import pytest

from pimlo.memory import (
    ByteChange,
    NoiseFilter,
    Snapshot,
    diff_memory,
    format_changes,
    snapshot_memory,
)


def test_snapshot_reads_each_region():
    mem = {a: a & 0xFF for a in range(0xC000, 0xE000)} | {a: 7 for a in range(0xFF80, 0xFFFF)}
    read = lambda addr, n: bytes(mem[addr + i] for i in range(n))  # noqa: E731
    snap = snapshot_memory(read, [(0xC000, 0x2000), (0xFF80, 0x7F)])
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


def test_noise_filter_idle_pairs():
    idle = []
    for i in range(20):
        before = {1: 0, 2: 0, 3: 0, 4: 0}
        after = {1: 0, 2: 0, 3: 0, 4: 0}
        if i < 3:
            after[1] = 1  # changes in 3 pairs
        if i < 2:
            after[2] = 1  # changes in 2 pairs
        if i < 5:
            after[4] = 1  # changes in 5 pairs...
            if i < 4:
                del after[4]  # ...but missing from `after` in 4 of them: counts once
        idle.append((before, after))
    f = NoiseFilter()
    f.observe_idle(idle)
    assert f.is_noise(1) and not f.is_noise(2) and not f.is_noise(3) and not f.is_noise(4)
    assert not f.is_noise(99)


def test_noise_filter_rules_combine():
    f = NoiseFilter()
    f.observe([{1: i} for i in range(10)])  # byte 1 changes in every turn snapshot pair
    assert f.is_noise(1)

    f.observe_idle([({2: 0}, {2: 1})] * 3)  # byte 2 changes in 3 idle pairs, no turn snapshots
    assert f.is_noise(2)

    values = [0, 1, 1, 2, 2, 2, 3, 3, 3, 3, 4]  # 4 changes in 10 pairs = 40%
    f.observe([{3: v} for v in values])
    assert not f.is_noise(3)  # no idle changes: a byte that moves only when pressed


def test_noise_filter_idle_min_param():
    f = NoiseFilter(idle_min=1)
    f.observe_idle([({5: 0}, {5: 1})])
    assert f.is_noise(5)


def test_format_changes_cap_and_labels():
    ch = [ByteChange(0xD362, 5, 6), ByteChange(0xD361, 3, 4)]
    assert format_changes(ch, digits=4).splitlines()[0] == "0xD361: 3 → 4"
    assert format_changes(ch, labels={0xD362: "m0417"}, digits=4).splitlines()[1] == "m0417: 5 → 6"
    out = format_changes([ByteChange(a, 0, 1) for a in range(5)], cap=2, digits=4).splitlines()
    assert out == [
        "5 bytes changed, too many to list one by one.",
        "The 1 most isolated of the 5 (fewest changed bytes close by), by address:",
        "0x0000: 0 → 1",
    ]
    assert format_changes([ByteChange(0xFF0010, 1, 2)], digits=6) == "0xFF0010: 1 → 2"
    assert format_changes([ByteChange(0x12, 1, 2)], digits=4) == "0x0012: 1 → 2"


def test_format_changes_at_cap_is_the_plain_list():
    ch = [ByteChange(0xFF0000 + 16 * i, i, i + 1) for i in range(80)]
    expected = "\n".join(f"0x{0xFF0000 + 16 * i:06X}: {i} → {i + 1}" for i in range(80))
    assert format_changes(ch, cap=80, digits=6) == expected


def test_format_changes_summarises_a_flood():
    ch = [ByteChange(0xFF1000 + i, 0, 1) for i in range(100)]
    ch += [ByteChange(0xFF3000 + 2 * i, 0, 1) for i in range(20)]
    ch += [ByteChange(0xFF8000 + 16 * i, i, i + 1) for i in range(50)]
    ch += [ByteChange(0xFFF000 + i, 5, 6) for i in range(3)]
    lines = format_changes(ch, cap=80, digits=6).splitlines()
    assert lines[:3] == [
        "173 bytes changed, too many to list one by one.",
        "120 of them are in 2 blocks of 8 or more changed bytes close together; "
        "largest: 0xFF1000-0xFF1063 (100), 0xFF3000-0xFF3026 (20)",
        "The 40 most isolated of the other 53 (fewest changed bytes close by), by address:",
    ]
    assert lines[3:] == [f"0x{0xFF8000 + 16 * i:06X}: {i} → {i + 1}" for i in range(40)]
    assert len(lines) == 43


def test_format_changes_rest_fits():
    ch = [ByteChange(0x1000 + i, 0, 1) for i in range(90)] + [ByteChange(0x2000, 0, 1), ByteChange(0x3000, 0, 1)]
    assert format_changes(ch, cap=80, digits=4).splitlines() == [
        "92 bytes changed, too many to list one by one.",
        "90 of them are in 1 block of 8 or more changed bytes close together; largest: 0x1000-0x1059 (90)",
        "The other 2, by address:",
        "0x2000: 0 → 1",
        "0x3000: 0 → 1",
    ]


