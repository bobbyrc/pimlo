"""Match probe calls (turn_speed_probe.py output lines) to LM Studio's server-side prefill/decode timings. Usage: python3 docs/measurements/turn_speed_probe_match.py <log without image lines> <probe_results.jsonl>"""
import re,sys,json
txt=open(sys.argv[1]).read().split('\n')
probes=[json.loads(l) for l in open(sys.argv[2])]
tasks={}
for l in txt:
    m=re.search(r'task (\d+) \| prompt eval time =\s+([\d.]+) ms /\s+(\d+) tokens',l)
    if m: tasks.setdefault(m.group(1),{}).update(pms=float(m.group(2)),pn=int(m.group(3)))
    m=re.search(r'task (\d+) \|\s+eval time =\s+([\d.]+) ms /\s+(\d+) tokens',l)
    if m: tasks.setdefault(m.group(1),{}).update(ems=float(m.group(2)),en=int(m.group(3)))
    m=re.search(r'id\s+(\d+) \| task (\d+) \| stop processing: n_tokens = (\d+)',l)
    if m: tasks.setdefault(m.group(2),{}).update(slot=m.group(1),ntot=int(m.group(3)))
for p in probes:
    want=p['prompt_tokens']+p['completion_tokens']
    hits=[(k,v) for k,v in tasks.items() if abs(v.get('ntot',0)-want)<=2 and 'pms' in v]
    for k,v in hits[-1:]:
        print(f"{p['variant']:18} prompt {p['prompt_tokens']} prefilled {v['pn']:5} (cached {p['prompt_tokens']-v['pn']:5}) prefill {v['pms']/1000:5.2f}s decode {v.get('ems',0)/1000:5.2f}s/{v.get('en')} tok slot {v.get('slot')}")
    if not hits: print(p['variant'],'no match')
