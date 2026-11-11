"""Generic memory watcher: snapshot RAM, diff snapshots, filter noisy bytes.

Knows nothing about any game. Which memory is readable comes from the emulator's Platform.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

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


IDLE_MIN = 3  # idle pairs that changed a byte before it is noise: 1-2 also hid cursor bytes (docs/measurements/2026-11-memory-noise.md)


class NoiseFilter:
    """Marks addresses that change on their own, not because of a press.

    An address is noise when it changed in more than `threshold` of the consecutive turn
    snapshot pairs, or in at least `idle_min` idle pairs (turn start to just before the first press).
    """

    def __init__(self, threshold: float = 0.5, idle_min: int = IDLE_MIN) -> None:
        self.threshold = threshold
        self.idle_min = idle_min
        self._changed: defaultdict[int, int] = defaultdict(int)
        self._pairs: defaultdict[int, int] = defaultdict(int)
        self._idle_changed: defaultdict[int, int] = defaultdict(int)

    def observe(self, snapshots: list[dict[int, int]]) -> None:
        for before, after in zip(snapshots, snapshots[1:]):
            for addr in before.keys() & after.keys():
                self._pairs[addr] += 1
                if before[addr] != after[addr]:
                    self._changed[addr] += 1

    def observe_idle(self, pairs: list[tuple[Mapping[int, int], Mapping[int, int]]]) -> None:
        """Count, per address, the idle pairs that changed it: (turn start, just before that turn's first press), when nothing was pressed."""
        for before, after in pairs:
            for addr in before.keys() & after.keys():
                if before[addr] != after[addr]:
                    self._idle_changed[addr] += 1

    def is_noise(self, address: int) -> bool:
        pairs = self._pairs.get(address, 0)
        rate_noise = pairs > 0 and self._changed[address] / pairs > self.threshold
        return rate_noise or self._idle_changed.get(address, 0) >= self.idle_min


BLOCK_GAP = 2  # unchanged bytes allowed between two changed bytes of one block (buffers hold runs of zeros)
BLOCK_MIN = 8  # changed bytes that make a block; a lone state byte rarely has 7 changed bytes this close
BLOCK_SHOWN = 3  # largest blocks named in a summary


def format_changes(
    changes: list[ByteChange], cap: int = 200, labels: dict[int, str] | None = None, *, digits: int
) -> str:
    """One line per change, sorted by address; past `cap` changes, a summary: the count, the largest blocks of changed bytes close together, and the `cap // 2` most isolated other bytes."""
    labels = labels or {}
    ordered = sorted(changes, key=lambda c: c.address)

    def name(c: ByteChange) -> str:
        return labels.get(c.address, f"0x{c.address:0{digits}X}")

    def line(c: ByteChange) -> str:
        return f"{name(c)}: {c.old} → {c.new}"

    if len(ordered) <= cap:
        return "\n".join(line(c) for c in ordered)

    regions: list[list[ByteChange]] = [[ordered[0]]]
    for prev, c in zip(ordered, ordered[1:]):
        if c.address - prev.address > BLOCK_GAP + 1:
            regions.append([])
        regions[-1].append(c)
    blocks = [r for r in regions if len(r) >= BLOCK_MIN]
    rest = [(c, len(r)) for r in regions if len(r) < BLOCK_MIN for c in r]

    lines = [f"{len(ordered)} bytes changed, too many to list one by one."]
    if blocks:
        total = sum(len(r) for r in blocks)
        largest = sorted(blocks, key=lambda r: (-len(r), r[0].address))[:BLOCK_SHOWN]
        spans = ", ".join(
            f"0x{r[0].address:0{digits}X}-0x{r[-1].address:0{digits}X} ({len(r)})" for r in largest
        )
        noun = "block" if len(blocks) == 1 else "blocks"
        lines.append(
            f"{total} of them are in {len(blocks)} {noun} of {BLOCK_MIN} or more changed bytes "
            f"close together; largest: {spans}"
        )
    shown = cap // 2
    other = "other " if blocks else ""
    if len(rest) <= shown:
        if rest:
            lines.append(f"The {other}{len(rest)}, by address:")
            lines.extend(line(c) for c, _ in rest)
    else:
        pick = sorted(rest, key=lambda cs: (cs[1], cs[0].address))[:shown]
        lines.append(
            f"The {shown} most isolated of the {other}{len(rest)} (fewest changed bytes close by), by address:"
        )
        lines.extend(line(c) for c, _ in sorted(pick, key=lambda cs: cs[0].address))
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
