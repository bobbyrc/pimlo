"""Measures how the pimlo run log, turn prompts and turn screenshots compress (2026-11 run-log report).

Usage:
  uv run python docs/measurements/run_log_audit.py events <events.jsonl>
  uv run python docs/measurements/run_log_audit.py samples <samples_dir> <events.jsonl>
  uv run python docs/measurements/run_log_audit.py state <snapshot.state>

samples_dir holds s<i>.tar files, each with last_prompt.json and turn.png copied off apple.
"""

import argparse
import base64
import bisect
import glob
import gzip
import hashlib
import io
import json
import lzma
import os
import tarfile
import time
from collections import defaultdict

import numpy as np
from PIL import Image


def h16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def events_report(path):
    raw = open(path, 'rb').read()
    by = defaultdict(int)
    n = defaultdict(int)
    first = last = None
    for line in raw.splitlines():
        e = json.loads(line)
        by[e['kind']] += len(line) + 1
        n[e['kind']] += 1
        if first is None:
            first = e['t']
        last = e['t']
    span = (last - first) / 3600
    total = len(raw)
    print(f'span {span:.2f} h, total {total} bytes, {total / span * 24 / 1e6:.2f} MB/day')
    print(f'{"kind":<16}{"count":>8}{"bytes":>12}{"avg":>8}{"MB/day":>9}')
    for k, b in sorted(by.items(), key=lambda kv: -kv[1]):
        print(f'{k:<16}{n[k]:>8}{b:>12}{b // n[k]:>8}{b / span * 24 / 1e6:>9.2f}')
    turns = n['turn'] + n['look']
    print(f'turns (turn + look) {turns}, {turns / span:.1f}/hour')
    print('gzip6', len(gzip.compress(raw, 6)), 'gzip9', len(gzip.compress(raw, 9)),
          'lzma', len(lzma.compress(raw)))


def state_report(path):
    raw = open(path, 'rb').read()
    g = len(gzip.compress(raw, 6))
    print(f'bytes {len(raw)} gzip6 {g} ({len(raw) / g:.1f}x) lzma {len(lzma.compress(raw))}')


def load_samples(samples_dir):
    """Distinct turns from the tars: {t: prompt record}, {t: turn.png bytes}."""
    recs, pngs = {}, {}
    paths = glob.glob(os.path.join(samples_dir, 's*.tar'))
    for p in sorted(paths, key=lambda s: int(os.path.basename(s)[1:-4])):
        try:
            with tarfile.open(p) as tar:
                members = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        except Exception:
            continue
        if 'last_prompt.json' not in members:
            continue
        rec = json.loads(members['last_prompt.json'])
        if rec['t'] in recs:
            continue
        recs[rec['t']] = rec
        pngs[rec['t']] = members.get('turn.png')
    return recs, pngs


def decode_frame(png):
    """The 160x144 game frame, recovered from the 3x-scaled turn.png."""
    big = np.asarray(Image.open(io.BytesIO(png)).convert('RGB'))
    return big[1::3, 1::3]


def avg(a):
    return sum(a) // len(a)


def prompt_report(recs, pngs):
    ts = sorted(recs)
    R = [recs[t] for t in ts]
    n = len(R)
    print('distinct turns', n)
    sysb = sum(len(r['system'].encode()) for r in R)
    usr = sum(len(r['user'].encode()) for r in R)
    print('avg system', sysb // n, 'avg user', usr // n,
          'distinct systems', len({r['system'] for r in R}))

    def rep(name, b):
        print(f'{name:34} {len(b) // n:7} B/turn')

    full = b''.join((json.dumps({"t": r['t'], "model": r['model'],
                                 "system": h16(r['system'].encode()), "user": r['user']},
                                ensure_ascii=False) + "\n").encode() for r in R)
    rep('A user raw (system by hash)', full)
    rep('B gzip6 of A', gzip.compress(full, 6))
    rep('C lzma of A', lzma.compress(full))
    for sep, name in (("\n\n", 'chunk'), ("\n", 'line')):
        seen = set()
        out = []
        turn_refs = []
        for r in R:
            refs = []
            for c in r['user'].split(sep):
                k = h16(c.encode())
                if k not in seen:
                    seen.add(k)
                    out.append(json.dumps({"h": k, "text": c}, ensure_ascii=False))
                refs.append(k)
            turn_refs.append(refs)
            out.append(json.dumps({"t": r['t'], "system": h16(r['system'].encode()),
                                   "sep": sep, "parts": refs}))
        b = ("\n".join(out) + "\n").encode()
        rep(f'D {name} dedup raw', b)
        rep(f'D {name} dedup gzip6', gzip.compress(b, 6))
        store = {d['h']: d['text'] for d in map(json.loads, out) if 'text' in d}
        for r, refs in zip(R, turn_refs):
            assert sep.join(store[k] for k in refs) == r['user'], \
                f'{name} dedup reconstruction failed at t={r["t"]}'
    print('last sampled prompt blocks (characters)',
          [len(c) for c in R[-1]['user'].split("\n\n")])


