"""Send the framework-authoring builder cases to a chat endpoint, one at a time, and log each reply.

Standard library only. Resumable: a case whose id is already in the log is skipped. Works for bt0 (the default
endpoint, basic auth) and for OpenRouter (bearer key, with a spend cap).

Commands (run from the repo root or this folder; no project environment needed):

  bt0 (default endpoint and credential):
  uv run --no-project --python 3.12 python docs/measurements/framework_call.py \
      --cases $S/cases.jsonl --log $S/replies.jsonl

  OpenRouter (bearer key from OPENROUTER_API_KEY, prices from the model's profile, capped at $5):
  uv run --no-project --python 3.12 python docs/measurements/framework_call.py \
      --cases $S/haiku/cases_h0.jsonl --log $S/haiku/replies_h0.jsonl \
      --url-prefix https://openrouter.ai/api/v1 --secret-env OPENROUTER_API_KEY --auth bearer \
      --price-in 0.10 --price-out 0.50 --cost-cap 5

  Optional: --gap 20 --max-calls 60 --only ID,ID --live-events $S/run/events.jsonl
  Offline checks (no credential, no request):
  uv run --no-project --python 3.12 python docs/measurements/framework_call.py --dry-run \
      --cases $S/haiku/cases_h0.jsonl --log $S/haiku/dry.jsonl --url-prefix https://openrouter.ai/api/v1
  uv run --no-project --python 3.12 python docs/measurements/framework_call.py --selftest

Credential: the environment variable named by --secret-env (default LLAMA_SWAP_BT0_BASIC_AUTH), else the line
NAME=... in ~/.config/pimlo/secrets.env. --auth basic (default) expects user:password and sends it as HTTP basic
auth; --auth bearer sends the value as "Authorization: Bearer <value>". It is never printed or logged.
--dry-run and --selftest read no credential and make no request.

Money: each logged reply gets cost_usd, which is usage.cost when the endpoint reports a number, else
prompt_tokens * --price-in / 1e6 + completion_tokens * --price-out / 1e6 (USD per million tokens; default 0).
--cost-cap USD stops the run before a call whose worst case would take the total past the cap. The worst case is
(payload characters / 3) * price-in / 1e6 + max_tokens * price-out / 1e6. The total starts from the cost_usd already
in the log, so a resumed run counts earlier spend. Shortcut: the input size is estimated from characters, so a
cap is only as good as the prices passed; the endpoint's own dashboard is the authority.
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
CHARS_PER_TOKEN = 3  # the worst-case input estimate: payload characters per token
LIVE_WINDOW_LINES = 400
LIVE_TURNS = 8
LIVE_FAIL_WINDOW_S = 600
LIVE_FAIL_LIMIT = 2
LIVE_SLOW_FACTOR = 2.0
LIVE_WAIT_S = 300
MAX_CONSECUTIVE_ERRORS = 2


def read_secret(name: str, auth: str) -> str:
    """The credential value. Never echoed: the error text names the variable, not its value."""
    value = os.environ.get(name, "").strip()
    if not value and SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                value = line.split("=", 1)[1].strip().strip("\"'")
                break
    if not value or (auth == "basic" and ":" not in value):
        sys.exit(f"{name} is missing or does not hold " + ("user:password" if auth == "basic" else "a key"))
    return value


def auth_header(secret: str, auth: str) -> str:
    if auth == "basic":
        return "Basic " + base64.b64encode(secret.encode()).decode()
    return "Bearer " + secret


def redactor(secret: str, auth: str):
    if auth == "basic":
        token = base64.b64encode(secret.encode()).decode()
        secrets = [s for s in (secret, token, secret.partition(":")[2]) if s]
    else:
        secrets = [secret]

    def redact(text: str) -> str:
        for s in sorted(secrets, key=len, reverse=True):
            text = text.replace(s, "<redacted>")
        return " ".join(text.split())[:600]

    return redact


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect would carry the Authorization header elsewhere


OPENER = urllib.request.build_opener(_NoRedirect)


def reply_cost(usage, price_in: float, price_out: float) -> float:
    """Dollars for one reply: the endpoint's usage.cost when it is a number, else the token counts at the prices."""
    usage = usage if isinstance(usage, dict) else {}
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        return float(cost)
    return (usage.get("prompt_tokens") or 0) * price_in / 1e6 + (usage.get("completion_tokens") or 0) * price_out / 1e6


def worst_case_usd(payload: dict, price_in: float, price_out: float) -> float:
    return len(json.dumps(payload)) / CHARS_PER_TOKEN * price_in / 1e6 + payload["max_tokens"] * price_out / 1e6


def over_cap(total: float, worst: float, cap: float | None) -> bool:
    return cap is not None and total + worst > cap


def read_log(path: Path) -> tuple[set[str], float]:
    """The ids already logged, and the dollars already spent in the log."""
    if not path.exists():
        return set(), 0.0
    done, spent = set(), 0.0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
            done.add(rec["id"])
            spent += float(rec.get("cost_usd") or 0)
        except (ValueError, KeyError, TypeError):
            pass  # a partial last line from an interrupted run
    return done, spent


