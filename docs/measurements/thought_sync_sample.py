#!/usr/bin/env python3
"""Read-only sampler for the live pimlo run on apple.

Usage: python3 docs/measurements/thought_sync_sample.py OUT_DIR SECONDS RUN_ID

Opens one ssh connection and runs a shell loop on apple that polls stream.jpg
(mtime only, then base64 when it changes), writing each new frame locally as
OUT_DIR/stream-<mtime>.jpg. Afterwards copies events.jsonl, the history turn
files and the run's snapshot/log/notebook files. Nothing is written on apple.
"""
import base64
import os
import re
import statistics
import subprocess
import sys

REMOTE_LOOP = """\
cd ~/.local/share/pimlo/runs/RUN_ID || exit 3
end=$(( $(date +%s) + SECONDS )); last=""
while [ $(date +%s) -lt $end ]; do
  m1=$(stat -f %Fm stream.jpg 2>/dev/null)
  if [ -n "$m1" ] && [ "$m1" != "$last" ]; then
    d=$(base64 -i stream.jpg)
    m2=$(stat -f %Fm stream.jpg 2>/dev/null)
    if [ "$m1" = "$m2" ]; then echo "JPG $m1"; echo "$d"; echo "END"; last=$m1; fi
  fi
  sleep 0.4
done
"""

SSH = ["ssh", "-o", "BatchMode=yes", "apple"]


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    out_dir, seconds, run_id = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    if not re.fullmatch(r"[A-Za-z0-9-]+", run_id):
        sys.exit(f"bad RUN_ID: {run_id!r}")
    os.makedirs(out_dir, exist_ok=True)
    hist_dir = os.path.join(out_dir, "history")
    run_dir = os.path.join(out_dir, "run")
    os.makedirs(hist_dir, exist_ok=True)
    os.makedirs(run_dir, exist_ok=True)

    remote = REMOTE_LOOP.replace("SECONDS", str(seconds)).replace("RUN_ID", run_id)

    mtimes = []
    proc = subprocess.Popen(SSH + [remote], stdout=subprocess.PIPE)
    current = None  # mtime string while collecting a frame
    chunks = []
    for raw in proc.stdout:
        line = raw.decode("ascii", "replace").rstrip("\r\n")
        if line.startswith("JPG "):
            current = line[4:].strip()
            chunks = []
        elif line == "END" and current is not None:
            data = base64.b64decode("".join(chunks))
            path = os.path.join(out_dir, f"stream-{current}.jpg")
            with open(path, "wb") as f:
                f.write(data)
            mtimes.append(float(current))
            if len(mtimes) % 30 == 0:
                print(f"{len(mtimes)} frames", flush=True)
            current = None
        elif current is not None:
            chunks.append(line.strip())
    rc = proc.wait()
    if rc != 0:
        print(f"remote loop exited {rc}", flush=True)

    def remote_to_file(cmd, dest):
        with open(dest, "wb") as f:
            r = subprocess.run(SSH + [cmd], stdout=f)
        return r.returncode

    print("events.jsonl rc", remote_to_file(
        f"cat ~/.local/share/pimlo/runs/{run_id}/events.jsonl",
        os.path.join(out_dir, "events.jsonl")), flush=True)

    # Turn files (plain or gzip) in one archive; a missing pattern only warns.
    tar_hist = subprocess.run(
        SSH + [f"cd /Volumes/Data/pimlo/history/{run_id} && tar cf - turns-*.jsonl* 2>/dev/null"],
        stdout=subprocess.PIPE)
    unpack = subprocess.run(["tar", "xf", "-", "-C", hist_dir], input=tar_hist.stdout)
    print("history rc", tar_hist.returncode, unpack.returncode, flush=True)

    tar_run = subprocess.run(
        SSH + [f"cd ~/.local/share/pimlo/runs/{run_id} && tar cf - snapshot-*.state streamer.log notebook.json 2>/dev/null"],
        stdout=subprocess.PIPE)
    unpack = subprocess.run(["tar", "xf", "-", "-C", run_dir], input=tar_run.stdout)
    print("run rc", tar_run.returncode, unpack.returncode, flush=True)

    # Summary.
    mtimes.sort()
    gaps = [b - a for a, b in zip(mtimes, mtimes[1:])]
    print(f"jpgs: {len(mtimes)}")
    if mtimes:
        print(f"first mtime: {mtimes[0]}")
        print(f"last mtime: {mtimes[-1]}")
    if gaps:
        print(f"gap min/median/max: {min(gaps):.3f} / {statistics.median(gaps):.3f} / {max(gaps):.3f} s")
    ev = os.path.join(out_dir, "events.jsonl")
    if os.path.exists(ev):
        with open(ev, "rb") as f:
            print(f"events.jsonl lines: {sum(1 for _ in f)}")
    print(f"history files: {sorted(os.listdir(hist_dir))}")
    print(f"run files: {sorted(os.listdir(run_dir))}")


if __name__ == "__main__":
    main()
