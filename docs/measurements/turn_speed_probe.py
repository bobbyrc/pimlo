"""Timed LM Studio calls with the bot's real prompt; variants test prefix caching, image cost and layout.
Usage: uv run python docs/measurements/turn_speed_probe.py <last_prompt.json> <turn.png> <variant>
Variants: base, tailchange, nbchange, noimage, small_image, sys_operator, sys_operator_tail, split3, split3_tail.
PRESENCE_PENALTY env var overrides the sampler's presence_penalty (default 1.5, the bot's value).
Reads BONSAI_SERVER_API_KEY from the environment or ~/.config/pimlo/secrets.env; never prints it. Prints one JSON line."""
import base64, json, os, sys, time, urllib.request, io
lp=json.load(open(sys.argv[1])); png=open(sys.argv[2],'rb').read(); variant=sys.argv[3]; tag=sys.argv[4] if len(sys.argv)>4 else ''
key=os.environ.get('BONSAI_SERVER_API_KEY') or next((l.split('=',1)[1].strip() for l in open(os.path.expanduser('~/.config/pimlo/secrets.env')) if l.startswith('BONSAI_SERVER_API_KEY=')),'')
from pimlo.slow_brain import schema

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))
system, user = lp['system'], lp['user']
split = user.index('Your notebook:')  # stable head (operator sections) vs volatile rest
if variant=='tailchange': user = user.replace('Screen changed since your last turn: yes','Screen changed since your last turn: no')
if variant=='nbchange': user = user.replace('Goal:', 'Goal (edited):',1)
if variant in('sys_operator','sys_operator_tail'):  # stable operator text moved into the system message
    system, user = system+'\n\n'+user[:split], user[split:]
    if variant=='sys_operator_tail': user=user.replace('Screen changed since your last turn: yes','Screen changed since your last turn: no')
if variant=='small_image':
    from PIL import Image
    im=Image.open(io.BytesIO(png)); im=im.resize((im.width//3, im.height//3), Image.NEAREST); b=io.BytesIO(); im.save(b,'PNG'); png=b.getvalue()
content=[{'type':'text','text':user}]
if variant!='noimage': content.append({'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(png).decode()}})
if variant.startswith('split3'):  # system / user(stable: operator + notebook) / user(volatile + image)
    cut=user.index('Your recent turns')
    stable, rest = user[:cut], user[cut:]
    if variant=='split3_tail': rest=rest.replace('Screen changed since your last turn: yes','Screen changed since your last turn: no')
    content[0]['text']=rest
    msgs=[{'role':'system','content':system},{'role':'user','content':stable},{'role':'user','content':content}]
if variant=='image_first': content=content[::-1]
msgs=locals().get('msgs') or [{'role':'system','content':system},{'role':'user','content':content}]
pp=float(os.environ.get('PRESENCE_PENALTY','1.5'))
body={'model':lp.get('model','ternary-bonsai-2-9b'),'messages':msgs,
      'response_format':{'type':'json_schema','json_schema':{'name':'plan','schema':schema(GB.buttons)}},'max_tokens':16384,
      'reasoning_effort':'none','temperature':0.7,'top_p':0.8,'top_k':20,'min_p':0.0,'presence_penalty':pp,'stream':True,
      'stream_options':{'include_usage':True}}
req=urllib.request.Request('http://100.64.0.1:1234/v1/chat/completions',data=json.dumps(body).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
t0=time.monotonic(); ttft=None; out=''; usage=None
with urllib.request.urlopen(req,timeout=180) as r:
    for raw in r:
        line=raw.decode().strip()
        if not line.startswith('data:') or line=='data: [DONE]': continue
        ch=json.loads(line[5:])
        if ch.get('usage'): usage=ch['usage']
        for c in ch.get('choices',[]):
            d=c.get('delta',{}).get('content')
            if d:
                if ttft is None: ttft=time.monotonic()-t0
                out+=d
total=time.monotonic()-t0
def _np(s):
    try: return len(json.loads(s).get('presses') or [])
    except Exception: return None
print(json.dumps({'variant':variant,'tag':tag,'ttft_s':round(ttft or 0,2),'total_s':round(total,2),'prompt_tokens':(usage or {}).get('prompt_tokens'),'completion_tokens':(usage or {}).get('completion_tokens'),'out_chars':len(out),'presses':_np(out),'pp':pp,'t':time.time()}))
