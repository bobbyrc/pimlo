"""Stream overlay frame cost: micro timings and a 60 s end-to-end streamer run on a copy of a run dir.

Usage:
  uv run python docs/measurements/stream_frame_bench.py RUN_DIR [--seconds 60] [--encoder h264_videotoolbox]

RUN_DIR is a copy of runs/<id>/ (events.jsonl, notebook.json, progress.json, screens.json, run.json; journey/
if present). It is copied again into a temp dir, so the bench never writes RUN_DIR. Prints JSON.

Micro: render_layer (runs about once a second while a turn is in flight) and compose + animate + tobytes
(runs every frame). Per-frame cost at 30 fps = compose mean + render mean / 30; worst frame = compose p99 +
render max. End to end: python -m pimlo.streamer writes a file for --seconds while a feeder writes 160x144
frames at 60 Hz; reports the streamer's own avg_frame_ms and fps from streamer.log.
"""
import argparse, json, re, shutil, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path

import numpy as np

from pimlo import overlay
from pimlo.framebus import FrameBus


def frame(i: int = 0) -> np.ndarray:
    y, x = np.mgrid[0:144, 0:160]
    return (((x + y + i) // 8 % 4) * 70).astype(np.uint8)[..., None].repeat(3, axis=2)


def micro(run: Path) -> dict:
    f = overlay.EventFollower(run)
    now = time.time()
    state = f.poll(now)
    renders = []
    for _ in range(40):
        t0 = time.perf_counter()
        layer = overlay.render_layer(state, now)
        renders.append((time.perf_counter() - t0) * 1000)
    comp = []
    fr = frame()
    for i in range(900):
        t0 = time.perf_counter()
        out = np.ascontiguousarray(overlay.compose(layer.img, fr))
        overlay.animate(out, layer, now + i / 30)
        out.tobytes()
        comp.append((time.perf_counter() - t0) * 1000)
    renders.sort(); comp.sort()
    r_mean, c_mean = statistics.mean(renders), statistics.mean(comp)
    return {"render_ms_mean": round(r_mean, 2), "render_ms_max": round(renders[-1], 2),
            "compose_ms_mean": round(c_mean, 3), "compose_ms_p99": round(comp[int(len(comp) * 0.99)], 3),
            "per_frame_ms_at_30fps": round(c_mean + r_mean / 30, 2),
            "worst_frame_ms": round(comp[int(len(comp) * 0.99)] + renders[-1], 2), "budget_ms": round(1000 / 30, 2)}


def end_to_end(run: Path, seconds: int, encoder: str) -> dict:
    bus = FrameBus(run / "frame.bin", create=True)
    stop = threading.Event()

    def feed():
        i = 0
        while not stop.is_set():
            bus.write(frame(i)); i += 1
            time.sleep(1 / 60)

    th = threading.Thread(target=feed, daemon=True); th.start()
    out = run / "out.mp4"
    proc = subprocess.run([sys.executable, "-m", "pimlo.streamer", "--run-dir", str(run), "--fps", "30",
                           "--out", str(out), "--encoder", encoder, "--seconds", str(seconds)],
                          capture_output=True, text=True, timeout=seconds + 60)
    stop.set(); th.join()
    log = (run / "streamer.log").read_text()
    m = re.findall(r"stopped frames=(\d+) avg_frame_ms=([\d.]+) fps=([\d.]+)", log)
    behind = len(re.findall(r"fell behind", log))
    if not m:
        return {"error": proc.stderr[-2000:] or log[-2000:]}
    frames, avg, fps = m[-1]
    return {"frames": int(frames), "avg_frame_ms": float(avg), "fps": float(fps), "fell_behind": behind}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--encoder", default="h264_videotoolbox")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run = Path(tmp) / "run"
        shutil.copytree(a.run_dir, run)
        res = {"micro": micro(run)}
        if a.seconds > 0:
            res["end_to_end"] = end_to_end(run, a.seconds, a.encoder)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
