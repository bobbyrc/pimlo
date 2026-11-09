# MVP live run on apple, 2026-11-09

Setup: the service runs on apple (M4, 16 GB) under `nohup` via `deploy/apple/run-forever.sh`. The slow brain is
ternary-bonsai-2-9b on aspen, with the 27B for escalation. The fast layer is Laya, which reads RAM for fast questions.
The streamer is ffmpeg with h264_videotoolbox at 1920x1080, 30 fps, plus a silent audio track, sending RTMP to Twitch.
The admin page is at http://apple.local.example.com:8787.

Timeline
- 00:37: first go-live. Every look failed with `[Errno 65] No route to host` until 00:48. macOS Local Network privacy
  blocked the detached Homebrew Python process from aspen's LAN address after the launching SSH session ended. Apple's
  curl was not blocked. Workaround: aspen's Tailscale address via `PIMLO_PLANNER_URL`.
- 00:48: restart, resumed from snapshot.
- 00:49: SIGKILL test. The watchdog restarted the service within 5 s and it resumed, but the old streamer was orphaned
  and kept the Twitch connection, so the new ffmpeg exited with 251. Fixed: the streamer now exits when its parent changes.
- 00:51-01:10: the streamer crashed 4 times with ZeroDivisionError in `overlay.compose`, from a zero-size frame on the
  frame bus. Each time it was respawned within 2 s. Guarded at three layers in dfa52f2. Root cause not found: 30,000
  emulator frames and 200 restore cycles never produced an empty screen.
- 01:12: redeployed at dfa52f2.

Measured window after the 01:12 redeploy (01:13-01:33)

| metric | value |
|---|---|
| looks | 226 (0 failed) |
| look latency p50 / p95 | 4.9 s / 7.8 s |
| stuck flag trips | 5 (1 escalation to 27B) |
| notebook entries at end | 22 (41 dropped by the 6000-char cap) |
| routines / named bytes / fast question | 0 / 0 / none |
| streamer crashes | 0 |
| apple memory free | 65% |
| service RSS | ~580 MB |
| streamer CPU / ffmpeg CPU | ~22% / ~22% |
| streamer frame time | ~9.3 ms avg |

Earlier window (00:49-00:59): 68 looks in 10 minutes, p50 2.9 s.

Behaviour
- The bot went from boot through the intro and the name entry screen into the first room, unaided.
- It then spent the window experimenting with an object in that room and writing lessons, for example "RIGHT+A from p05
  causes byte shifts but NO screen change".
- It has not used named memory bytes, routines or fast questions yet, so Laya has not run.

Kill and resume checks (passed)
- SIGTERM: writes a final snapshot and the streamer stops on the signal.
- SIGKILL: the watchdog restarts the service within 5 s and it resumes from the newest snapshot.
