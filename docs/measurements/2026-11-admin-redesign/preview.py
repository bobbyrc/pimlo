"""Local admin preview: serves the worktree's admin_static against a copied run dir, no bot, no LM.
Usage: uv run python docs/measurements/2026-11-admin-redesign/preview.py <copy of a run dir> [port] [--turn-in-flight]
The run dir must be a COPY (scp the small files from apple); this writes frame.bin into it.
Writes the copied frame into frame.bin every 250 ms so the live feed has a picture.
"""
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.admin import serve
from pimlo.framebus import FrameBus

run_dir = Path(sys.argv[1])
port = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 8799
FRAME = np.asarray(Image.open(Path(__file__).parent / "frame.png").convert("RGB"))
STARTED = time.time() - 7000
SETTINGS = {"memory_diffs": True, "affordances": True, "goal_staleness": True, "repeat_presses": True,
            "movement_summary": False, "button_labels_note": False, "show_removed": True,
            "halve_keeps_start": False, "facts_location": True, "facts_player_marker": False,
            "facts_entities": False, "facts_counters": False, "facts_dwell": False, "facts_names": False}


class Ctl:
    def __init__(self):
        self.run_dir = run_dir
        self.paused = False
        self.slow = "ornith-1.5-35b-a3b"
        self.esc = "google/gemma-4-26b-a4b-qat"

    def command(self, name, **args):
        print("command", name, args, flush=True)
        if name == "pause":
            self.paused = True
        if name == "resume":
            self.paused = False
        if name == "set_models":
            self.slow, self.esc = args.get("slow", self.slow), args.get("escalation", self.esc)

    def status(self):
        return {"frame_no": 411552, "paused": self.paused, "turn_in_flight": "--turn-in-flight" in sys.argv,
                "fails": 0, "slow_model": self.slow, "escalation_model": self.esc, "fast_enabled": True,
                "started_t": STARTED, "screens_seen": 173, "operator_pending": 0,
                "run": {"id": "pure-ornith", "name": "pure ornith 2h bench", "game": "PokemonRed-GameBoy"},
                "stream_alive": True, "stream_restarts": 0, "settings": dict(SETTINGS)}

    def latest_frame(self):
        return FRAME

    def restart_stream(self):
        print("restart_stream", flush=True)

    def list_models(self):
        return [self.slow, self.esc, "ternary-bonsai-2-9b", "ternary-bonsai-2-27b", "qwen3.8-27b"]

    def model_state(self):
        return {"loaded": [{"model": "ornith-1.5-35b-a3b", "instance_id": "ornith-1.5-35b-a3b", "context_length": 8192, "by_pimlo": False, "status": "loaded"},
                           {"model": "google/gemma-4-26b-a4b-qat", "instance_id": "google/gemma-4-26b-a4b-qat", "context_length": 16384, "by_pimlo": False, "status": "loaded"}],
                "last": {"t": time.time() - 3600, "action": "unload", "model": "ternary-bonsai-2-9b", "instance_id": "ternary-bonsai-2-9b", "ok": True, "seconds": None, "error": None},
                "error": None, "checked_t": time.time(), "unload_unknown": False}

    def list_runs(self):
        return [{"id": "night-1", "name": "night-1 baseline", "game": "PokemonRed-GameBoy", "created": 1794297240.0, "current": False},
                {"id": "pure-ornith", "name": "pure ornith 2h bench", "game": "PokemonRed-GameBoy", "created": 1794359430.0, "current": True}]

    def list_games(self):
        return [{"id": "PokemonRed-GameBoy", "playable": True, "supported": True}]

    def create_run(self, game, name):
        return {"id": "new", "name": name, "game": game, "created": time.time(), "current": False}

    def switch_run(self, run_id): pass
    def rename_run(self, run_id, name): pass
    def archive_run(self, run_id): pass

    def list_prompts(self):
        return [{"id": "player_brief", "title": "Player brief", "description": "System prompt of every slow turn.",
                 "placeholders": ["buttons", "fps"], "default": "You are pimlo. Buttons: {buttons}. {fps} fps.",
                 "text": "You are pimlo. Buttons: {buttons}. {fps} fps.", "overridden": False}]

    def set_prompt(self, prompt_id, text): pass
    def reset_prompt(self, prompt_id): pass

    def set_run_setting(self, name, value):
        SETTINGS[name] = value
        return dict(SETTINGS)


def pump():
    bus = FrameBus(run_dir / "frame.bin", create=True)
    while True:
        bus.write(FRAME)
        time.sleep(0.25)


threading.Thread(target=pump, daemon=True).start()
server = serve(Ctl(), "127.0.0.1", port, frozenset({"127.0.0.1", "localhost"}))
print(f"http://127.0.0.1:{port}/", flush=True)
while True:
    time.sleep(3600)
