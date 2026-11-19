"""Benchmark queue runner: runs the jobs in bench/jobs/ one at a time, each as a series of paired bot runs.

A job is one run setting (or null for an A/A comparison, defaults against defaults). Each pair starts two
short bot runs from the same saved state: the "variant" arm with the setting on, the "baseline" arm with
defaults. benchmark.judge decides when the comparison has a verdict. Results go to
<bench dir>/results/<job>/result.json; trials to results/<job>/runs/<arm>-<pair>/, each with its own data
dir inside its folder.

Files read in the repo: bench/manifest.json (models, turns, start states), bench/jobs/<id>.json (one job each,
run in file-name order), bench/adopted.json (settings the loop switched on for the live bot).

The runner never loads or unloads a model; it only checks that the models are loaded (models_ready). It pauses
the live bot only when the bot was playing, and resumes only a pause it made itself. A job that changes protected
paths (the judge, game data, model profiles, this file) is refused, unless it came in the same commit as the manifest.
"""

import ast
import fcntl
import hashlib
import http.client
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from pimlo import benchmark, lmstudio, model_profiles, runs
from pimlo.config import load_settings
from pimlo.run_settings import DEFAULTS

REPO = Path(__file__).resolve().parents[2]
TRIAL_TIMEOUT_S = 3600
KILL_GRACE_S = 12
KEEP_TRIALS_DAYS = 14
PROTECTED = ("src/pimlo/games/", "src/pimlo/model_profiles/", "tests/test_no_game_knowledge.py", "AGENTS.md",
             "src/pimlo/screens.py", "src/pimlo/progress.py", "src/pimlo/benchmark.py", "src/pimlo/bench_runner.py",
             "bench/manifest.json", "bench/adopted.json")
LIVE_ADMIN = os.environ.get("PIMLO_LIVE_ADMIN", "http://127.0.0.1:8787")
LIVE_CHECKOUT = Path(os.environ.get("PIMLO_LIVE_CHECKOUT", "~/code/pimlo")).expanduser()
LIVE_LABEL = os.environ.get("PIMLO_LIVE_LABEL", "com.bcraig.pimlo.agent")
POLL_S = 5
KILL_POLL_S = 0.5
DEPLOY_WAIT_S = 180
PAUSE_WAIT_S = 200
IDLE_S = 600
BOT_CMD: list[str] | None = None  # tests replace the bot command with a fake
_running: list[subprocess.Popen] = []  # trial processes in flight, so serve's cleanup can reach them


def bench_dir() -> Path:
    return load_settings().data_dir / "bench"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"git {args[0]} failed")
    return r.stdout


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def _out(cmd: list[str], cwd: Path | None = None) -> str | None:
    r = _run(cmd, cwd=cwd)
    return r.stdout.strip() if r.returncode == 0 else None


# 1. Jobs and results

def load_manifest(repo: Path = REPO) -> dict:
    return json.loads((repo / "bench" / "manifest.json").read_text(encoding="utf-8"))


def load_job(path: Path) -> dict:
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"id": path.stem, "setting": None, "hypothesis": None, "invalid": str(e)}
    if not isinstance(job, dict):
        return {"id": path.stem, "setting": None, "hypothesis": None, "invalid": "not a JSON object"}
    if "setting" not in job:
        return {"id": path.stem, "setting": None, "hypothesis": None,
                "invalid": "setting is required: a run setting name or null"}
    if job.get("setting") is not None and not isinstance(job["setting"], str):
        return {"id": path.stem, "setting": None, "hypothesis": None,
                "invalid": "setting must be a run setting name or null"}
    job["id"] = path.stem
    return job


def read_result(bdir: Path, job_id: str) -> dict | None:
    result = _read_json(bdir / "results" / job_id / "result.json")
    return result if isinstance(result, dict) else None


def write_result(bdir: Path, result: dict) -> None:
    _write_json(bdir / "results" / result["id"] / "result.json", result)


