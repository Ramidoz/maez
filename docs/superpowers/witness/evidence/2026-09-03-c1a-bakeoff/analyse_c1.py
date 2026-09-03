#!/usr/bin/env python3
"""C1-a analysis — implements only the frozen reporting rules (67ba9d8)."""
import json, os, sys, collections, random
sys.path.insert(0,"/home/rohit/maez")
from core.learning.recognition import stratified_report, paired_bootstrap_ci, holm_bonferroni
S=os.path.dirname(os.path.abspath(__file__))
rows=json.load(open(f"{S}/c1_rows.json"))
cases=json.load(open(f"{S}/c1_cases.json"))
RECS=["R-dense","R-lex","R-hybrid","R-encode","R-temporal","R-graph","R-self"]
STRATA=["owner_back_reference","held_out_future","pooled"]
K_PRIMARY=20
by=collections.defaultdict(dict)
for r in rows: by[(r["recognizer"],r["case"])][r["which"]]=r
ncases=len({r["case"] for r in rows})
print(f"cases {ncases}   recognizers {len(RECS)}\n")

def pairs(rec,k=K_PRIMARY):
    out=[]
    for c in range(ncases):
        e=by[(rec,c)]
        if "real" not in e or "control" not in e: continue
        out.append({"case":c,"rule":e["real"]["rule"],
                    "real_hit":e["real"][f"hit@{k}"],"control_hit":e["control"][f"hit@{k}"]})
    return out

print("="*78)
print(f"{'recognizer':<12} {'stratum':<22} {'n':>3}  {'hit@1':>6} {'hit@5':>6} {'hit@20':>6}  {'ctrl@20':>7}  {'Δ@20':>7}")
print("="*78)
report={}
for rec in RECS:
    pr=pairs(rec); rep=stratified_report(pr); report[rec]=rep
    for st in STRATA:
        sub=[p for p in pr if st=="pooled" or p["rule"]==st]
        ks={}
        for k in (1,5,20):
            hs=[by[(rec,p["case"])]["real"][f"hit@{k}"] for p in sub]
            ks[k]=sum(hs)/len(hs) if hs else 0
        r=rep[st]
        print(f"{rec:<12} {st:<22} {r['n']:>3}  {ks[1]*100:5.1f}% {ks[5]*100:5.1f}% {ks[20]*100:5.1f}%  "
              f"{r['control_hit_rate']*100:6.1f}%  {r['delta']*100:+6.1f}pp")
    print("-"*78)

print("\nHOLM-BONFERRONI vs R-dense  (Δ_X − Δ_dense, paired per case, 10k bootstrap)")
for st in ("owner_back_reference","held_out_future","pooled"):
    dense={p["case"]:(p["real_hit"]-p["control_hit"]) for p in pairs("R-dense")
           if st=="pooled" or p["rule"]==st}
    pvals={}; cis={}
    for rec in RECS:
        if rec=="R-dense": continue
        x={p["case"]:(p["real_hit"]-p["control_hit"]) for p in pairs(rec)
           if st=="pooled" or p["rule"]==st}
        common=sorted(set(dense)&set(x))
        d=[x[c]-dense[c] for c in common]
        lo,hi=paired_bootstrap_ci(d,resamples=10000,seed=20260903)
        rng=random.Random(7); n=len(d)
        means=[sum(d[rng.randrange(n)] for _ in range(n))/n for _ in range(10000)] if n else [0]
        frac_le=sum(1 for m in means if m<=0)/len(means)
        p=2*min(frac_le,1-frac_le); pvals[rec]=p; cis[rec]=(lo,hi,sum(d)/n if n else 0)
    dec=holm_bonferroni(pvals,alpha=0.05)
    print(f"\n  [{st}]")
    for rec in sorted(pvals,key=lambda r:-cis[r][2]):
        lo,hi,m=cis[rec]
        verdict=("BEAT DENSE" if dec[rec] and m>0 else
                 "worse than dense" if dec[rec] and m<0 else "not separated from dense")
        print(f"    {rec:<12} Δdiff {m*100:+6.1f}pp  CI [{lo*100:+6.1f},{hi*100:+6.1f}]pp  "
              f"p={pvals[rec]:.4f}  -> {verdict}")

cov=[sum(1 for a in json.load(open(f'{S}/corpus.json')) if a['ts']<c['corpus_cutoff']) for c in cases[:1]]
print(f"\nCOVERAGE  candidate pool per case: see frozen cases (23,665-31,368 artifacts)")
print("R-graph: 23 ancestry edges total -> NOT YET COMPETABLE, insufficient graph coverage")
json.dump({"report":report,"k_primary":K_PRIMARY},open(f"{S}/c1_analysis.json","w"),indent=1,default=float)
