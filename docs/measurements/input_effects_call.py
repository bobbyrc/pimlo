"""Send the replay cases built by input_effects_replay.py to the bt0 endpoint, one at a time, and log each reply.

Standard library only. Resumable: a case whose id is already in the log is skipped.

Commands (run from the repo root):

  python3 docs/measurements/input_effects_call.py --cases $S/cases.jsonl --log $S/replies.jsonl
  python3 docs/measurements/input_effects_call.py --cases $S/cases.jsonl --log $S/replies.jsonl \
      --gap 20 --max-calls 60 --only 84-base,90-po --live-events $S/run/events.jsonl
  python3 docs/measurements/input_effects_call.py --cases $S/cases.jsonl --log $S/dry.jsonl --dry-run
  python3 docs/measurements/input_effects_call.py --selftest

The live guard (--live-events) checks the bot's events file before each call and pauses the run when the live
model's throughput (completion tokens per second, over its last 8 turns of at least 200 tokens) falls below 0.6 of
its starting baseline, or when two turn_failed events land in 10 minutes.

Credential: the environment variable LLAMA_SWAP_BT0_BASIC_AUTH, else the line LLAMA_SWAP_BT0_BASIC_AUTH=...
in ~/.config/pimlo/secrets.env (user:password). It is sent as HTTP basic auth and is never printed or logged.
--dry-run reads no credential and makes no request.
"""

import argparse
import base64
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SECRET_ENV = "LLAMA_SWAP_BT0_BASIC_AUTH"
SECRETS_FILE = Path("~/.config/pimlo/secrets.env").expanduser()
DEFAULT_URL_PREFIX = "https://ai.bt0.dev/v1"
TIMEOUT_S = 300
MAX_CALLS_CAP = 60
LIVE_WINDOW_LINES = 400
LIVE_TURNS = 8
LIVE_MIN_TOKENS = 200  # shorter turns are too noisy to judge throughput
LIVE_FAIL_WINDOW_S = 600
LIVE_FAIL_LIMIT = 2
LIVE_SLOW_FRACTION = 0.6
LIVE_WAIT_S = 300
MAX_CONSECUTIVE_ERRORS = 2


def read_secret() -> str:
    """The user:password value. Never echoed: the error text names the variable, not its value."""
    value = os.environ.get(SECRET_ENV, "").strip()
    if not value and SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(SECRET_ENV + "="):
                value = line.split("=", 1)[1].strip().strip("\"'")
                break
    if ":" not in value:
        sys.exit(f"{SECRET_ENV} is missing or does not hold user:password")
    return value


def redactor(secret: str):
    token = base64.b64encode(secret.encode()).decode()
    secrets = [s for s in (secret, token, secret.partition(":")[2]) if s]

    def redact(text: str) -> str:
        for s in sorted(secrets, key=len, reverse=True):
            text = text.replace(s, "<redacted>")
        return " ".join(text.split())[:600]

    return redact


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect would carry the Authorization header elsewhere


OPENER = urllib.request.build_opener(_NoRedirect)


def read_log(path: Path) -> set[str]:
    if not path.exists():
        return set()
    done = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            done.add(json.loads(line)["id"])
        except (ValueError, KeyError):
            pass  # a partial last line from an interrupted run
    return done


