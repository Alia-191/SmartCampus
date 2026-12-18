-- =====================================================================
-- SmartCampus — Database (PostgreSQL)
-- ---------------------------------------------------------------------
-- This file is safe to run:
--   * on an empty database (creates everything from scratch)
--   * or on your existing old database (Database.sql) without deleting data:
--     every CREATE uses IF NOT EXISTS, every INSERT uses ON CONFLICT DO NOTHING,
--     and old tables are extended with ALTER ... ADD COLUMN IF NOT EXISTS.
--
-- Running:
--   psql -U postgres -d SmartCampus -f smartcampus.sql
--
-- Mapping rooms to hardware (hw_channel):
--   1 = Classroom  (TEC1/FAN1/LED1/DOOR1/BUZZ1/DHT1/RCWL1/FLAME1)
--   2 = Hall 1     (TEC2/FAN2/LED2/DOOR2/BUZZ2/DHT2/RCWL2/FLAME2)
-- =====================================================================

BEGIN;   -- the whole file runs in one transaction; the COMMIT at the end saves it

-- 1) Buildings
CREATE TABLE IF NOT EXISTS buildings (
    building_id SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE
);

-- 2) Rooms
CREATE TABLE IF NOT EXISTS rooms (
    room_id     SERIAL PRIMARY KEY,
    building_id INT NOT NULL REFERENCES buildings(building_id),
    room_name   VARCHAR(50) NOT NULL,
    room_type   VARCHAR(20) NOT NULL CHECK (room_type IN ('hall','class')),
    UNIQUE (building_id, room_name)
);
-- channel number on the board (1 or 2) — this maps the room to its pins
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS hw_channel SMALLINT UNIQUE
    CHECK (hw_channel IN (1,2));

-- 3) IoT devices (one ESP32-S3 board for both rooms, one row per room)
CREATE TABLE IF NOT EXISTS iot_devices (
    device_id   SERIAL PRIMARY KEY,
    room_id     INT NOT NULL REFERENCES rooms(room_id),
    device_name VARCHAR(50) NOT NULL,
    mac_address VARCHAR(17) UNIQUE,
    status      VARCHAR(10) NOT NULL DEFAULT 'offline'
                CHECK (status IN ('online','offline')),
    last_seen   TIMESTAMPTZ
);

-- 4) Sensor readings (every 5 seconds per room)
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

-- 5) Command log (every state change of any load)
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
-- the old constraints only allowed fan/light/door_lock; extend them for the new loads
ALTER TABLE device_commands DROP CONSTRAINT IF EXISTS device_commands_target_check;
ALTER TABLE device_commands DROP CONSTRAINT IF EXISTS device_commands_action_check;
ALTER TABLE device_commands ADD CONSTRAINT device_commands_target_check
    CHECK (target IN ('tec','fan','light','door','buzzer','fan_old','door_lock'));
ALTER TABLE device_commands ADD CONSTRAINT device_commands_action_check
    CHECK (action IN ('ON','OFF','OPEN','CLOSE','LOCK','UNLOCK'));
ALTER TABLE device_commands ADD COLUMN IF NOT EXISTS source VARCHAR(10) DEFAULT 'auto';  -- auto | manual | fire

-- 6) Instructors
CREATE TABLE IF NOT EXISTS instructors (
    instructor_id  SERIAL PRIMARY KEY,
    full_name      VARCHAR(100) NOT NULL
);

-- 7) Real weekly schedule (for actual operation after the demo)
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

-- 8) Demo schedule (simulation): consecutive lectures per room after pressing Start
--    rows per room = number of back-to-back lectures. If another lecture follows
--    the door stays open; otherwise wait 30 seconds and close everything.
CREATE TABLE IF NOT EXISTS demo_schedule (
    demo_id       SERIAL PRIMARY KEY,
    room_id       INT NOT NULL REFERENCES rooms(room_id),
    lecture_order SMALLINT NOT NULL CHECK (lecture_order >= 1),
    course_name   VARCHAR(100) NOT NULL,
    instructor_id INT REFERENCES instructors(instructor_id),
    UNIQUE (room_id, lecture_order)
);

