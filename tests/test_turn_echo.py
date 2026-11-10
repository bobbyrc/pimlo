from test_bot import A, FakeEmu, RecordingBrain, events, kinds, run_bg, stop_join, wait_until
from pimlo.bot import Bot
from pimlo.slow_brain import SlowDecision


class RefusedOpBrain(RecordingBrain):
    """Every turn sends one applied op and one refused op (vote on an id that does not exist)."""

    def take_turn(self, inp, escalate):
        super().take_turn(inp, escalate)
        return SlowDecision("turn thought", list(self.presses),
                            [{"op": "add", "kind": "lesson", "text": "walls block"},
                             {"op": "vote", "id": "l99", "delta": 1}],
                            [], [], "m", 0.0, None, None, expect="door opens")


def test_recent_turn_lists_only_applied_ops(tmp_path):
    brain = RefusedOpBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    stop_join(bot, t)
    (turn,) = brain.inputs[1].recent_turns
    assert turn.notebook == ["add lesson: walls block"]


def test_turn_event_still_lists_all_sent_ops(tmp_path):
    brain = RefusedOpBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["notebook_ops"] == ["add lesson: walls block", "vote l99 +1"]
