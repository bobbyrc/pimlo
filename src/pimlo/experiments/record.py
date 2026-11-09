"""Record a scripted button session: memory before/after each press plus a screenshot.

Experiment tooling: loads the integration's save state, which the bot itself never does.
"""

import argparse
import base64
import gzip
import json
from dataclasses import dataclass
from pathlib import Path

from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.memory import REGIONS, snapshot_memory
from pimlo.probe import _png

SCRIPT: list[Press] = [
    Press(frozenset({b}), 16, 16) for b in ("RIGHT", "RIGHT", "LEFT", "LEFT", "DOWN", "DOWN", "UP", "UP", "A", "B")
]


@dataclass
class RecordedStep:
    press: Press
    before: dict[int, int]
    after: dict[int, int]
    screenshot_png: bytes


def _regions_to_json(snap: dict[int, int]) -> dict[str, str]:
    """Contiguous address runs as start-address -> hex bytes."""
    runs: dict[str, bytearray] = {}
    prev = None
    for addr in sorted(snap):
        if prev is None or addr != prev + 1:
            start = f"{addr:04x}"
            runs[start] = bytearray()
        runs[start].append(snap[addr])
        prev = addr
    return {k: v.hex() for k, v in runs.items()}


def _regions_from_json(d: dict[str, str]) -> dict[int, int]:
    return {int(k, 16) + i: b for k, v in d.items() for i, b in enumerate(bytes.fromhex(v))}


@dataclass
class Recording:
    idle: list[dict[int, int]]
    steps: list[RecordedStep]

    def save(self, path: Path) -> None:
        doc = {
            "idle": [_regions_to_json(s) for s in self.idle],
            "steps": [
                {
                    "buttons": sorted(st.press.buttons), "hold": st.press.hold, "wait": st.press.wait,
                    "before": _regions_to_json(st.before), "after": _regions_to_json(st.after),
                    "screenshot_png": base64.b64encode(st.screenshot_png).decode(),
                }
                for st in self.steps
            ],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc))

    @classmethod
    def load(cls, path: Path) -> "Recording":
        doc = json.loads(path.read_text())
        return cls(
            idle=[_regions_from_json(s) for s in doc["idle"]],
            steps=[
                RecordedStep(
                    Press(frozenset(s["buttons"]), s["hold"], s["wait"]),
                    _regions_from_json(s["before"]), _regions_from_json(s["after"]),
                    base64.b64decode(s["screenshot_png"]),
                )
                for s in doc["steps"]
            ],
        )


def record_session(emu, script: list[Press], idle_frames: int = 60) -> Recording:
    regions = REGIONS["GameBoy"]
    snap = lambda: snapshot_memory(emu.read_memory, regions)  # noqa: E731
    idle = []
    for _ in range(idle_frames):
        emu.step(frozenset())
        idle.append(snap())
    steps = []
    for press in script:
        before = snap()
        apply_press(emu, press)
        steps.append(RecordedStep(press, before, snap(), _png(emu.frame())))
    return Recording(idle, steps)


def main(argv: list[str] | None = None) -> None:
    s = load_settings()
    ap = argparse.ArgumentParser(prog="pimlo.experiments.record")
    ap.add_argument("--out", type=Path, default=s.data_dir / "experiments" / "recording.json")
    a = ap.parse_args(argv)
    emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, s.data_dir / "work")
    try:
        emu.restore(gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes()))
        rec = record_session(emu, SCRIPT)
    finally:
        emu.close()
    rec.save(a.out)
    print(f"{a.out} ({a.out.stat().st_size} bytes, {len(rec.steps)} steps)")


if __name__ == "__main__":
    main()
