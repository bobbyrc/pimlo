"""Parity spike: same ROM, same core, same button inputs. Does service.py produce the same emulated
memory and screen as pimlo's stable-retro adapter, and can a stable-retro snapshot be restored by it?

record (repo env):  uv run python parity.py record --rom ROM --out DIR
replay (spike env): uv run --isolated --no-project --with numpy python -I parity.py replay --core CORE --rom ROM --out DIR
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# (frames, buttons held); cumulative checkpoints are 600, 608, 728, 736, 856, 864, 1104
SCRIPT = [(600, []), (8, ["START"]), (120, []), (8, ["A"]), (120, []), (8, ["A"]), (240, [])]
WRAM = (0xC000, 0x2000)  # Game Boy work RAM
HEAD = 16  # bytes of work RAM kept as hex for eyeballing
STATE_AFTER = 5  # index of the entry after which the stable-retro state is saved (checkpoint 864)


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def record(rom: Path, out: Path) -> None:
    from PIL import Image

    from pimlo.emulator import RetroEmulator
    from pimlo.games.pokemon_red import INTEGRATION_DIR

    out.mkdir(parents=True, exist_ok=True)
    emu = RetroEmulator("PokemonRed-GameBoy", INTEGRATION_DIR, rom, out / "work")

    def checkpoint(frames: int) -> dict:
        wram = emu.read_memory(*WRAM)
        return {"frames": frames, "wram_sha1": sha1(wram), "screen_sha1": sha1(emu.frame().tobytes()),
                "wram_head": wram[:HEAD].hex()}

    frames, checkpoints, state = 0, [], None
    for i, (n, buttons) in enumerate(SCRIPT):
        for _ in range(n):
            emu.step(frozenset(buttons))
        frames += n
        checkpoints.append(checkpoint(frames))
        if i == STATE_AFTER:
            blob = emu.snapshot()
            (out / "stable_retro_state.bin").write_bytes(blob)
            state = {"frames": frames, "length": len(blob), "wram_sha1": checkpoints[-1]["wram_sha1"]}

    Image.fromarray(emu.frame()).save(out / "sr_frame_1104.png")
    record_json = {"checkpoints": checkpoints, "state": state, "buttons": list(emu.buttons), "fps": emu.fps}
    (out / "record.json").write_text(json.dumps(record_json, indent=2))
    print(json.dumps(record_json, indent=2))


def replay(core: str, rom: Path, out: Path, offset: int) -> None:
    from service import EmulatorService, png_bytes

    rec = json.loads((out / "record.json").read_text())
    svc = EmulatorService(core)
    svc.start()
    try:
        svc.load_game(str(rom))
        # stable-retro steps 3 frames while it sets up (one in RetroEnv.__init__, one in env.reset(), one more inside), measured
        if offset > 0:
            svc.run(offset)
        frames, checkpoints = 0, []
        for n, buttons in SCRIPT:
            svc.run(n, buttons)
            frames += n
            wram = svc.read_address(*WRAM)
            shot = svc.screenshot()
            checkpoints.append({"frames": frames, "wram_sha1": sha1(wram),
                                "screen_sha1": sha1(shot["rgb"]), "wram_head": wram[:HEAD].hex()})
        (out / "svc_frame_1104.png").write_bytes(png_bytes(shot["width"], shot["height"], shot["rgb"]))

        blob = (out / "stable_retro_state.bin").read_bytes()
        restore = {"state_bytes": len(blob)}
        try:
            svc._call("unserialize", blob=blob)  # test-only: there is no public restore
            restore["ok"] = True
        except Exception as e:
            restore["ok"] = False
            restore["error"] = f"{type(e).__name__}: {e}"
        if restore["ok"]:
            restore["wram_sha1_after_restore"] = sha1(svc.read_address(*WRAM))
            restore["wram_equals_state"] = restore["wram_sha1_after_restore"] == rec["state"]["wram_sha1"]
            svc.run(240)
            restore["wram_sha1_after_240"] = sha1(svc.read_address(*WRAM))
            restore["wram_equals_checkpoint_1104"] = (
                restore["wram_sha1_after_240"] == rec["checkpoints"][-1]["wram_sha1"])
        service_state_len = len(svc.snapshot())
    finally:
        svc.stop()

    comparison = [{"frames": s["frames"], "wram_equal": s["wram_sha1"] == r["wram_sha1"],
                   "screen_equal": s["screen_sha1"] == r["screen_sha1"]}
                  for s, r in zip(checkpoints, rec["checkpoints"], strict=True)]
    result = {"core": core, "rom": str(rom), "offset": offset, "checkpoints": checkpoints, "comparison": comparison,
              "restore": restore, "service_snapshot_len": service_state_len,
              "stable_retro_state_len": rec["state"]["length"]}
    (out / "replay.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("record")
    r.add_argument("--rom", required=True)
    r.add_argument("--out", required=True)
    p = sub.add_parser("replay")
    p.add_argument("--core", required=True)
    p.add_argument("--rom", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--offset", type=int, default=3)
    a = ap.parse_args()
    if a.mode == "record":
        record(Path(a.rom), Path(a.out))
    else:
        replay(a.core, Path(a.rom), Path(a.out), a.offset)


if __name__ == "__main__":
    main()
