"""Where the output tokens go: per-field share of characters in model outputs logged by LM Studio. Usage: python3 docs/measurements/turn_speed_outputs.py <log without image lines>"""
import json, re, sys, statistics as st, collections
txt=open(sys.argv[1]).read()
rows=[]
for m in re.finditer(r'"content": ("(?:[^"\\]|\\.)*"),\n\s*"reasoning_content".*?"completion_tokens": (\d+)', txt, re.S):
    try: content=json.loads(m.group(1)); data=json.loads(content)
    except Exception: continue
    ct=int(m.group(2))
    compact=json.dumps(data,separators=(',',':'))
    f={k:len(json.dumps(v,separators=(',',':'))) for k,v in data.items()}
    rows.append((ct,len(content),len(compact),f,data))
print('outputs',len(rows))
ct=sum(r[0] for r in rows); ch=sum(r[1] for r in rows); cc=sum(r[2] for r in rows)
print('tokens/output med',st.median(r[0] for r in rows),' chars/token %.2f'%(ch/ct),' whitespace share of chars %.0f%%'%(100*(ch-cc)/ch))
tot=collections.Counter()
for r in rows:
    for k,v in r[3].items(): tot[k]+=v
for k,v in tot.most_common(): print(f'{k:10} {100*v/cc:5.1f}% of compact chars')
# presses per turn and holds
n=collections.Counter(len(r[4].get('presses') or []) for r in rows); print('presses/turn',sorted(n.items()))
