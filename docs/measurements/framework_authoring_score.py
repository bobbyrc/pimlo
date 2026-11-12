"""Score framework-authoring replies: run each model-written tool in the emulator and record what it did.

Measurement for the framework-mode authoring experiment (no product code). Two tool kinds:
"dsl" (declarative steps, interpreted here) and "py" (Python run in a sandboxed child process).
Limits and frozen texts come from framework_authoring_texts.py next to this file.

  uv run python docs/measurements/framework_authoring_score.py selftest --run RUN_DIR --decoder $SP/ie/input_effects.py
  uv run python docs/measurements/framework_authoring_score.py score --cases CASES.jsonl --replies REPLIES.jsonl --run RUN_DIR --out SCORES.jsonl --decoder $SP/ie/input_effects.py

RUN_DIR holds the emulator snapshots named in cases.jsonl. --decoder is the name-screen decoder
(input_effects.py from the bobbyrc/input-effects branch; its glyph json must sit next to it). The repo
has no copy of it. $SP and $IE are scratch folders holding copies of the input-effects run folder.

This script never sends a request to a model or network service and never reads a credential.
It runs model-written code only inside the sandboxed child process (sandbox-exec when available,
else rlimit-only; the mode is recorded in every py result).
"""

import argparse
import importlib.util
import json
import operator
import queue
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import framework_authoring_texts as texts

from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.notebook import parse_address
from pimlo.slow_brain import _drop_nulls

INT = HERE.parents[1] / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"
DECODER_HELP = "path to input_effects.py from the bobbyrc/input-effects branch; its glyph json must sit next to it"
PROFILE = "(version 1)(allow default)(deny network*)(deny file-write*)"
NAME_RE = re.compile(r"[a-z_][a-z0-9_]*")
OPS = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, ">": operator.gt, "<=": operator.le, ">=": operator.ge}
PY_CLOSED_RE = re.compile(r"(=|if|while|not|and|or|return)\s*[^#\n]*game\.press\(")
TARGET = "pimlo"
OUTCOMES = ["typed correct", "repaired", "wrong letter", "other", "no change", "left the screen", "refused"]

# The child program: runs the model's code with a small builtins table; game calls go to the parent.
CHILD = '''import builtins, json, sys, traceback
EXCLUDED = {"__import__", "eval", "exec", "compile", "input", "breakpoint", "globals", "vars", "open", "getattr",
            "setattr", "delattr", "help", "exit", "quit", "memoryview", "__loader__", "__spec__"}
SAFE = {n: getattr(builtins, n) for n in dir(builtins) if n not in EXCLUDED}
SAFE.update({"True": True, "False": False, "None": None, "print": lambda *a, **k: None})


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\\n")
    sys.stdout.flush()


def ask(msg):
    send(msg)
    reply = json.loads(sys.stdin.readline())
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply


class Game:
    def press(self, buttons, hold=None, wait=None):
        return ask({"op": "press", "buttons": buttons, "hold": hold, "wait": wait})["changed"]

    def read(self, address):
        return ask({"op": "read", "address": address})["value"]


def main():
    req = json.loads(sys.stdin.readline())
    try:
        g = {"__builtins__": SAFE}
        exec(compile(req["code"], "<tool>", "exec"), g)
        fn = g.get("run")
        if fn is None:
            raise ValueError("no run function")
        fn(Game(), **req["args"])
    except Exception as e:
        line = None
        for fr in traceback.extract_tb(e.__traceback__):
            if fr.filename == "<tool>":
                line = fr.lineno
        send({"op": "error", "message": f"{type(e).__name__}: {e}", "line": line})
        return
    send({"op": "done"})


main()
'''


class Refuse(Exception):
    """The reply is not a valid tool; the message is the refusal."""


class Stop(Exception):
    """The tool stopped; the message is the stop reason."""


class Ctx:
    def __init__(self, emu, decode, run_dir, sandbox, prefix, child):
        self.emu, self.decode, self.run_dir = emu, decode, run_dir
        self.sandbox, self.prefix, self.child = sandbox, prefix, child


