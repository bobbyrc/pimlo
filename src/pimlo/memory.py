"""Generic memory watcher: snapshot RAM, diff snapshots, filter noisy bytes.

Knows nothing about any game. Console memory regions are console facts only.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

# Console memory regions as (start, length). Game Boy: work RAM and high RAM.
REGIONS: dict[str, list[tuple[int, int]]] = {"GameBoy": [(0xC000, 0x2000), (0xFF80, 0x7F)]}


class Snapshot(Mapping[int, int]):
    """Read-only address -> byte value over copied memory blocks; building one only copies bytes."""

    __slots__ = ("_blocks",)

    def __init__(self, blocks: list[tuple[int, bytes]]) -> None:
        self._blocks = tuple((start, bytes(data)) for start, data in blocks)

    def _find(self, address: object) -> tuple[int, bytes] | None:
        if isinstance(address, int):
            for start, data in self._blocks:
                if start <= address < start + len(data):
                    return start, data
        return None

    def __getitem__(self, address: int) -> int:
        block = self._find(address)
        if block is None:
            raise KeyError(address)
        return block[1][address - block[0]]

    def __contains__(self, address: object) -> bool:
        return self._find(address) is not None

    def __iter__(self) -> Iterator[int]:
        for start, data in self._blocks:
            yield from range(start, start + len(data))

    def __len__(self) -> int:
        return sum(len(data) for _, data in self._blocks)


def snapshot_memory(
    read: Callable[[int, int], bytes], regions: list[tuple[int, int]] | tuple[tuple[int, int], ...]
) -> "Snapshot":
    """Read every region and return a read-only address -> byte value mapping."""
    return Snapshot([(start, read(start, length)) for start, length in regions])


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


def _delta(old: int, new: int) -> int:
    return (new - old + 128) % 256 - 128


def press_rows(
    steps: list[tuple[str, dict[int, int], dict[int, int]]], noise: NoiseFilter
) -> list[tuple[int, list[int]]]:
    """(address, signed delta per press) for bytes that changed under some but not every press."""
    addrs = {c.address for _, b, a in steps for c in diff_memory(b, a) if not noise.is_noise(c.address)}
    rows = []
    for addr in addrs:
        deltas = [_delta(b[addr], a[addr]) if addr in b and addr in a else 0 for _, b, a in steps]
        if all(deltas):  # changed under every press: not tied to any one button
            continue
        rows.append((addr, deltas))

    def key(row: tuple[int, list[int]]) -> tuple[int, int, int, int]:
        # Repeated presses of one button should move a byte the same way each time.
        by_name: dict[str, list[int]] = {}
        for (n, _, _), d in zip(steps, row[1]):
            by_name.setdefault(n, []).append(d)
        repeated = [ds for ds in by_name.values() if len(ds) > 1]
        inconsistent = sum(len(set(ds)) > 1 for ds in repeated)
        consistent_nonzero = sum(len(set(ds)) == 1 and ds[0] != 0 for ds in repeated)
        return inconsistent, -consistent_nonzero, max(abs(d) for d in row[1]), row[0]

    return sorted(rows, key=key)


def press_table(
    steps: list[tuple[str, dict[int, int], dict[int, int]]],
    noise: NoiseFilter,
    cap: int = 150,
    labels: dict[int, str] | None = None,
) -> str:
    """Header of press names, then one line per byte: its signed change (0 = none) under each press."""
    labels = labels or {}
    rows = press_rows(steps, noise)
    names = [n for n, _, _ in steps]
    lines = ["Presses in order: " + ", ".join(names)]
    for addr, deltas in rows[:cap]:
        cells = " | ".join(f"{n} {d:+d}" if d else f"{n} 0" for n, d in zip(names, deltas))
        lines.append(f"{labels.get(addr, f'0x{addr:04X}')}: {cells}")
    if len(rows) > cap:
        lines.append(f"… and {len(rows) - cap} more")
    return "\n".join(lines)
