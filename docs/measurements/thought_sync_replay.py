# Replays recorded live turns through the real Bot, GameLoop, emulator, SlowBrain and streamer.
# The recorded replies are served in order, each after its recorded time to first token and total
# latency, so the bot sees the live timing. Logs every emulator frame, press, frame-bus write and
# composed stream frame (composed rows come from thought_sync_streamer_wrap.py) with exact frame numbers.
# Measurement harness, not product code. Writes only under --out and a tempfile dir (and --flv).
#
# Usage (from the repo root):
#   uv run python docs/measurements/thought_sync_replay.py --history turns.jsonl --snapshot S.state \
#       --notebook notebook.json --from EPOCH --count N --out DIR --flv FILE.flv
import argparse, copy, dataclasses, json, math, os, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

from pimlo import bot as botmod
from pimlo.audiobus import AudioBus
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.framebus import FrameBus
from pimlo.planner_client import PlanResult
from pimlo.progress import load_probe
from pimlo.slow_brain import SlowBrain
from pimlo.spend import Spend

REPO = Path(__file__).resolve().parents[2]
CHUNK = 12  # characters per streamed chunk, as a fake LM Studio stream would send
exhausted = threading.Event()  # set when the recorded replies run out (the bot is then stopped)


class FakeClient:
    """Stands in for PlannerClient: serves the recorded replies in order, with their recorded timing.

    SlowBrain.take_turn copies this object (copy.copy) and sets .model on the copy, so the mutable
    state (next index, served log, lock) is shared by reference, never rebound on the instance."""

    def __init__(self, records, served):
        self.model = None
        self.records = records
        self.served = served
        self.lock = threading.Lock()
        self.state = {"next": 0}

    def complete_json(self, system, user_text, image_png, schema, max_tokens=16384, reasoning="on", on_partial=None):
        t0 = time.monotonic()
        with self.lock:
            i = self.state["next"]
            self.state["next"] += 1
        if i >= len(self.records):
            exhausted.set()
            time.sleep(3600)  # the harness stops the bot long before this
            raise RuntimeError("no recorded replies left")
        rec = self.records[i]
        answer = rec["answer"]
        ttft = rec.get("ttft_s") or 0.0
        lat = rec.get("latency_s") or ttft
        entry = {"i": i, "t_call": time.time(), "rec_t": rec["t"], "ttft": ttft, "latency": lat,
                 "n_presses": len(answer.get("presses") or []), "t_presses": None}
        self.served.append(entry)
        text = json.dumps(answer, ensure_ascii=False)
        keys = list(answer)
        cut = None  # length of the text up to and including the presses array (its closing brace excluded)
        if "presses" in answer:
            upto = keys[:keys.index("presses") + 1]
            cut = len(json.dumps({k: answer[k] for k in upto}, ensure_ascii=False)) - 1
        # absolute deadlines from entry, so sleep overshoot and parsing do not accumulate
        time.sleep(max(0, t0 + ttft - time.monotonic()))
        n = math.ceil(len(text) / CHUNK)
        for k in range(1, n + 1):
            time.sleep(max(0, t0 + ttft + (lat - ttft) * k / n - time.monotonic()))
            if on_partial is not None:
                if cut is not None and entry["t_presses"] is None and k * CHUNK >= cut:
                    entry["t_presses"] = time.time()
                on_partial(text[:k * CHUNK])
        return PlanResult(data=copy.deepcopy(answer), reasoning=None, latency_s=lat,
                          prompt_tokens=rec.get("prompt_tokens"), completion_tokens=rec.get("completion_tokens"),
                          tokens_per_s=None, ttft_s=ttft, finish_reason=rec.get("finish_reason") or "stop")