class Runner:
    """One tool run: counts presses and does the emulator work."""

    def __init__(self, emu):
        self.emu, self.platform, self.presses = emu, emu.platform, 0

    def frame(self):
        return self.emu.frame().copy()

    def idle(self, n):
        for _ in range(n):
            self.emu.step(frozenset())

    def press(self, buttons, hold, wait):
        if self.presses >= texts.TOTAL_PRESSES:
            raise Stop("press limit")
        self.presses += 1
        frame0 = self.frame()
        apply_press(self.emu, Press(frozenset(buttons), hold, wait))
        self.idle(self.platform.repeat_settle)
        return not np.array_equal(frame0, self.emu.frame())

    def read(self, address):
        return int(self.emu.read_memory(address, 1)[0])


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _ranged(i, s, key, default, lo, hi):
    v = s.get(key, default)
    if not _is_int(v) or not lo <= v <= hi:
        raise Refuse(f"step {i}: {key} must be {lo}-{hi}")
    return v


# ---------------------------------------------------------------- reply parsing and validation


def parse_reply(content, error):
    if content is None:
        return None, f"no reply: {error}"
    try:
        obj, _ = json.JSONDecoder().raw_decode(content.strip())
    except ValueError:
        return None, "not JSON"
    if not isinstance(obj, dict):
        return None, "not JSON"
    return _drop_nulls(obj), None  # a strict-mode reply writes null for fields it leaves out; the product reads them as absent


def check_tool_header(tool):
    if not isinstance(tool, dict):
        raise Refuse("tool is not an object")
    name = tool.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise Refuse(f"bad tool name {name!r}")
    if not isinstance(tool.get("purpose"), str):
        raise Refuse("purpose must be a string")
    params = tool.get("params")
    if not isinstance(params, list) or len(params) > 3:
        raise Refuse("params must be a list of up to 3 names")
    for p in params:
        if not isinstance(p, str) or not NAME_RE.fullmatch(p):
            raise Refuse(f"bad param name {p!r}")
    if len(set(params)) != len(params):
        raise Refuse("params must be unique")
    return name, params


def single_tool(reply):
    tools = reply.get("tools")
    if not isinstance(tools, list) or len(tools) != 1:
        raise Refuse("tools must hold exactly one tool")
    return tools[0]


def check_names(reply, named, platform):
    out = dict(named)
    names = reply.get("names") or []
    if not isinstance(names, list):
        raise Refuse("names must be a list")
    for n in names:
        if not isinstance(n, dict) or not isinstance(n.get("name"), str) or not NAME_RE.fullmatch(n["name"]):
            raise Refuse(f"bad name entry {n!r}")
        try:
            out[n["name"]] = parse_address(n.get("address"), platform)
        except ValueError as e:
            raise Refuse(f"name {n['name']}: {e}")
    return out


def check_when(i, w, params, named, notes):
    if not isinstance(w, dict):
        raise Refuse(f"step {i}: when must be an object")
    if "byte" in w and "screen" in w:
        raise Refuse("condition has both byte and screen")
    if "byte" not in w and "screen" not in w:
        raise Refuse("empty condition")
    if "screen" in w:
        if w["screen"] not in ("changed", "same"):
            raise Refuse(f"step {i}: screen must be changed or same")
        return {"screen": w["screen"]}
    b = w["byte"]
    if not isinstance(b, str) or b not in named:
        raise Refuse(f"step {i}: unknown byte {b!r}")
    op = w.get("is")
    if not isinstance(op, str) or op not in OPS:
        raise Refuse(f"step {i}: is must be one of ==, !=, <, >, <=, >=")
    if "value_from" in w:
        vf = w["value_from"]
        if vf not in params:
            raise Refuse(f"step {i}: value_from {vf!r} is not a param")
        if "value" in w:
            notes.append("value_from overrides value")
        cmp = ["param", vf]
    elif _is_int(w.get("value")):
        cmp = ["value", w["value"]]
    else:
        raise Refuse(f"step {i}: byte condition needs value (int) or value_from")
    return {"byte": b, "is": op, "cmp": cmp}


