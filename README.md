# SmartCampus: نظام أتمتة القاعات (Classroom + Hall 1)

```
smartcampus/
├── database/smartcampus.sql          قاعدة البيانات (PostgreSQL)
├── backend/                          الباك اند (FastAPI) + الداشبورد
│   ├── main.py                       الـ API واللوب الأساسي
│   ├── controller.py                 منطق السيناريو لكل غرفة
│   ├── db.py                         الكتابة والقراءة من PostgreSQL
│   ├── mqtt_link.py                  الاتصال بالبورد عن طريق MQTT (Mosquitto)
│   ├── simulator.py                  بورد وهمية للتجربة من غير هاردوير
│   ├── static/index.html             الداشبورد (3D + تحكم يدوي)
│   ├── static/three.min.js           مكتبة الـ 3D (عشان تشتغل من غير نت)
│   ├── requirements.txt
│   └── run.bat
├── mosquitto/                        إعداد Mosquitto للويندوز
│   ├── mosquitto.conf                listener 1883 0.0.0.0 + allow_anonymous true
│   ├── run_mosquitto.bat             تشغيل Mosquitto بالإعداد ده
│   └── open_firewall_1883.bat        فتح بورت 1883 في الفايروول
└── firmware/SmartCampus_Automation/SmartCampus_Automation.ino   كود ESP32-S3
```

## خطوات التشغيل

1. **الداتا بيز**: افتح pgAdmin أو psql على داتا بيز `SmartCampus` وشغّل
   `database/smartcampus.sql`. الملف آمن على الداتا بيز القديمة: مش بيمسح حاجة،
   بيضيف الجداول والأعمدة الناقصة بس.
2. **Mosquitto**: (متسطب على الجهاز) من فولدر `mosquitto` كليك يمين على
   `open_firewall_1883.bat` ثم Run as administrator (مرة واحدة بس)، وبعدين كليك يمين على
   `run_mosquitto.bat` ثم Run as administrator، والشباك يفضل مفتوح.
   Mosquitto 2 من غير الإعداد ده بيسمع على localhost بس ومش هيقبل البورد.
3. **الباك اند**: من فولدر `backend` شغّل `run.bat` (أو
   `pip install -r requirements.txt` ثم `uvicorn main:app --host 0.0.0.0 --port 8000`).
   حط باسورد الداتا بيز في متغير البيئة `DB_PASSWORD` (أو مكان `YOUR_DB_PASSWORD` في `main.py`).
4. **الداشبورد**: افتح `http://localhost:8000/`. لو البورد مش متوصلة هتلاقي
   "No board connected" ومفيش أي قراءات (--). لو عايز تجرب من غير هاردوير، فيه
   قسم **Simulation** تحت في الداشبورد: بيشغّل بورد وهمية والقراءات بيتكتب جنبها SIM،
   ومش بيلمس البورد الحقيقية خالص.
5. **البورد**: افتح `SmartCampus_Automation.ino` في Arduino IDE.
   - المكتبات: ESP32Servo، DHT sensor library (Adafruit) + Adafruit Unified Sensor، ArduinoJson v7، PubSubClient
   - Board: ESP32S3 Dev Module، Flash 16MB، PSRAM OPI
   - `MQTT_SERVER` = `192.168.137.1` (IP الهوت سبوت في ويندوز)، والواي فاي `DESKTOP`، واكتب باسورد الواي فاي مكان `YOUR_WIFI_PASSWORD` في `WIFI_PASS`
   - ارفع واستخدم بورت UART اليمين بس (GPIO20 هو FAN2)
   - شغّل الهوت سبوت "DESKTOP" من اللابتوب، والبورد هتتصل لوحدها والداشبورد هيكتب "Board connected"

> لمبة الـ RGB على البورد: أزرق = بتدور على الواي فاي، بنفسجي = الواي فاي تمام بس Mosquitto مش بيرد،
> برتقالي = Mosquitto تمام بس الباك اند مش شغال، أخضر = كله تمام، أحمر سريع = حريق.

## توبيكات MQTT (room_id: 1 = Classroom، 2 = Hall 1)

