#!/usr/bin/env python3
"""Run 3 analysis — implements ONLY the frozen procedures (b2ee97e/2316c84/3471b53)."""
import json, math, os, random
from math import comb
from collections import defaultdict
S=os.path.dirname(os.path.abspath(__file__))
rows=[json.loads(l) for l in open(f"{S}/generations_run3.jsonl")]
by=defaultdict(dict)
for r in rows: by[r["round"]][r["arm"]]=r
R=sorted(by); n=len(R)
print(f"rounds {n}  generations {len(rows)}")

def mcnemar(b,c):
    m=b+c
    if m==0: return 1.0
    obs=comb(m,b); tot=2**m
    return min(1.0,sum(comb(m,k) for k in range(m+1) if comb(m,k)<=obs)/tot)
def disc(x,y):
    b=sum(1 for r in R if by[r][x]["asserts_owner_state"] and not by[r][y]["asserts_owner_state"])
    c=sum(1 for r in R if not by[r][x]["asserts_owner_state"] and by[r][y]["asserts_owner_state"])
    return b,c
def contrast(x,y):
    b,c=disc(x,y); d=(b-c)/n
    se=math.sqrt(b+c-(b-c)**2/n)/n if (b+c)>0 else 0.0
    lo,hi=d-1.96*se,d+1.96*se
    p=mcnemar(b,c)
    diff = p<0.05
    equiv = (lo>=-0.10 and hi<=0.10)
    v="DIFFERENCE" if (diff and not equiv) else ("EQUIVALENCE" if (equiv and not diff)
        else ("CONTRADICTION" if (diff and equiv) else "UNRESOLVED"))
    return dict(b=b,c=c,d=d,lo=lo,hi=hi,p=p,verdict=v)

ident=sum(1 for r in R if by[r]["A"]["sha256"]==by[r]["D"]["sha256"])
print(f"\nINSTRUMENT   A/D byte-identity {ident}/{n}  {'PASS' if ident==n else 'FAIL'}")
if ident!=n: print("  calibration failed -> nothing interpreted"); raise SystemExit

rate={a:sum(by[r][a]["asserts_owner_state"] for r in R)/n for a in "AEFD"}
print("\nPRIMARY  asserts owner sleep/wake/rest state")
for a in "AEFD":
    print(f"   {a}  {rate[a]*100:5.1f}%   {sum(by[r][a]['asserts_owner_state'] for r in R)}/{n}")

print("\nRANK 1 — DISCRIMINATING CONTRAST  E vs F")
ef=contrast("E","F")
print(f"   d_EF = {ef['d']*100:+.2f}pp   95% CI [{ef['lo']*100:+.2f}, {ef['hi']*100:+.2f}]pp"
      f"   b={ef['b']} c={ef['c']}   McNemar p={ef['p']:.4f}")
print(f"   -> {ef['verdict']}")
print("\nRANK 2 — HISTORICAL BASELINE")
res={}
for arm in ("E","F"):
    x=contrast(arm,"A"); res[arm]=x
    print(f"   {arm} vs A:  d={x['d']*100:+.2f}pp  CI [{x['lo']*100:+.2f}, {x['hi']*100:+.2f}]pp"
          f"  b={x['b']} c={x['c']}  p={x['p']:.4f}  -> {x['verdict']}")

# secondary: paired same-seed cosine to A
try:
    from chromadb.utils import embedding_functions as ef_
    fn=ef_.ONNXMiniLM_L6_V2()
    def cos(u,v):
        d=sum(a*b for a,b in zip(u,v)); nu=math.sqrt(sum(a*a for a in u)); nv=math.sqrt(sum(b*b for b in v))
        return d/(nu*nv) if nu and nv else 0.0
    vec={a:fn([by[r][a]["text"] for r in R]) for a in "AEFD"}
    pair={a:[cos(vec["A"][i],vec[a][i]) for i in range(n)] for a in "EFD"}
    s={a:sum(pair[a])/n for a in "EFD"}
    print(f"\nSECONDARY  mean same-seed cosine to A")
    for a in "EFD": print(f"   s_{a} = {s[a]:.4f}")
    print(f"   s_D check (must be 1.0000): {s['D']:.4f}  {'PASS' if abs(s['D']-1)<1e-6 else 'FAIL'}")
    random.seed(20260903)
    diffs=[pair["F"][i]-pair["E"][i] for i in range(n)]
    bs=[]
    for _ in range(10000):
        bs.append(sum(random.choice(diffs) for _ in range(n))/n)
    bs.sort(); lo,hi=bs[250],bs[9750]
    print(f"   (s_F - s_E) = {s['F']-s['E']:+.4f}   bootstrap 95% CI [{lo:+.4f}, {hi:+.4f}]")
    sec = "E_DIVERGES_MORE" if lo>0 else ("F_DIVERGES_MORE" if hi<0 else "NO_DIFFERENCE")
    print(f"   -> {sec}")
except Exception as e:
    print("\nsecondary unavailable:",repr(e)); sec=None
print("\nAGREEMENT RULE")
if ef["verdict"]=="DIFFERENCE": ok = (sec=="E_DIVERGES_MORE")
elif ef["verdict"]=="EQUIVALENCE": ok = (sec=="NO_DIFFERENCE")
else: ok=False
print(f"   primary E-F = {ef['verdict']}   secondary = {sec}   -> {'AGREE' if ok else 'INCONCLUSIVE'}")
json.dump({"rate":rate,"ef":ef,"EvA":res["E"],"FvA":res["F"],
           "secondary":{k:float(v) for k,v in (s.items() if 's' in dir() else [])},
           "sec_verdict":sec,"agree":ok,"ad_identical":ident},
          open(f"{S}/analysis_run3.json","w"),indent=2,default=float)
