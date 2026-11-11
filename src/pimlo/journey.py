"""Journey: small thumbnails of the screens the bot found, shown on the stream.

A screen is kept when its fingerprint (see screens.py) differs in at least JOURNEY_MIN_BITS bits from every
kept one, so the strip shows different places rather than near-copies. Files live in runs/<id>/journey/:
NNNNNN.png thumbnails plus index.json. Everything is written atomically, and bad input or a file error never
raises (the stream must keep running).
"""

import functools
import json
import os
import re
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.screens import fingerprint

JOURNEY_DIR = "journey"  # runs/<id>/journey/: NNNNNN.png thumbnails + index.json
JOURNEY_MAX = 128  # thumbnails kept; over it, every second one is dropped (the newest always stays)
JOURNEY_MIN_BITS = 20  # a kept screen differs from every kept one in at least this many fingerprint bits
JOURNEY_SHOW = 7  # thumbnails on stream
BLANK_BITS = 4  # a fingerprint with at most this many bits set is near-blank: never kept
THUMB_MAX = (320, 288)  # a larger frame is shrunk to fit before saving

_FILE = re.compile(r"\d+\.png")
_FP = re.compile(r"[0-9a-f]{16}")


class Journey:
    def __init__(self, run_dir: Path) -> None:
        self.dir = run_dir / JOURNEY_DIR
        self.items: list[dict] = self._load()
        self._next = max((int(item["file"][:-4]) + 1 for item in self.items), default=0)

    def _load(self) -> list[dict]:
        try:
            data = json.loads((self.dir / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("items"), list):
            return []
        items = []
        for item in data["items"]:
            if not (isinstance(item, dict) and isinstance(item.get("file"), str) and _FILE.fullmatch(item["file"])
                    and isinstance(item.get("fp"), str) and _FP.fullmatch(item["fp"])
                    and isinstance(item.get("t"), (int, float)) and (self.dir / item["file"]).exists()):
                continue
            try:
                t = float(item["t"])
            except OverflowError:  # an int too big for a float: the item is invalid
                continue
            items.append({"file": item["file"], "fp": item["fp"], "t": t})
        return items

    def __len__(self) -> int:
        return len(self.items)

    def consider(self, frame: np.ndarray, t: float) -> bool:
        """Keep a thumbnail of frame when it is a new, non-blank screen. True when kept."""
        if not (isinstance(frame, np.ndarray) and frame.ndim == 3 and frame.shape[2] == 3
                and frame.shape[0] > 0 and frame.shape[1] > 0):
            return False
        name = f"{self._next:06d}.png"
        try:
            fp = fingerprint(frame)
            if fp.bit_count() <= BLANK_BITS:
                return False
            if any((fp ^ int(item["fp"], 16)).bit_count() < JOURNEY_MIN_BITS for item in self.items):
                return False
            img = Image.fromarray(np.ascontiguousarray(frame.astype(np.uint8)))
            img.thumbnail(THUMB_MAX, Image.Resampling.LANCZOS)  # no-op when it already fits
            self.dir.mkdir(parents=True, exist_ok=True)
            final = self.dir / name
            tmp = self.dir / (name + ".tmp")
            img.save(tmp, format="PNG")
            os.replace(tmp, final)
            items = self.items + [{"file": name, "fp": f"{fp:016x}", "t": float(t)}]
            dropped: list[dict] = []
            if len(items) > JOURNEY_MAX:
                keep = items[::2]
                if keep[-1] is not items[-1]:
                    keep.append(items[-1])
                dropped = [item for item in items if item not in keep]
                items = keep
            self._write_index(items)
        except (OSError, ValueError, TypeError, OverflowError):
            for path in (self.dir / name, self.dir / (name + ".tmp")):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False
        self.items = items
        self._next += 1
        for item in dropped:
            (self.dir / item["file"]).unlink(missing_ok=True)
        return True

    def _write_index(self, items: list[dict]) -> None:
        index = self.dir / "index.json"
        tmp = self.dir / "index.json.tmp"
        tmp.write_text(json.dumps({"version": 1, "items": items}), encoding="utf-8")
        os.replace(tmp, index)

    def picks(self, n: int = JOURNEY_SHOW) -> tuple[str, ...]:
        """Absolute paths of up to n kept thumbnails, evenly spread, oldest first, newest last."""
        count = len(self.items)
        if n <= 0 or count == 0:
            return ()
        if count <= n:
            indices = range(count)
        elif n == 1:
            indices = [count - 1]
        else:
            indices = sorted({round(k * (count - 1) / (n - 1)) for k in range(n)})
        return tuple(str(self.dir / self.items[i]["file"]) for i in indices)


@functools.lru_cache(maxsize=64)
def load_thumb(path: str, w: int, h: int) -> Image.Image | None:
    """The image at path, scaled to fit inside w x h keeping its aspect ratio; None when it cannot be read."""
    try:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
        s = min(w / rgb.width, h / rgb.height)
        size = (max(1, round(rgb.width * s)), max(1, round(rgb.height * s)))
        return rgb.resize(size, Image.Resampling.LANCZOS)
    except (OSError, ValueError):
        return None
