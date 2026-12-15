import {spawn} from 'node:child_process'; import fs from 'node:fs';
const [port,prof]=process.argv.slice(2); fs.rmSync(prof,{recursive:true,force:true});
const ch=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--user-data-dir='+prof,'--remote-debugging-port=0','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--use-mock-keychain','--window-size=1440,900','about:blank'],{stdio:'ignore'});
const zz=ms=>new Promise(r=>setTimeout(r,ms));
let code=0;
try{
 let dp; for(let i=0;i<100&&!dp;i++){await zz(100);try{dp=fs.readFileSync(prof+'/DevToolsActivePort','utf8').split('\n')[0]}catch{}}
 const t=(await (await fetch(`http://127.0.0.1:${dp}/json`)).json()).find(x=>x.type==='page');
 const ws=new WebSocket(t.webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r);
 let id=0; const w={}; ws.onmessage=m=>{m=JSON.parse(m.data); if(m.id)w[m.id](m.result)};
 const call=(method,params={})=>new Promise(r=>{w[++id]=r;ws.send(JSON.stringify({id,method,params}))});
 await call('Page.enable');
 await call('Page.addScriptToEvaluateOnNewDocument',{source:`window.__t=[];const f=window.fetch;window.fetch=async(...a)=>{const t0=performance.now();const r=await f(...a);const j=r.json.bind(r);r.json=async()=>{const x=await j();__t.push([String(a[0]),t0,performance.now()]);return x};return r}`});
 await call('Page.navigate',{url:`http://127.0.0.1:${port}/`}); await zz(4000);
 await call('Runtime.evaluate',{expression:'__t.length=0'}); await zz(20000);
 const r=await call('Runtime.evaluate',{returnByValue:true,expression:`({t:__t,hidden:document.hidden,fps:document.querySelector('#fps').textContent})`});
 const {t:T,hidden,fps}=r.result.value; const tr=T.filter(x=>x[0]==='/api/traces');
 const q=(v,p)=>{v=[...v].sort((a,b)=>a-b);return +v[Math.floor((v.length-1)*p)].toFixed(2)}; const s=v=>({n:v.length,median:q(v,.5),p10:q(v,.1),p90:q(v,.9),p99:q(v,.99),max:q(v,1)});
 const gap=tr.slice(1).map((x,i)=>x[1]-tr[i][1]);
 const D=k=>s(T.filter(x=>x[0].startsWith(k)).map(x=>x[2]-x[1]));
 const other=[];for(let i=0;i<tr.length-1;i++){const a=tr[i][1],b=tr[i+1][1];other.push(b-a-T.filter(x=>x[1]>=a&&x[1]<b).reduce((u,x)=>u+x[2]-x[1],0))}
 console.log(JSON.stringify({hidden,fps,round:s(gap),traces:D('/api/traces'),menu:D('/api/menu'),meas:D('/api/meas'),outside_fetch:s(other),raw:T}));
 ws.close();
}catch(e){console.error(e);code=1}finally{ch.kill();await new Promise(r=>ch.exitCode!==null||ch.signalCode?r():ch.on('exit',r));process.exit(code)}
