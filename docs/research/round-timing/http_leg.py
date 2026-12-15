import sys; sys.dont_write_bytecode=True
import http.client, json, subprocess, time, socket, os
H=sys.argv[1]; sys.path.insert(0,H)
S=os.path.dirname(os.path.abspath(__file__))
pc=time.perf_counter
def st(n,v):
    v=sorted(v);q=lambda p:round(v[int((len(v)-1)*p)],2)
    r=dict(n=len(v),median=q(.5),p10=q(.1),p90=q(.9),p99=q(.99),max=q(1));print(n,r,flush=True);return r
out={}
import gui
b=gui.SyntheticBackend()
for n,f in (("backend read_traces (synthetic only)",b.read_traces),("backend read_meas (synthetic only)",b.read_meas)):
    v=[]
    for _ in range(500): a=pc();f();v.append((pc()-a)*1e3)
    out[n]={"raw":v,**st(n,v)}
k=socket.socket();k.bind(("127.0.0.1",0));port=k.getsockname()[1];k.close()
srv=subprocess.Popen([sys.executable,"-B",H+"/gui.py","--synthetic","--port",str(port)],stdout=subprocess.DEVNULL)
try:
    time.sleep(1); assert srv.poll() is None
    for u in ("/api/traces","/api/menu?items=TIM","/api/meas"):
        v=[]
        for _ in range(500):
            a=pc();c=http.client.HTTPConnection("127.0.0.1",port);c.request("GET",u);r=c.getresponse();d=json.loads(r.read());c.close();v.append((pc()-a)*1e3)
        out[u]={"raw":v,**st(u+" new connection",v)}
        print("   http version",r.version,"will_close",r.will_close)
    if len(sys.argv)>2:
        js=S+"/page_rate.mjs"
        r=subprocess.run(["node",js,str(port),S+"/chrome-profile"],capture_output=True,text=True,timeout=90)
        print(r.stdout[-3000:],r.stderr[-1500:]); 
        if r.returncode==0: out["page"]=json.loads(r.stdout.splitlines()[-1])
finally:
    srv.terminate();srv.wait()
json.dump(out,open(S+"/http-leg.json","w"))
