"""Which turn's thought does each stream.jpg show? OCR the side panel, match against turn events.
Reports, per frame: turns behind the newest finished turn, and seconds since that newest turn."""
import json, sys, glob, re, subprocess, datetime, statistics as st
from PIL import Image
live = sys.argv[1]
evs = [json.loads(l) for l in open(f"{live}/events.jsonl")]
turns = [e for e in evs if e["kind"] == "turn" and e.get("thought")]
W = lambda s: set(re.findall(r"[a-z]{3,}", s.lower()))
res = []
for f in sorted(glob.glob(f"{live}/stream-*.jpg")):
    T = float(re.search(r"stream-([\d.]+)\.jpg", f).group(1))
    crop = Image.open(f).crop((1200, 330, 1900, 790))
    tmp = f + ".crop.png"; crop.save(tmp)
    txt = subprocess.run(["tesseract", tmp, "-", "--psm", "6"], capture_output=True, text=True).stdout
    done = [e for e in turns if e["t"] <= T]
    if len(done) < 4: continue
    cands = done[-4:][::-1]  # newest first
    scores = [len(W(txt) & W(c["thought"])) / max(1, len(W(" ".join(c["thought"].split()[:25])))) for c in cands]
    best = max(range(len(cands)), key=lambda i: scores[i])
    if scores[best] < 0.3: res.append((T, None, T - cands[0]["t"], txt[:60].replace("\n", " "))); continue
    res.append((T, best, T - cands[0]["t"], ""))
ok = [r for r in res if r[1] is not None]
print("frames", len(res), "matched", len(ok))
from collections import Counter
print("turns behind newest finished turn:", dict(Counter(r[1] for r in ok)))
for r in ok:
    if r[1] != 0: print("  behind", r[1], "at", datetime.datetime.fromtimestamp(r[0]).strftime("%H:%M:%S"), "%.2f s after newest turn event" % r[2])
print("unmatched (chat/notice/failed OCR):", [(datetime.datetime.fromtimestamp(r[0]).strftime("%H:%M:%S"), r[3]) for r in res if r[1] is None][:10])
