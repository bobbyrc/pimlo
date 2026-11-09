# Measure flash (video) vs beep (audio) offset in an encoded file. Prints one row per flash.
import subprocess, sys
import numpy as np
path = sys.argv[1]
def run(args): return subprocess.run(args, capture_output=True, check=True).stdout
# video: 64x36 gray frames; the game sits in the middle region, so use mean brightness of the full frame delta
W, H = 64, 36
v = np.frombuffer(run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"]), np.uint8)
v = v.reshape(-1, H, W).astype(np.float32).mean((1, 2))
vt = np.array([float(x.strip(b",")) for x in run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", path]).split()])
vt = vt[:len(v)]
base = np.median(v); vflash = vt[np.where((v[1:] > base + 10) & (v[:-1] <= base + 10))[0] + 1]
RATE = 44100
a = np.frombuffer(run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]), np.int16).astype(np.float32)
win = 441; env = np.sqrt(np.convolve(a * a, np.ones(win) / win, "same"))
on = np.where((env[1:] > 2000) & (env[:-1] <= 2000))[0] + 1
aon = []
for i in on:
    if not aon or i - aon[-1] > RATE: aon.append(i)
aon = np.array(aon) / RATE
print(f"video flashes={len(vflash)} audio beeps={len(aon)} video_dur={vt[-1]:.1f}s audio_dur={len(a)/RATE:.1f}s")
offs = []
for t in vflash:
    j = np.argmin(np.abs(aon - t)) if len(aon) else None
    if j is not None and abs(aon[j] - t) < 8.0: offs.append((t, t - aon[j]))
offs = np.array(offs)
if len(offs):
    print("video-minus-audio offset (s; positive = video late): first %.3f last %.3f median %.3f min %.3f max %.3f" % (offs[0,1], offs[-1,1], np.median(offs[:,1]), offs[:,1].min(), offs[:,1].max()))
    for t, o in offs[:: max(1, len(offs)//12)]: print(f"  t={t:7.1f}s offset={o:+.3f}")
