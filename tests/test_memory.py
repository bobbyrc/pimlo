from pimlo.memory import (
    REGIONS,
    ByteChange,
    NoiseFilter,
    diff_memory,
    format_changes,
    snapshot_memory,
)


def test_snapshot_reads_each_region():
    mem = {a: a & 0xFF for a in range(0xC000, 0xE000)} | {a: 7 for a in range(0xFF80, 0xFFFF)}
    read = lambda addr, n: bytes(mem[addr + i] for i in range(n))  # noqa: E731
    snap = snapshot_memory(read, REGIONS["GameBoy"])
    assert len(snap) == 0x2000 + 0x7F and snap[0xC001] == 1 and snap[0xFF80] == 7


def test_diff_lists_only_changes_sorted():
    assert diff_memory({1: 0, 2: 5, 3: 9}, {1: 0, 2: 6, 3: 8}) == [
        ByteChange(2, 5, 6),
        ByteChange(3, 9, 8),
    ]


def test_noise_filter_extremes():
    idle = [{1: i % 256, 2: 4} for i in range(10)]  # byte 1 changes every frame, byte 2 never
    f = NoiseFilter()
    f.observe(idle)
    assert f.is_noise(1) and not f.is_noise(2) and not f.is_noise(99)


def test_format_changes_cap_and_labels():
    ch = [ByteChange(0xD362, 5, 6), ByteChange(0xD361, 3, 4)]
    assert format_changes(ch).splitlines()[0] == "0xD361: 3 → 4"
    assert format_changes(ch, labels={0xD362: "m0417"}).splitlines()[1] == "m0417: 5 → 6"
    assert format_changes([ByteChange(a, 0, 1) for a in range(5)], cap=2).splitlines()[-1] == (
        "… and 3 more"
    )