| Topic | الاتجاه | المحتوى |
|---|---|---|
| smartcampus/classroom/{id}/sensor | البورد → الباك اند (كل ثانية) | `{"temperature":24.1,"humidity":55,"motion_detected":false,"flame_detected":false,"flame_raw":3900}` |
| smartcampus/classroom/{id}/command | الباك اند → البورد | `{"tec":1,"fan":1,"light":1,"door":1,"buzzer":0,"fire":0}` أو `{"target":"light","action":"ON"}` |
| smartcampus/classroom/{id}/status | البورد → (retained) | حالة الريليهات الفعلية |
| smartcampus/device/status | البورد (retained + Last Will) | online / offline |

تجربة سريعة من غير الباك اند (والـ backend مقفول):
`mosquitto_sub -h 192.168.137.1 -t "smartcampus/#" -v` و
`mosquitto_pub -h 192.168.137.1 -t smartcampus/classroom/1/command -m "{\"target\":\"light\",\"action\":\"ON\"}"`

## السيناريو (للغرفتين، كل غرفة لوحدها)

| الوقت من Start | اللي بيحصل |
|---|---|
| 0 ث | التكييف (TEC + المراوح) يتسمح له يشتغل: يشتغل لو الحرارة أعلى من 25° ويطفي عند 24° |
| 30 ث | الأنوار تنور والباب يتفتح |
| 60 ث | المحاضرة تبدأ (مدتها دقيقتين) |
| نهاية المحاضرة | فيه محاضرة بعدها في الجدول؟ الباب يفضل مفتوح والمحاضرة اللي بعدها تبدأ. مفيش؟ نستنى 30 ث ونقفل الباب والأنوار والتكييف |
| حريق في أي وقت | TEC + المراوح OFF فورًا، الباب يفتح فورًا، الأنوار ON (لو منورة تفضل)، بازر الغرفة ON |

كل التوقيتات والحرارة في جدول `settings` في الداتا بيز. جدول العرض في `demo_schedule`
(افتراضيًا: Classroom فيها محاضرتين، Hall فيها محاضرة واحدة، عشان يبان الفرق) وتقدر
تعدله من الداشبورد.

## حساس الحركة (RCWL-0516)

- **وقت المحاضرة:** لو مفيش حركة دقيقة كاملة، الأنوار والتكييف يطفوا والباب يفضل مفتوح، وأول ما ترجع حركة يرجعوا.
- **والغرفة مقفولة:** أي حركة = تنبيه أمان والأنوار تنور، وتطفي بعد 30 ثانية من آخر حركة.
- **لو الحساس معلّق** (بيقرا حركة 3 دقايق من غير انقطاع) بيتجاهل لحد ما يقرا "لا". وتقدر تخليه "متجاهل" من الداشبورد.
- البورد بتفلتر القراية: لازم تثبت 300ms قبل ما تتحسب.

## التحكم اليدوي

كل حمل في كل غرفة له 3 حالات: **تلقائي / تشغيل / إيقاف**. TEC والمراوح على ريليهات
منفصلة (CH1/CH2 و CH3/CH4)، فتقدر تطفي الـ TEC لوحده وتسيب المراوح شغالة (فيه زرار
جاهز لده). "رجّع الكل تلقائي" بيرجّع الغرفة للسيناريو. الحريق بيكسب على اليدوي في كل
حاجة ما عدا البازر (عشان تقدر تسكّته).

## الحريق على البورد

البورد بتنفذ إجراءات الحريق بنفسها فورًا، حتى لو الواي فاي أو الباك اند واقعين. للتجربة من
غير نار: اكتب `f` (Classroom) أو `g` (Hall) في Serial Monitor، و`s` يطبع الحالة.

## الـ API (للتوثيق)

| Method | Path | الوظيفة |
|---|---|---|
| POST | /api/scenario/start | بدء السيناريو |
| POST | /api/scenario/stop | إيقاف السيناريو |
| POST | /api/rooms/{1,2}/override | `{"device":"tec","value":false}`، و `null` = تلقائي |
| POST | /api/rooms/{1,2}/auto | رجوع الكل تلقائي |
| POST | /api/all-off | كله يطفي والأبواب تتقفل |
| PUT  | /api/rooms/{1,2}/schedule | `{"lectures":["...","..."]}` |
| GET  | /api/state | الحالة الكاملة للداشبورد |
| POST | /api/device/sync | بديل HTTP للـ MQTT (للاختبار بس) |

كل الـ API موثقة تفاعليًا على `http://localhost:8000/docs`.