def test_format_changes_block_gap_is_two_unchanged_bytes():
    close = [ByteChange(0x10 + 3 * i, 0, 1) for i in range(8)]  # gap of 2 unchanged bytes: one block
    apart = [ByteChange(0x100 + 4 * i, 0, 1) for i in range(8)]  # gap of 3: eight singletons
    singles = [ByteChange(0x1000 + 16 * i, 0, 1) for i in range(70)]
    out = format_changes(close + apart + singles, cap=80, digits=4).splitlines()
    assert out[1].startswith("8 of them are in 1 block")
    assert "0x0010-0x0025 (8)" in out[1]


def test_press_table():
    from pimlo.memory import NoiseFilter, press_table

    steps = [
        ("RIGHT", {1: 255, 2: 0, 3: 9, 4: 0, 5: 7}, {1: 0, 2: 255, 3: 10, 4: 1, 5: 8}),
        ("LEFT", {1: 0, 2: 0, 3: 9, 4: 0, 5: 7}, {1: 0, 2: 0, 3: 9, 4: 1, 5: 8}),
        ("A+B", {1: 0, 2: 0, 3: 9, 4: 0, 5: 7}, {1: 0, 2: 0, 3: 9, 4: 1, 5: 8}),
    ]
    nf = NoiseFilter()
    nf.observe([{5: 0}, {5: 1}])  # 5 is idle noise
    out = press_table(steps, nf).split("\n")
    assert out[0] == "Presses in order: RIGHT, LEFT, A+B"
    # 4 changed under every press -> dropped; 5 noise -> dropped; no repeats, so by |delta| then address
    assert out[1:] == [
        "0x0001: RIGHT +1 | LEFT 0 | A+B 0",
        "0x0002: RIGHT -1 | LEFT 0 | A+B 0",
        "0x0003: RIGHT +1 | LEFT 0 | A+B 0",
    ]
    capped = press_table(steps, nf, cap=1, labels={1: "m0001"}).split("\n")
    assert capped[1:] == ["m0001: RIGHT +1 | LEFT 0 | A+B 0", "… and 2 more"]


def test_press_table_ranks_consistent_bytes_first():
    from pimlo.memory import NoiseFilter, press_table

    def step(name, d1, d2, d3):  # bytes 1..3 start at 10 and move by the given deltas
        return (name, {1: 10, 2: 10, 3: 10, 9: 0}, {1: 10 + d1, 2: 10 + d2, 3: 10 + d3, 9: 0})

    steps = [step("RIGHT", 1, 0, 1), step("RIGHT", 1, 0, 0), step("LEFT", -1, 0, 0), step("LEFT", -1, 1, 0), step("A", 0, 0, 0)]
    lines = press_table(steps, NoiseFilter()).split("\n")[1:]
    # 1: consistent under both buttons; 2: changed once (RIGHT 0,0 ok; LEFT 0,+1 inconsistent); 3: RIGHT inconsistent
    assert [l[:6] for l in lines] == ["0x0001", "0x0002", "0x0003"]


def _fake_read(start, n):
    return bytes(range(start % 256, start % 256 + n))


def test_snapshot_is_read_only_mapping():
    snap = snapshot_memory(_fake_read, [(0x10, 3), (0x7E0000, 2)])
    assert snap[0x11] == 0x11
    assert 0x7E0001 in snap and 0x13 not in snap and "x" not in snap
    assert len(snap) == 5
    assert list(snap) == [0x10, 0x11, 0x12, 0x7E0000, 0x7E0001]
    assert snap == {0x10: 0x10, 0x11: 0x11, 0x12: 0x12, 0x7E0000: 0, 0x7E0001: 1}
    assert snap.get(0x99) is None
    with pytest.raises(KeyError):
        snap[0x99]
    with pytest.raises(TypeError):
        snap[0x10] = 1  # type: ignore[index]


def test_snapshot_copies_its_bytes():
    buf = bytearray(b"\x01\x02")
    snap = snapshot_memory(lambda start, n: buf, [(0x20, 2)])
    buf[0] = 99
    assert snap[0x20] == 1


def test_diff_memory_accepts_snapshots():
    before = Snapshot([(0x10, b"\x01\x02")])
    after = Snapshot([(0x10, b"\x01\x05")])
    assert diff_memory(before, after) == [ByteChange(0x11, 2, 5)]
    assert diff_memory(before, {0x10: 1, 0x11: 9}) == [ByteChange(0x11, 2, 9)]
    assert diff_memory({0x10: 1, 0x11: 9}, before) == [ByteChange(0x11, 9, 2)]


def test_empty_regions_give_empty_snapshot():
    assert len(snapshot_memory(_fake_read, [])) == 0
