-- =====================================================================
-- SmartCampus — قاعدة البيانات (PostgreSQL)
-- ---------------------------------------------------------------------
-- الملف ده آمن يتشغل:
--   * على داتا بيز فاضية (هيعمل كل حاجة من الأول)
--   * أو على الداتا بيز القديمة بتاعتك (Database.sql) من غير ما يمسح بيانات:
--     كل CREATE فيه IF NOT EXISTS، وكل INSERT فيه ON CONFLICT DO NOTHING،
--     والجداول القديمة بتتوسع بـ ALTER ... ADD COLUMN IF NOT EXISTS.
--
-- التشغيل:
--   psql -U postgres -d SmartCampus -f smartcampus.sql
--
-- ربط الغرف بالهاردوير (hw_channel):
--   1 = Classroom  (TEC1/FAN1/LED1/DOOR1/BUZZ1/DHT1/RCWL1/FLAME1)
--   2 = Hall 1     (TEC2/FAN2/LED2/DOOR2/BUZZ2/DHT2/RCWL2/FLAME2)
-- =====================================================================

BEGIN;   -- كل الملف في transaction واحدة، والـ COMMIT في الآخر بيحفظها

-- 1) المباني
CREATE TABLE IF NOT EXISTS buildings (
    building_id SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE
);

-- 2) الغرف
CREATE TABLE IF NOT EXISTS rooms (
    room_id     SERIAL PRIMARY KEY,
    building_id INT NOT NULL REFERENCES buildings(building_id),
    room_name   VARCHAR(50) NOT NULL,
    room_type   VARCHAR(20) NOT NULL CHECK (room_type IN ('hall','class')),
    UNIQUE (building_id, room_name)
);
-- رقم القناة على البورد (1 أو 2) — ده اللي بيربط الغرفة بالبنات
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS hw_channel SMALLINT UNIQUE
    CHECK (hw_channel IN (1,2));

-- 3) أجهزة IoT (بورد ESP32-S3 واحدة للغرفتين، صف لكل غرفة)
CREATE TABLE IF NOT EXISTS iot_devices (
    device_id   SERIAL PRIMARY KEY,
    room_id     INT NOT NULL REFERENCES rooms(room_id),
    device_name VARCHAR(50) NOT NULL,
    mac_address VARCHAR(17) UNIQUE,
    status      VARCHAR(10) NOT NULL DEFAULT 'offline'
                CHECK (status IN ('online','offline')),
    last_seen   TIMESTAMPTZ
);

-- 4) قراءات الحساسات (كل 5 ثواني لكل غرفة)
CREATE TABLE IF NOT EXISTS sensor_readings (
    reading_id      BIGSERIAL PRIMARY KEY,
    device_id       INT NOT NULL REFERENCES iot_devices(device_id),
    room_id         INT NOT NULL REFERENCES rooms(room_id),
    temperature     NUMERIC(4,1),
    humidity        NUMERIC(4,1),
    motion_detected BOOLEAN,
    flame_detected  BOOLEAN DEFAULT FALSE,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS flame_raw INT;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS source VARCHAR(10) DEFAULT 'device';
CREATE INDEX IF NOT EXISTS idx_readings_room_time ON sensor_readings (room_id, recorded_at DESC);

-- 5) سجل الأوامر (كل تغيير في حالة أي حمل)
CREATE TABLE IF NOT EXISTS device_commands (
    command_id  BIGSERIAL PRIMARY KEY,
    room_id     INT NOT NULL REFERENCES rooms(room_id),
    device_id   INT NOT NULL REFERENCES iot_devices(device_id),
    target      VARCHAR(10) NOT NULL,
    action      VARCHAR(10) NOT NULL,
    reason      VARCHAR(100),
    sent_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    status      VARCHAR(10) NOT NULL DEFAULT 'sent'
                CHECK (status IN ('sent','confirmed','failed'))
);
-- القيود القديمة كانت بتسمح بـ fan/light/door_lock بس؛ نوسّعها للأحمال الجديدة
ALTER TABLE device_commands DROP CONSTRAINT IF EXISTS device_commands_target_check;
ALTER TABLE device_commands DROP CONSTRAINT IF EXISTS device_commands_action_check;
ALTER TABLE device_commands ADD CONSTRAINT device_commands_target_check
    CHECK (target IN ('tec','fan','light','door','buzzer','fan_old','door_lock'));
