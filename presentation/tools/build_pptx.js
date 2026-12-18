const pptxgen = require('pptxgenjs');
const fs = require('fs');
const IDS=["cover","team","agenda","problem","survey","solution","arch","hardware","dht","rcwl","flame","flowA","flowB","maquette","subsys","wiring","lecture","sim","modes","fire","evening","dash","backend","challenges","impact","deploy","next","thanks"];
const NAMES=["Ahmed Mohamed Saber","Rokia Hazem AbdELKORNA","Mohamed Yusuf Ali","Sarah Mohamed Shaban","Ahmed Mohamed Ali","Aliaa Abdelhameed Mohamed"];
const SPK={cover:0,team:0,agenda:0,problem:0,survey:0,solution:1,arch:1,hardware:1,dht:2,rcwl:2,flame:2,flowA:2,flowB:2,maquette:3,subsys:3,wiring:3,lecture:4,sim:4,modes:4,fire:4,evening:4,dash:5,backend:5,challenges:5,impact:5,deploy:5,next:5};
const NOTE={
 cover:"Welcome the committee. Smart Campus, under the supervision of Dr. Ahmed Tohamy.",
 team:"Introduce the six presenters in speaking order. The talk follows one day in the two rooms.",
 agenda:"Four parts: problem, proposal, plan, implementation, and who presents each.",
 problem:"Lights and AC are switched by hand and left on. Two empty rooms here still use about 2 kW. Survey: six rooms, three questions per period.",
 survey:"199 of 223 empty periods (89.2%) still had lights or AC on. Grey bars: empty periods. Red: empty but powered. Hand over to the solution.",
 solution:"Sense, check, act. Sensors read the room, the system checks the schedule, then lights, AC and door respond. An emergency always wins.",
 arch:"Sensors to ESP32-S3, MQTT through Mosquitto, FastAPI with PostgreSQL, and the 2D/3D dashboard. Readings every second, commands on change.",
 hardware:"ESP32-S3, 8-channel relay, DHT22, RCWL-0516, flame sensor. The relays are ready for 220 V loads.",
 dht:"DHT22 reads every 2.5 s. AC on at 25 °C, off at 24 °C, only while a lecture needs the room.",
 rcwl:"Microwave radar, covers the whole room, works in the dark. Empty for 1 minute: lights and AC off, door stays open. Video plays faster than real time.",
 flame:"IR flame sensor, faster than smoke or heat sensors. We read the analog pin, so sensitivity is set in code.",
 flowA:"Temperature controls the AC. Humidity is monitored only.",
 flowB:"Motion: energy saving during a lecture, security alert when locked. Flame: confirmed twice, then the emergency response.",
 maquette:"Our CAD model of the hall and classroom. The basement holds the controller, relays and power.",
 subsys:"Four outputs per room: AC (thermocouple and fans together), SG90 door, 12 V LED strip, buzzer.",
 wiring:"Full schematic: ESP32-S3, 12 V supply with two LM2596 converters, sensors, relays and loads.",
 lecture:"0 s AC allowed, 30 s lights and door, 60 s lecture, at the end close after 30 s if no lecture follows.",
 sim:"Recording of the day simulation at 3×. In the web version this slide is interactive: timeline, lecturer absent, fire, intruder, energy totals.",
 modes:"Automatic by schedule and sensors, or manual from the dashboard: Auto, On or Off per device. All Auto hands control back.",
 fire:"Flame confirmed: AC off, door open, lights on, buzzer on, on the board itself. Students evacuate.",
 evening:"Last lecture ends, wait 30 s, room closes and locks. Motion in a locked room triggers a security alert.",
 dash:"2D view for readings and manual control, 3D view of this same model driven by live data.",
 backend:"MQTT carries data, FastAPI runs the logic and API, PostgreSQL stores readings and events.",
 challenges:"False fire alarms, a GPIO shared with USB, broker reachability, a stuck motion sensor, and how each was fixed.",
 impact:"About 112 kWh saved per week, about 450 per month, about 1,570 per semester, assuming about 1 kW per hall.",
 deploy:"One ESP32 covers two halls as built, about four with an expander. Needs 220 V relays, Wi-Fi, one server and approvals.",
 next:"Compare with published research, gradual dimming, the real timetable, measured energy reports.",
 thanks:"Thank the committee and take questions."
};
const CLIP={rcwl:1,lecture:1,sim:1,fire:1};
const pres=new pptxgen(); pres.layout='LAYOUT_WIDE'; pres.title='Smart Campus Defense';
IDS.forEach((id,i)=>{
  const s=pres.addSlide(); const n=String(i+1).padStart(2,'0');
  const img=`/home/user/pp/jpg/${n}.jpg`;
  const mp4=`/home/user/pp/${id}.mp4`;
  if(CLIP[id] && fs.existsSync(mp4)){
    s.addMedia({type:'video',path:mp4,x:0,y:0,w:13.333,h:7.5,cover:'image/jpeg;base64,'+fs.readFileSync(img).toString('base64')});
  } else s.addImage({path:img,x:0,y:0,w:13.333,h:7.5,altText:id});
  const sp=SPK[id]; s.addNotes((sp!=null?`Speaker ${sp+1}: ${NAMES[sp]}\n\n`:'')+NOTE[id]);
});
pres.writeFile({fileName:'/mnt/project-files/presentation/SmartCampus_Defense_backup.pptx'}).then(f=>console.log('wrote',f));
