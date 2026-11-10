"""Turn latency, acting gap and presses per turn from a run's events.jsonl. Usage: uv run --with numpy python docs/measurements/turn_speed_events.py <events.jsonl> [since_epoch_seconds]"""
import json, sys, statistics as st, collections
ev=[json.loads(l) for l in open(sys.argv[1])]
since=float(sys.argv[2]) if len(sys.argv)>2 else 0
ev=[e for e in ev if e['t']>=since]
kinds=collections.Counter(e['kind'] for e in ev); print(kinds.most_common(25))
def q(xs,p): xs=sorted(xs); return xs[min(len(xs)-1,int(p*len(xs)))] if xs else None
rows=[]; start=None; prev_turn_t=None
for e in ev:
    k=e['kind']
    if k in('turn_start','look_start'):
        gap = e['t']-prev_turn_t if prev_turn_t else None
        start=(e, gap)
    elif k in('turn','look') and start:
        s,gap=start
        rows.append(dict(model=e.get('model'),lat=e.get('latency_s'),wall=e['t']-s['t'],gap=gap,pt=e.get('prompt_tokens'),ct=e.get('completion_tokens'),np=len(e.get('buttons',[])),t=e['t'],ops=len(e.get('notebook_ops') or []),thought=len(e.get('thought') or ''), expect=len(e.get('expect') or '')))
        prev_turn_t=e['t']; start=None
    elif k in ('turn_failed','look_failed','resume','start'):
        start=None; prev_turn_t=None
print('turns',len(rows))
by=collections.defaultdict(list)
for r in rows: by[r['model']].append(r)
for m,rs in by.items():
    print('\n==',m,len(rs))
    for f in ('lat','wall','gap','pt','ct','np','thought','expect','ops'):
        xs=[r[f] for r in rs if r[f] is not None]
        if xs: print(f'{f:8} med {st.median(xs):8.2f} p10 {q(xs,.1):8.2f} p90 {q(xs,.9):8.2f} mean {st.mean(xs):8.2f}')
    # regression lat ~ a + b*pt + c*ct
    import numpy as np
    d=[(r['lat'],r['pt'],r['ct']) for r in rs if r['lat'] and r['pt'] and r['ct']]
    if len(d)>20:
        y=np.array([x[0] for x in d]); X=np.array([[1,x[1],x[2]] for x in d])
        coef,*_=np.linalg.lstsq(X,y,rcond=None); print('fit lat = %.3f + %.5f*pt + %.4f*ct'%tuple(coef), ' -> decode tok/s %.1f'%(1/coef[2]))
    print('presses/turn dist', sorted(collections.Counter(r['np'] for r in rs).items()))
