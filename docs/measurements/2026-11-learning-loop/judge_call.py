"""Send judge cases to the LLM judge (OpenRouter) and log each reply. Resumable.

Run from a temp folder with the product venv (the only pimlo import is the secret loader):
  ~/code/pimlo/.venv/bin/python judge_call.py --cases cases.jsonl --log replies.jsonl \
      --budget-usd 0.80 --gap 1.0 --max-calls 500
Dry run (no pimlo import, no key, no request):
  python3 judge_call.py --cases cases.jsonl --log /tmp/none.jsonl --dry-run
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "anthropic/claude-haiku-5.5"
TITLE = "pimlo-learning-loop-judge"
TIMEOUT_S = 120
MAX_CONSECUTIVE_ERRORS = 3

SYSTEM = (
    "You are auditing turns of an AI agent that plays a video game on an emulator. The agent is never "
    "told which game it is and must learn the game by playing. For one turn you get IMAGE 1, the screen "
    "the agent saw when it decided; IMAGE 2, the screen at the start of its next turn, after its presses; "
    "the text the agent was shown (its notebook, its recent turns and other signals); and the agent's "
    "answer (thought, presses, expect, notebook operations). Judge only from the images and the text. "
    "Answer every field. Use \"unclear\" when the images do not let you decide."
)

QUESTIONS = """Answer in JSON with these fields:
perception: does the agent's thought describe IMAGE 1 correctly in the details its plan depends on (what is on screen, where things are, any text)? correct | partly | wrong | unclear
expect_held: compare the agent's expect with IMAGE 2. Did the screen come out as the expect said? yes | partly | no | unclear | no_expect (expect missing or empty)
plan_followed: do the presses carry out what the thought says it will do? yes | no | unclear
notes_true: for the notebook operations that add, edit or merge entries, are their texts true of IMAGE 1 and the recent turns? all_true | some_false | unverifiable | no_notes
relevant_note: is there an entry in the agent's notebook (as shown in the text, before this turn's operations) that bears directly on what the agent is doing on this screen? yes | no
relevant_note_use: if relevant_note is yes, did the thought and presses follow that entry, go against it, or ignore it? followed | against | ignored | na
relevant_note_true: if relevant_note is yes, is that entry true of what IMAGE 1 and the recent turns show? true | false | unverifiable | na
repeats_failed_plan: do the agent's recent turns show this same plan (the same presses toward the same aim) already tried at least twice without reaching its aim, and does this turn try it again? yes | no
checks_last_turn: does the thought, or a vote in the notebook operations, take into account whether the previous turn's expectation (the field expected on the last line of Your recent turns) came true? yes | no | no_previous
note: one sentence giving the main reason for your answers to perception, expect_held and repeats_failed_plan."""

ENUMS = [
    ("perception", ["correct", "partly", "wrong", "unclear"]),
    ("expect_held", ["yes", "partly", "no", "unclear", "no_expect"]),
    ("plan_followed", ["yes", "no", "unclear"]),
    ("notes_true", ["all_true", "some_false", "unverifiable", "no_notes"]),
    ("relevant_note", ["yes", "no"]),
    ("relevant_note_use", ["followed", "against", "ignored", "na"]),
    ("relevant_note_true", ["true", "false", "unverifiable", "na"]),
    ("repeats_failed_plan", ["yes", "no"]),
    ("checks_last_turn", ["yes", "no", "no_previous"]),
]
FIELDS = [name for name, _ in ENUMS] + ["note"]
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": FIELDS,
    "properties": {
        **{name: {"type": "string", "enum": options} for name, options in ENUMS},
        "note": {"type": "string"},
    },
}


def build_body(case, require_parameters=True):
    final_text = case["text"] + "\n\n" + QUESTIONS
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": "IMAGE 1 (the screen the agent saw when it decided):"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + case["before_png"]}},
                {"type": "text", "text": "IMAGE 2 (the screen at the start of its next turn, after its presses):"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + case["after_png"]}},
                {"type": "text", "text": final_text},
            ]},
        ],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "audit", "schema": SCHEMA}},
        "reasoning": {"effort": "none"},
        "provider": {"require_parameters": True},
        "usage": {"include": True},
        "max_tokens": 600,
    }
    if not require_parameters:
        del body["provider"]
    return body


def cost_of(usage):
    """(dollars, estimated): usage.cost when OpenRouter sends it, else Haiku 5.5 list prices per token."""
    if not isinstance(usage, dict):
        return 0.0, False
    if usage.get("cost") is not None:
        return float(usage["cost"]), False
    return ((usage.get("prompt_tokens") or 0) * 0.10e-6
            + (usage.get("completion_tokens") or 0) * 0.50e-6), True


def parse_reply(content):
    """First JSON object in the reply text (fences and trailing text allowed); None if not JSON."""
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj, _ = json.JSONDecoder().raw_decode(text)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def load_cases(path):
    cases = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                cases.append(json.loads(line))
    return cases


def load_log(path):
    entries = []
    if not os.path.exists(path):
        return entries
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                entries.append(json.loads(line))
    return entries


def redact(text, key):
    if key:
        text = text.replace(key, "<redacted>")
    return text


def call_openrouter(body, key):
    """Returns (http_status, parsed_response_or_None, error_text_or_None)."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(URL, data=data, method="POST", headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "X-Title": TITLE,
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        body_text = e.read()[:500].decode("utf-8", "replace")
        return e.code, None, redact(f"HTTP {e.code}: {body_text}", key)
    except Exception as e:  # timeout, connection reset, bad JSON in the response
        return None, None, redact(f"{type(e).__name__}: {e}", key)