def pending_jobs(repo: Path = REPO, bdir: Path | None = None) -> list[dict]:
    bdir = bench_dir() if bdir is None else bdir
    jobs = []
    for path in sorted((repo / "bench" / "jobs").glob("*.json")):
        job = load_job(path)
        result = read_result(bdir, job["id"])
        if result is None or result.get("verdict") is None:
            jobs.append(job)
    return jobs


# 2. Validation

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _game(state: dict) -> runs.Game | None:
    return runs.find_game(state["game"], load_settings().rom_path.parent)


def added_in(repo: Path, relpath: str) -> str:
    """The oldest first-parent commit that added relpath. A merge counts as one commit (its diff from its first parent)."""
    commits = _git(repo, "log", "--first-parent", "--diff-filter=A", "--format=%H", "HEAD", "--", relpath).split()
    if not commits:
        raise RuntimeError(f"no commit adds {relpath}")
    return commits[-1]


def _protected_refusal(job: dict, repo: Path) -> str | None:
    try:
        commit = added_in(repo, f"bench/jobs/{job['id']}.json")
        if commit == added_in(repo, "bench/manifest.json"):
            return None  # trusted: the job came with the manifest
        out = _git(repo, "diff", "-z", "--no-renames", "--name-only", f"{commit}^1", commit)
        names = [n for n in out.split("\0") if n and n.startswith(PROTECTED)]
    except RuntimeError as e:
        return f"cannot check the commit that added {job['id']}: {e}"
    if names:
        return f"commit {commit[:10]} that added {job['id']} changes protected paths: {', '.join(names)}"
    return defaults_refusal(job, repo, commit) or screen_code_refusal(job, repo, commit)


