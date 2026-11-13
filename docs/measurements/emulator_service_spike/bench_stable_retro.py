"""Spike benchmark: raw and adapter speed of stable-retro's Game Boy core (gambatte).

Run from the repo root:
  uv run python docs/measurements/emulator_service_spike/bench_stable_retro.py \
      --rom <pokemon_red.gb> --out <scratch dir>
Writes OUT/bench_stable_retro.json and prints the same JSON.

stable-retro allows one emulator per process, so reset and gil each run in their own
subprocess (--only reset / --only gil), which prints one JSON line.
"""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import stable_retro

from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR

WARMUP = 60
SRAM_NOTE = "0xA000 block is one 8 KiB bank of the cartridge RAM as stable-retro maps it"


def fps_of(step, frames, repeats):
    runs = []
    for _ in range(repeats):
        t = time.perf_counter()
        for _ in range(frames):
            step()
        runs.append(frames / (time.perf_counter() - t))
    return {"fps_runs": [round(r, 2) for r in runs], "median_fps": round(statistics.median(runs), 2)}


def warm(emu):
    for _ in range(WARMUP):
        emu.step()


def sha(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def frame_hash(emu):
    return sha(emu.frame().tobytes())


def sram_hash(emu):
    try:
        return sha(emu.read_memory(0xA000, 0x2000))
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


def measure(result, name, fn):
    try:
        result[name] = fn()
    except Exception as e:  # keep going: the script must always finish
        result[name] = {"error": f"{type(e).__name__}: {e}"}


def m_reset(emu):
    for _ in range(120):
        emu.step()
    boot_hash = frame_hash(emu)
    sram0 = sram_hash(emu)
    for _ in range(480):
        emu.step()
    pre_reset_hash = frame_hash(emu)
    emu._env.reset()
    emu.step()
    post_reset_1_hash = frame_hash(emu)
    for _ in range(119):
        emu.step()
    after_reset_120_hash = frame_hash(emu)
    sram1 = sram_hash(emu)
    sram_ok = not (sram0.startswith("error") or sram1.startswith("error"))
    return {
        "boot_hash": boot_hash,
        "sram0_hash": sram0,
        "pre_reset_hash": pre_reset_hash,
        "post_reset_1_hash": post_reset_1_hash,
        "after_reset_120_hash": after_reset_120_hash,
        "sram1_hash": sram1,
        "boot_screen_equal_after_env_reset": after_reset_120_hash == boot_hash,
        "post_reset_1_equals_pre_reset": post_reset_1_hash == pre_reset_hash,
        "sram_block_equal": (sram0 == sram1) if sram_ok else None,
        "note": SRAM_NOTE,
    }


def m_gil(emu):
    core = emu._env.em
    counter = [0]
    stop = threading.Event()

    def spin():
        while not stop.is_set():
            counter[0] += 1

    th = threading.Thread(target=spin, daemon=True)
    th.start()
    c0 = counter[0]
    time.sleep(0.5)
    a = counter[0] - c0
    c1 = counter[0]
    steps = 0
    t = time.perf_counter()
    while time.perf_counter() - t < 0.5:
        core.step()
        steps += 1
    b = counter[0] - c1
    stop.set()
    th.join()
    return {
        "switchinterval": sys.getswitchinterval(),
        "increments_during_sleep": a,
        "increments_during_step_loop": b,
        "core_steps_during_loop": steps,
        "ratio_b_over_a": b / a if a else None,
    }


ONLY = {"reset": m_reset, "gil": m_gil}


def run_only(name, rom, out):
    """Subprocess mode: one emulator, one measurement, one JSON line on stdout."""
    try:
        emu = RetroEmulator("PokemonRed-GameBoy", INTEGRATION_DIR, rom, out / f"work-{name}")
        res = ONLY[name](emu)
    except Exception as e:
        res = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(res))


def run_subprocess(name, rom, out):
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--rom", str(rom), "--out", str(out), "--only", name],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {"error": proc.stderr[-500:]}
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"error": proc.stderr[-500:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames", type=int, default=3600)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--only", choices=sorted(ONLY))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rom = Path(args.rom)

    if args.only:
        run_only(args.only, rom, out)
        return

    result = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version,
        "frames": args.frames,
        "repeats": args.repeats,
    }

    try:
        emu = RetroEmulator("PokemonRed-GameBoy", INTEGRATION_DIR, rom, out / "work")
    except Exception as e:
        result["setup_error"] = f"{type(e).__name__}: {e}"
        print(json.dumps(result, indent=2))
        (out / "bench_stable_retro.json").write_text(json.dumps(result, indent=2))
        return

    em = emu._env.em
    env = emu._env

    def m_em_step():
        warm(emu)
        return fps_of(em.step, args.frames, args.repeats)

    def m_emu_step():
        warm(emu)
        return fps_of(emu.step, args.frames, args.repeats)

    def m_gameloop_pattern():
        warm(emu)

        def tick():
            emu.step(); emu.frame(); emu.audio()

        t = time.perf_counter()
        for _ in range(600):
            tick()
        return {"frames": 600, "fps": round(600 / (time.perf_counter() - t), 2)}

    def m_gameloop_pattern_with_memory():
        warm(emu)

        def tick():
            emu.step(); emu.frame(); emu.audio(); emu.read_memory(0xC000, 0x2000)

        t = time.perf_counter()
        for _ in range(600):
            tick()
        return {"frames": 600, "fps": round(600 / (time.perf_counter() - t), 2)}

    def m_audio():
        warm(emu)
        total = 0
        for _ in range(600):
            emu.step()
            total += emu.audio().size // 2  # interleaved stereo: samples / 2
        expected = emu.audio_rate / emu.fps * 600
        return {
            "stereo_frames": total,
            "audio_rate": emu.audio_rate,
            "fps": emu.fps,
            "expected": expected,
            "ratio": total / expected,
        }

    def m_api():
        return {
            "em_methods": sorted(m for m in dir(em) if not m.startswith("_")),
            "has_reset": hasattr(em, "reset"),
            "memory_blocks": {hex(s): len(b) for s, b in env.data.memory.blocks.items()},
        }

    def m_versions():
        gambatte = Path(stable_retro.__file__).parent / "cores" / "gambatte_libretro.dylib"
        return {
            "stable_retro": importlib.metadata.version("stable-retro"),
            "gambatte_core_exists": gambatte.exists(),
        }

    measure(result, "em_step", m_em_step)
    measure(result, "emu_step", m_emu_step)
    measure(result, "gameloop_pattern", m_gameloop_pattern)
    measure(result, "gameloop_pattern_with_memory", m_gameloop_pattern_with_memory)
    measure(result, "audio", m_audio)
    measure(result, "api", m_api)

    try:
        emu.close()  # the subprocesses below need the process-wide emulator slot free
    except Exception:
        pass
    result["reset_behaviour"] = run_subprocess("reset", rom, out)
    result["gil"] = run_subprocess("gil", rom, out)
    measure(result, "versions", m_versions)

    print(json.dumps(result, indent=2))
    (out / "bench_stable_retro.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
