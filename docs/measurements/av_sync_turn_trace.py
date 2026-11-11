# Real Bot + GameLoop, stub slow brain (5 s think, START/B toggles with hold 4, the model's typical short hold).
# Records per turn: screenshot frame, presses' first/last frame, next screenshot frame; and frame-bus write gaps.
import json, sys, tempfile, threading, time, shutil
import numpy as np
from pathlib import Path
from pimlo import bot as botmod
from pimlo.buttons import Press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.framebus import FrameBus
from pimlo.progress import load_probe
from pimlo.slow_brain import SlowDecision

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))
s = load_settings(); integ = Path("src/pimlo/games/pokemon_red/integration") / s.game
run = Path(sys.argv[1]); shutil.rmtree(run, ignore_errors=True); run.mkdir(parents=True)
shutil.copy(sys.argv[2], run / "snapshot-1.state"); shutil.copy(sys.argv[3], run / "notebook.json")
emu = RetroEmulator(s.game, integ, s.rom_path, Path(tempfile.mkdtemp()))
looks = []
class Stub:
    settings = None
    def take_turn(self, inp, escalate):
        t0 = time.time(); fno = inp.obs.frame_no
        looks.append({"shot_frame": fno, "screen_changed": inp.screen_changed, "t": t0, "frame": np.array(inp.obs.frame)})
        time.sleep(5.0)
        b = "START" if len(looks) % 2 else "B"
        return SlowDecision(f"turn {len(looks)}", [Press(frozenset([b]), 4, 0)], [], [], [], "stub", 5.0, None, None)
bus = FrameBus(run / "frame.bin", create=True)
b = botmod.Bot(emu, Stub(), None, run, realtime=True, frame_sink=bus.write, progress_probe=load_probe(integ))
gaps = []
def probe():
    rd = FrameBus(run / "frame.bin", create=False); last = rd.seq(); lt = time.monotonic()
    while not b._stop.is_set():
        q = rd.seq(); now = time.monotonic()
        if q != last and q % 2 == 0: gaps.append(now - lt); lt = now; last = q
        time.sleep(0.001)
threading.Thread(target=probe, daemon=True).start()
threading.Timer(float(sys.argv[4]), b.stop).start()
b.run(None)
log = b.loop.pressed_log()
for i, L in enumerate(looks[:-1]):
    nxt = looks[i + 1]["shot_frame"]
    p = [e for e in log if L["shot_frame"] < e[0] < nxt]
    if p:
        f0, _, pr = p[0]
        print(f"turn {i+1}: shot@{L['shot_frame']} press {'+'.join(pr.buttons)} hold {pr.hold} frames {f0}..{f0+pr.hold-1} "
              f"(lands {(f0-L['shot_frame'])/GB.fps:.2f} s after its screenshot), next shot@{nxt} = {nxt-(f0+pr.hold-1)} frames after last held frame, "
              f"next turn told screen_changed={looks[i+1]['screen_changed']}")
base = looks[0]["frame"].astype(int)
def menu(fr): return np.abs(fr.astype(int)[:, 80:] - base[:, 80:]).mean() > 20  # right half differs from the no-menu screen
seen_same_turn = 0
for i, L in enumerate(looks[:-1]):
    want = "open" if (i + 1) % 2 else "closed"  # odd turns press START (opens), even turns press B (closes)
    got = "open" if menu(looks[i + 1]["frame"]) else "closed"
    seen_same_turn += want == got
    print(f"turn {i+1} pressed {'START' if (i+1) % 2 else 'B'} -> menu should be {want}; turn {i+2} screenshot shows {got}")
print(f"press results seen on the very next turn: {seen_same_turn} of {len(looks) - 1}")
gs = sorted(gaps)
print(f"frame-bus writes={len(gs)} gap p50={gs[len(gs)//2]*1000:.1f}ms p99={gs[int(len(gs)*.99)]*1000:.1f}ms max={gs[-1]*1000:.1f}ms >100ms={sum(g>0.1 for g in gs)}")
