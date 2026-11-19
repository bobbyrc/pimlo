import json
import threading
import time

import numpy as np

from pimlo.bot import Bot
from pimlo.buttons import Press
from pimlo.platform import Platform
from pimlo.slow_brain import SlowDecision

A = Press(frozenset({"A"}), 1, 0)


class FakeEmu:
    buttons = ("A", "B", "UP")
    platform = Platform(("A", "B", "UP"), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

    def __init__(self):
        self.restored = None

    def step(self, pressed=frozenset()):
        pass

    def frame(self):
        return np.zeros((2, 2, 3), dtype=np.uint8)

    def read_memory(self, address, length):
        return bytes(length)

    def snapshot(self):
        return b"state"

    def restore(self, blob):
        self.restored = blob


class FakeBrain:
    def take_turn(self, inp, escalate):
        return SlowDecision("t", [A], [], [], [], "m", 0.0, None, None)


def events(run_dir):
    return [json.loads(line) for line in (run_dir / "events.jsonl").read_text().splitlines()]


def test_run_stops_after_max_turns(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    t = threading.Thread(target=bot.run, args=(None,), kwargs={"max_turns": 3}, daemon=True)
    t.start()
    t.join(30)
    assert not t.is_alive(), "run did not return after 3 turns"
    assert [e["kind"] for e in events(tmp_path)].count("turn") == 3


def test_run_without_max_turns_stops_on_game_time(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot.run(duration_s=0.5)
    assert bot._turns_logged == sum(e["kind"] == "turn" for e in events(tmp_path))
