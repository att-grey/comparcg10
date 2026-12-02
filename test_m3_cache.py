"""Tests for M3 Part 1, the cache core (cache_setup, access_cache, translate).

Run with:  python -m pytest test_m3_cache.py -v
"""

import importlib
import math
from pathlib import Path

import pytest

import vmcachesim

HERE = Path(__file__).parent
BIG = str(HERE / "A-9_new_trunk.trc")
TINY = str(HERE / "TinyTrace.trc")
TEST = str(HERE / "TestTrace.trc")


class Args:
    def __init__(self, s=1024, b=16, a=2, r="RR", p=1024, u=50.0, n=1000, f=None):
        self.s, self.b, self.a, self.r = s, b, a, r
        self.p, self.u, self.n = p, u, n
        self.f = f if f is not None else [TINY]


def fresh(**kw):
    """Reload the module so the cache and vm dicts start empty."""
    m = importlib.reload(vmcachesim)
    args = Args(**kw)
    cache = m.cache_calc(args)
    m.cache_setup(args, cache)
    return m, args, cache


# --------------------------------------------------------------------------
# Physical addresses
# --------------------------------------------------------------------------

def test_physical_address_keeps_the_page_offset():
    m = importlib.reload(vmcachesim)
    assert m.physical_address(0x123, 0xABCDEF) == 0x123DEF
    assert m.physical_address(0, 0xFFF) == 0xFFF
    assert m.physical_address(7, 0x1000) == 7 << 12


@pytest.mark.parametrize("vaddr", [0, 0xFFF, 0x1000, 0x010C428C, 0x7FFE0300])
def test_translate_returns_an_address_not_a_word(vaddr):
    m, args, _ = fresh()
    mem = m.memory_calc(args)
    m.vm_setup(mem, 1)
    phys = m.translate(0, vaddr)
    assert isinstance(phys, int)
    # the offset inside the page must survive translation untouched
    assert phys & 0xFFF == vaddr & 0xFFF


def test_same_virtual_page_translates_to_the_same_frame():
    m, args, _ = fresh()
    m.vm_setup(m.memory_calc(args), 1)
    first = m.translate(0, 0x5000)
    second = m.translate(0, 0x5ABC)
    assert first >> 12 == second >> 12


# --------------------------------------------------------------------------
# cache_setup
# --------------------------------------------------------------------------

@pytest.mark.parametrize("s,b,a", [(8, 4, 1), (1024, 16, 2), (512, 64, 16), (8192, 32, 8)])
def test_cache_is_built_with_the_right_shape(s, b, a):
    m, args, cache = fresh(s=s, b=b, a=a)
    assert len(m.cache_state["valid"]) == cache["rows"]
    assert all(len(row) == a for row in m.cache_state["valid"])
    assert len(m.cache_state["tag"]) == cache["rows"]
    assert cache["rows"] * a == cache["total_blocks"]


def test_every_block_starts_invalid():
    m, _, _ = fresh()
    assert not any(any(row) for row in m.cache_state["valid"])


def test_counters_start_at_zero():
    m, _, _ = fresh()
    stats = m.cache_stats()
    assert all(value == 0 for value in stats.values())


@pytest.mark.parametrize("b,expected", [(4, 4), (8, 8), (16, 16), (32, 32), (64, 64)])
def test_miss_cost_is_four_cycles_per_four_bytes(b, expected):
    m, _, _ = fresh(s=1024, b=b, a=1)
    assert m.cache_state["miss_cycles"] == 4 * math.ceil(b / 4)
    assert m.cache_state["miss_cycles"] == expected


# --------------------------------------------------------------------------
# Hits, compulsory misses, conflict misses
# --------------------------------------------------------------------------

def test_first_touch_is_a_compulsory_miss_and_second_is_a_hit():
    m, _, _ = fresh(s=1024, b=16, a=2)
    m.access_cache(0, 4)
    assert m.cache_stats()["compulsory"] == 1
    m.access_cache(0, 4)
    stats = m.cache_stats()
    assert stats["hits"] == 1
    assert stats["compulsory"] == 1
    assert stats["conflict"] == 0


def test_filling_a_row_then_a_new_tag_is_a_conflict_miss():
    # direct mapped, 8 rows of 4-byte blocks: addresses 32 apart share row 0
    m, _, cache = fresh(s=8, b=4, a=1)
    rows = cache["rows"]
    stride = rows * 4
    m.access_cache(0, 1)              # compulsory, row 0
    m.access_cache(stride, 1)         # same row, different tag
    stats = m.cache_stats()
    assert stats["compulsory"] == 1
    assert stats["conflict"] == 1


def test_a_row_holds_as_many_tags_as_it_has_ways():
    m, _, cache = fresh(s=8, b=4, a=4)
    stride = cache["rows"] * 4
    for i in range(4):                # fill all four ways of row 0
        m.access_cache(i * stride, 1)
    assert m.cache_stats()["compulsory"] == 4
    assert m.cache_stats()["conflict"] == 0
    for i in range(4):                # all four should still be resident
        m.access_cache(i * stride, 1)
    assert m.cache_stats()["hits"] == 4
    m.access_cache(4 * stride, 1)     # a fifth tag forces an eviction
    assert m.cache_stats()["conflict"] == 1


def test_accesses_always_equal_hits_plus_both_miss_kinds():
    m, _, _ = fresh(s=8, b=4, a=2)
    for addr in range(0, 4096, 3):
        m.access_cache(addr, 5)
    stats = m.cache_stats()
    assert stats["hits"] + stats["compulsory"] + stats["conflict"] == stats["accesses"]


