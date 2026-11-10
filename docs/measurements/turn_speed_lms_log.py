"""Per-request prefill/decode split from LM Studio (llama.cpp) server logs. Usage: python3 docs/measurements/turn_speed_lms_log.py <filtered log>"""
import re, sys, statistics as st
pe=re.compile(r'task (\d+) \| prompt eval time =\s+([\d.]+) ms /\s+(\d+) tokens')
ee=re.compile(r'task (\d+) \|\s+eval time =\s+([\d.]+) ms /\s+(\d+) tokens')
rel=re.compile(r'task (\d+) \| stop processing: n_tokens = (\d+)')
model=re.compile(r'\]\[(ternary-bonsai-2-\w+)\]')
T={}; cur=None
for line in open(sys.argv[1]):
    m=model.search(line)
    if m: cur=m.group(1)
    for rx,keys in ((pe,('pms','pn')),(ee,('ems','en'))):
        m=rx.search(line)
        if m:
            d=T.setdefault(m.group(1),{'model':cur}); d[keys[0]]=float(m.group(2)); d[keys[1]]=int(m.group(3))
    m=rel.search(line)
    if m and m.group(1) in T: T[m.group(1)]['ntot']=int(m.group(2))
def q(xs,p): xs=sorted(xs); return xs[min(len(xs)-1,int(p*len(xs)))]
for mod in sorted({d['model'] for d in T.values()}, key=str):
    rs=[d for d in T.values() if d['model']==mod and 'pms' in d and 'ems' in d and 'ntot' in d]
    if not rs: continue
    for d in rs:
        d['prompt']=d['ntot']-d['en']; d['cached']=d['prompt']-d['pn']
    print(f'== {mod}: {len(rs)} requests')
    for k,lab in (('pms','prefill ms'),('ems','decode ms'),('prompt','prompt tokens'),('pn','prefilled tokens'),('cached','cached tokens'),('en','output tokens')):
        xs=[d[k] for d in rs]; print(f'{lab:17} med {st.median(xs):8.0f}  p10 {q(xs,.1):8.0f}  p90 {q(xs,.9):8.0f}')
    print('prefill tok/s med %.0f   decode tok/s med %.1f'%(st.median(d['pn']/d['pms']*1000 for d in rs), st.median(d['en']/d['ems']*1000 for d in rs)))
    print('share of LLM time in prefill: %.0f%%'%(100*sum(d['pms'] for d in rs)/sum(d['pms']+d['ems'] for d in rs)))