def _write(path: Path, rows) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", nargs="+", required=True, type=Path)
    ap.add_argument("--snapshot", required=True, type=Path)
    ap.add_argument("--notebook", type=Path)
    ap.add_argument("--from", dest="from_t", type=float, default=None, help="use records with t >= EPOCH")
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--flv", required=True, type=Path)
    ap.add_argument("--encoder", default="h264_videotoolbox")
    a = ap.parse_args()

    # ---- history: read, sort, filter
    recs = []
    for f in a.history:
        for line in f.read_text().splitlines():
            if line.strip():
                recs.append(json.loads(line))
    recs.sort(key=lambda r: r["t"])
    after = [r for r in recs if a.from_t is None or r["t"] >= a.from_t]
    kept = [r for r in after if isinstance(r.get("answer"), dict) and r.get("error") is None]
    records = kept[:a.count]
    print(f"history: {len(recs)} records; {len(recs) - len(after)} before --from; "
          f"{len(after) - len(kept)} skipped (no dict answer or an error); "
          f"{len(kept) - len(records)} beyond --count; serving {len(records)}")
    if not records:
        raise SystemExit("no usable records")

    # ---- setup
    out, flv = a.out.resolve(), a.flv.resolve()
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    shutil.copy(a.snapshot, out / "snapshot-1.state")
    if a.notebook:
        shutil.copy(a.notebook, out / "notebook.json")
    model = records[0]["model"]
    os.environ["PIMLO_HISTORY_DIR"] = str(out / "history")
    s = dataclasses.replace(load_settings(), data_dir=out / "data", slow_model=model, escalation_model=model,
                            history_dir=out / "history")
    integ = REPO / "src/pimlo/games/pokemon_red/integration" / s.game
    emu = RetroEmulator(s.game, integ, s.rom_path, Path(tempfile.mkdtemp()))
    bus = FrameBus(out / "frame.bin", create=True)
    abus = AudioBus(out / "audio.bin", create=True, rate=int(emu.audio_rate))

    # emulator frame log: frame_no after the k-th step (k from 0) is k + 1
    steps = []
    orig_step = emu.step

    def step(pressed=frozenset()):
        orig_step(pressed)
        steps.append({"frame": len(steps) + 1, "t": time.time(), "buttons": sorted(pressed)})

    emu.step = step

    served: list = []
    brain = SlowBrain(FakeClient(records, served), s)
    buslog: list = []
    tb = None  # the TBot, set below; the sink only runs once the bot is running

    class TBot(botmod.Bot):
        cur_frame_no = None

        def _tick(self, obs, t):
            self.cur_frame_no = obs.frame_no
            super()._tick(obs, t)

    def sink(frame):
        bus.write(frame)
        buslog.append({"seq": bus.seq(), "frame": tb.cur_frame_no, "t": time.time()})

    tb = TBot(emu, brain, None, out, realtime=True, frame_sink=sink, audio_sink=abus.write,
              progress_probe=load_probe(integ), spend=Spend(s.data_dir / "spend.json", "replay"))

    submits: list = []
    orig_submit = tb.loop.submit

    def submit(presses, source):
        batch = orig_submit(presses, source)
        submits.append({"t": time.time(), "frame": tb.loop.latest().frame_no, "batch": batch, "n": len(presses),
                        "source": source, "early": tb._turn_future is not None})
        return batch

    tb.loop.submit = submit

    presses_log, repeats_log = [], []
    seen_p, seen_r = set(), set()

    def drain() -> None:
        for frame_no, source, p in tb.loop.pressed_log():
            if (frame_no, source) not in seen_p:
                seen_p.add((frame_no, source))
                presses_log.append({"frame": frame_no, "source": source, "buttons": sorted(p.buttons),
                                    "hold": p.hold, "wait": p.wait, "repeat": p.repeat})
        for start, p, ran, stopped in tb.loop.repeat_log():
            if start not in seen_r:
                seen_r.add(start)
                repeats_log.append({"start": start, "buttons": sorted(p.buttons), "ran": ran, "stopped": stopped})

    poll_stop = threading.Event()

    def poller() -> None:
        while not poll_stop.is_set():
            drain()
            time.sleep(0.05)

    poll_thread = threading.Thread(target=poller, daemon=True)
    poll_thread.start()

    # ---- run
    t_bot = threading.Thread(target=tb.run, args=(None,), daemon=True)
    t_bot.start()
    deadline = time.time() + 300
    while bus.seq() == 0:  # the bot has written its first frame
        if not t_bot.is_alive() or time.time() > deadline:
            raise RuntimeError("bot did not write a frame")
        time.sleep(0.05)

    streamer = subprocess.Popen(
        [sys.executable, str(REPO / "docs/measurements/thought_sync_streamer_wrap.py"),
         "--run-dir", str(out), "--out", str(flv), "--encoder", a.encoder], cwd=REPO)
    print(f"streamer pid={streamer.pid} -> {flv}")

    while not exhausted.wait(1.0):
        if not t_bot.is_alive():
            raise RuntimeError("bot thread ended before the recorded replies ran out")
    time.sleep(12)  # let the last presses run and show
    tb.stop()
    t_bot.join(30)
    if t_bot.is_alive():
        print("warning: bot thread still running 30 s after stop")
    streamer.send_signal(signal.SIGTERM)
    try:
        streamer_rc = streamer.wait(30)
    except subprocess.TimeoutExpired:
        streamer.kill()
        streamer_rc = "killed"
    poll_stop.set()
    poll_thread.join(5)
    drain()

    # ---- logs
    _write(out / "steps.jsonl", steps)
    _write(out / "bus.jsonl", buslog)
    _write(out / "presses.jsonl", presses_log)
    _write(out / "repeats.jsonl", repeats_log)
    _write(out / "submits.jsonl", submits)
    _write(out / "served.jsonl", served)

    # ---- summary
    events = [json.loads(x) for x in (out / "events.jsonl").read_text().splitlines() if x.strip()]
    turns = sum(1 for e in events if e.get("kind") == "turn")
    composed = [json.loads(x) for x in (out / "composed.jsonl").read_text().splitlines() if x.strip()] \
        if (out / "composed.jsonl").exists() else []
    early = sum(1 for x in submits if x["early"])
    answer_presses = sum(x["n_presses"] for x in served)
    fps_steps = (len(steps) - 1) / (steps[-1]["t"] - steps[0]["t"]) if len(steps) > 1 else float("nan")
    fps_comp = (len(composed) - 1) / (composed[-1]["t"] - composed[0]["t"]) if len(composed) > 1 else float("nan")
    print(f"records served: {len(served)} of {len(records)}")
    print(f"turn events in events.jsonl: {turns}")
    print(f"presses logged: {len(presses_log)} (answers' presses total {answer_presses}; repeats logged: {len(repeats_log)})")
    print(f"submits: early {early} of {len(submits)}")
    print(f"steps logged: {len(steps)} at {fps_steps:.2f} fps")
    print(f"bus writes: {len(buslog)}")
    print(f"composed rows: {len(composed)} at {fps_comp:.2f}/s; streamer exit: {streamer_rc}")
    print(f"out: {out}")


if __name__ == "__main__":
    main()