-- 9) Fire alarms
CREATE TABLE IF NOT EXISTS fire_alert (
    alert_id     SERIAL PRIMARY KEY,
    room_id      INT NOT NULL REFERENCES rooms(room_id),
    device_id    INT NOT NULL REFERENCES iot_devices(device_id),
    triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at  TIMESTAMPTZ,
    status       VARCHAR(10) NOT NULL DEFAULT 'ACTIVE'
                 CHECK (status IN ('ACTIVE','RESOLVED'))
);

-- 10) Live state per room (one row per room)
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

-- 11) Scenario runs (each Start press)
CREATE TABLE IF NOT EXISTS scenario_runs (
    run_id      SERIAL PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at    TIMESTAMPTZ,
    status      VARCHAR(12) NOT NULL DEFAULT 'running'
                CHECK (status IN ('running','finished','stopped')),
    mode        VARCHAR(10) NOT NULL DEFAULT 'device'   -- device | sim
);

-- 12) Event log shown on the dashboard
CREATE TABLE IF NOT EXISTS events (
    event_id    BIGSERIAL PRIMARY KEY,
    room_id     INT REFERENCES rooms(room_id),
    run_id      INT REFERENCES scenario_runs(run_id),
    kind        VARCHAR(20) NOT NULL,      -- scenario | ac | door | fire | motion | security | manual | system
    message     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (created_at DESC);

-- 13) Settings (timings in seconds, temperatures in degrees Celsius)
CREATE TABLE IF NOT EXISTS settings (
    key   VARCHAR(50) PRIMARY KEY,
    value VARCHAR(100) NOT NULL
);
INSERT INTO settings (key, value) VALUES
 ('ac_lead_seconds',      '60'),   -- AC starts one minute before the lecture
 ('open_after_ac_seconds','30'),   -- lights and doors 30 seconds after the AC
 ('lecture_seconds',      '120'),  -- lecture duration in the demo = two minutes
 ('close_delay_seconds',  '30'),   -- if no lecture follows: wait 30 seconds and close
 ('temp_on_c',            '25'),   -- AC turns on if temperature is above 25
 ('temp_off_c',           '24'),   -- and turns off once it reaches 24
 ('motion_empty_seconds', '60'),   -- no motion for a minute during a lecture = lights and AC OFF
 ('intruder_hold_seconds','30'),   -- motion while room is closed: lights stay on 30 s after last motion
 ('motion_stuck_seconds', '180'),  -- continuous motion for 3 minutes = sensor stuck, ignored
 ('motion_enabled',       'true')  -- false = ignore the motion sensor in decisions
ON CONFLICT (key) DO NOTHING;
-- AC cut-off threshold is now 24 (if the database still has the old value 21)
UPDATE settings SET value = '24' WHERE key = 'temp_off_c' AND value = '21';

-- =====================================================================
-- Seed data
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

-- sample instructor name (optional): if your instructors table has extra required columns
-- this line is skipped without stopping the rest of the file
DO $$
BEGIN
  INSERT INTO instructors (full_name)
  SELECT 'Dr. Eman Fawzy'
  WHERE NOT EXISTS (SELECT 1 FROM instructors WHERE full_name = 'Dr. Eman Fawzy');
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'instructor sample skipped: %', SQLERRM;
END $$;

-- default demo schedule: Classroom has two back-to-back lectures, Hall has one lecture
-- (so the demo shows both cases: door stays open, and closing after 30 seconds)
INSERT INTO demo_schedule (room_id, lecture_order, course_name, instructor_id)
SELECT r.room_id, v.ord, v.course, (SELECT MIN(instructor_id) FROM instructors)
FROM (VALUES ('Classroom', 1, 'Embedded Systems'),
             ('Classroom', 2, 'IoT Networks'),
             ('Hall 1',    1, 'Control Engineering')) AS v(room, ord, course)
JOIN rooms r ON r.room_name = v.room
ON CONFLICT (room_id, lecture_order) DO NOTHING;

COMMIT;  -- final save (even if Auto commit is off in pgAdmin)

-- confirmation: this message appears in the Messages tab
DO $$
BEGIN
  RAISE NOTICE 'SmartCampus OK: % tables in public, % rooms',
    (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'),
    (SELECT count(*) FROM rooms WHERE hw_channel IS NOT NULL);
END $$;
SELECT room_id, room_name, hw_channel FROM rooms ORDER BY hw_channel;