def frame_report(recs, pngs):
    ts = sorted(recs)
    sz, pal, rgb, cols = [], [], [], []
    for t in ts:
        b = pngs[t]
        if not b:
            continue
        sz.append(len(b))
        f = decode_frame(b)
        im = Image.fromarray(f)
        u = len(np.unique(f.reshape(-1, 3), axis=0))
        cols.append(u)
        buf = io.BytesIO()
        im.save(buf, 'PNG', optimize=True)
        rgb.append(len(buf.getvalue()))
        if u <= 256:
            p = im.quantize(colors=u, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
            assert np.array_equal(np.asarray(p.convert('RGB')), f), 'palette lossy'
            buf = io.BytesIO()
            p.save(buf, 'PNG', optimize=True)
            pal.append(len(buf.getvalue()))
    print('frame shape', f.shape, 'colors', min(cols), max(cols))
    print('turn.png grid avg', avg(sz), 'native rgb png', avg(rgb),
          'native paletted png', avg(pal), 'max pal', max(pal))

    hs, idx = [], []
    for t in ts:
        b = pngs[t]
        if not b:
            continue
        f = decode_frame(b)
        hs.append(h16(f.tobytes()))
        _, inv = np.unique(f.reshape(-1, 3), axis=0, return_inverse=True)
        idx.append(inv.astype(np.uint8).tobytes())
    print('frames', len(hs), 'distinct', len(set(hs)),
          'consecutive repeats', sum(a == b for a, b in zip(hs, hs[1:])))
    cat = b''.join(idx)
    print('raw idx gzip/frame', len(gzip.compress(cat, 6)) // len(idx),
          'lzma/frame', len(lzma.compress(cat)) // len(idx))


def load_events(events_path):
    evs = []
    with open(events_path) as fh:
        for line in fh:
            try:
                evs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return evs


def segment_report(recs, pngs, events_path):
    events = load_events(events_path)
    turns = sorted((e for e in events if e.get('kind') == 'turn'), key=lambda e: e['t'])
    turn_ts = [e['t'] for e in turns]
    starts = sorted(e['t'] for e in events if e.get('kind') == 'turn_start')
    order = sorted(recs)

    def answer(pt):
        """First turn after the prompt, unless another turn_start came first."""
        i = bisect.bisect_right(turn_ts, pt)
        if i == len(turns):
            return None
        j = bisect.bisect_right(starts, pt)
        if j < len(starts) and starts[j] < turns[i]['t']:
            return None
        return turns[i]

    # Each sample's own turn_start is the latest start at or before its prompt time.
    own = {}
    for pt in order:
        i = bisect.bisect_right(starts, pt) - 1
        own[pt] = starts[i] if i >= 0 else None
    first_own = own[order[0]]
    lo = bisect.bisect_left(starts, first_own) if first_own is not None else 0
    m = bisect.bisect_right(starts, order[-1]) - lo
    k = len({v for v in own.values() if v is not None})
    print(f'sampled {k} of {m} turn_starts in window')

    out = []
    seen = set()
    joined = 0

    def fpng(f):
        im = Image.fromarray(f)
        u = len(np.unique(f.reshape(-1, 3), axis=0))
        if u <= 256:
            im = im.quantize(colors=u, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        b = io.BytesIO()
        im.save(b, 'PNG', optimize=True)
        return b.getvalue()

    for pt in order:
        r = recs[pt]
        ev = answer(pt)
        joined += ev is not None
        f = decode_frame(pngs[pt])
        fh = h16(f.tobytes())
        sh = h16(r['system'].encode())
        rec = {"v": 1, "t": pt, "model": r["model"],
               "escalated": ev.get("escalated") if ev else None,
               "system": {"sha": sh}, "user": r["user"],
               "frame": {"sha": fh, "w": int(f.shape[1]), "h": int(f.shape[0])},
               "answer": ({k: ev.get(k) for k in ("thought", "buttons", "expect",
                                                  "notebook_ops", "goal")} if ev else None),
               "latency_s": ev.get("latency_s") if ev else None,
               "prompt_tokens": ev.get("prompt_tokens") if ev else None,
               "completion_tokens": ev.get("completion_tokens") if ev else None,
               "error": None}
        if sh not in seen:
            seen.add(sh)
            rec["system"]["text"] = r["system"]
        if fh not in seen:
            seen.add(fh)
            rec["frame"]["png"] = base64.b64encode(fpng(f)).decode()
        out.append(json.dumps(rec, ensure_ascii=False))
    print(f'answers joined: {joined} of {len(order)}')
    b = ("\n".join(out) + "\n").encode()
    n = len(out)
    t0 = time.time()
    g = gzip.compress(b, 6)
    tg = time.time() - t0
    t0 = time.time()
    x = lzma.compress(b)
    tx = time.time() - t0
    print(f'turns {n} raw/turn {len(b) // n} gzip/turn {len(g) // n} '
          f'({tg * 1e3 / n:.2f} ms/turn) lzma/turn {len(x) // n} ({tx * 1e3 / n:.2f} ms/turn)')


def main():
    ap = argparse.ArgumentParser(description='Run-log, prompt and screenshot compression audit.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('events', help='size and compression of events.jsonl')
    p.add_argument('path')
    p = sub.add_parser('samples', help='prompt, screenshot and archive-segment sizes')
    p.add_argument('samples_dir')
    p.add_argument('events')
    p = sub.add_parser('state', help='size and compression of a save-state file')
    p.add_argument('path')
    args = ap.parse_args()
    if args.cmd == 'events':
        events_report(args.path)
    elif args.cmd == 'state':
        state_report(args.path)
    else:
        recs, pngs = load_samples(args.samples_dir)
        prompt_report(recs, pngs)
        frame_report(recs, pngs)
        segment_report(recs, pngs, args.events)


if __name__ == "__main__":
    main()