def live_events(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines()[-LIVE_WINDOW_LINES:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def median_latency(events: list[dict]) -> float | None:
    lat = [e["latency_s"] for e in events if e.get("kind") == "turn" and isinstance(e.get("latency_s"), (int, float))]
    return statistics.median(lat[-LIVE_TURNS:]) if lat else None


def live_problem(path: Path, baseline: float | None) -> str | None:
    """Why the live bot looks unwell, or None. Reads the bot's events file; never writes to it."""
    events = live_events(path)
    if baseline is not None:
        now_med = median_latency(events)
        if now_med is not None and now_med > LIVE_SLOW_FACTOR * baseline:
            return f"median turn latency {now_med:.1f} s over the last {LIVE_TURNS} turns is over 2x the baseline {baseline:.1f} s"
    now = time.time()
    fails = sum(1 for e in events if e.get("kind") == "turn_failed" and now - float(e.get("t", 0)) <= LIVE_FAIL_WINDOW_S)
    if fails >= LIVE_FAIL_LIMIT:
        return f"{fails} turn_failed events in the last 10 minutes"
    return None


def guard(path: Path, baseline: float | None) -> bool:
    """True to go on. A problem gets one wait of LIVE_WAIT_S and one recheck; a second problem stops the run."""
    why = live_problem(path, baseline)
    if why is None:
        return True
    print(f"live guard: {why}; waiting {LIVE_WAIT_S} s", file=sys.stderr)
    time.sleep(LIVE_WAIT_S)
    why = live_problem(path, baseline)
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
    """Offline checks of the redactor, the cost rules and the cap rule. No network, no credential."""
    key = "sk-or-FAKE-0123456789"
    text = redactor(key, "bearer")(f"HTTP 401: Authorization: Bearer {key} was refused")
    assert key not in text and "<redacted>" in text, text
    pair = "user:FAKE-password-1"
    token = base64.b64encode(pair.encode()).decode()
    text = redactor(pair, "basic")(f"HTTP 401: Basic {token} and {pair}")
    assert pair not in text and token not in text, text
    assert auth_header(key, "bearer") == "Bearer " + key
    assert abs(reply_cost({"cost": 0.0012}, 0.1, 0.5) - 0.0012) < 1e-12
    assert abs(reply_cost({"prompt_tokens": 1000, "completion_tokens": 100}, 0.1, 0.5) - 0.00015) < 1e-12
    assert reply_cost(None, 0.1, 0.5) == 0.0
    assert over_cap(0.9, 0.2, 1.0) is True
    assert over_cap(0.5, 0.2, 1.0) is False
    assert over_cap(5.0, 9.0, None) is False
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, help="the cases file (built by framework_authoring_build.py)")
    ap.add_argument("--log", type=Path, help="the replies log (appended to)")
    ap.add_argument("--gap", type=float, default=20.0, help="seconds between calls (default 20)")
    ap.add_argument("--max-calls", type=int, default=MAX_CALLS_CAP, help=f"calls per run, at most {MAX_CALLS_CAP}")
    ap.add_argument("--only", default="", help="comma-separated case ids to send")
    ap.add_argument("--live-events", type=Path, default=None, help="the bot's events.jsonl; enables the live guard")
    ap.add_argument("--url-prefix", default=DEFAULT_URL_PREFIX, help="every case URL must start with this")
    ap.add_argument("--secret-env", default=SECRET_ENV, help=f"variable holding the credential (default {SECRET_ENV})")
    ap.add_argument("--auth", choices=("basic", "bearer"), default="basic", help="how the credential is sent")
    ap.add_argument("--cost-cap", type=float, default=None, help="stop before a call that would pass this many USD")
    ap.add_argument("--price-in", type=float, default=0.0, help="USD per million input tokens (fallback and estimate)")
    ap.add_argument("--price-out", type=float, default=0.0, help="USD per million output tokens (fallback and estimate)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent; no credential, no request")
    ap.add_argument("--selftest", action="store_true", help="run the offline checks and exit")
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
    done, spent = read_log(a.log)
    todo = [c for c in cases if c["id"] not in done and (not only or c["id"] in only)]
    print(f"{len(cases)} cases, {len(done)} already logged, {len(todo)} to send (cap {max_calls}); "
          f"spent so far ${spent:.6f}", file=sys.stderr)

    if a.dry_run:
        for c in todo[:max_calls]:
            sent = {**c["payload"], "stream": False}
            size = len(json.dumps(sent).encode())
            print(f"{c['id']:12} {c['url']} payload_bytes={size}")
        return

    secret = read_secret(a.secret_env, a.auth)
    redact = redactor(secret, a.auth)
    auth = auth_header(secret, a.auth)
    baseline = None
    if a.live_events is not None:
        baseline = median_latency(live_events(a.live_events))
        print(f"live guard baseline: {baseline} s", file=sys.stderr)

    errors = 0
    sent = 0
    with a.log.open("a", encoding="utf-8") as log:
        for c in todo:
            if sent >= max_calls:
                print(f"stopping: reached --max-calls {max_calls}", file=sys.stderr)
                break
            if a.live_events is not None and not guard(a.live_events, baseline):
                break
            worst = worst_case_usd({**c["payload"], "stream": False}, a.price_in, a.price_out)
            if over_cap(spent, worst, a.cost_cap):
                print(f"stopping: cost cap ${a.cost_cap:.4f} (spent ${spent:.6f}; next call's worst case "
                      f"${worst:.6f})", file=sys.stderr)
                break
            rec = send(c, auth, redact)
            rec["cost_usd"] = reply_cost(rec["usage"], a.price_in, a.price_out)
            spent += rec["cost_usd"]
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log.flush()
            sent += 1
            status = "error" if rec["error"] else f"ok finish={rec['finish_reason']}"
            print(f"{c['id']:12} {rec['latency_s']:7.2f} s {status}  cost ${rec['cost_usd']:.6f}  "
                  f"total ${spent:.6f}", file=sys.stderr)
            errors = errors + 1 if rec["error"] else 0
            if errors >= MAX_CONSECUTIVE_ERRORS:
                print(f"stopping: {errors} errors in a row", file=sys.stderr)
                break
            if a.gap > 0 and c is not todo[-1]:
                time.sleep(a.gap)


if __name__ == "__main__":
    main()
