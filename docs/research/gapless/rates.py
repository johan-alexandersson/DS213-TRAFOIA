"""PROTOTYPE - throwaway. Records at several rates with the current settings; needs a 1 kHz wave on CH A, GUI closed."""
import sys,time,statistics as st; sys.path.insert(0,'.')
from recording import *
s=SerialScope(); f=None; s.stream()
while not f: f=s.next_frame(s.n,2)
print({k:f['menu'][k] for k in ('CPA','RNA','CPB','RNB','T3S','T4S','TIM','OUT','FRQ','RUN')}, 'lcd',f['lcd']); s.stream(False); time.sleep(1.5)
def go(rate,secs=4,**k):
    r=Recording(s,rate,reader=1,**k); time.sleep(1.2); n0=r.next;t=time.perf_counter(); time.sleep(secs); n=r.next-n0; w=time.perf_counter()-t; l=r.settings()['lcd']; r.stop(); time.sleep(.2)
    v=r.a if k.get('chans',3)!=2 else r.b; g=[c for c in v if c!=255]; mid=(min(g)+max(g))/2; h=max(3,(max(g)-min(g))/8); e=[];q=None
    for i,c in enumerate(v):
        if c==255: q=None
        elif c>mid+h:
            if q==0:e.append(i)
            q=1
        elif c<mid-h:q=0
    sp=[b-a for a,b in zip(e,e[1:])]; sl=[x for _,x in r.slips]
    print(f"{rate:7.0f} {str(k):42s} real {r.rate:9.1f} arrived {n/w:9.1f} lcd {l} restarts {r.seg} over {r.over} lost {r.lost} clk med {st.median(sl) if sl else 0:.2f} max {max(sl,default=0):.2f} freq {r.rate/st.median(sp) if sp else 0:.1f} Hz odd {sum(abs(x-st.median(sp))>max(2,.1*st.median(sp)) for x in sp) if sp else 0}/{len(sp)}",flush=True)
try:
    for r in (1e3,3e3,1e4,15e3,2e4,3e4,4e4,6e4): go(r)
    for r in (1e4,3e4,6e4): go(r,method=WRAP,opts=2)
    for r in (2e4,3e4,4e4,5e4,77e3,9e4): go(r,chans=1)
    for r in (3e4,77e3): go(r,method=WRAP,opts=2,chans=1)
finally: s.stream(); print('alive',s.next_frame(s.n,2) is not None); s.close()
