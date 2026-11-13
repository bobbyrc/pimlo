"""Headless speed: in-process core vs the service worker, bulk and per-frame and per-turn traffic."""
import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from libretro import Core  # noqa: E402
from service import EmulatorService  # noqa: E402


def guard(report: dict, key: str, fn) -> None:
    try:
        report[key] = fn()
    except Exception as e:
        report[key] = {"error": f"{type(e).__name__}: {e}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames", type=int, default=3600)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--option", action="append", default=[])
    args = ap.parse_args()
    options = {}
    for s in args.option:
        key, _, value = s.partition("=")
        options[key] = value
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    frames, repeats = args.frames, args.repeats
    rep = {
        "machine": {"platform": platform.platform(), "machine": platform.machine(),
                    "python": sys.version},
        "core_path": args.core, "rom": args.rom, "frames": frames, "repeats": repeats,
        "options": options,
    }
    sysdir = tempfile.mkdtemp(prefix="bench-sys-")

    # 1. in_process
    def in_process():
        core = Core(args.core, options, sysdir)
        core.load_game(args.rom)
        rep["core"] = core.info
        rep["av"] = core.av
        core.run(60)
        runs = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            core.run(frames)
            runs.append(frames / (time.perf_counter() - t0))
        t0 = time.perf_counter()
        for _ in range(600):
            core.run(1)
            core.screen()
            core.take_audio()
        with_av = 600 / (time.perf_counter() - t0)
        return {"fps_runs": runs, "fps_median": statistics.median(runs),
                "in_process_with_av_fps": with_av}
    guard(rep, "in_process", in_process)

    # 2-4. service
    svc = EmulatorService(args.core, options=options, system_dir=sysdir)
    try:
        svc.start()
        info = svc.load_game(args.rom)
        rep.setdefault("core", info["info"])
        rep.setdefault("av", info["av"])
        svc.run(60)

        def bulk():
            runs = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                svc.run(frames)
                runs.append(frames / (time.perf_counter() - t0))
            return {"fps_runs": runs, "fps_median": statistics.median(runs)}
        guard(rep, "service_bulk", bulk)

        def per_frame():
            nbytes = 0
            svc.audio()  # drop audio left by the no-audio runs above, so it is not counted here
            t0 = time.perf_counter()
            for _ in range(600):
                r = svc.run(1, video=True, audio=True)
                nbytes += len(r["rgb"]) + len(r["audio"])
            dt = time.perf_counter() - t0
            return {"calls": 600, "seconds": dt, "calls_per_s": 600 / dt,
                    "bytes_per_call": nbytes / 600}
        guard(rep, "service_per_frame_av", per_frame)

        def turn():
            n = info["regions"]["system_ram"]
            svc.audio()  # drop audio left by the per-frame run above
            t0 = time.perf_counter()
            for _ in range(100):
                svc.run(8, ["A"])
                svc.run(30)
                svc.screenshot()
                svc.read_memory("system_ram", 0, n)
            dt = time.perf_counter() - t0
            return {"iterations": 100, "seconds": dt, "iterations_per_s": 100 / dt,
                    "ms_per_iteration": dt * 1000 / 100}
        guard(rep, "service_turn", turn)
    except Exception as e:
        rep["service_error"] = f"{type(e).__name__}: {e}"
    finally:
        svc.stop()

    text = json.dumps(rep, indent=2)
    (out / "bench.json").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