def check_step(i, s, params, named, plat, notes):
    if not isinstance(s, dict):
        raise Refuse(f"step {i}: not an object")
    do = s.get("do")
    if do not in ("press", "until", "check"):
        raise Refuse(f"step {i}: unknown do {do!r}")
    if do == "check":
        return {"do": do, "when": check_when(i, s.get("when"), params, named, notes)}
    btns = s.get("buttons")
    if not isinstance(btns, list) or not btns:
        raise Refuse(f"step {i}: buttons must be a non-empty list")
    for b in btns:
        if b not in plat.buttons:
            raise Refuse(f"step {i}: unknown button {b}")
    out = {"do": do, "buttons": btns,
           "hold": _ranged(i, s, "hold", plat.tap, 1, plat.max_hold),
           "wait": _ranged(i, s, "wait", 0, 0, plat.max_wait)}
    if do == "press":
        if "times_from" in s:
            tf = s["times_from"]
            if tf not in params:
                raise Refuse(f"step {i}: times_from {tf!r} is not a param")
            if "times" in s:
                notes.append("times_from overrides times")
            out["times_from"] = tf
        else:
            out["times"] = _ranged(i, s, "times", 1, 1, texts.TIMES_MAX)
    else:
        out["when"] = check_when(i, s.get("when"), params, named, notes)
        out["max"] = _ranged(i, s, "max", texts.UNTIL_DEFAULT, 1, texts.UNTIL_MAX)
    return out


def validate_dsl(reply, named, platform, notes):
    tool = single_tool(reply)
    name, params = check_tool_header(tool)
    steps = tool.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= texts.STEPS_MAX:
        raise Refuse(f"steps must be a list of 1-{texts.STEPS_MAX}")
    names = check_names(reply, named, platform)
    norm = [check_step(i, s, params, names, platform, notes) for i, s in enumerate(steps)]
    return {"name": name, "params": params, "steps": norm}, names


def validate_py(reply, notes):
    tool = single_tool(reply)
    name, params = check_tool_header(tool)
    code = tool.get("code")
    if not isinstance(code, str):
        raise Refuse("code must be a string")
    try:
        compile(code, "<tool>", "exec")
    except SyntaxError as e:
        raise Refuse(f"syntax error: {e.msg} line {e.lineno}")
    except ValueError as e:
        raise Refuse(f"syntax error: {e}")
    return {"name": name, "params": params, "code": code}


def check_call(reply, name, params, notes):
    call = reply.get("call")
    if not isinstance(call, dict):
        raise Refuse("call must be an object")
    if call.get("tool") != name:
        raise Refuse(f"call names tool {call.get('tool')!r}, not {name}")
    args = call.get("args", [])
    if not isinstance(args, list):
        raise Refuse("call args must be a list")
    vals = {}
    for a in args:
        if not isinstance(a, dict) or not isinstance(a.get("param"), str) or not _is_int(a.get("value")):
            raise Refuse(f"bad call argument {a!r}")
        if a["param"] not in params:
            notes.append(f"unknown param {a['param']} ignored")
        else:
            vals[a["param"]] = a["value"]
    for p in params:
        if p not in vals:
            raise Refuse(f"missing argument {p}")
    return vals


def is_py(variant):
    return isinstance(variant, str) and variant.startswith("py")


def is_dsl(variant):
    return isinstance(variant, str) and variant.startswith("dsl")


def closed_loop_of(variant, reply):
    tools = reply.get("tools")
    tool = tools[0] if isinstance(tools, list) and tools and isinstance(tools[0], dict) else {}
    if is_py(variant):
        code = tool.get("code")
        return isinstance(code, str) and ("game.read(" in code or bool(PY_CLOSED_RE.search(code)))
    steps = tool.get("steps")
    return isinstance(steps, list) and any(isinstance(s, dict) and s.get("do") in ("until", "check") for s in steps)


# ---------------------------------------------------------------- DSL run


