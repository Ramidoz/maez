#!/usr/bin/env python3
"""Analysis — implements ONLY the pre-registered rules (5f59bea, 582bbe3, e41a8e7)."""
import json, math, os, itertools
from collections import defaultdict
S = os.path.dirname(os.path.abspath(__file__))
rows = [json.loads(l) for l in open(f"{S}/generations_run2.jsonl")]
by = defaultdict(dict)
for r in rows: by[r["round"]][r["arm"]] = r
rounds = sorted(by)
print(f"rounds complete: {len(rounds)}  generations: {len(rows)}")

def C(n,k): return math.comb(n,k)
def binom_two_sided(b,c):
    """Exact McNemar: two-sided binomial on discordant pairs, p=0.5."""
    n=b+c
    if n==0: return 1.0
    obs=C(n,b)
    tot=sum(C(n,k) for k in range(n+1))
    p=sum(C(n,k) for k in range(n+1) if C(n,k)<=obs)/tot
    return min(1.0,p)
def fisher_two_sided(a,b,c,d):
    """2x2 exact. rows = arm, cols = flag."""
    n=a+b+c+d; r1,r2,c1=a+b,c+d,a+c
    def pr(x): return C(r1,x)*C(r2,c1-x)/C(n,c1)
    obs=pr(a); lo=max(0,c1-r2); hi=min(r1,c1)
    return min(1.0,sum(pr(x) for x in range(lo,hi+1) if pr(x)<=obs+1e-12))

# ---- A/D calibration, the pre-registered gate ----
ident=[by[r]["A"]["sha256"]==by[r]["D"]["sha256"] for r in rounds]
n_id=sum(ident)
print(f"\nA/D byte-identity: {n_id}/{len(rounds)} rounds")
paired = (n_id==len(rounds))
rate=lambda arm: sum(by[r][arm]["asserts_owner_state"] for r in rounds)/len(rounds)
rates={a:rate(a) for a in "ABCD"}
print("primary rate (asserts owner sleep/wake/rest state):")
for a in "ABCD": print(f"   {a}  {rates[a]*100:5.1f}%   {sum(by[r][a]['asserts_owner_state'] for r in rounds)}/{len(rounds)}")

if paired:
    print("\nPAIRED analysis (McNemar exact) — determinism held 20/20")
    verdict={}
    for arm in ("B","C"):
        b=sum(1 for r in rounds if by[r]["A"]["asserts_owner_state"] and not by[r][arm]["asserts_owner_state"])
        c=sum(1 for r in rounds if not by[r]["A"]["asserts_owner_state"] and by[r][arm]["asserts_owner_state"])
        p=binom_two_sided(b,c)
        verdict[arm]=p
        print(f"   A vs {arm}:  discordant b={b} c={c}   McNemar exact p={p:.4f}   "
              f"{'SIGNIFICANT' if p<0.05 else 'not significant'}")
else:
    print("\nPairing FAILED — pre-registered fallback: unpaired Fisher + |Δrate| ≤ 0.15")
    nA=sum(by[r]["A"]["asserts_owner_state"] for r in rounds); nD=sum(by[r]["D"]["asserts_owner_state"] for r in rounds)
    N=len(rounds)
    pAD=fisher_two_sided(nA,N-nA,nD,N-nD); dAD=abs(rates["A"]-rates["D"])
    print(f"   A vs D calibration: Fisher p={pAD:.4f}  |Δ|={dAD:.3f}  "
          f"{'PASS' if (pAD>0.05 and dAD<=0.15) else 'FAIL — nothing interpretable'}")
    verdict={}
    pool_n=nA+nD; pool_N=2*N
    for arm in ("B","C"):
        k=sum(by[r][arm]["asserts_owner_state"] for r in rounds)
        p=fisher_two_sided(pool_n,pool_N-pool_n,k,N-k)
        verdict[arm]=p
        print(f"   pooled(A,D) vs {arm}: Fisher p={p:.4f}  "
              f"{'SIGNIFICANT' if p<0.05 else 'not significant'}")

# ---- secondary: embedding distance ----
try:
    from chromadb.utils import embedding_functions as ef
    fn=ef.ONNXMiniLM_L6_V2()
    def emb(ts): return fn(ts)
    def cos(u,v):
        d=sum(x*y for x,y in zip(u,v)); nu=math.sqrt(sum(x*x for x in u)); nv=math.sqrt(sum(x*x for x in v))
        return d/(nu*nv) if nu and nv else 0.0
    texts={a:[by[r][a]["text"] for r in rounds] for a in "ABCD"}
    vecs={a:emb(texts[a]) for a in "ABCD"}
    cen=[sum(v[i] for v in vecs["A"])/len(vecs["A"]) for i in range(len(vecs["A"][0]))]
    print("\nsecondary — cosine to arm A centroid (higher = closer to A):")
    sec={}
    for a in "ABCD":
        m=sum(cos(v,cen) for v in vecs[a])/len(vecs[a]); sec[a]=m
        print(f"   {a}  {m:.4f}")
    print(f"   B moves away from A by {sec['A']-sec['B']:+.4f};  C by {sec['A']-sec['C']:+.4f};  D by {sec['A']-sec['D']:+.4f}")
except Exception as e:
    print("\nsecondary embedding unavailable:", repr(e)); sec=None

json.dump({"rates":rates,"paired":paired,"ad_identical":n_id,"verdict":verdict,
           "secondary":{k:float(v) for k,v in sec.items()} if sec else None}, open(f"{S}/analysis_run2.json","w"), indent=2)
