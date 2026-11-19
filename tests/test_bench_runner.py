"""bench_runner: job selection, refusals, trial launching, the comparison loop, live-service handling and status.

No real bot, server or machine: the bot is a fake script, the live admin and model server are monkeypatched,
and every path lives under tmp_path.
"""

import fcntl
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pimlo import bench_runner as br
from pimlo import benchmark, model_profiles, runs
from pimlo.config import Settings
from pimlo.run_settings import DEFAULTS

RUN_SETTINGS_BASE = 'DEFAULTS: dict[str, bool] = {"memory_diffs": True, "movement_summary": False}\n'
STATE_TEXT = b"STATE-A"
STATE_SHA = hashlib.sha256(STATE_TEXT).hexdigest()
HELD_TEXT = b"STATE-B"
HELD_SHA = hashlib.sha256(HELD_TEXT).hexdigest()

FAKE_BOT = '''
import json, os, sys, time
from pathlib import Path
argv = sys.argv[1:]
run = Path(argv[argv.index("--run-dir") + 1])
turns = int(argv[argv.index("--turns") + 1])
mode = os.environ.get("FAKE_MODE", "ok")
arm = json.loads((run / "bench.json").read_text())["arm"]
(run / "data_dir.txt").write_text(os.environ["PIMLO_DATA_DIR"])
# outside the trial folder: start_trial wipes the folder (and its data dir) before each retry
marker = Path(os.environ["FAKE_MARKER"])
if mode == "sleep":
    time.sleep(60)
if mode == "spawn":
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    (run / "child.pid").write_text(str(child.pid))
    time.sleep(60)
if mode == "flaky" and arm == "variant" and not marker.exists():
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("x")
    sys.exit(1)
with open(run / "events.jsonl", "a") as f:
    for i in range(turns):
        f.write(json.dumps({"t": i, "kind": "turn"}) + "\\n")
sys.exit(0)
'''


def manifest_for(states=None):
    states = states if states is not None else [
        {"id": "t1", "role": "tuning", "game": "G-Genesis", "sha256": STATE_SHA, "source": "x"},
        {"id": "h1", "role": "held_out", "game": "G-Genesis", "sha256": HELD_SHA, "source": "x"},
    ]
    return {"version": 1, "turns": 3, "models": {"slow": "slow-m", "escalation": "esc-m"}, "states": states}