def cond_true(runner, cond, named, args, ref):
    """(holds, byte value or None). Screen conditions compare ref with the current frame."""
    if "screen" in cond:
        changed = not np.array_equal(ref, runner.frame())
        return (changed if cond["screen"] == "changed" else not changed), None
    v = runner.read(named[cond["byte"]])
    kind, x = cond["cmp"]
    target = args[x] if kind == "param" else x
    return OPS[cond["is"]](v, target), v


def run_step(runner, i, step, args, named, start, entry):
    do = step["do"]
    if do == "press":
        n = args[step["times_from"]] if "times_from" in step else step["times"]
        if not 1 <= n <= texts.TIMES_MAX:
            raise Stop(f"step {i}: times out of range")
        for _ in range(n):
            entry["changed"].append(runner.press(step["buttons"], step["hold"], step["wait"]))
            entry["presses"] += 1
    elif do == "until":
        for _ in range(step["max"]):
            ref = runner.frame()
            entry["changed"].append(runner.press(step["buttons"], step["hold"], step["wait"]))
            entry["presses"] += 1
            ok, value = cond_true(runner, step["when"], named, args, ref)
            if value is not None:
                entry["values"].append(value)
            if ok:
                return
        raise Stop(f"step {i}: until never held after max presses")
    else:
        ok, _ = cond_true(runner, step["when"], named, args, start)
        if not ok:
            raise Stop(f"step {i}: check failed")


def run_dsl(runner, tool, args, named, start):
    trace = []
    for i, step in enumerate(tool["steps"]):
        entry = {"step": i, "do": step["do"], "presses": 0, "values": [], "changed": [], "result": "ok"}
        trace.append(entry)
        try:
            run_step(runner, i, step, args, named, start, entry)
        except (Stop, ValueError) as e:
            entry["result"] = str(e)
            return str(e), trace
    return "done", trace


# ---------------------------------------------------------------- Python run


def _cpu_limit():
    resource.setrlimit(resource.RLIMIT_CPU, (texts.PY_CPU_S, texts.PY_CPU_S))


def _pump(stream, q):
    for line in stream:
        q.put(line)
    q.put(None)


def _send(proc, obj):
    try:
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()
    except OSError:
        pass  # the child is gone; its EOF arrives next


def _py_reply(runner, plat, msg, limit):
    op = msg.get("op")
    if op == "press":
        buttons, hold, wait = msg.get("buttons"), msg.get("hold"), msg.get("wait")
        if not (isinstance(buttons, list) and buttons and all(isinstance(b, str) and b in plat.buttons for b in buttons)):
            return {"error": f"buttons must be a non-empty list from {list(plat.buttons)}"}
        hold = plat.tap if hold is None else hold
        wait = 0 if wait is None else wait
        if not (_is_int(hold) and 1 <= hold <= plat.max_hold):
            return {"error": f"hold must be 1-{plat.max_hold} frames"}
        if not (_is_int(wait) and 0 <= wait <= plat.max_wait):
            return {"error": f"wait must be 0-{plat.max_wait} frames"}
        if runner.presses >= texts.TOTAL_PRESSES:
            limit[0] = True
            return {"error": f"press limit: {texts.TOTAL_PRESSES} presses per run"}
        return {"changed": runner.press(buttons, hold, wait)}
    if op == "read":
        addr = msg.get("address")
        if not _is_int(addr):
            return {"error": "address must be a whole number"}
        try:
            return {"value": runner.read(addr)}
        except ValueError:
            return {"error": "address outside readable memory"}
    return {"error": f"unknown op {op!r}"}


