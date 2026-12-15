import json,glob,sys
f=sorted(glob.glob(sys.argv[1]+"/round-timing-live-*.json"))[-1]; d=json.load(open(f)); R=d["raw"]
m=lambda v:sum(v)/len(v)
med=lambda v:sorted(v)[len(v)//2]
print(f,d["dev"],d["sector_bytes"],d.get("error"),d.get("remount"),d["context_before"],d["context_after"],d["started"])
for k in("rounds page-like","rounds no-wait"):
    r=R[k]["rounds"];x=R[k]["exchanges"];n=len(r)
    print(k,n,"mean round",m([q["ms"] for q in r]),"wait",m([q["ms"]-q["work_ms"] for q in r]),"p10..",{c:round(sum(e["ms"] for e in x if e["cmd"]==c)/n,2) for c in("CAPA","GET","MEAS A","MEAS B")},"resends",sum(e["resends"] for e in x),"write",m([e["write_ms"] for e in x]),"read",m([q for e in x for q in e["read_ms"]]))
for k in R:
    if "poll" in k:
        v=[e["ms"] for e in R[k]];n=len(v);t=(R[k][-1]["done"]-R[k][0]["t"])
        print(k,"rate/s",round(n/t,1),"write",round(m([e["write_ms"] for e in R[k]]),2),"read",round(m([q for e in R[k] for q in e["read_ms"]]),2),"polls",round(m([e["polls"] for e in R[k]]),2),"resends",sum(e["resends"] for e in R[k]))
for k in("PING poll0 random-phase","CAPA poll0 random-phase"):
    from collections import Counter
    c=Counter(e["polls"] for e in R[k]);n=len(R[k]);print(k,{p:round(100*c[p]/n,1) for p in sorted(c)})
    rd=m([q for e in R[k] for q in e["read_ms"]]); s=sum(c[p] for p in(2,3,4))/n; print("  read",round(rd,2),"share seen on 2..4",s,"=> mean pass", 3*rd/s)
    print("  mean pass from polls 2-3 only", 2*rd/((c[2]+c[3])/n))
for k in("PING poll0 back-to-back","CAPA poll0 back-to-back"):
    e=R[k];g=[(b["done"]-a["done"])*1e3 for a,b in zip(e,e[1:])];print(k,"gap mean",m(g),"min",min(g))
tot=sum(e["resends"] for k in R if "poll" in k for e in R[k])+sum(e["resends"] for k in("rounds page-like","rounds no-wait") for e in R[k]["exchanges"]);cnt=sum(len(R[k]) for k in R if "poll" in k)+sum(len(R[k]["exchanges"]) for k in("rounds page-like","rounds no-wait"));print("exchanges",cnt,"resends",tot)
print(json.load(open(sys.argv[1]+"/http-leg.json")).keys())