@pytest.fixture(autouse=True)
def fast_polling(monkeypatch):
    monkeypatch.setattr(br, "POLL_S", 0.02)
    monkeypatch.setattr(br, "KILL_POLL_S", 0.02)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A repo dir with a manifest, a bench dir with both states, and settings, game and model stubs."""
    repo = tmp_path / "repo"
    (repo / "bench" / "jobs").mkdir(parents=True)
    (repo / "bench" / "manifest.json").write_text(json.dumps(manifest_for()))
    bdir = tmp_path / "bench"
    (bdir / "states").mkdir(parents=True)
    (bdir / "states" / f"{STATE_SHA}.state").write_bytes(STATE_TEXT)
    (bdir / "states" / f"{HELD_SHA}.state").write_bytes(HELD_TEXT)
    roms = tmp_path / "roms"
    monkeypatch.setattr(br, "load_settings", lambda: Settings(
        data_dir=tmp_path / "data", rom_path=roms / "g.gb", planner_url="http://planner.invalid",
        slow_model="slow-m", escalation_model="esc-m", bonsai_server_api_key="secret-key"))
    monkeypatch.setattr(runs, "find_game", lambda gid, roms_dir: runs.Game(
        id=gid, integration_dir=tmp_path / "integ", rom_path=roms / "g.gb", supported=True) if gid == "G-Genesis" else None)
    monkeypatch.setattr(model_profiles, "is_remote", lambda model, directory=None: False)
    return {"repo": repo, "bdir": bdir, "tmp": tmp_path}


def write_job(repo, job_id, setting, hypothesis="h"):
    (repo / "bench" / "jobs" / f"{job_id}.json").write_text(json.dumps({"setting": setting, "hypothesis": hypothesis}))


def load(repo, job_id):
    return br.load_job(repo / "bench" / "jobs" / f"{job_id}.json")


def fake_scores(monkeypatch, judge=None):
    """trial_score counts the "turn" lines the fake bot writes; judge is replaced by the caller."""
    def score(run_dir, turns):
        lines = (Path(run_dir) / "events.jsonl").read_text().splitlines() if (Path(run_dir) / "events.jsonl").exists() else []
        return {"turns": sum(1 for line in lines if json.loads(line)["kind"] == "turn"), "new_screens": 0, "stuck": 0,
                "turn_failures": 0, "latency_median_s": None, "areas": 0, "milestones": 0}
    monkeypatch.setattr(benchmark, "trial_score", score, raising=False)
    monkeypatch.setattr(benchmark, "EXISTING_AIDS", frozenset(), raising=False)
    if judge is not None:
        monkeypatch.setattr(benchmark, "judge", judge, raising=False)


def use_fake_bot(tmp_path, monkeypatch, mode):
    script = tmp_path / "fake_bot.py"
    script.write_text(FAKE_BOT)
    monkeypatch.setattr(br, "BOT_CMD", [sys.executable, str(script)])
    monkeypatch.setenv("FAKE_MODE", mode)
    monkeypatch.setenv("FAKE_MARKER", str(tmp_path / "failed-once"))


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout


def commit(repo, message, files):
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


# 1. jobs and results

def test_pending_jobs_order_and_verdict_rule(world):
    repo, bdir = world["repo"], world["bdir"]
    for name in ("b", "a", "c"):
        write_job(repo, name, "movement_summary")
    br.write_result(bdir, {"id": "a", "verdict": "win"})
    br.write_result(bdir, {"id": "b", "verdict": None})
    assert [j["id"] for j in br.pending_jobs(repo, bdir)] == ["b", "c"]


def test_read_result_missing_is_none(world):
    assert br.read_result(world["bdir"], "nope") is None


def test_malformed_job_file_is_pending_and_refused(world):
    repo, bdir = world["repo"], world["bdir"]
    (repo / "bench" / "jobs" / "bad.json").write_text("{not json")
    (repo / "bench" / "jobs" / "list.json").write_text("[1, 2]")
    assert [j["id"] for j in br.pending_jobs(repo, bdir)] == ["bad", "list"]
    result = br.run_job(bdir, load(repo, "bad"), manifest_for(), repo)
    assert result["verdict"] == "refused"
    assert result["reasons"][0].startswith("job file bad is not a valid job: ")
    result = br.run_job(bdir, load(repo, "list"), manifest_for(), repo)
    assert result["reasons"] == ["job file list is not a valid job: not a JSON object"]
    (repo / "bench" / "jobs" / "listset.json").write_text('{"setting": [1]}')
    result = br.run_job(bdir, load(repo, "listset"), manifest_for(), repo)
    assert result["verdict"] == "refused"
    assert result["reasons"] == ["job file listset is not a valid job: setting must be a run setting name or null"]


def test_job_without_setting_key_is_refused(world):
    repo, bdir = world["repo"], world["bdir"]
    (repo / "bench" / "jobs" / "nokey.json").write_text(json.dumps({"hypothesis": "x"}))
    job = load(repo, "nokey")
    assert job == {"id": "nokey", "setting": None, "hypothesis": None,
                   "invalid": "setting is required: a run setting name or null"}
    result = br.run_job(bdir, job, manifest_for(), repo)
    assert result["verdict"] == "refused"
    assert result["reasons"] == ["job file nokey is not a valid job: setting is required: a run setting name or null"]


# 2. refusals

def test_valid_aa_job_is_not_refused(world):
    write_job(world["repo"], "aa", None)
    assert br.refusal(load(world["repo"], "aa"), manifest_for(), world["bdir"], world["repo"]) is None


@pytest.mark.parametrize("setting, text", [
    ("no_such_setting", "unknown run setting"),
    ("memory_diffs", "already on by default"),
    ("facts_names", "cannot be benchmarked"),
    ("emulator_service", "cannot be benchmarked"),
    (5, "must be a run setting name or null"),
    (["memory_diffs"], "must be a run setting name or null"),
])
def test_refuses_bad_settings(world, setting, text):
    write_job(world["repo"], "j", setting)
    reason = br.refusal(load(world["repo"], "j"), manifest_for(), world["bdir"], world["repo"])
    assert reason and text in reason


def test_refuses_remote_model(world, monkeypatch):
    monkeypatch.setattr(model_profiles, "is_remote", lambda model, directory=None: model == "esc-m")
    write_job(world["repo"], "aa", None)
    reason = br.refusal(load(world["repo"], "aa"), manifest_for(), world["bdir"], world["repo"])
    assert reason and "remote model esc-m" in reason


def test_refuses_bad_sha(world):
    (world["bdir"] / "states" / f"{STATE_SHA}.state").write_bytes(b"tampered")
    write_job(world["repo"], "aa", None)
    reason = br.refusal(load(world["repo"], "aa"), manifest_for(), world["bdir"], world["repo"])
    assert reason and "does not match its sha256" in reason


def test_refuses_missing_state(world):
    (world["bdir"] / "states" / f"{HELD_SHA}.state").unlink()
    write_job(world["repo"], "aa", None)
    reason = br.refusal(load(world["repo"], "aa"), manifest_for(), world["bdir"], world["repo"])
    assert reason and "is missing" in reason


def test_refuses_missing_game(world, monkeypatch):
    monkeypatch.setattr(runs, "find_game", lambda gid, roms_dir: None)
    write_job(world["repo"], "aa", None)
    reason = br.refusal(load(world["repo"], "aa"), manifest_for(), world["bdir"], world["repo"])
    assert reason and "not installed" in reason


def test_protected_paths_in_git_history(world):
    repo, bdir = world["repo"], world["bdir"]
    git(repo, "init", "-q", "-b", "main")
    manifest_text = (repo / "bench" / "manifest.json").read_text()
    # commit 1: manifest, job a and progress.py: trusted because the job came with the manifest
    commit(repo, "1", {"bench/manifest.json": manifest_text,
                       "bench/jobs/a.json": json.dumps({"setting": "movement_summary", "hypothesis": "h"}),
                       "src/pimlo/progress.py": "a", "src/pimlo/run_settings.py": RUN_SETTINGS_BASE})
    # commit 2: job b plus an edit to a protected file: refused
    commit(repo, "2", {"bench/jobs/b.json": json.dumps({"setting": "movement_summary", "hypothesis": "h"}),
                       "src/pimlo/progress.py": "b"})
    # commit 3: job c plus a new, unprotected file: allowed
    commit(repo, "3", {"bench/jobs/c.json": json.dumps({"setting": "movement_summary", "hypothesis": "h"}),
                       "src/pimlo/new_aid.py": "x"})
    # a merge: job d and a protected edit on a side branch, merged with --no-ff
    git(repo, "checkout", "-q", "-b", "side")
    commit(repo, "side", {"bench/jobs/d.json": json.dumps({"setting": "movement_summary", "hypothesis": "h"}),
                          "src/pimlo/progress.py": "d"})
    git(repo, "checkout", "-q", "main")
    commit(repo, "4", {"other.txt": "x"})
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")

    manifest = manifest_for()
    ref = lambda job_id: br.refusal(load(repo, job_id), manifest, bdir, repo)  # noqa: E731
    assert ref("a") is None
    assert ref("c") is None
    assert "src/pimlo/progress.py" in ref("b")
    assert "src/pimlo/progress.py" in ref("d")
    write_job(repo, "zz", "movement_summary")  # never committed: git cannot say who added it
    assert "cannot check" in br.refusal(load(repo, "zz"), manifest, bdir, repo)


def test_protected_file_moved_is_refused_by_its_old_path(world):
    repo, bdir = world["repo"], world["bdir"]
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "1", {"bench/manifest.json": (repo / "bench" / "manifest.json").read_text(),
                       "src/pimlo/progress.py": "a"})
    git(repo, "mv", "src/pimlo/progress.py", "src/pimlo/other.py")
    commit(repo, "2", {"bench/jobs/b.json": json.dumps({"setting": "movement_summary", "hypothesis": "h"})})
    reason = br.refusal(load(repo, "b"), manifest_for(), bdir, repo)
    assert reason and "src/pimlo/progress.py" in reason


# 3. trials

def test_pair_plan_rotation_and_held_out(world):
    manifest = manifest_for([
        {"id": "t1", "role": "tuning", "game": "g", "sha256": "x", "source": ""},
        {"id": "t2", "role": "tuning", "game": "g", "sha256": "x", "source": ""},
        {"id": "h1", "role": "held_out", "game": "g", "sha256": "x", "source": ""},
        {"id": "h2", "role": "held_out", "game": "g", "sha256": "x", "source": ""},
    ])
    plan = br.pair_plan(manifest)
    assert len(plan) == benchmark.STAGE2_PAIRS + 6
    assert [s["id"] for p, stage, s in plan if stage == "tuning"] == ["t1", "t2"] * (benchmark.STAGE2_PAIRS // 2)
    assert [p for p, stage, _ in plan if stage == "held_out"] == list(range(benchmark.STAGE2_PAIRS, benchmark.STAGE2_PAIRS + 6))
    assert [s["id"] for p, stage, s in plan if stage == "held_out"] == ["h1", "h2"] * 3


def test_pair_plan_without_held_out_stops_after_tuning(world):
    plan = br.pair_plan(manifest_for([{"id": "t1", "role": "tuning", "game": "g", "sha256": "x", "source": ""}]))
    assert len(plan) == benchmark.STAGE2_PAIRS and all(stage == "tuning" for _, stage, _ in plan)


def test_run_pair_success_and_done_file(world, monkeypatch):
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "ok")
    write_job(world["repo"], "j", "movement_summary")
    job = load(world["repo"], "j")
    trials = br.run_pair(world["bdir"], job, manifest_for(), 0, "tuning", manifest_for()["states"][0],
                         deadline_s=60)
    assert [(t["arm"], t["done"], t["attempts"], t["turns"]) for t in trials] == [
        ("variant", True, 1, 3), ("baseline", True, 1, 3)]
    for arm in ("variant", "baseline"):
        assert (br.trial_dir(world["bdir"], "j", arm, 0) / "done").exists()
    variant_settings = json.loads((br.trial_dir(world["bdir"], "j", "variant", 0) / "settings.json").read_text())
    baseline_settings = json.loads((br.trial_dir(world["bdir"], "j", "baseline", 0) / "settings.json").read_text())
    assert variant_settings["movement_summary"] is True and baseline_settings["movement_summary"] is False


def test_run_pair_retries_failed_arm_once(world, monkeypatch):
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "flaky")
    write_job(world["repo"], "j", "movement_summary")
    trials = br.run_pair(world["bdir"], load(world["repo"], "j"), manifest_for(), 0, "tuning",
                         manifest_for()["states"][0], deadline_s=60)
    by_arm = {t["arm"]: t for t in trials}
    assert by_arm["variant"]["done"] and by_arm["variant"]["attempts"] == 2
    assert by_arm["baseline"]["done"] and by_arm["baseline"]["attempts"] == 1


def test_pair_trials_get_separate_data_dirs(world, monkeypatch):
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "ok")
    write_job(world["repo"], "j", "movement_summary")
    br.run_pair(world["bdir"], load(world["repo"], "j"), manifest_for(), 0, "tuning",
                manifest_for()["states"][0], deadline_s=60)
    for arm in ("variant", "baseline"):
        folder = br.trial_dir(world["bdir"], "j", arm, 0)
        data_dir = Path((folder / "data_dir.txt").read_text())
        assert data_dir == folder / "data" and data_dir.is_dir()
    assert (br.trial_dir(world["bdir"], "j", "variant", 0) / "data_dir.txt").read_text() != \
        (br.trial_dir(world["bdir"], "j", "baseline", 0) / "data_dir.txt").read_text()


def test_run_pair_deadline_stops_trials(world, monkeypatch):
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "sleep")
    monkeypatch.setattr(br, "POLL_S", 0.05)
    write_job(world["repo"], "j", "movement_summary")
    started = time.monotonic()
    trials = br.run_pair(world["bdir"], load(world["repo"], "j"), manifest_for(), 0, "tuning",
                         manifest_for()["states"][0], deadline_s=1)
    assert time.monotonic() - started < 30
    assert [t["done"] for t in trials] == [False, False]
    assert all(t["attempts"] == 2 for t in trials)
    assert br._running == []


def test_kill_leftovers_stops_only_verified_pid(world):
    folder = br.trial_dir(world["bdir"], "j", "variant", 0)
    folder.mkdir(parents=True)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(folder)],
                            start_new_session=True)
    (folder / "trial.pid").write_text(str(proc.pid))
    try:
        br.kill_leftovers(world["bdir"], "j")
        assert proc.wait(timeout=20) != 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# 4. models

def test_models_ready_checks_loaded_instances(world, monkeypatch):
    seen = {}

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=None):
        seen["auth"] = req.get_header("Authorization")
        reply = {"models": [{"key": "slow-m", "loaded_instances": [{"id": "slow-m", "config": {}}]},
                            {"key": "esc-m", "loaded_instances": []}]}
        return Reply(json.dumps(reply).encode())

    monkeypatch.setattr(br.urllib.request, "urlopen", fake_urlopen)
    reason = br.models_ready(manifest_for())
    assert reason == "models not loaded: esc-m"
    assert "secret-key" not in reason and seen["auth"] == "Bearer secret-key"


# 5. live service

def test_pause_and_resume_live(world, monkeypatch):
    bdir = world["bdir"]
    posts = []
    monkeypatch.setattr(br, "live_post", lambda path, body: posts.append((path, body)) or True)

    monkeypatch.setattr(br, "live_status", lambda: {"paused": True, "run": {"id": "r0"}})
    br.pause_live(bdir)
    assert posts == [] and not (bdir / "paused-live").exists()

    monkeypatch.setattr(br, "live_status", lambda: {"paused": False, "run": {"id": "r1"}})
    br.pause_live(bdir)
    assert json.loads((bdir / "paused-live").read_text())["run"] == "r1"
    br.resume_live(bdir)
    assert posts[-1] == ("/command", {"name": "resume"}) and not (bdir / "paused-live").exists()

    br.pause_live(bdir)
    monkeypatch.setattr(br, "live_post", lambda path, body: False)
    br.resume_live(bdir)
    assert (bdir / "paused-live").exists()


def test_pause_waits_for_turn_in_flight(world, monkeypatch):
    bdir = world["bdir"]
    statuses = [
        {"paused": False, "stopping": False, "run": {"id": "r1"}, "turn_in_flight": True},
        {"paused": False, "stopping": False, "run": {"id": "r1"}, "turn_in_flight": True},
        {"paused": False, "stopping": False, "run": {"id": "r1"}, "turn_in_flight": False},
    ]
    calls = []

    def fake_status():
        calls.append(1)
        return statuses[len(calls) - 1]

    monkeypatch.setattr(br, "live_status", fake_status)
    monkeypatch.setattr(br, "live_post", lambda path, body: True)
    br.pause_live(bdir)
    assert len(calls) == 3
    assert (bdir / "paused-live").exists()


def fake_git(answers):
    """A stand-in for br._run: the first answer whose key the joined command starts with."""
    calls = []

    def run(cmd, cwd=None, timeout=120):
        calls.append(cmd)
        joined = " ".join(cmd)
        for key, (rc, out) in answers.items():
            if joined.startswith(key):
                return subprocess.CompletedProcess(cmd, rc, out, "")
        return subprocess.CompletedProcess(cmd, 1, "", "unexpected")
    return run, calls


BASE_ANSWERS = {
    "git status --porcelain": (0, ""), "git rev-parse --abbrev-ref HEAD": (0, "main"),
    "git fetch -q origin": (0, ""), "git rev-list --count HEAD..origin/main": (0, "2"),
    "git merge-base --is-ancestor": (0, ""), "git pull --ff-only -q": (0, ""),
    "git rev-parse --short HEAD": (0, "abc1234"), "uv sync --frozen -q": (0, ""),
    "launchctl kickstart": (0, ""),
}


def test_deploy_live_skips_dirty_checkout(monkeypatch, tmp_path):
    run, calls = fake_git({**BASE_ANSWERS, "git status --porcelain": (0, " M x.py")})
    monkeypatch.setattr(br, "_run", run)
    assert br.deploy_live(tmp_path, "lbl").startswith("skip: checkout has uncommitted")
    assert not any(c[0] == "launchctl" for c in calls)


def test_deploy_live_up_to_date(monkeypatch, tmp_path):
    run, calls = fake_git({**BASE_ANSWERS, "git rev-list --count HEAD..origin/main": (0, "0")})
    monkeypatch.setattr(br, "_run", run)
    monkeypatch.setattr(br, "live_status", lambda: pytest.fail("no deploy expected"))
    assert br.deploy_live(tmp_path, "lbl") == "up to date"
    assert not any(c[0] == "launchctl" for c in calls)


def test_deploy_live_deploys_and_kickstarts(monkeypatch, tmp_path):
    run, calls = fake_git(BASE_ANSWERS)
    monkeypatch.setattr(br, "_run", run)
    monkeypatch.setattr(br, "live_status", lambda: {
        "paused": True, "turn_in_flight": False, "stopping": False,
        "started_t": 2.0 if any(c[0] == "launchctl" for c in calls) else 1.0})
    monkeypatch.setattr(br, "DEPLOY_WAIT_S", 1)
    assert br.deploy_live(tmp_path, "com.test.label") == "deployed abc1234"
    assert ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.test.label"] in calls


def test_deploy_live_times_out_when_started_t_never_changes(monkeypatch, tmp_path):
    run, calls = fake_git(BASE_ANSWERS)
    monkeypatch.setattr(br, "_run", run)
    monkeypatch.setattr(br, "live_status", lambda: {"paused": True, "turn_in_flight": False,
                                                    "stopping": False, "started_t": 1.0})
    monkeypatch.setattr(br, "DEPLOY_WAIT_S", 0.1)
    monkeypatch.setattr(br, "POLL_S", 0.01)
    assert br.deploy_live(tmp_path, "lbl") == \
        f"restarted abc1234, but the service did not answer within {br.DEPLOY_WAIT_S} s"
    assert any(c[0] == "launchctl" for c in calls)


# 6. run_job

def run_job_setup(world, monkeypatch, judge):
    fake_scores(monkeypatch, judge)
    use_fake_bot(world["tmp"], monkeypatch, "ok")
    write_job(world["repo"], "aa", None)
    return load(world["repo"], "aa")


def test_run_job_aa_runs_every_tuning_pair_and_gets_a_verdict(world, monkeypatch):
    def judge(trials, aa=False):
        verdict = "inconclusive" if len(trials) >= 2 * benchmark.STAGE2_PAIRS else None
        return {"stages": {}, "verdict": verdict, "reasons": ["r"], "next": None}
    job = run_job_setup(world, monkeypatch, judge)
    monkeypatch.setattr(br, "models_ready", lambda manifest: None)
    pairs = []
    real = br.run_pair

    def spy(*args, **kwargs):
        pairs.append(args[3])
        return real(*args, **kwargs)
    monkeypatch.setattr(br, "run_pair", spy)

    result = br.run_job(world["bdir"], job, manifest_for(), world["repo"])
    assert pairs == list(range(benchmark.STAGE2_PAIRS))
    assert len(result["trials"]) == 2 * benchmark.STAGE2_PAIRS
    assert result["verdict"] == "inconclusive" and result["finished"] is not None
    assert br.read_result(world["bdir"], "aa")["verdict"] == "inconclusive"


def test_run_job_models_not_ready_then_resumes(world, monkeypatch):
    def judge(trials, aa=False):
        return {"stages": {}, "verdict": "inconclusive" if len(trials) >= 2 * benchmark.STAGE2_PAIRS else None, "reasons": [], "next": None}
    job = run_job_setup(world, monkeypatch, judge)
    answers = [None, "models not loaded: esc-m"]
    monkeypatch.setattr(br, "models_ready", lambda manifest: answers.pop(0) if answers else None)
    pairs = []
    real = br.run_pair

    def spy(*args, **kwargs):
        pairs.append(args[3])
        return real(*args, **kwargs)
    monkeypatch.setattr(br, "run_pair", spy)

    first = br.run_job(world["bdir"], job, manifest_for(), world["repo"])
    assert first["verdict"] is None and first["note"] == "models not loaded: esc-m"
    assert pairs == [0] and len(first["trials"]) == 2

    second = br.run_job(world["bdir"], job, manifest_for(), world["repo"])
    assert pairs == [0] + list(range(1, benchmark.STAGE2_PAIRS))  # pair 0 was done and is not rerun
    assert second["verdict"] == "inconclusive" and second["note"] is None


def test_run_job_result_json_reflects_completed_pair(world, monkeypatch):
    # the real judge: one complete tuning pair is "1 of 6 tuning pairs"
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "ok")
    write_job(world["repo"], "aa", None)
    job = load(world["repo"], "aa")
    seen_on_disk = []
    answers = [None]

    def models_ready(manifest):
        # the second call happens right after pair 0 was written: result.json must already be current
        if answers:
            return answers.pop(0)
        seen_on_disk.append(br.read_result(world["bdir"], "aa")["reasons"])
        return "models not loaded: esc-m"
    monkeypatch.setattr(br, "models_ready", models_ready)

    result = br.run_job(world["bdir"], job, manifest_for(), world["repo"])
    assert seen_on_disk == [["1 of 6 tuning pairs"]]
    assert br.read_result(world["bdir"], "aa")["reasons"] == ["1 of 6 tuning pairs"]
    assert result["verdict"] is None and result["note"] == "models not loaded: esc-m"


# 7. serve and status

def test_serve_returns_3_without_jobs(world, monkeypatch):
    monkeypatch.setattr(br, "live_status", lambda: None)
    monkeypatch.setattr(br, "live_post", lambda path, body: False)
    assert br.serve(one=True, bdir=world["bdir"], repo=world["repo"]) == 3


def test_serve_returns_2_when_lock_held(world):
    world["bdir"].mkdir(parents=True, exist_ok=True)
    with open(world["bdir"] / "runner.lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert br.serve(one=True, bdir=world["bdir"], repo=world["repo"]) == 2


def test_serve_sleeps_after_a_failed_job(world, monkeypatch):
    class Stop(Exception):
        pass

    write_job(world["repo"], "a", "movement_summary")
    codes = [4]

    def fake_serve_job(bdir, job, repo):
        if not codes:
            raise Stop()
        return codes.pop(0)

    sleeps = []
    monkeypatch.setattr(br, "IDLE_S", 7)
    monkeypatch.setattr(br, "_serve_job", fake_serve_job)
    monkeypatch.setattr(br.time, "sleep", sleeps.append)
    with pytest.raises(Stop):
        br.serve(one=False, bdir=world["bdir"], repo=world["repo"])
    assert sleeps == [7]


def test_status_json_lists_pending_and_finished(world, capsys):
    repo, bdir = world["repo"], world["bdir"]
    write_job(repo, "a", "movement_summary")
    write_job(repo, "b", "fixed_region")
    br.write_result(bdir, {"id": "a", "verdict": "win", "finished": 5.0})
    br.status(as_json=True, bdir=bdir, repo=repo)
    out = json.loads(capsys.readouterr().out)
    assert out["running"] is None
    assert out["pending"] == ["b"]
    assert [(row["id"], row["verdict"]) for row in out["finished"]] == [("a", "win")]
    assert out["live_paused_by_bench"] is False


def test_prune_old_keeps_result_drops_trials(world):
    bdir = world["bdir"]
    br.write_result(bdir, {"id": "old", "verdict": "win", "finished": time.time() - 30 * 86400})
    (bdir / "results" / "old" / "runs" / "variant-00").mkdir(parents=True)
    br.prune_old(bdir)
    assert (bdir / "results" / "old" / "result.json").exists()
    assert not (bdir / "results" / "old" / "runs").exists()


# 9. Review fixes

def job_text(setting):
    return json.dumps({"setting": setting, "hypothesis": "h"})


def test_protected_names_with_unusual_characters_are_refused(world):
    repo, bdir = world["repo"], world["bdir"]
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "1", {"bench/manifest.json": (repo / "bench" / "manifest.json").read_text(),
                       "src/pimlo/run_settings.py": RUN_SETTINGS_BASE})
    commit(repo, "2", {"bench/jobs/b.json": job_text("movement_summary"), "src/pimlo/games/é.py": "x"})
    commit(repo, "3", {"bench/jobs/c.json": job_text("movement_summary"), "src/pimlo/games/a b.py": "x"})
    reason = br.refusal(load(repo, "b"), manifest_for(), bdir, repo)
    assert reason and "src/pimlo/games/é.py" in reason
    reason = br.refusal(load(repo, "c"), manifest_for(), bdir, repo)
    assert reason and "src/pimlo/games/a b.py" in reason


BASE_PLUS_NEW = RUN_SETTINGS_BASE.replace("}", ', "new_aid": False}')


def defaults_repo(world, base, new):
    """Commit 1 holds the manifest and base run_settings (None: no file); commit 2 holds new. Returns commit 2."""
    repo = world["repo"]
    git(repo, "init", "-q", "-b", "main")
    files = {"bench/manifest.json": (repo / "bench" / "manifest.json").read_text()}
    if base is not None:
        files["src/pimlo/run_settings.py"] = base
    commit(repo, "1", files)
    commit(repo, "2", {"src/pimlo/run_settings.py": new})
    return git(repo, "rev-parse", "HEAD").strip()


def test_defaults_refusal_allows_only_its_own_default_off_key(world):
    head = defaults_repo(world, RUN_SETTINGS_BASE, BASE_PLUS_NEW)
    assert br.defaults_refusal({"id": "j", "setting": "new_aid"}, world["repo"], head) is None


@pytest.mark.parametrize("new, text", [
    (BASE_PLUS_NEW.replace('"new_aid": False', '"new_aid": True'), "new_aid must default to False"),
    (BASE_PLUS_NEW.replace('"movement_summary": False', '"movement_summary": True'),
     "changes the default of movement_summary"),
    (BASE_PLUS_NEW.replace('"movement_summary": False, ', ''), "removes movement_summary"),
    (BASE_PLUS_NEW.replace('"new_aid": False', '"new_aid": False, "other": False'), "other"),
    ("X = 1\n", "cannot read DEFAULTS"),
])
def test_defaults_refusal_refuses_other_changes(world, new, text):
    head = defaults_repo(world, RUN_SETTINGS_BASE, new)
    reason = br.defaults_refusal({"id": "j", "setting": "new_aid"}, world["repo"], head)
    assert reason and text in reason


def test_defaults_refusal_missing_file_is_refused(world):
    head = defaults_repo(world, None, BASE_PLUS_NEW)
    reason = br.defaults_refusal({"id": "j", "setting": "new_aid"}, world["repo"], head)
    assert reason and "cannot read DEFAULTS" in reason


def test_refusal_applies_defaults_check_to_a_job_commit(world):
    repo = world["repo"]
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "1", {"bench/manifest.json": (repo / "bench" / "manifest.json").read_text(),
                       "src/pimlo/run_settings.py": RUN_SETTINGS_BASE})
    commit(repo, "2", {"bench/jobs/j.json": job_text("movement_summary"),
                       "src/pimlo/run_settings.py": RUN_SETTINGS_BASE.replace("True", "False")})
    reason = br.refusal(load(repo, "j"), manifest_for(), world["bdir"], repo)
    assert reason and "changes the default of memory_diffs" in reason


def test_pinned_commit_picks_oldest_unfinished_result_with_trials(world, capsys):
    bdir, repo = world["bdir"], world["repo"]
    assert br.pinned_commit(bdir) is None
    br.write_result(bdir, {"id": "b", "verdict": None, "commit": "bbb", "trials": [{"done": True}]})
    br.write_result(bdir, {"id": "a", "verdict": None, "commit": "aaa", "trials": [{"done": True}]})
    br.write_result(bdir, {"id": "0", "verdict": None, "commit": "zero", "trials": []})
    br.write_result(bdir, {"id": "c", "verdict": "win", "commit": "ccc", "trials": [{"done": True}]})
    assert br.pinned_commit(bdir) == "aaa"
    br.status(as_json=True, bdir=bdir, repo=repo)
    assert json.loads(capsys.readouterr().out)["pin"] == "aaa"


def test_run_job_resumed_from_moved_commit_is_incomplete(world, monkeypatch):
    repo, bdir = world["repo"], world["bdir"]
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "1", {"README.md": "x"})
    head = git(repo, "rev-parse", "HEAD").strip()
    write_job(repo, "aa", None)
    br.write_result(bdir, {"id": "aa", "verdict": None, "commit": "1234567890" + "a" * 30,
                           "trials": [{"arm": "variant", "pair": 0, "done": True}]})
    monkeypatch.setattr(br, "run_pair", lambda *a, **k: pytest.fail("no trials expected"))
    result = br.run_job(bdir, load(repo, "aa"), manifest_for(), repo)
    assert result["verdict"] == "incomplete"
    assert result["reasons"] == [f"code moved from 1234567890 to {head[:10]} between attempts"]


def test_pause_writes_marker_before_pause_post(world, monkeypatch):
    bdir = world["bdir"]
    marker = bdir / "paused-live"
    seen = []
    monkeypatch.setattr(br, "live_status", lambda: {"paused": False, "stopping": False, "run": {"id": "r1"},
                                                    "turn_in_flight": False})

    def post(path, body):
        if body == {"name": "pause"}:
            seen.append(marker.exists())
        return True
    monkeypatch.setattr(br, "live_post", post)
    br.pause_live(bdir)
    assert seen == [True]

    marker.unlink()
    monkeypatch.setattr(br, "live_post", lambda path, body: False)
    br.pause_live(bdir)
    assert not marker.exists()


def test_deploy_live_skips_unless_paused_and_idle(monkeypatch, tmp_path):
    monkeypatch.setattr(br, "DEPLOY_WAIT_S", 0.1)
    for status in ({"paused": False, "turn_in_flight": False}, {"paused": True, "turn_in_flight": True}):
        run, calls = fake_git(BASE_ANSWERS)
        monkeypatch.setattr(br, "_run", run)
        monkeypatch.setattr(br, "live_status", lambda status=status: {**status, "stopping": False, "started_t": 1.0})
        assert br.deploy_live(tmp_path, "lbl") == "skip: live bot is not paused and idle"
        assert not any(c[:3] == ["git", "pull", "--ff-only"] for c in calls)
        assert not any(c[0] == "launchctl" for c in calls)


def test_deploy_live_pulls_syncs_then_restarts(monkeypatch, tmp_path):
    run, calls = fake_git(BASE_ANSWERS)
    monkeypatch.setattr(br, "_run", run)
    monkeypatch.setattr(br, "live_status", lambda: {
        "paused": True, "turn_in_flight": False, "stopping": False,
        "started_t": 2.0 if any(c[0] == "launchctl" for c in calls) else 1.0})
    monkeypatch.setattr(br, "DEPLOY_WAIT_S", 1)
    assert br.deploy_live(tmp_path, "com.test.label") == "deployed abc1234"
    pull = next(i for i, c in enumerate(calls) if c[:3] == ["git", "pull", "--ff-only"])
    sync = next(i for i, c in enumerate(calls) if c[:3] == ["uv", "sync", "--frozen"])
    kick = next(i for i, c in enumerate(calls) if c[0] == "launchctl")
    assert pull < sync < kick
    assert calls[sync] == ["uv", "sync", "--frozen", "-q"]


def test_deploy_live_skips_restart_when_uv_sync_fails(monkeypatch, tmp_path):
    run, calls = fake_git({**BASE_ANSWERS, "uv sync --frozen -q": (1, "")})
    monkeypatch.setattr(br, "_run", run)
    monkeypatch.setattr(br, "DEPLOY_WAIT_S", 0.1)
    monkeypatch.setattr(br, "live_status", lambda: {"paused": True, "turn_in_flight": False,
                                                    "stopping": False, "started_t": 1.0})
    assert br.deploy_live(tmp_path, "lbl") == "skip: uv sync failed"
    assert not any(c[0] == "launchctl" for c in calls)


def _wait_child(folder, timeout=20):
    path = folder / "child.pid"
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    return int(path.read_text())


def _gone(pid, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def _kill_pids(*pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _start_spawning_trial(world, monkeypatch):
    fake_scores(monkeypatch)
    use_fake_bot(world["tmp"], monkeypatch, "spawn")
    write_job(world["repo"], "j", "movement_summary")
    manifest = manifest_for()
    proc = br.start_trial(world["bdir"], load(world["repo"], "j"), manifest, "variant", 0, "tuning",
                          manifest["states"][0])
    return proc, br.trial_dir(world["bdir"], "j", "variant", 0)


def test_stop_proc_stops_the_trial_process_group(world, monkeypatch):
    proc, folder = _start_spawning_trial(world, monkeypatch)
    child = None
    try:
        child = _wait_child(folder)
        br.stop_proc(proc)
        assert _gone(child), "the trial's child process survived stop_proc"
        assert proc.poll() is not None
    finally:
        _kill_pids(*[p for p in (proc.pid, child) if p])
        proc.wait(timeout=20)


def test_kill_leftovers_stops_the_trial_process_group(world, monkeypatch):
    proc, folder = _start_spawning_trial(world, monkeypatch)
    child = None
    try:
        child = _wait_child(folder)
        br.kill_leftovers(world["bdir"], "j")
        assert _gone(child), "the trial's child process survived kill_leftovers"
        assert proc.wait(timeout=20) != 0
    finally:
        _kill_pids(*[p for p in (proc.pid, child) if p])
        proc.wait(timeout=20)


def test_serve_job_waits_without_pausing_when_models_not_loaded(world, monkeypatch):
    repo, bdir = world["repo"], world["bdir"]
    write_job(repo, "aa", None)
    job = load(repo, "aa")
    posts = []
    monkeypatch.setattr(br, "models_ready", lambda manifest: "models not loaded: esc-m")
    monkeypatch.setattr(br, "live_status", lambda: {"paused": False, "stopping": False, "run": {"id": "r1"},
                                                    "turn_in_flight": False})
    monkeypatch.setattr(br, "live_post", lambda path, body: posts.append((path, body)) or True)
    monkeypatch.setattr(br, "run_job", lambda *a, **k: pytest.fail("no run expected"))
    assert br._serve_job(bdir, job, repo) == 4
    assert not any(body == {"name": "pause"} for _, body in posts)
    assert br.read_result(bdir, "aa") is None  # no result is created just to hold the note

    br.write_result(bdir, {"id": "aa", "verdict": None, "trials": [], "note": None})
    assert br._serve_job(bdir, job, repo) == 4
    assert br.read_result(bdir, "aa")["note"] == "models not loaded: esc-m"
    assert not any(body == {"name": "pause"} for _, body in posts)


# 10. Screen recording code

BOT_BASE = ("class Bot:\n    def _start_turn(self, frame):\n        self.screens.visit(fingerprint(frame))\n"
            "        self.screens.save()\n")


def screen_repo(world, bot_new, bot_base=BOT_BASE):
    """Commit 1 holds the manifest, run settings and bot.py; commit 2 is the candidate job. Returns commit 2."""
    repo = world["repo"]
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "1", {"bench/manifest.json": (repo / "bench" / "manifest.json").read_text(),
                       "src/pimlo/run_settings.py": RUN_SETTINGS_BASE, "src/pimlo/bot.py": bot_base})
    commit(repo, "2", {"bench/jobs/j.json": job_text("new_aid"), "src/pimlo/run_settings.py": BASE_PLUS_NEW,
                       "src/pimlo/bot.py": bot_new})
    return git(repo, "rev-parse", "HEAD").strip()


def test_screen_code_refuses_candidate_adding_screen_new(world):
    screen_repo(world, BOT_BASE + '        self.log(screen_new=True)\n')
    reason = br._protected_refusal({"id": "j", "setting": "new_aid"}, world["repo"])
    assert reason and "changes how bot.py records screens (screen_new)" in reason


def test_screen_code_refuses_candidate_removing_screens_save(world):
    screen_repo(world, BOT_BASE.replace("        self.screens.save()\n", ""))
    reason = br._protected_refusal({"id": "j", "setting": "new_aid"}, world["repo"])
    assert reason and "changes how bot.py records screens (self.screens)" in reason


def test_screen_code_allows_unrelated_bot_line(world):
    screen_repo(world, BOT_BASE + "        self.note = 1\n")
    assert br._protected_refusal({"id": "j", "setting": "new_aid"}, world["repo"]) is None


def test_screen_code_unreadable_commit_is_refused(world):
    reason = br.screen_code_refusal({"id": "j", "setting": "new_aid"}, world["repo"], "deadbeef" * 5)
    assert reason and "cannot read the bot.py change" in reason
