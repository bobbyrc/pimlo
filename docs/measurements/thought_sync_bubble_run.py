"""Acceptance run for the thought bubble (B + game tag): the real streamer on a copy of a live run, never Twitch.

A feeder replays a window of the run's events in real time (shifted to now) into a temp run dir and writes each
turn's archived screenshot to the frame bus, so the picture is the turn's screen (presses are not animated).
turn_early events get "frames" (hold + wait, times the repeat count, per press, from the archived reply), the
field the input-effects stream adds. The streamer (thought_sync_streamer_wrap.py: composed.jsonl per frame) writes
a local FLV; frames at the mockup moments are extracted and set beside the mockups.

usage: uv run python docs/measurements/thought_sync_bubble_run.py RUN_COPY HISTORY_JSONL MOCKUP_DIR OUT_DIR
"""
import base64, io, json, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo.framebus import FrameBus
from pimlo.overlay import font

RUN, HIST, MOCK, OUT = (Path(a) for a in sys.argv[1:5])
OUT.mkdir(parents=True, exist_ok=True)
# the two turns of the mockups (thought_sync_mockups.py)
P_START, P_EARLY, N_START = 1794509657.836149, 1794509667.9667149, 1794509671.6874392
PRESS_S = 16 / 59.7275
MOMENTS = {"thinking": N_START + 13.0, "pressing": P_EARLY + PRESS_S * 3.5}
W0, W1 = P_START - 14.0, N_START + 18.0  # replayed window (live time)

events = [json.loads(l) for l in open(RUN / "events.jsonl")]
records = [json.loads(l) for l in open(HIST)]
png = {r["frame"]["sha"]: r["frame"]["png"] for r in records if r.get("frame") and "png" in r["frame"]}


def record_for(t):
    return min(records, key=lambda r: abs(r["t"] - t))


def shot(t):
    r = record_for(t)
    return np.array(Image.open(io.BytesIO(base64.b64decode(png[r["frame"]["sha"]]))).convert("RGB"))


def with_frames(e, start):
    """turn_early plus "frames" from the archived reply of its turn."""
    presses = (record_for(start)["answer"] or {}).get("presses") or []
    frames = [(p.get("hold", 1) + p.get("wait", 0)) * max(1, p.get("repeat", 1)) for p in presses]
    return {**e, "frames": frames} if len(frames) == len(e.get("buttons", [])) else e


run = Path(tempfile.mkdtemp())
for name in ("notebook.json", "progress.json", "run.json", "screens.json", "settings.json"):
    if (RUN / name).exists():
        shutil.copy(RUN / name, run / name)
if (RUN / "journey").exists():
    shutil.copytree(RUN / "journey", run / "journey")
before = [e for e in events if e["t"] < W0]
window = [e for e in events if W0 <= e["t"] <= W1]
bus = FrameBus(run / "frame.bin", create=True)
first_start = max(e["t"] for e in before if e["kind"] == "turn_start")
bus.write(shot(first_start))
t0 = time.time() + 3.0  # live W0 maps to t0
shift = t0 - W0
with open(run / "events.jsonl", "w") as f:  # history before the window, shifted so ages stay right
    for e in before:
        f.write(json.dumps({**e, "t": e["t"] + shift}) + "\n")

proc = subprocess.Popen([sys.executable, "docs/measurements/thought_sync_streamer_wrap.py", "--run-dir", str(run),
                         "--out", str(OUT / "bubble.flv"), "--encoder", "h264_videotoolbox"])


def feed():
    start, cur = first_start, shot(first_start)
    for e in window:
        while time.time() < e["t"] + shift:
            bus.write(cur)
            time.sleep(1 / 60)
        if e["kind"] == "turn_start":
            start, cur = e["t"], shot(e["t"])
            bus.write(cur)
        out = with_frames(e, start) if e["kind"] == "turn_early" else e
        with open(run / "events.jsonl", "a") as f:
            f.write(json.dumps({**out, "t": e["t"] + shift}) + "\n")
    while time.time() < W1 + shift + 1:
        bus.write(cur)
        time.sleep(1 / 60)


feeder = threading.Thread(target=feed)
feeder.start()
feeder.join()
proc.terminate()
proc.wait(timeout=30)
rows = [json.loads(l) for l in open(run / "composed.jsonl")]
print(f"composed rows {len(rows)}; streamer log:", (run / "streamer.log").read_text().strip().splitlines()[-2:])

shots = {}
for name, live_t in MOMENTS.items():
    want = live_t + shift
    idx = min(range(len(rows)), key=lambda i: abs(rows[i]["t"] - want))
    dst = OUT / f"impl-{name}.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(OUT / "bubble.flv"), "-vf", f"select=eq(n\\,{idx})",
                    "-vframes", "1", str(dst)], check=True)
    shots[name] = Image.open(dst).convert("RGB")
    print(name, "row", idx, "dt", round(rows[idx]["t"] - want, 3))


def label(img, text):
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, img.width, 44), fill=(11, 12, 16))
    d.text((16, 22), text, font=font("semibold", 26), fill=(231, 233, 240), anchor="lm")
    return img


for name in MOMENTS:  # mockup left, implementation right, each half size
    mock = Image.open(MOCK / f"B-{name}.png").convert("RGB").resize((960, 540), Image.LANCZOS)
    impl = shots[name].resize((960, 540), Image.LANCZOS)
    sheet = Image.new("RGB", (1920, 584), (11, 12, 16))
    sheet.paste(label(Image.new("RGB", (960, 44)), f"mockup B · {name}"), (0, 0))
    sheet.paste(label(Image.new("RGB", (960, 44)), f"implementation · {name}"), (960, 0))
    sheet.paste(mock, (0, 44))
    sheet.paste(impl, (960, 44))
    sheet.save(OUT / f"side-by-side-{name}.png")

cells = [("today", MOCK / "today-{}.png"), ("mockup B", MOCK / "B-{}.png"), ("implementation", OUT / "impl-{}.png")]
sheet = Image.new("RGB", (640 * 2 + 24, 400 * 3 + 8), (19, 21, 28))
d = ImageDraw.Draw(sheet)
for col, name in enumerate(MOMENTS):
    for row, (lab, path) in enumerate(cells):
        im = Image.open(str(path).format(name)).convert("RGB").resize((640, 360), Image.LANCZOS)
        x, y = 8 + col * 648, row * 400 + 8
        d.text((x, y + 16), f"{lab} · {name}", font=font("semibold", 20), fill=(231, 233, 240), anchor="lm")
        sheet.paste(im, (x, y + 36))
sheet.save(OUT / "phone-compare.png")
print("wrote", sorted(p.name for p in OUT.glob("*.png")))