def run(args):
    from pimlo.config import secret  # the product's secret loader; the key is never printed

    key = secret("OPENROUTER_API_KEY")
    if not key:
        print("OPENROUTER_API_KEY is not set (environment or secrets file)")
        return 1

    cases = load_cases(args.cases)
    log_entries = load_log(args.log)
    done = {e["id"] for e in log_entries if e.get("ok") is True}
    spent = sum(float(e.get("cost") or 0.0) for e in log_entries)
    todo = [c for c in cases if c["id"] not in done]
    print(f"cases {len(cases)}, already ok {len(done)}, to do {len(todo)}, spent so far ${spent:.4f}")

    calls = ok_count = err_count = 0
    spent_now = 0.0
    consecutive = 0
    with open(args.log, "a", encoding="utf-8") as log:
        for case in todo:
            if spent >= args.budget_usd:
                print("budget reached")
                break
            if calls >= args.max_calls:
                print("max calls reached")
                break
            if calls:
                time.sleep(args.gap)

            started = time.monotonic()
            status, response, error = call_openrouter(build_body(case, not args.no_require_parameters), key)
            latency = round(time.monotonic() - started, 3)
            calls += 1

            usage = None
            reply = None
            raw = None
            if response is not None:
                usage = response.get("usage")
                try:
                    content = response["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError):
                    content = None
                reply = parse_reply(content)
                if reply is None:
                    error = "reply is not valid JSON"
                    raw = content
                else:
                    missing = [f for f in FIELDS if f not in reply]
                    if missing:
                        error = "reply missing keys: " + ", ".join(missing)
            cost, cost_estimated = cost_of(usage)
            ok = error is None and reply is not None
            entry = {
                "id": case["id"],
                "ok": ok,
                "reply": reply,
                "raw": raw,
                "usage": usage,
                "cost": cost,
                "cost_estimated": cost_estimated,
                "latency_s": latency,
                "error": error,
                "http_status": status,
            }
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            log.flush()

            spent += cost
            spent_now += cost
            if ok:
                ok_count += 1
                consecutive = 0
            else:
                err_count += 1
                consecutive += 1
                print(f"error on {case['id']}: {error}")
                if consecutive >= MAX_CONSECUTIVE_ERRORS:
                    print("3 errors in a row, stopping")
                    break

    print(f"calls made {calls}, ok {ok_count}, errors {err_count}, "
          f"spent this invocation ${spent_now:.4f}, spent total ${spent:.4f}")
    return 0


def dry_run(args):
    cases = load_cases(args.cases)[:3]
    for case in cases:
        body = build_body(case, not args.no_require_parameters)
        final_text = body["messages"][1]["content"][-1]["text"]
        print(f"{case['id']}: body {len(json.dumps(body).encode('utf-8'))} bytes")
        print("  final text: " + final_text[:300].replace("\n", "\n  "))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--budget-usd", type=float, default=0.80)
    ap.add_argument("--gap", type=float, default=1.0)
    ap.add_argument("--max-calls", type=int, default=500)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-require-parameters", action="store_true",
                    help="drop the provider key (default: keep require_parameters)")
    args = ap.parse_args()
    return dry_run(args) if args.dry_run else run(args)


if __name__ == "__main__":
    sys.exit(main())