def live_events(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines()[-LIVE_WINDOW_LINES:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def throughput(e: dict) -> float | None:
    """Completion tokens per second of one live turn event, or None when it cannot be judged."""
    lat, tok = e.get("latency_s"), e.get("completion_tokens")
    if e.get("kind") != "turn" or not isinstance(lat, (int, float)) or not isinstance(tok, (int, float)):
        return None
    if lat <= 0 or tok < LIVE_MIN_TOKENS:
        return None
    return tok / lat


def recent_throughput(events: list[dict]) -> float | None:
    """Median throughput of the last LIVE_TURNS qualifying turns, or None when there are none."""
    tps = [t for t in (throughput(e) for e in events) if t is not None][-LIVE_TURNS:]
    return statistics.median(tps) if tps else None


def live_problem(events: list[dict], baseline: float | None) -> str | None:
    """Why the live bot looks unwell, or None. Works on events already read; never writes to the bot's file."""
    if baseline is not None:
        now_tps = recent_throughput(events)
        if now_tps is not None and now_tps < LIVE_SLOW_FRACTION * baseline:
            return (f"median throughput {now_tps:.1f} tok/s over the last {LIVE_TURNS} turns is under "
                    f"0.6x the baseline {baseline:.1f} tok/s")
    now = time.time()
    fails = sum(1 for e in events if e.get("kind") == "turn_failed" and now - float(e.get("t", 0)) <= LIVE_FAIL_WINDOW_S)
    if fails >= LIVE_FAIL_LIMIT:
        return f"{fails} turn_failed events in the last 10 minutes"
    return None


def guard(path: Path, baseline: float | None) -> bool:
    """True to go on. A problem gets one wait of LIVE_WAIT_S and one recheck; a second problem stops the run."""
    why = live_problem(live_events(path), baseline)
    if why is None:
        return True
    print(f"live guard: {why}; waiting {LIVE_WAIT_S} s", file=sys.stderr)
    time.sleep(LIVE_WAIT_S)
    why = live_problem(live_events(path), baseline)
    if why is None:
        return True
    print(f"live guard: still {why}; stopping", file=sys.stderr)
    return False


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def send(case: dict, auth: str | None, redact) -> dict:
    payload = dict(case["payload"])
    payload["stream"] = False  # the replay wants one whole reply, not the bot's streamed form
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = auth
    rec = {"id": case["id"], "rec": case["rec"], "variant": case["variant"], "wall": now_iso(), "latency_s": None,
           "status": None, "content": None, "reasoning_chars": 0, "finish_reason": None, "usage": None, "error": None}
    start = time.monotonic()
    try:
        req = urllib.request.Request(case["url"], data=body, headers=headers, method="POST")
        with OPENER.open(req, timeout=TIMEOUT_S) as resp:
            rec["status"] = resp.status
            data = json.loads(resp.read())
        choice = data["choices"][0]
        message = choice.get("message") or {}
        rec["content"] = message.get("content")
        rec["reasoning_chars"] = len(message.get("reasoning_content") or "")
        rec["finish_reason"] = choice.get("finish_reason")
        rec["usage"] = data.get("usage")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code
        detail = e.read().decode("utf-8", "replace") if e.fp else ""
        rec["error"] = redact(f"HTTP {e.code}: {detail}")
    except Exception as e:  # any failure is one logged error; the run decides whether to go on
        rec["error"] = redact(f"{type(e).__name__}: {e}")
    rec["latency_s"] = round(time.monotonic() - start, 3)
    return rec


def selftest() -> None:
    """Check the live guard on fake in-memory events; asserts, so any failure stops with a traceback."""
    now = time.time()

    def turn(tok: int, lat: float) -> dict:
        return {"kind": "turn", "t": now, "completion_tokens": tok, "latency_s": lat}

    # 50 tok/s baseline from eight normal turns; the 100-token turn is too short and must be ignored
    baseline = recent_throughput([turn(1000, 20.0)] * 8 + [turn(100, 1000.0)])
    assert baseline == 50.0, baseline
    # a slow but long turn (3,200 tokens in 52 s, 61.5 tok/s) must not trip the guard
    assert live_problem([turn(1000, 20.0)] * 7 + [turn(3200, 52.0)], baseline) is None
    # halved throughput (1,000 tokens in 40 s, 25 tok/s) must trip it, printing both numbers
    why = live_problem([turn(1000, 40.0)] * 8, baseline)
    assert why and "25.0 tok/s" in why and "50.0 tok/s" in why, why
    # no qualifying events: no throughput check
    assert recent_throughput([turn(100, 5.0)]) is None
    assert live_problem([turn(100, 5.0)], baseline) is None
    # two turn_failed events in the last 10 minutes trip the guard
    fails = [{"kind": "turn_failed", "t": now}] * 2
    assert "turn_failed" in (live_problem(fails, baseline) or ""), fails
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--log", type=Path)
    ap.add_argument("--selftest", action="store_true", help="check the live guard on fake events and exit")
    ap.add_argument("--gap", type=float, default=20.0, help="seconds between calls (default 20)")
    ap.add_argument("--max-calls", type=int, default=MAX_CALLS_CAP, help=f"calls per run, at most {MAX_CALLS_CAP}")
    ap.add_argument("--only", default="", help="comma-separated case ids to send")
    ap.add_argument("--live-events", type=Path, default=None, help="the bot's events.jsonl; enables the live guard")
    ap.add_argument("--url-prefix", default=DEFAULT_URL_PREFIX, help="every case URL must start with this")
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent; no credential, no request")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    if a.cases is None or a.log is None:
        ap.error("--cases and --log are required")

    max_calls = min(a.max_calls, MAX_CALLS_CAP)
    if max_calls != a.max_calls:
        print(f"--max-calls {a.max_calls} capped at {MAX_CALLS_CAP}", file=sys.stderr)
    only = {x for x in a.only.split(",") if x.strip()}
    cases = [json.loads(line) for line in a.cases.read_text(encoding="utf-8").splitlines() if line.strip()]
    for c in cases:
        if not c["url"].startswith(a.url_prefix):
            sys.exit(f"case {c['id']}: URL does not start with {a.url_prefix}")
    done = read_log(a.log)
    todo = [c for c in cases if c["id"] not in done and (not only or c["id"] in only)]
    print(f"{len(cases)} cases, {len(done)} already logged, {len(todo)} to send (cap {max_calls})", file=sys.stderr)

    if a.dry_run:
        for c in todo[:max_calls]:
            size = len(json.dumps({**c["payload"], "stream": False}).encode())
            print(f"{c['id']:12} {c['url']} payload_bytes={size}")
        return

    secret = read_secret()
    redact = redactor(secret)
    auth = "Basic " + base64.b64encode(secret.encode()).decode()
    baseline = None
    if a.live_events is not None:
        baseline = recent_throughput(live_events(a.live_events))
        print(f"live guard baseline: {baseline:.1f} tok/s" if baseline is not None
              else "live guard baseline: none (no qualifying turns)", file=sys.stderr)

    errors = 0
    sent = 0
    with a.log.open("a", encoding="utf-8") as log:
        for c in todo:
            if sent >= max_calls:
                print(f"stopping: reached --max-calls {max_calls}", file=sys.stderr)
                break
            if a.live_events is not None and not guard(a.live_events, baseline):
                break
            rec = send(c, auth, redact)
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log.flush()
            sent += 1
            status = "error" if rec["error"] else f"ok finish={rec['finish_reason']}"
            print(f"{c['id']:12} {rec['latency_s']:7.2f} s {status}", file=sys.stderr)
            errors = errors + 1 if rec["error"] else 0
            if errors >= MAX_CONSECUTIVE_ERRORS:
                print(f"stopping: {errors} errors in a row", file=sys.stderr)
                break
            if a.gap > 0 and c is not todo[-1]:
                time.sleep(a.gap)


if __name__ == "__main__":
    main()