# --------------------------------------------------------------------------
# Cycles
# --------------------------------------------------------------------------

def test_a_hit_costs_one_cycle():
    m, _, _ = fresh(s=1024, b=16, a=2)
    m.access_cache(0, 4)
    before = m.cache_stats()["cycles"]
    returned = m.access_cache(0, 4)
    assert returned == 1
    assert m.cache_stats()["cycles"] == before + 1


@pytest.mark.parametrize("b", [4, 8, 16, 32, 64])
def test_a_miss_costs_four_cycles_per_four_bytes(b):
    m, _, _ = fresh(s=1024, b=b, a=1)
    returned = m.access_cache(0, 1)
    assert returned == 4 * math.ceil(b / 4)


def test_returned_cycles_match_what_the_counter_moved_by():
    m, _, _ = fresh(s=8, b=8, a=2)
    for addr in (0, 64, 128, 0, 7, 4096):
        before = m.cache_stats()["cycles"]
        returned = m.access_cache(addr, 6)
        assert m.cache_stats()["cycles"] - before == returned


# --------------------------------------------------------------------------
# Accesses that straddle block boundaries
# --------------------------------------------------------------------------

def test_an_access_inside_one_block_is_a_single_row_access():
    m, _, _ = fresh(s=1024, b=16, a=2)
    m.access_cache(0, 16)
    assert m.cache_stats()["accesses"] == 1


def test_seven_bytes_over_a_boundary_touches_two_rows():
    # the case called out in the task list: 16-byte blocks, 7 bytes starting
    # at offset 12 run into the next block
    m, _, _ = fresh(s=1024, b=16, a=2)
    m.access_cache(12, 7)
    assert m.cache_stats()["accesses"] == 2


def test_an_access_spanning_several_blocks_counts_each_one():
    m, _, _ = fresh(s=1024, b=4, a=1)
    m.access_cache(2, 7)              # bytes 2..8 fall in blocks 0, 1 and 2
    assert m.cache_stats()["accesses"] == 3


@pytest.mark.parametrize("b", [4, 8, 16, 32, 64])
@pytest.mark.parametrize("num_bytes", [1, 4, 7, 16, 33])
def test_row_count_matches_the_blocks_the_bytes_cover(b, num_bytes):
    m, _, _ = fresh(s=1024, b=b, a=1)
    addr = 13
    expected = ((addr + num_bytes - 1) // b) - (addr // b) + 1
    m.access_cache(addr, num_bytes)
    assert m.cache_stats()["accesses"] == expected


def test_a_zero_length_access_does_nothing():
    m, _, _ = fresh()
    assert m.access_cache(0, 0) == 0
    assert m.cache_stats()["accesses"] == 0


# --------------------------------------------------------------------------
# Replacement
# --------------------------------------------------------------------------

def test_round_robin_cycles_through_the_ways():
    m, _, cache = fresh(s=8, b=4, a=4, r="RR")
    stride = cache["rows"] * 4
    for i in range(4):
        m.access_cache(i * stride, 1)
    start = m.cache_state["next_way"][0]
    for i in range(4, 8):             # four more evictions
        m.access_cache(i * stride, 1)
    assert m.cache_state["next_way"][0] == start
    assert m.cache_stats()["conflict"] == 4


def test_random_replacement_stays_inside_the_row():
    m, _, cache = fresh(s=8, b=4, a=4, r="RND")
    stride = cache["rows"] * 4
    for i in range(40):
        m.access_cache(i * stride, 1)
    assert all(len(row) == 4 for row in m.cache_state["tag"])
    stats = m.cache_stats()
    assert stats["compulsory"] + stats["conflict"] == 40


# --------------------------------------------------------------------------
# Wired into the simulation
# --------------------------------------------------------------------------

def simulate(**kw):
    m, args, cache = fresh(**kw)
    mem = m.memory_calc(args)
    traces = [m.parse_trace(f) for f in args.f]
    m.vm_setup(mem, len(traces))
    stats, _ = m.run_simulation(args, traces)
    return m, stats, traces


def test_the_simulation_touches_the_cache():
    m, stats, _ = simulate(f=[TINY])
    assert m.cache_stats()["accesses"] > 0


def test_every_translated_address_reaches_the_cache():
    m, stats, traces = simulate(f=[TINY, TEST], b=64)
    # with 64-byte blocks a 4-byte access rarely straddles, so the cache sees
    # at least one row per address and never fewer
    assert m.cache_stats()["accesses"] >= stats["mapped"]


def test_cache_invariant_holds_after_a_full_run():
    m, _, _ = simulate(f=[BIG], s=1024, b=16, a=2)
    stats = m.cache_stats()
    assert stats["hits"] + stats["compulsory"] + stats["conflict"] == stats["accesses"]
    assert stats["cycles"] >= stats["accesses"]


def test_a_bigger_cache_misses_less():
    _, _, _ = simulate(f=[BIG])
    small = simulate(f=[BIG], s=8, b=16, a=1)[0].cache_stats()
    large = simulate(f=[BIG], s=8192, b=16, a=1)[0].cache_stats()
    assert large["hits"] > small["hits"]


def test_compulsory_misses_never_exceed_the_block_count():
    m, _, _ = simulate(f=[BIG], s=1024, b=16, a=2)
    cache = m.cache_calc(Args(s=1024, b=16, a=2))
    assert m.cache_stats()["compulsory"] <= cache["total_blocks"]
