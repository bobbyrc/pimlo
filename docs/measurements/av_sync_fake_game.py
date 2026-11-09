# Fake game for the A/V test: writes frame.bin/audio.bin like the game loop does (59.7275 fps, 32768 Hz,
# ~549 samples per frame). Every 2 s one frame turns white for 6 frames AND a 1 kHz tone plays for
# the same 6 frames' samples. Optional --stall-every/--stall-s freezes ONLY the frame bus (audio keeps
# flowing), like a blocked bot thread would.
import argparse, time
from pathlib import Path
import numpy as np
from pimlo.framebus import FrameBus
from pimlo.audiobus import AudioBus
ap = argparse.ArgumentParser(); ap.add_argument("run_dir", type=Path); ap.add_argument("seconds", type=float)
ap.add_argument("--period", type=float, default=17.0); ap.add_argument("--stall-every", type=float, default=0); ap.add_argument("--stall-s", type=float, default=0)
a = ap.parse_args(); a.run_dir.mkdir(parents=True, exist_ok=True)
FPS, RATE, SPF = 59.7275, 32768, 549  # emulator measured 549.08 samples/frame
fb = FrameBus(a.run_dir / "frame.bin", create=True); ab = AudioBus(a.run_dir / "audio.bin", create=True, rate=RATE)
black = np.zeros((144, 160, 3), np.uint8); white = np.full((144, 160, 3), 255, np.uint8)
t = np.arange(SPF) / RATE; tone = (np.sin(2 * np.pi * 1000 * t) * 12000).astype(np.int16)
tone = np.stack([tone, tone], 1); quiet = np.zeros((SPF, 2), np.int16)
period = round(a.period * FPS); start = time.perf_counter(); f = 0; stall_until = -1
while time.perf_counter() - start < a.seconds:
    flash = (f % period) < 6
    now = time.perf_counter() - start
    if a.stall_every and f % round(a.stall_every * FPS) == round(a.stall_every * FPS) // 2:
        stall_until = now + a.stall_s
    if now >= stall_until:
        fb.write(white if flash else black)
    ab.write(tone if flash else quiet)
    f += 1
    d = start + f / FPS - time.perf_counter()
    if d > 0: time.sleep(d)