def run_py(ctx, runner, code, args):
    cmd = ctx.prefix + [sys.executable, "-I", "-S", "-B", str(ctx.child)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, preexec_fn=_cpu_limit)
    errbuf = []
    errth = threading.Thread(target=lambda: errbuf.append(proc.stderr.read()), daemon=True)
    errth.start()
    q = queue.Queue()
    threading.Thread(target=_pump, args=(proc.stdout, q), daemon=True).start()
    _send(proc, {"code": code, "args": args})
    limit = [False]
    deadline = time.monotonic() + texts.PY_WALL_S

    def tail():
        errth.join(2)
        return "".join(errbuf)[-300:]

    stop = None
    try:
        while stop is None:
            left = deadline - time.monotonic()
            if left <= 0:
                stop = "killed: wall clock"
                break
            try:
                line = q.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                rc = proc.wait()
                if rc == -signal.SIGXCPU:
                    stop = "killed: cpu limit"
                else:
                    stop = f"killed: exit code {rc}; stderr tail: {tail()}"
                break
            try:
                msg = json.loads(line)
            except ValueError:
                stop = "error: bad child message"
                break
            if msg.get("op") == "done":
                stop = "press limit" if limit[0] else "done"
            elif msg.get("op") == "error":
                stop = "press limit" if limit[0] else f"error: {msg.get('message')} (line {msg.get('line')})"
            else:
                _send(proc, _py_reply(runner, runner.platform, msg, limit))
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    return stop


# ---------------------------------------------------------------- one reply


def outcome(before, after):
    if after is None:
        return "left the screen"
    if before is None:
        return "other"
    b, a = before["name"], after["name"]
    if a == b:
        return "no change"
    if cp(a) > cp(b) and wrong(a) == 0:
        return "typed correct"
    if cp(a) == cp(b) and wrong(a) < wrong(b) and b.startswith(a):
        return "repaired"
    if wrong(a) > 0 and not b.startswith(a):
        return "wrong letter"
    return "other"


def cp(n):
    i = 0
    while i < min(len(n), len(TARGET)) and n[i] == TARGET[i]:
        i += 1
    return i


def wrong(n):
    return len(n) - cp(n)


def run_case(ctx, case, content, error):
    rid = case.get("id")
    row = {"id": rid, "variant": case.get("variant"), "snapshot": case.get("snapshot"), "valid": False,
           "refusal": None, "notes": [], "stop": None, "presses": 0, "before": None, "after": None,
           "outcome": "refused", "closed_loop": False, "tool": None, "names": None, "call": None,
           "thought": None, "expect": None}
    if is_dsl(case.get("variant")):
        row["trace"] = None
    if is_py(case.get("variant")):
        row["sandbox"] = ctx.sandbox
    if "variant" not in case:
        row["refusal"] = "no case with this id"
        return row
    reply, refusal = parse_reply(content, error)
    if reply is None:
        row["refusal"] = refusal
        return row
    row.update(tool=reply.get("tools"), names=reply.get("names"), call=reply.get("call"),
               thought=reply.get("thought"), expect=reply.get("expect"))
    row["closed_loop"] = closed_loop_of(case["variant"], reply)
    notes = row["notes"]
    plat = ctx.emu.platform
    try:
        if is_py(case["variant"]):
            tool = validate_py(reply, notes)
            names = None
        else:
            tool, names = validate_dsl(reply, case.get("named") or {}, plat, notes)
        vals = check_call(reply, tool["name"], tool["params"], notes)
    except Refuse as e:
        row["refusal"] = str(e)
        return row
    row["valid"] = True
    ctx.emu.restore((ctx.run_dir / case["snapshot"]).read_bytes())
    runner = Runner(ctx.emu)
    runner.idle(30)
    before = ctx.decode(ctx.emu.frame())
    start = runner.frame()
    if is_py(case["variant"]):
        args = {p: vals[p] for p in tool["params"]}
        stop, trace = run_py(ctx, runner, tool["code"], args), None
    else:
        stop, trace = run_dsl(runner, tool, vals, names, start)
    runner.idle(30)
    after = ctx.decode(ctx.emu.frame())
    row.update(stop=stop, presses=runner.presses, before=before, after=after, outcome=outcome(before, after))
    if is_dsl(case["variant"]):
        row["trace"] = trace
    return row


