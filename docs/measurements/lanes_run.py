"""Acceptance run for the single-agent lanes layout: the real streamer on a copy of a live run, never Twitch.

A feeder replays the run's events around one moment in real time (shifted to now) into a temp run dir and writes
each turn's archived screenshot to the frame bus; the streamer (thought_sync_streamer_wrap.py) writes a local FLV.
The frame at the moment is set beside the mockup, and a phone sheet (today's main, mockup, implementation) is made.
The moment is the one team_mockups.py uses: 9 s into the thinking of the newest archived turn.

usage: uv run python docs/measurements/lanes_run.py RUN_COPY HISTORY_JSONL MOCKUP_PNG TODAY_PNG OUT_DIR
"""
import base64, io, json, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo.framebus import FrameBus
from pimlo.overlay import font

RUN, HIST, MOCK, TODAY, OUT = (Path(a) for a in sys.argv[1:6])
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "lanes.flv").unlink(missing_ok=True)  # ffmpeg will not overwrite it, and an old one would be read back
(OUT / "impl-single.png").unlink(missing_ok=True)
events = [json.loads(l) for l in open(RUN / "events.jsonl")]
records = [json.loads(l) for l in open(HIST)]
png = {r["frame"]["sha"]: r["frame"]["png"] for r in records if r.get("frame") and "png" in r["frame"]}
starts = [e["t"] for e in events if e["kind"] == "turn_start"]
START = min(starts, key=lambda t: abs(t - max(r["t"] for r in records)))
MOMENT = START + 9.0
W0, W1 = START - 100.0, MOMENT + 2.0  # back far enough for the previous turn's screen


def shot(t):
    r = min(records, key=lambda r: abs(r["t"] - t))
    return np.array(Image.open(io.BytesIO(base64.b64decode(png[r["frame"]["sha"]]))).convert("RGB"))


run = Path(tempfile.mkdtemp())
for name in ("notebook.json", "progress.json", "run.json", "screens.json", "settings.json"):
    if (RUN / name).exists():
        shutil.copy(RUN / name, run / name)
before = [e for e in events if e["t"] < W0]
window = [e for e in events if W0 <= e["t"] <= W1]
bus = FrameBus(run / "frame.bin", create=True)
first = max(t for t in starts if t < W0)
bus.write(shot(first))
t0 = time.time() + 3.0
shift = t0 - W0
with open(run / "events.jsonl", "w") as f:
    for e in before:
        f.write(json.dumps({**e, "t": e["t"] + shift}) + "\n")
proc = subprocess.Popen([sys.executable, "docs/measurements/thought_sync_streamer_wrap.py", "--run-dir", str(run),
                         "--out", str(OUT / "lanes.flv"), "--encoder", "h264_videotoolbox"])


def feed():
    cur = shot(first)
    for e in window:
        while time.time() < e["t"] + shift:
            bus.write(cur)
            time.sleep(1 / 60)
        if e["kind"] == "turn_start":
            cur = shot(e["t"])
            bus.write(cur)
        with open(run / "events.jsonl", "a") as f:
            f.write(json.dumps({**e, "t": e["t"] + shift}) + "\n")
    while time.time() < W1 + shift:
        bus.write(cur)
        time.sleep(1 / 60)


th = threading.Thread(target=feed)
th.start()
th.join()
proc.terminate()
proc.wait(timeout=30)
rows = [json.loads(l) for l in open(run / "composed.jsonl")]
print("composed rows", len(rows), (run / "streamer.log").read_text().strip().splitlines()[-2:])
idx = min(range(len(rows)), key=lambda i: abs(rows[i]["t"] - (MOMENT + shift)))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(OUT / "lanes.flv"), "-vf", f"select=eq(n\\,{idx})",
                "-vframes", "1", str(OUT / "impl-single.png")], check=True)
impl = Image.open(OUT / "impl-single.png").convert("RGB")


def band(img, text):
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, img.width, 44), fill=(11, 12, 16))
    d.text((16, 22), text, font=font("semibold", 26), fill=(231, 233, 240), anchor="lm")
    return img


sheet = Image.new("RGB", (1920, 584), (11, 12, 16))
sheet.paste(band(Image.new("RGB", (960, 44)), "mockup A · single agent"), (0, 0))
sheet.paste(band(Image.new("RGB", (960, 44)), "implementation"), (960, 0))
sheet.paste(Image.open(MOCK).convert("RGB").resize((960, 540), Image.LANCZOS), (0, 44))
sheet.paste(impl.resize((960, 540), Image.LANCZOS), (960, 44))
sheet.save(OUT / "side-by-side-single.png")
phone = Image.new("RGB", (656, 400 * 3 + 8), (19, 21, 28))
d = ImageDraw.Draw(phone)
for k, (label, im) in enumerate([("today (main)", Image.open(TODAY)), ("mockup A", Image.open(MOCK)),
                                 ("implementation", impl)]):
    y = k * 400 + 8
    d.text((8, y + 16), label, font=font("semibold", 20), fill=(231, 233, 240), anchor="lm")
    phone.paste(im.convert("RGB").resize((640, 360), Image.LANCZOS), (8, y + 36))
phone.save(OUT / "phone-compare-lanes.png")
print("row", idx, "dt", round(rows[idx]["t"] - (MOMENT + shift), 3), "wrote", sorted(p.name for p in OUT.glob("*.png")))