def _defaults_of(repo: Path, rev: str) -> dict:
    """The literal DEFAULTS dict in src/pimlo/run_settings.py at rev. Raises when it cannot be read."""
    tree = ast.parse(_git(repo, "show", f"{rev}:src/pimlo/run_settings.py"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "DEFAULTS":
            value = node.value
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DEFAULTS" for t in node.targets):
            value = node.value
        else:
            continue
        if value is None:
            continue
        defaults = ast.literal_eval(value)
        if not isinstance(defaults, dict):
            raise ValueError("DEFAULTS is not a dict")
        return defaults
    raise ValueError("no DEFAULTS assignment")


def defaults_refusal(job: dict, repo: Path, commit: str) -> str | None:
    """A candidate may add only its own key to run_settings.DEFAULTS, and only with that default off."""
    setting = job["setting"]
    try:
        old = _defaults_of(repo, f"{commit}^1")
        new = _defaults_of(repo, commit)
    except (RuntimeError, SyntaxError, TypeError, ValueError) as e:
        return f"cannot read DEFAULTS in src/pimlo/run_settings.py: {e}"
    removed = [k for k in old if k not in new]
    if removed:
        return f"{job['id']} removes {', '.join(removed)} from run_settings.DEFAULTS"
    changed = [k for k in old if repr(new[k]) != repr(old[k])]
    if changed:
        return f"{job['id']} changes the default of {', '.join(changed)}"
    added = [k for k in new if k not in old]
    extra = [k for k in added if k != setting]
    if extra:
        return f"{job['id']} adds run settings besides its own: {', '.join(extra)}"
    if setting in added and new[setting] is not False:
        return f"{setting} must default to False, not {new[setting]!r}"
    return None


SCREEN_MARKERS = ("screen_new", "screens.visit", "fingerprint(", "self.screens")


def screen_code_refusal(job: dict, repo: Path, commit: str) -> str | None:
    """A candidate may not change how bot.py records screens: the score counts its screen_new flags, and
    the "screens" guard checks them against screens.json only while those calls are left alone."""
    try:
        diff = _git(repo, "diff", "-U0", "--no-renames", f"{commit}^1", commit, "--", "src/pimlo/bot.py")
    except RuntimeError as e:
        return f"cannot read the bot.py change in {commit[:10]}: {e}"
    for line in diff.splitlines():
        if not line.startswith(("+", "-")) or line.startswith(("+++", "---")):
            continue
        for marker in SCREEN_MARKERS:
            if marker in line:
                return f"commit {commit[:10]} that added {job['id']} changes how bot.py records screens ({marker})"
    return None


def _state_refusal(state: dict, bdir: Path) -> str | None:
    path = bdir / "states" / f"{state['sha256']}.state"
    if not path.is_file():
        return f"state {state['id']} is missing ({path})"
    if _sha256(path) != state["sha256"]:
        return f"state {state['id']} does not match its sha256"
    game = _game(state)
    if game is None or game.rom_path is None:
        return f"game {state['game']} for state {state['id']} is not installed with its ROM"
    return None


def refusal(job: dict, manifest: dict, bdir: Path, repo: Path = REPO) -> str | None:
    if job.get("invalid"):
        return f"job file {job['id']} is not a valid job: {job['invalid']}"
    setting = job.get("setting")
    if setting is not None and not isinstance(setting, str):
        return "setting must be a run setting name or null"
    if setting is not None:
        if setting not in DEFAULTS:
            return f"unknown run setting {setting!r}"
        if DEFAULTS[setting] is True:
            return f"{setting} is already on by default"
        if setting == "emulator_service" or setting.startswith("facts_"):
            return f"{setting} cannot be benchmarked this way"
    for model in manifest["models"].values():
        if model_profiles.is_remote(model):
            return f"remote model {model} is not allowed in a benchmark"
    for state in manifest["states"]:
        reason = _state_refusal(state, bdir)
        if reason:
            return reason
    return _protected_refusal(job, repo) if setting is not None else None


# 3. Trials

def pair_plan(manifest: dict) -> list[tuple[int, str, dict]]:
    tuning = [s for s in manifest["states"] if s["role"] == "tuning"]
    held = [s for s in manifest["states"] if s["role"] == "held_out"]
    if not tuning:
        return []
    plan = [(i, "tuning", tuning[i % len(tuning)]) for i in range(benchmark.STAGE2_PAIRS)]
    if held:
        plan += [(benchmark.STAGE2_PAIRS + i, "held_out", held[i % len(held)]) for i in range(benchmark.HELD_OUT_PAIRS)]
    return plan


def trial_dir(bdir: Path, job_id: str, arm: str, pair: int) -> Path:
    return bdir / "results" / job_id / "runs" / f"{arm}-{pair:02d}"


def start_trial(bdir: Path, job: dict, manifest: dict, arm: str, pair: int, stage: str, state: dict) -> subprocess.Popen:
    folder = trial_dir(bdir, job["id"], arm, pair)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    setting = job["setting"]
    _write_json(folder / "settings.json",
                {**DEFAULTS, **({setting: True} if arm == "variant" and setting else {})})
    shutil.copyfile(bdir / "states" / f"{state['sha256']}.state", folder / "snapshot-1.state")
    _write_json(folder / "bench.json", {"job": job["id"], "arm": arm, "pair": pair, "stage": stage,
                                        "state": state["id"], "turns": manifest["turns"]})
    game = _game(state)
    data = folder / "data"
    data.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "PIMLO_HISTORY_DIR"}
    env.update(PIMLO_DATA_DIR=str(data), PIMLO_ROM_PATH=str(game.rom_path), PIMLO_GAME=game.id,
               PIMLO_SLOW_MODEL=manifest["models"]["slow"], PIMLO_ESCALATION_MODEL=manifest["models"]["escalation"])
    cmd = (BOT_CMD or [sys.executable, "-m", "pimlo.bot"]) + [
        "--turns", str(manifest["turns"]), "--no-laya", "--run-dir", str(folder),
        "--integration-dir", str(game.integration_dir)]
    with open(folder / "bot.log", "ab") as log:
        proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (folder / "trial.pid").write_text(str(proc.pid), encoding="utf-8")
    return proc


def _signal_group(pid: int, sig: int) -> bool:
    """Signal the process group led by pid (trials start their own session). False when no such group is left."""
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def stop_proc(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            _signal_group(proc.pid, signal.SIGTERM)
            try:
                proc.wait(KILL_GRACE_S)
            except subprocess.TimeoutExpired:
                _signal_group(proc.pid, signal.SIGKILL)
                proc.wait()
    except (OSError, subprocess.SubprocessError):
        pass


def _succeeded(bdir: Path, job: dict, manifest: dict, arm: str, pair: int, proc: subprocess.Popen) -> bool:
    folder = trial_dir(bdir, job["id"], arm, pair)
    turns = manifest["turns"]
    ok = proc.returncode == 0 and benchmark.trial_score(folder, turns)["turns"] >= turns
    if ok:
        (folder / "done").touch()
    return ok


def _run_arms(bdir: Path, job: dict, manifest: dict, pair: int, stage: str, state: dict,
              arms: tuple[str, ...], deadline_s: float) -> dict[str, bool]:
    procs: dict[str, subprocess.Popen] = {}
    try:
        for arm in arms:
            procs[arm] = start_trial(bdir, job, manifest, arm, pair, stage, state)
            _running.append(procs[arm])
        deadline = time.monotonic() + deadline_s
        while any(p.poll() is None for p in procs.values()) and time.monotonic() < deadline:
            time.sleep(POLL_S)
    finally:
        for proc in procs.values():
            stop_proc(proc)
            if proc in _running:
                _running.remove(proc)
    return {arm: _succeeded(bdir, job, manifest, arm, pair, procs[arm]) for arm in arms}


def run_pair(bdir: Path, job: dict, manifest: dict, pair: int, stage: str, state: dict,
             deadline_s: float = TRIAL_TIMEOUT_S) -> list[dict]:
    arms = ("variant", "baseline")
    ok = _run_arms(bdir, job, manifest, pair, stage, state, arms, deadline_s)
    attempts = {arm: 1 for arm in arms}
    for arm in arms:
        if not ok[arm]:
            attempts[arm] = 2
            ok[arm] = _run_arms(bdir, job, manifest, pair, stage, state, (arm,), deadline_s)[arm]
    trials = []
    for arm in arms:
        folder = trial_dir(bdir, job["id"], arm, pair)
        trials.append({"arm": arm, "pair": pair, "stage": stage, "state": state["id"], "done": ok[arm],
                       "attempts": attempts[arm], **benchmark.trial_score(folder, manifest["turns"])})
    return trials


def _live_command(pid: int) -> str | None:
    """The command line of a running process that is not a zombie (ps is the only source for it here), else None."""
    r = _run(["ps", "-o", "stat=,command=", "-p", str(pid)], timeout=10)
    parts = r.stdout.strip().split(None, 1) if r.returncode == 0 else []
    if not parts or parts[0].startswith("Z"):
        return None
    return parts[1] if len(parts) > 1 else ""


def _pid_alive(pid: int | None) -> bool:
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def kill_leftovers(bdir: Path, job_id: str) -> None:
    """Stop trial processes that a crashed runner left running. Only a PID whose command line still names its trial folder."""
    for pidfile in sorted((bdir / "results" / job_id / "runs").glob("*/trial.pid")):
        pid = _read_pid(pidfile)
        if pid is None:
            continue
        command = _live_command(pid)
        if command is None or str(pidfile.parent) not in command:
            continue
        if not _signal_group(pid, signal.SIGTERM):
            continue
        deadline = time.monotonic() + KILL_GRACE_S
        while _live_command(pid) is not None and time.monotonic() < deadline:
            time.sleep(KILL_POLL_S)
        if _live_command(pid) is not None:
            _signal_group(pid, signal.SIGKILL)


# 4. Models

def models_ready(manifest: dict) -> str | None:
    cfg = load_settings()
    headers = {"Authorization": f"Bearer {cfg.bonsai_server_api_key}"} if cfg.bonsai_server_api_key else {}
    req = urllib.request.Request(cfg.planner_url.rstrip("/") + "/api/v1/models", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read())
    except (OSError, ValueError, http.client.HTTPException) as e:
        return f"model server not reachable: {type(e).__name__}"
    if not isinstance(data, dict):
        return "model server gave an unexpected reply"
    _, instances = lmstudio._parse(data)
    loaded = {i["model"] for i in instances}
    missing = sorted({m for m in manifest["models"].values() if m not in loaded})
    return f"models not loaded: {', '.join(missing)}" if missing else None


# 5. Live service

def live_status() -> dict | None:
    try:
        with urllib.request.urlopen(LIVE_ADMIN + "/status", timeout=5) as r:
            data = json.loads(r.read())
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return data if isinstance(data, dict) else None


def live_post(path: str, body: dict) -> bool:
    req = urllib.request.Request(LIVE_ADMIN + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except (OSError, http.client.HTTPException):
        return False


def pause_live(bdir: Path) -> None:
    st = live_status()
    if not (st and not st.get("paused") and not st.get("stopping")):
        return
    run = st.get("run")
    marker = bdir / "paused-live"
    # the marker goes first: a kill between the pause and the marker would leave the live bot paused with no marker
    _write_json(marker, {"run": run.get("id") if isinstance(run, dict) else None, "t": time.time()})
    if not live_post("/command", {"name": "pause"}):
        marker.unlink(missing_ok=True)
        return
    deadline = time.monotonic() + PAUSE_WAIT_S
    while time.monotonic() < deadline:
        live = live_status()
        if not isinstance(live, dict) or not live.get("turn_in_flight"):
            return
        time.sleep(POLL_S)


def resume_live(bdir: Path) -> None:
    marker = bdir / "paused-live"
    if marker.exists() and live_post("/command", {"name": "resume"}):
        marker.unlink(missing_ok=True)


def deploy_live(checkout: Path = LIVE_CHECKOUT, label: str = LIVE_LABEL) -> str:
    status = _out(["git", "status", "--porcelain"], checkout)
    if status is None:
        return "skip: git status failed"
    if status:
        return "skip: checkout has uncommitted changes"
    branch = _out(["git", "rev-parse", "--abbrev-ref", "HEAD"], checkout)
    if branch != "main":
        return f"skip: checkout is on {branch!r}, not main"
    if _run(["git", "fetch", "-q", "origin"], checkout).returncode != 0:
        return "skip: git fetch failed"
    behind = _out(["git", "rev-list", "--count", "HEAD..origin/main"], checkout)
    if behind is None:
        return "skip: git rev-list failed"
    if behind == "0":
        return "up to date"
    if _run(["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"], checkout).returncode != 0:
        return "skip: local main is not a fast-forward of origin/main"
    live = live_status()
    if not (isinstance(live, dict) and live.get("paused") and not live.get("turn_in_flight")):
        return "skip: live bot is not paused and idle"
    if _run(["git", "pull", "--ff-only", "-q"], checkout).returncode != 0:
        return "skip: git pull failed"
    if _run(["uv", "sync", "--frozen", "-q"], checkout, timeout=600).returncode != 0:
        return "skip: uv sync failed"
    sha = _out(["git", "rev-parse", "--short", "HEAD"], checkout) or "?"
    old = (live_status() or {}).get("started_t")
    if _run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"]).returncode != 0:
        return f"failed: launchctl kickstart of {label}"
    deadline = time.monotonic() + DEPLOY_WAIT_S
    while True:
        st = live_status()
        if st is not None and st.get("stopping") is False and st.get("started_t") not in (None, old):
            return f"deployed {sha}"
        if time.monotonic() >= deadline:
            return f"restarted {sha}, but the service did not answer within {DEPLOY_WAIT_S} s"
        time.sleep(POLL_S)


def apply_adopted(repo: Path = REPO) -> list[str]:
    """Switch on the adopted settings in the live bot; returns the names that are now on."""
    try:
        names = json.loads((repo / "bench" / "adopted.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(names, list):
        return []
    settings = (live_status() or {}).get("settings") or {}
    return [name for name in names
            if settings.get(name) is True or live_post("/settings", {"name": name, "value": True})]


# 6. The comparison

def pinned_commit(bdir: Path | None = None) -> str | None:
    """The commit the oldest unfinished comparison that has trials started from; bench-forever checks it out."""
    bdir = bench_dir() if bdir is None else bdir
    for path in sorted((bdir / "results").glob("*/result.json"), key=lambda p: p.parent.name):
        result = _read_json(path)
        if isinstance(result, dict) and result.get("verdict") is None and result.get("trials"):
            return result.get("commit")
    return None


def _head(repo: Path) -> str | None:
    try:
        return _git(repo, "rev-parse", "HEAD").strip()
    except RuntimeError:
        return None


def _done_arms(trials: list[dict]) -> dict[int, set[str]]:
    done: dict[int, set[str]] = {}
    for t in trials:
        if t.get("done"):
            done.setdefault(t["pair"], set()).add(t["arm"])
    return done


def _new_result(job: dict, manifest: dict, repo: Path) -> dict:
    setting = job["setting"]
    return {"version": 1, "id": job["id"], "job": f"bench/jobs/{job['id']}.json", "commit": _head(repo),
            "started": time.time(), "finished": None, "setting": setting, "hypothesis": job.get("hypothesis"),
            "variant": {setting: True} if setting else {}, "baseline": {}, "models": manifest["models"],
            "turns": manifest["turns"], "existing_aid": setting in benchmark.EXISTING_AIDS, "trials": [],
            "stages": {}, "verdict": None, "reasons": [], "note": None}


def _judge(result: dict, aa: bool) -> dict:
    j = benchmark.judge(result["trials"], aa)
    result["stages"] = j["stages"]
    result["reasons"] = j["reasons"]
    return j


def _finish(bdir: Path, result: dict, verdict: str, reasons: list[str]) -> dict:
    result.update(verdict=verdict, reasons=reasons, finished=time.time())
    write_result(bdir, result)
    return result


def run_job(bdir: Path, job: dict, manifest: dict, repo: Path = REPO) -> dict:
    result = read_result(bdir, job["id"]) or _new_result(job, manifest, repo)
    reason = refusal(job, manifest, bdir, repo)
    if reason:
        return _finish(bdir, result, "refused", [reason])
    head = _head(repo)
    old = result.get("commit")
    if result.get("trials") and old is not None and head is not None and old != head:
        return _finish(bdir, result, "incomplete", [f"code moved from {old[:10]} to {head[:10]} between attempts"])
    kill_leftovers(bdir, job["id"])
    result["trials"] = [t for t in result["trials"] if t.get("done")]
    write_result(bdir, result)
    aa = job["setting"] is None
    for pair, stage, state in pair_plan(manifest):
        if aa and stage == "held_out":
            break
        if _done_arms(result["trials"]).get(pair) == {"variant", "baseline"}:
            continue
        j = _judge(result, aa)
        if j["verdict"] is not None:
            break
        if j["next"] == "held_out" and stage == "tuning":
            continue
        note = models_ready(manifest)
        if note:
            result["note"] = note
            write_result(bdir, result)
            return result
        result["note"] = None
        trials = run_pair(bdir, job, manifest, pair, stage, state)
        result["trials"] = [t for t in result["trials"] if t["pair"] != pair] + trials
        _judge(result, aa)
        write_result(bdir, result)
        failed = [t["arm"] for t in trials if not t["done"]]
        if failed:
            return _finish(bdir, result, "incomplete", [f"pair {pair} {', '.join(failed)} failed twice"])
    j = _judge(result, aa)
    if j["verdict"] is None:
        return _finish(bdir, result, "inconclusive", j["reasons"] + ["not enough held-out pairs"])
    return _finish(bdir, result, j["verdict"], j["reasons"])


def _raise_exit(signum, frame) -> None:
    raise SystemExit(143)


def _serve_job(bdir: Path, job: dict, repo: Path) -> int:
    _write_json(bdir / "runner.json", {"pid": os.getpid(), "job": job["id"], "started": time.time()})
    try:
        manifest = load_manifest(repo)
        reason = models_ready(manifest)
        if reason:
            print(f"{job['id']}: waiting: {reason}")
            held = read_result(bdir, job["id"])
            if held is not None:
                held["note"] = reason
                write_result(bdir, held)
            return 4
        pause_live(bdir)
        result = run_job(bdir, job, manifest, repo)
        if result["verdict"] is None:
            print(f"{job['id']}: stopped unfinished: {result['note']}")
            return 4
        print(f"{job['id']}: {result['verdict']}")
        print(f"deploy: {deploy_live()}")
        print(f"adopted: {apply_adopted(repo)}")
        return 0
    finally:
        for proc in list(_running):
            stop_proc(proc)
        resume_live(bdir)
        (bdir / "runner.json").unlink(missing_ok=True)


def serve(one: bool = True, bdir: Path | None = None, repo: Path = REPO) -> int:
    bdir = bench_dir() if bdir is None else Path(bdir)
    bdir.mkdir(parents=True, exist_ok=True)
    lock = open(bdir / "runner.lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        print("bench runner already running")
        return 2
    old_handler = signal.signal(signal.SIGTERM, _raise_exit)
    try:
        while True:
            jobs = pending_jobs(repo, bdir)
            if not jobs:
                resume_live(bdir)
                prune_old(bdir)
                if one:
                    return 3
                time.sleep(IDLE_S)
                continue
            code = _serve_job(bdir, jobs[0], repo)
            if one:
                return code
            if code:
                time.sleep(IDLE_S)
    finally:
        signal.signal(signal.SIGTERM, old_handler)
        lock.close()


def prune_old(bdir: Path) -> None:
    cutoff = time.time() - KEEP_TRIALS_DAYS * 86400
    for path in (bdir / "results").glob("*/result.json"):
        result = _read_json(path)
        if not isinstance(result, dict) or not isinstance(result.get("finished"), (int, float)):
            continue
        if result["finished"] < cutoff:
            shutil.rmtree(path.parent / "runs", ignore_errors=True)


# 8. Status

def _running_status(bdir: Path) -> dict | None:
    runner = _read_json(bdir / "runner.json")
    if not isinstance(runner, dict):
        return None
    job_id = str(runner.get("job", ""))
    result = read_result(bdir, job_id) or {}
    trials = []
    for folder in sorted((bdir / "results" / job_id / "runs").glob("*")):
        events = folder / "events.jsonl"
        pid = _read_pid(folder / "trial.pid")
        trials.append({"dir": str(folder), "pid": pid, "alive": _pid_alive(pid),
                       "newest_event_age_s": round(time.time() - events.stat().st_mtime, 1) if events.exists() else None})
    pairs_done = sum(1 for arms in _done_arms(result.get("trials", [])).values() if arms == {"variant", "baseline"})
    pid = runner.get("pid")
    return {"job": job_id, "pid": pid, "alive": _pid_alive(pid), "started": runner.get("started"),
            "pairs_done": pairs_done, "trials": trials}


def _finished(bdir: Path) -> list[dict]:
    rows = []
    for path in (bdir / "results").glob("*/result.json"):
        result = _read_json(path)
        if isinstance(result, dict) and result.get("verdict") is not None:
            rows.append({"id": result.get("id"), "verdict": result["verdict"], "finished": result.get("finished"),
                         "result": str(path)})
    return sorted(rows, key=lambda row: row["finished"] or 0, reverse=True)


def status(as_json: bool = False, bdir: Path | None = None, repo: Path = REPO) -> None:
    bdir = bench_dir() if bdir is None else Path(bdir)
    out = {"bench_dir": str(bdir), "running": _running_status(bdir),
           "pending": [job["id"] for job in pending_jobs(repo, bdir)], "finished": _finished(bdir),
           "live_paused_by_bench": (bdir / "paused-live").exists(), "pin": pinned_commit(bdir)}
    if as_json:
        print(json.dumps(out, indent=2))
        return
    running = out["running"]
    if running:
        print(f"running: {running['job']} (pid {running['pid']}, alive {running['alive']}), "
              f"{running['pairs_done']} pairs done")
    else:
        print("running: nothing")
    print("pending: " + (", ".join(out["pending"]) or "none"))
    for row in out["finished"][:10]:
        print(f"finished: {row['id']} {row['verdict']} {row['result']}")
    if out["live_paused_by_bench"]:
        print("live bot: paused by the bench runner")
