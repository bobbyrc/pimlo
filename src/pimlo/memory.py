"""Generic memory watcher: snapshot RAM, diff snapshots, filter noisy bytes.

Knows nothing about any game. Console memory regions are console facts only.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

# Console memory regions as (start, length). Game Boy: work RAM and high RAM.
REGIONS: dict[str, list[tuple[int, int]]] = {"GameBoy": [(0xC000, 0x2000), (0xFF80, 0x7F)]}


def snapshot_memory(
    read: Callable[[int, int], bytes], regions: list[tuple[int, int]]
) -> dict[int, int]:
    """Read every region and return address -> byte value."""
    snap: dict[int, int] = {}
    for start, length in regions:
        for offset, value in enumerate(read(start, length)):
            snap[start + offset] = value
    return snap


@dataclass(frozen=True)
class ByteChange:
    address: int
    old: int
    new: int


def diff_memory(before: dict[int, int], after: dict[int, int]) -> list[ByteChange]:
    """Return the bytes present in both snapshots whose value differs, by address."""
    return [
        ByteChange(addr, before[addr], after[addr])
        for addr in sorted(before.keys() & after.keys())
        if before[addr] != after[addr]
    ]


class NoiseFilter:
    """Marks addresses that change too often during idle frames to be meaningful.

    Counts, per address, how many consecutive snapshot pairs changed it. An address
    is noise when that fraction exceeds `threshold`.
    """

    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold
        self._changed: defaultdict[int, int] = defaultdict(int)
        self._pairs: defaultdict[int, int] = defaultdict(int)

    def observe(self, snapshots: list[dict[int, int]]) -> None:
        for before, after in zip(snapshots, snapshots[1:]):
            for addr in before.keys() & after.keys():
                self._pairs[addr] += 1
                if before[addr] != after[addr]:
                    self._changed[addr] += 1

    def is_noise(self, address: int) -> bool:
        pairs = self._pairs.get(address, 0)
        return pairs > 0 and self._changed[address] / pairs > self.threshold


def format_changes(
    changes: list[ByteChange], cap: int = 200, labels: dict[int, str] | None = None
) -> str:
    """One line per change, sorted by address; lines beyond `cap` are summarised."""
    labels = labels or {}
    ordered = sorted(changes, key=lambda c: c.address)
    lines = [
        f"{labels.get(c.address, f'0x{c.address:04X}')}: {c.old} → {c.new}"
        for c in ordered[:cap]
    ]
    if len(ordered) > cap:
        lines.append(f"… and {len(ordered) - cap} more")
    return "\n".join(lines)
