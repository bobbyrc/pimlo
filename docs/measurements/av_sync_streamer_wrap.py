# Runs the real streamer, counting audio chunks _AudioPipe.put drops because its queue is full.
import sys, time, pimlo.streamer as s
t0=time.monotonic(); when=[]
drops = [0]; puts = [0]; orig = s._AudioPipe.put
def put(self, data):
    puts[0] += 1
    if self._q.full(): drops[0] += 1; when.append(time.monotonic()-t0)
    return orig(self, data)
s._AudioPipe.put = put
import os
V=os.environ.get("VARIANT","")
if V:
    orig_args=s.ffmpeg_args
    def args(*a, **k):
        r=orig_args(*a, **k)
        if V=="tqs":
            i=r.index("s16le"); r[i-1:i-1]=["-thread_queue_size","4096"]
        if V=="tqsv":
            i=r.index("rawvideo"); r[i-1:i-1]=["-thread_queue_size","4096"]
        if V=="noshortest":
            r.remove("-shortest")
        print("ARGS", " ".join(x if not x.startswith("pipe:") else "pipe:N" for x in r), file=sys.stderr)
        return r
    s.ffmpeg_args=args
try:
    s.main(sys.argv[1:])
finally:
    print(f"audio puts={puts[0]} dropped={drops[0]} drop times first={when[:1]} last={when[-1:]} per-10s={[sum(1 for w in when if k*10<=w<k*10+10) for k in range(int(max(when or [0])//10)+1)]}", file=sys.stderr)
