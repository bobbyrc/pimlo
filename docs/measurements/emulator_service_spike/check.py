"""Evidence script: video/audio delivery, save-RAM across reset, memory reads, crash and hang recovery."""
import argparse
import hashlib
import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service import EmulatorDied, EmulatorHung, EmulatorService, png_bytes, wav_bytes  # noqa: E402


def sha(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def guard(report: dict, key: str, fn) -> None:
    try:
        report[key] = fn()
    except Exception as e:  # every step is recorded, never fatal
        report[key] = {"error": f"{type(e).__name__}: {e}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--option", action="append", default=[])
    args = ap.parse_args()
    options = {}
    for s in args.option:
        key, _, value = s.partition("=")
        options[key] = value
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    srm = out / "battery.srm"
    rep = {"core": args.core, "rom": args.rom, "options": options}
    svc = EmulatorService(args.core, options=options, timeout_s=5)
    st = {}  # shared state between steps

    # 1. start and load
    def s1():
        svc.start()
        info = svc.load_game(args.rom, save_ram_path=str(srm))
        st["info"] = info
        return {"info": info, "pid": svc.pid}
    guard(rep, "1_load", s1)
    info = st.get("info")

    # 2. video and audio delivery
    def s2():
        av = info["av"]
        fps, rate = av["fps"], av["sample_rate"]
        calls, audio_chunks = [], []
        prev = svc.status()["video_frames"]
        last = None
        for _ in range(10):
            r = svc.run(60, video=True, audio=True)
            calls.append({"video_frames_delta": r["video_frames"] - prev,
                          "rgb_len": len(r["rgb"]), "width": r["width"], "height": r["height"],
                          "audio_frames": r["audio_frames"]})
            prev = r["video_frames"]
            audio_chunks.append(r["audio"])
            last = r
        total_audio = sum(c["audio_frames"] for c in calls)
        expected = rate / fps * 600
        if last["width"] and last["height"]:
            (out / "frame_600.png").write_bytes(png_bytes(last["width"], last["height"], last["rgb"]))
        pcm = b"".join(audio_chunks)
        (out / "audio_600.wav").write_bytes(wav_bytes(pcm, int(round(rate))))
        return {"fps": fps, "sample_rate": rate, "calls": calls,
                "total_video_frames": sum(c["video_frames_delta"] for c in calls),
                "total_audio_frames": total_audio, "expected_audio_frames": expected,
                "audio_ratio": total_audio / expected}
    guard(rep, "2_video_audio", s2)

    # 3. reset keeps save RAM
    def s3():
        size = info["regions"]["save_ram"]
        sys_size = info["regions"]["system_ram"]
        svc.unload_game()
        pattern = bytes((i * 7 + 3) & 0xFF for i in range(size))
        srm.write_bytes(pattern)
        svc.load_game(args.rom, save_ram_path=str(srm))
        svc.run(120)
        boot_load = sha(svc.screenshot()["rgb"])
        svc.run(480)
        sram_before = svc.read_memory("save_ram", 0, size)
        wram_before = sha(svc.read_memory("system_ram", 0, sys_size))
        svc.reset()
        svc.run(120)
        shot = svc.screenshot()
        boot_reset = sha(shot["rgb"])
        if shot["width"] and shot["height"]:
            (out / "screen_after_reset_120.png").write_bytes(
                png_bytes(shot["width"], shot["height"], shot["rgb"]))
        svc.run(480)
        sram_after = svc.read_memory("save_ram", 0, size)
        wram_after = sha(svc.read_memory("system_ram", 0, sys_size))
        return {
            "size": size,
            "sha1_pattern_file": sha(pattern),
            "sha1_sram_before": sha(sram_before),
            "sha1_sram_after": sha(sram_after),
            "first16_before": sram_before[:16].hex(),
            "first16_after": sram_after[:16].hex(),
            "first16_pattern": pattern[:16].hex(),
            "sram_equal": sram_before == sram_after,
            "differing_bytes_before_after": sum(a != b for a, b in zip(sram_before, sram_after)),
            "game_changed_sram_at_boot": sram_before != pattern,
            "boot_screen_equal": boot_load == boot_reset,
            "wram_before": wram_before,
            "wram_after": wram_after,
        }
    guard(rep, "3_reset_keeps_sram", s3)

    # 4. memory reads
    def s4():
        r = {"system_ram_0_16": svc.read_memory("system_ram", 0, 16).hex()}
        if info["memory_map"]:
            try:
                a = svc.read_address(0xC000, 16)
                r["read_address_c000_16"] = a.hex()
                r["read_address_equals_system_ram"] = a == svc.read_memory("system_ram", 0, 16)
                r["wram_full_equal"] = (svc.read_address(0xC000, 0x2000)
                                        == svc.read_memory("system_ram", 0, 0x2000))
            except Exception as e:
                r["read_address_error"] = f"{type(e).__name__}: {e}"
        else:
            r["read_address"] = "skipped: empty memory_map"
        return r
    guard(rep, "4_memory_reads", s4)

    # 5. crash recovery (kill -9)
    def s5():
        n = info["regions"]["system_ram"]
        svc.run(60)
        svc.snapshot()
        wram_snap = sha(svc.read_memory("system_ram", 0, n))
        svc.run(60)
        old = svc.pid
        os.kill(old, signal.SIGKILL)
        t0 = time.perf_counter()
        r = {"old_pid": old}
        try:
            svc.run(1)
            r["detected"] = "no exception (unexpected)"
        except EmulatorDied as e:
            r["exception"] = type(e).__name__
            r["message"] = str(e)
        r["detect_s"] = time.perf_counter() - t0
        r["restart_s"] = svc.restart(resume=True)
        r["new_pid"] = svc.pid
        r["wram_after_restart_sha1"] = sha(svc.read_memory("system_ram", 0, n))
        r["wram_snapshot_sha1"] = wram_snap
        r["wram_equal"] = r["wram_after_restart_sha1"] == wram_snap
        r["frame_no_after_run60"] = svc.run(60)["frame_no"]
        st["wram_snap"] = wram_snap
        return r
    guard(rep, "5_crash_recovery", s5)

    # 6. hang (SIGSTOP)
    def s6():
        n = info["regions"]["system_ram"]
        svc.timeout_s = 2.0
        old = svc.pid
        os.kill(old, signal.SIGSTOP)
        t0 = time.perf_counter()
        r = {"old_pid": old}
        try:
            svc.run(1)
            r["detected"] = "no exception (unexpected)"
        except EmulatorHung as e:
            r["exception"] = type(e).__name__
            r["message"] = str(e)
        r["detect_s"] = time.perf_counter() - t0
        try:
            os.kill(old, 0)
            r["old_pid_gone"] = False
        except ProcessLookupError:
            r["old_pid_gone"] = True
        r["restart_s"] = svc.restart(resume=True)
        r["new_pid"] = svc.pid
        wram = sha(svc.read_memory("system_ram", 0, n))
        r["wram_after_restart_sha1"] = wram
        r["wram_equal_snapshot"] = wram == st.get("wram_snap")
        r["frame_no_after_run60"] = svc.run(60)["frame_no"]
        return r
    guard(rep, "6_hang", s6)

    # 7. stop
    guard(rep, "7_stop", lambda: (svc.stop(), {"stopped": True})[1])

    text = json.dumps(rep, indent=2)
    (out / "check.json").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
