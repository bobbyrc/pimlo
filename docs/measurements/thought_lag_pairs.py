"""Pair each sampled turn.png (the model's exact screen) with that turn's thought/presses; numbered contact sheets."""
import json, sys, glob, os, datetime
from PIL import Image, ImageDraw
live = sys.argv[1]
evs = [json.loads(l) for l in open(f"{live}/events.jsonl")]
starts = [e for e in evs if e["kind"] == "turn_start"]
turns = [e for e in evs if e["kind"] == "turn"]
rows = []
for d in sorted(glob.glob(f"{live}/turn-*")):
    mt = float(d.split("turn-")[1])
    st = min(starts, key=lambda e: abs(e["t"] - mt))
    if abs(st["t"] - mt) > 1: continue
    nxt = next((e for e in turns if e["t"] > st["t"]), None)
    if nxt is None: continue
    rows.append((st, nxt, d))
out = open(f"{live}/pairs.txt", "w")
for i, (st, tu, d) in enumerate(rows):
    hhmm = datetime.datetime.fromtimestamp(st["t"]).strftime("%H:%M:%S")
    print(f"#{i} {hhmm} changed={st.get('screen_changed')} esc={st.get('escalated')} pressed={tu['buttons']}\n   thought: {tu['thought']}\n   expect: {tu['expect']}", file=out)
for k in range(0, len(rows), 8):
    sheet = Image.new("RGB", (4 * 330, 2 * 310), "white"); dr = ImageDraw.Draw(sheet)
    for j, (st, tu, d) in enumerate(rows[k:k + 8]):
        im = Image.open(f"{d}/turn.png").convert("RGB"); im = im.resize((320, 288), Image.NEAREST)
        x, y = (j % 4) * 330, (j // 4) * 310
        sheet.paste(im, (x, y + 18)); dr.text((x + 2, y + 2), f"#{k + j} pressed after: {'+'.join(tu['buttons']) or '-'}", fill="red")
    sheet.save(f"{live}/sheet-{k // 8:02d}.png")
print(len(rows), "turns paired")