ALTER TABLE device_commands ADD CONSTRAINT device_commands_action_check
    CHECK (action IN ('ON','OFF','OPEN','CLOSE','LOCK','UNLOCK'));
ALTER TABLE device_commands ADD COLUMN IF NOT EXISTS source VARCHAR(10) DEFAULT 'auto';  -- auto | manual | fire

-- 6) الدكاترة
CREATE TABLE IF NOT EXISTS instructors (
    instructor_id  SERIAL PRIMARY KEY,
    full_name      VARCHAR(100) NOT NULL
);

-- 7) الجدول الأسبوعي الحقيقي (للتشغيل الفعلي بعد العرض)
CREATE TABLE IF NOT EXISTS class_schedule (
    slot_id       SERIAL PRIMARY KEY,
    room_id       INT NOT NULL REFERENCES rooms(room_id),
    instructor_id INT NOT NULL REFERENCES instructors(instructor_id),
    course_name   VARCHAR(100) NOT NULL,
    iso_dow       SMALLINT NOT NULL CHECK (iso_dow BETWEEN 1 AND 7),
    start_time    TIME NOT NULL,
    end_time      TIME NOT NULL,
    CHECK (end_time > start_time)
);

-- 8) جدول العرض (المحاكاة): المحاضرات المتتالية لكل غرفة بعد ما تدوس Start
--    عدد الصفوف لكل غرفة = عدد المحاضرات ورا بعض. لو فيه محاضرة بعدها
--    الباب يفضل مفتوح، لو مفيش يستنى 30 ثانية ويقفل كل حاجة.
CREATE TABLE IF NOT EXISTS demo_schedule (
    demo_id       SERIAL PRIMARY KEY,
    room_id       INT NOT NULL REFERENCES rooms(room_id),
    lecture_order SMALLINT NOT NULL CHECK (lecture_order >= 1),
    course_name   VARCHAR(100) NOT NULL,
    instructor_id INT REFERENCES instructors(instructor_id),
    UNIQUE (room_id, lecture_order)
);

-- 9) إنذارات الحريق
CREATE TABLE IF NOT EXISTS fire_alert (
    alert_id     SERIAL PRIMARY KEY,
    room_id      INT NOT NULL REFERENCES rooms(room_id),
    device_id    INT NOT NULL REFERENCES iot_devices(device_id),
    triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at  TIMESTAMPTZ,
    status       VARCHAR(10) NOT NULL DEFAULT 'ACTIVE'
                 CHECK (status IN ('ACTIVE','RESOLVED'))
);

-- 10) الحالة اللحظية لكل غرفة (صف لكل غرفة)
CREATE TABLE IF NOT EXISTS device_status (
    room_id      INTEGER PRIMARY KEY REFERENCES rooms(room_id),
    light_state  VARCHAR(3),
    ac_state     VARCHAR(3),
    received_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS light_state VARCHAR(3);
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS ac_state VARCHAR(3);
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS received_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS tec_on     BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS fan_on     BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS light_on   BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS door_open  BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS buzzer_on  BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS fire       BOOLEAN DEFAULT FALSE;
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS phase      VARCHAR(20);
ALTER TABLE device_status ADD COLUMN IF NOT EXISTS overrides  JSONB DEFAULT '{}'::jsonb;

-- 11) تشغيلات السيناريو (كل ضغطة Start)
CREATE TABLE IF NOT EXISTS scenario_runs (
    run_id      SERIAL PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at    TIMESTAMPTZ,
    status      VARCHAR(12) NOT NULL DEFAULT 'running'
                CHECK (status IN ('running','finished','stopped')),
    mode        VARCHAR(10) NOT NULL DEFAULT 'device'   -- device | sim
);