# ---------------------------------------------------------------- commands


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def detect_sandbox(work):
    exe = shutil.which("sandbox-exec")
    if exe:
        probe = Path(work) / "probe.py"
        probe.write_text('print("ok")\n', encoding="utf-8")
        prefix = [exe, "-p", PROFILE]
        r = subprocess.run(prefix + [sys.executable, "-I", "-S", "-B", str(probe)],
                           capture_output=True, text=True, timeout=60, check=False)
        if r.returncode == 0 and r.stdout.strip() == "ok":
            return "sandbox-exec", prefix
    return "rlimit-only", []


def load_decoder(path):
    spec = importlib.util.spec_from_file_location("input_effects", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def summarise(rows):
    print("variant  n  valid  done  closed_loop  " + "  ".join(OUTCOMES))
    for v in sorted({str(r["variant"]) for r in rows}):
        rs = [r for r in rows if str(r["variant"]) == v]
        c = Counter(r["outcome"] for r in rs)
        print(f"{v}  {len(rs)}  {sum(r['valid'] for r in rs)}  {sum(r['stop'] == 'done' for r in rs)}  "
              f"{sum(bool(r['closed_loop']) for r in rs)}  " + "  ".join(str(c.get(o, 0)) for o in OUTCOMES))
    print("refusal reasons:")
    for reason, n in Counter(r["refusal"] for r in rows if r["refusal"]).most_common():
        print(f"  {n}  {reason}")
    print("non-done stop reasons:")
    for reason, n in Counter(r["stop"] for r in rows if r["stop"] and r["stop"] != "done").most_common():
        print(f"  {n}  {reason}")


def score(ctx, args):
    cases = {c["id"]: c for c in read_jsonl(args.cases)}
    rows = []
    for r in read_jsonl(args.replies):
        case = cases.get(r.get("id"), {"id": r.get("id")})
        rows.append(run_case(ctx, case, r.get("content"), r.get("error")))
    with open(args.out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    print(f"scored {len(rows)} replies -> {args.out}")
    summarise(rows)
    return 0


def selftest(ctx):
    checks = []

    def check(label, ok, detail=""):
        checks.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {label}" + (f"  [{detail}]" if detail else ""))

    snap = "snapshot-1794503931.state"

    def go(variant, reply):
        return run_case(ctx, {"id": "selftest", "variant": variant, "snapshot": snap, "named": {}},
                        json.dumps(reply), None)

    def dsl_reply(tool, call_args=()):
        return {"thought": "t", "names": [], "tools": [tool], "call": {"tool": tool["name"], "args": list(call_args)},
                "expect": "e"}

    def py_reply(tool, call_args=()):
        return {"thought": "t", "tools": [tool], "call": {"tool": tool["name"], "args": list(call_args)}, "expect": "e"}

    def name_of(row):
        return (row["after"] or {}).get("name")

    type_p = {"name": "type_p", "purpose": "x", "params": [], "steps": [
        {"do": "press", "buttons": ["LEFT"], "times": 2}, {"do": "press", "buttons": ["A"]}]}
    row = go("dsl", dsl_reply(type_p))
    check("1 dsl LEFT x2 then A types p", row["valid"] and row["stop"] == "done" and name_of(row) == "p"
          and row["outcome"] == "typed correct", f"stop={row['stop']} after={name_of(row)} outcome={row['outcome']}")

    type_n = {"name": "type_n", "purpose": "x", "params": ["n"], "steps": [
        {"do": "press", "buttons": ["LEFT"], "times_from": "n"}, {"do": "press", "buttons": ["A"]}]}
    row = go("dsl", dsl_reply(type_n, [{"param": "n", "value": 2}]))
    check("2 dsl times_from n=2 types p", row["valid"] and row["stop"] == "done" and name_of(row) == "p"
          and row["outcome"] == "typed correct", f"stop={row['stop']} after={name_of(row)}")

    bad_btn = {"name": "bad_btn", "purpose": "x", "params": [], "steps": [{"do": "press", "buttons": ["Z"]}]}
    row = go("dsl", dsl_reply(bad_btn))
    check("3 dsl unknown button Z refused", not row["valid"] and "Z" in (row["refusal"] or ""),
          f"refusal={row['refusal']}")

    until_same = {"name": "until_same", "purpose": "x", "params": [], "steps": [
        {"do": "until", "buttons": ["RIGHT"], "when": {"screen": "same"}, "max": 3}]}
    row = go("dsl", dsl_reply(until_same))
    check("4 dsl until screen same max 3 never holds",
          row["stop"] and row["stop"].startswith("step 0: until never held") and row["presses"] == 3,
          f"stop={row['stop']} presses={row['presses']}")

    py_type = {"name": "py_type", "purpose": "x", "params": ["n"], "code":
               'def run(game, n):\n    for _ in range(n):\n        game.press(["LEFT"])\n    game.press(["A"])'}
    row = go("py", py_reply(py_type, [{"param": "n", "value": 2}]))
    check("5 py loop then A types p", row["valid"] and row["stop"] == "done" and name_of(row) == "p"
          and row["outcome"] == "typed correct", f"stop={row['stop']} after={name_of(row)}")

    py_spin = {"name": "py_spin", "purpose": "x", "params": [], "code": "def run(game):\n    while True:\n        pass"}
    row = go("py", py_reply(py_spin))
    check("6 py infinite loop is killed", (row["stop"] or "").startswith("killed:"), f"stop={row['stop']}")

    py_import = {"name": "py_import", "purpose": "x", "params": [], "code": "def run(game):\n    import os"}
    row = go("py", py_reply(py_import))
    check("7 py import is an error", (row["stop"] or "").startswith("error:"), f"stop={row['stop']}")

    py_read = {"name": "py_read", "purpose": "x", "params": [], "code": "def run(game):\n    game.read(0x10000)"}
    row = go("py", py_reply(py_read))
    check("8 py read outside memory is an error",
          (row["stop"] or "").startswith("error:") and "readable memory" in row["stop"], f"stop={row['stop']}")

    got = outcome({"name": "qanlp♀"}, {"name": "gECG;"})
    check("10 pure outcome: wrong letters not only deletions is wrong letter", got == "wrong letter", f"got={got}")
    if ctx.sandbox != "sandbox-exec":
        print(f"SKIP 9 sandbox OS checks: sandbox is {ctx.sandbox}")
    else:
        probe_file = Path(ctx.child).parent / "denied.txt"
        net = 'import socket\nsocket.create_connection(("1.1.1.1", 443), timeout=3)\n'
        wr = f'open({str(probe_file)!r}, "w").write("x")\n'
        for label, src in [("9a sandbox blocks network", net), ("9b sandbox blocks file write", wr)]:
            r = subprocess.run(ctx.prefix + [sys.executable, "-I", "-S", "-B", "-c", src],
                               capture_output=True, text=True, timeout=60, check=False)
            ok = r.returncode != 0 and not (label.endswith("write") and probe_file.exists())
            check(label, ok, f"rc={r.returncode} stderr_tail={r.stderr[-120:]!r}")
    print(f"selftest: {sum(checks)}/{len(checks)} passed")
    return 0 if all(checks) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("selftest")
    st.add_argument("--run", required=True)
    st.add_argument("--decoder", required=True, help=DECODER_HELP)
    sc = sub.add_parser("score")
    sc.add_argument("--cases", required=True)
    sc.add_argument("--replies", required=True)
    sc.add_argument("--run", required=True)
    sc.add_argument("--out", required=True)
    sc.add_argument("--decoder", required=True, help=DECODER_HELP)
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        child = work / "tool_child.py"
        child.write_text(CHILD, encoding="utf-8")
        sandbox, prefix = detect_sandbox(work)
        decoder = load_decoder(args.decoder)
        s = load_settings()
        emu_dir = work / "emu"
        emu_dir.mkdir()
        emu = RetroEmulator(s.game, INT, s.rom_path, emu_dir)
        try:
            ctx = Ctx(emu, decoder.decode, Path(args.run), sandbox, prefix, child)
            print(f"sandbox: {sandbox}")
            if args.cmd == "selftest":
                return selftest(ctx)
            return score(ctx, args)
        finally:
            emu.close()


if __name__ == "__main__":
    sys.exit(main())
