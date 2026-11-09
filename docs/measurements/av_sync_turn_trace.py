# Real Bot + GameLoop, stub slow brain (5 s think, START/B toggles with hold 4, the model's typical short hold).
# Records per turn: screenshot frame, presses' first/last frame, next screenshot frame; and frame-bus write gaps.
import json, sys, tempfile, threading, time, shutil
from pathlib import Path
from pimlo import bot as botmod
from pimlo.buttons import Press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.framebus import FrameBus
from pimlo.progress import load_probe
from pimlo.runtime import FPS
from pimlo.slow_brain import SlowDecision
s = load_settings(); integ = Path("src/pimlo/games/pokemon_red/integration") / s.game
run = Path(sys.argv[1]); shutil.rmtree(run, ignore_errors=True); run.mkdir(parents=True)
shutil.copy(sys.argv[2], run / "snapshot-1.state"); shutil.copy(sys.argv[3], run / "notebook.json")
emu = RetroEmulator(s.game, integ, s.rom_path, Path(tempfile.mkdtemp()))
looks = []
class Stub:
    settings = None
    def look(self, inp, escalate):
        t0 = time.time(); fno = inp.obs.frame_no
        looks.append({"shot_frame": fno, "screen_changed": inp.screen_changed, "t": t0})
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
              f"(lands {(f0-L['shot_frame'])/FPS:.2f} s after its screenshot), next shot@{nxt} = {nxt-(f0+pr.hold-1)} frames after last held frame, "
              f"next turn told screen_changed={looks[i+1]['screen_changed']}")
gs = sorted(gaps)
print(f"frame-bus writes={len(gs)} gap p50={gs[len(gs)//2]*1000:.1f}ms p99={gs[int(len(gs)*.99)]*1000:.1f}ms max={gs[-1]*1000:.1f}ms >100ms={sum(g>0.1 for g in gs)}")