-- 12) سجل الأحداث اللي بيظهر في الداشبورد
CREATE TABLE IF NOT EXISTS events (
    event_id    BIGSERIAL PRIMARY KEY,
    room_id     INT REFERENCES rooms(room_id),
    run_id      INT REFERENCES scenario_runs(run_id),
    kind        VARCHAR(20) NOT NULL,      -- scenario | ac | door | fire | motion | security | manual | system
    message     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (created_at DESC);

-- 13) الإعدادات (التوقيتات بالثواني والحرارة بالدرجة المئوية)
CREATE TABLE IF NOT EXISTS settings (
    key   VARCHAR(50) PRIMARY KEY,
    value VARCHAR(100) NOT NULL
);
INSERT INTO settings (key, value) VALUES
 ('ac_lead_seconds',      '60'),   -- التكييف يشتغل قبل المحاضرة بدقيقة
 ('open_after_ac_seconds','30'),   -- الأنوار والأبواب بعد التكييف بـ 30 ثانية
 ('lecture_seconds',      '120'),  -- زمن المحاضرة في العرض = دقيقتين
 ('close_delay_seconds',  '30'),   -- لو مفيش محاضرة بعدها: نستنى 30 ثانية ونقفل
 ('temp_on_c',            '25'),   -- التكييف يشتغل لو الحرارة أعلى من 25
 ('temp_off_c',           '24'),   -- ويطفي أول ما توصل 24
 ('motion_empty_seconds', '60'),   -- مفيش حركة دقيقة وقت المحاضرة = أنوار وتكييف OFF
 ('intruder_hold_seconds','30'),   -- حركة والغرفة مقفولة: النور يفضل 30 ث بعد آخر حركة
 ('motion_stuck_seconds', '180'),  -- حركة من غير انقطاع 3 دقايق = الحساس معلّق، يتجاهل
 ('motion_enabled',       'true')  -- false = تجاهل حساس الحركة في القرارات
ON CONFLICT (key) DO NOTHING;
-- حد فصل التكييف بقى 24 (لو الداتا بيز لسه على القيمة القديمة 21)
UPDATE settings SET value = '24' WHERE key = 'temp_off_c' AND value = '21';

-- =====================================================================
-- بيانات البداية
-- =====================================================================
INSERT INTO buildings (name) VALUES ('Engineering Building')
ON CONFLICT (name) DO NOTHING;

INSERT INTO rooms (building_id, room_name, room_type)
SELECT b.building_id, v.room_name, v.room_type
FROM (VALUES ('Hall 1','hall'), ('Classroom','class')) AS v(room_name, room_type)
JOIN buildings b ON b.name = 'Engineering Building'
ON CONFLICT (building_id, room_name) DO NOTHING;

UPDATE rooms SET hw_channel = 1 WHERE room_name = 'Classroom' AND hw_channel IS NULL
  AND NOT EXISTS (SELECT 1 FROM rooms WHERE hw_channel = 1);
UPDATE rooms SET hw_channel = 2 WHERE room_name = 'Hall 1' AND hw_channel IS NULL
  AND NOT EXISTS (SELECT 1 FROM rooms WHERE hw_channel = 2);

INSERT INTO iot_devices (room_id, device_name)
SELECT r.room_id, 'ESP32-S3 / CH' || r.hw_channel
FROM rooms r
WHERE r.hw_channel IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM iot_devices d WHERE d.room_id = r.room_id);

-- اسم دكتور تجريبي (اختياري): لو جدول instructors عندك فيه أعمدة زيادة إجبارية
-- السطر ده بيتخطى من غير ما يوقف باقي الملف
DO $$
BEGIN
  INSERT INTO instructors (full_name)
  SELECT 'Dr. Eman Fawzy'
  WHERE NOT EXISTS (SELECT 1 FROM instructors WHERE full_name = 'Dr. Eman Fawzy');
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'instructor sample skipped: %', SQLERRM;
END $$;

-- جدول العرض الافتراضي: Classroom فيها محاضرتين ورا بعض، Hall فيها محاضرة واحدة
-- (عشان العرض يوري الحالتين: الباب يفضل مفتوح، والقفل بعد 30 ثانية)
INSERT INTO demo_schedule (room_id, lecture_order, course_name, instructor_id)
SELECT r.room_id, v.ord, v.course, (SELECT MIN(instructor_id) FROM instructors)
FROM (VALUES ('Classroom', 1, 'Embedded Systems'),
             ('Classroom', 2, 'IoT Networks'),
             ('Hall 1',    1, 'Control Engineering')) AS v(room, ord, course)
JOIN rooms r ON r.room_name = v.room
ON CONFLICT (room_id, lecture_order) DO NOTHING;

COMMIT;  -- حفظ نهائي (حتى لو Auto commit مقفول في pgAdmin)

-- تأكيد: الرسالة دي بتظهر في تاب Messages
DO $$
BEGIN
  RAISE NOTICE 'SmartCampus OK: % tables in public, % rooms',
    (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'),
    (SELECT count(*) FROM rooms WHERE hw_channel IS NOT NULL);
END $$;
SELECT room_id, room_name, hw_channel FROM rooms ORDER BY hw_channel;
