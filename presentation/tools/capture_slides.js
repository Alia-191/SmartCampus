const {chromium}=require('/opt/node-tools/node_modules/playwright');
const IDS=["cover","team","agenda","problem","survey","solution","arch","hardware","dht","rcwl","flame","flowA","flowB","maquette","subsys","wiring","lecture","sim","modes","fire","evening","dash","backend","challenges","impact","deploy","next","thanks"];
const STILL_T={cover:6,team:4,agenda:4,problem:6,survey:5,solution:11,arch:4,hardware:4,dht:9,rcwl:3,flame:6,flowA:3,flowB:3,maquette:4,subsys:2,wiring:3,lecture:17,sim:12,modes:4,fire:7,evening:12,dash:3,backend:4,challenges:4,impact:6,deploy:5,next:4,thanks:5};
const CLIPS={lecture:[2,24],fire:[1,15],sim:[0,16],rcwl:[0,20]};
(async()=>{
 const b=await chromium.launch({args:['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader','--ignore-gpu-blocklist']});
 const only=process.argv[2], from=+(process.argv[3]||0);
 const p=await b.newPage({viewport:only==='clips'?{width:1280,height:720}:{width:1920,height:1080}});
 await p.addInitScript(()=>{
   let now=0; const q=[]; window.__q=q;
   performance.now=()=>now; window.requestAnimationFrame=cb=>{q.push(cb);return q.length;};
   window.__step=(ms)=>{now+=ms; const cbs=q.splice(0); cbs.forEach(cb=>cb(now));};
 });
 p.on('pageerror',e=>console.log('ERR',e.message));
 await p.goto('file:///home/user/SmartCampus_Defense_offline.html#cover');
 // advance until model ready
 for(let i=0;i<4000;i++){ await p.evaluate(()=>window.__step(50)); if(await p.evaluate(()=>document.getElementById('load').style.display==='none')) break; await p.waitForTimeout(5);}
 await p.addStyleTag({content:'.bot{display:none!important}.s{transition:none!important}#sun{transition:none!important}.ribbon .dot,.ribbon .now{transition:none!important}'});
 for(let i=0;i<IDS.length;i++){
   const id=IDS[i]; if(i<from) continue; if(only==='clips' && !CLIPS[id]) continue;
   await p.evaluate(h=>{location.hash=h},'#'+id);
   await p.waitForTimeout(50);
   if(id==='sim'){ await p.evaluate(()=>document.querySelector('[data-spd="12"]').click()); }
   const step=async(sec)=>{for(let k=0;k<Math.round(sec*10);k++) await p.evaluate(()=>window.__step(100));};
   if(only!=='clips'){ await step(STILL_T[id]); await p.screenshot({path:`/home/user/pp/still/${String(i+1).padStart(2,'0')}.png`}); }
   else {
     const [a,z]=CLIPS[id]; await step(a);
     const n=Math.round((z-a)*12);
     for(let f=0;f<n;f++){ await p.evaluate(()=>window.__step(83)); await p.screenshot({path:`/home/user/pp/clip/${id}_${String(f).padStart(4,'0')}.jpg`,type:'jpeg',quality:85}); }
     console.log('clip',id,n);
   }
 }
 await b.close();
})();
