# Screenshot the bot would take (right after the last held frame, wait 0) vs the settled screen, per hold length.
import hashlib, sys, tempfile
from pathlib import Path
import numpy as np
from PIL import Image
from pimlo.emulator import RetroEmulator
from pimlo.config import load_settings
s = load_settings()
emu = RetroEmulator(s.game, Path("src/pimlo/games/pokemon_red/integration") / s.game, s.rom_path, Path(tempfile.mkdtemp()))
snap = Path(sys.argv[1]).read_bytes(); out = Path(sys.argv[2])
sig = lambda: hashlib.sha1(np.asarray(emu.frame()).tobytes()).hexdigest()
def idle(n):
    for _ in range(n): emu.step(frozenset())
def press(b, hold):
    before = sig()
    for _ in range(hold): emu.step(frozenset([b]))
    shot = sig(); img = np.array(emu.frame())
    idle(120); final = sig()
    return ("no effect" if final == before else "STALE (pre-press)" if shot == before else "final" if shot == final else "partial"), img
for seq in (["START"], ["START", "B"], ["START", "DOWN"], ["LEFT"], ["UP"], ["DOWN"]):
    for hold in (1, 2, 4, 6, 8):
        emu.restore(snap); idle(180)
        for b in seq[:-1]: press(b, 8)
        res, img = press(seq[-1], hold)
        print(f"{'+'.join(seq[:-1]) + ' then ' if len(seq) > 1 else ''}{seq[-1]} hold {hold}: screenshot is {res}")
        if seq == ["START"] and hold == 8: Image.fromarray(img).save(out / "start_hold8_shot.png")
