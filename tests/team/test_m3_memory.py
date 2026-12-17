"""Team tests for M3 (ContextManager: enforce & recall)."""

from agentos.kernel.syscalls import Err, Ok
from _helpers import events, make_kernel


def _add_msgs(pcb, contents):
    pcb.messages += [{"role": "tool", "content": c} for c in contents]


def test_m3_unlimited_capacity_is_noop_and_tracks_max(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=None, system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    _add_msgs(p, ["one two three", "four five six"])

    k.memory.enforce(p, k)

    assert len(p.messages) == 4
    assert p.swap == []
    assert p.evictions == 0
    assert events(k, "EVICT") == []
    assert p.max_context_tokens == 8


def test_m3_fifo_does_not_evict_when_within_capacity(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=10, system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    _add_msgs(p, ["one two three", "four five"])  # total = 1 + 1 + 3 + 2 = 7 <= 10

    k.memory.enforce(p, k)

    assert len(p.messages) == 4
    assert p.swap == []
    assert p.evictions == 0
    assert p.max_context_tokens == 7


def test_m3_pinned_messages_never_evicted(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=1, system_prompt="sys prompt here")
    k.spawn("a", "long goal here", [])
    p = k.find("a")
    _add_msgs(p, ["m1 m1", "m2 m2"])

    k.memory.enforce(p, k)

    assert [m["content"] for m in p.messages] == ["sys prompt here", "long goal here"]
    assert [m["content"] for m in p.swap] == ["m1 m1", "m2 m2"]
    assert p.evictions == 2
    ev = events(k, "EVICT")
    assert len(ev) == 2
    assert [e["tokens"] for e in ev] == [8, 6]
    assert all(e["policy"] == "fifo" for e in ev)
    assert p.max_context_tokens == 6


def test_m3_summarize_merges_two_long_messages(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=20, context_policy="summarize", system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    m1 = " ".join(f"a{i}" for i in range(12))  # 12 tokens
    m2 = " ".join(f"b{i}" for i in range(12))  # 12 tokens
    _add_msgs(p, [m1, m2])  # total = 1 + 1 + 12 + 12 = 26 > 20

    k.memory.enforce(p, k)

    # Summary: "[summary] a0..a5 | b0..b5" -> 1 + 6 + 1 + 6 = 14 tokens (< 24)
    # Total after 1 step: 1 + 1 + 14 = 16 <= 20
    assert len(p.messages) == 3
    assert p.messages[2]["summary"] is True
    assert p.messages[2]["role"] == "system"
    assert [m["content"] for m in p.swap] == [m1, m2]
    assert p.evictions == 1
    ev = events(k, "EVICT")
    assert len(ev) == 1
    assert ev[0]["policy"] == "summarize"
    assert ev[0]["tokens"] == 16
    assert p.max_context_tokens == 16


def test_m3_summarize_falls_back_to_fifo_when_not_smaller(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=4, context_policy="summarize", system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    # Two short messages: 2 + 2 = 4 tokens; summary "[summary] a1 a2 | b1 b2" is 6 tokens (not smaller!)
    _add_msgs(p, ["a1 a2", "b1 b2"])  # total = 1 + 1 + 2 + 2 = 6 > 4

    k.memory.enforce(p, k)

    assert [m["content"] for m in p.messages] == ["sys", "goal", "b1 b2"]
    assert [m["content"] for m in p.swap] == ["a1 a2"]
    assert p.evictions == 1
    ev = events(k, "EVICT")
    assert len(ev) == 1
    assert ev[0]["policy"] == "summarize"
    assert ev[0]["tokens"] == 4


def test_m3_summarize_falls_back_to_fifo_with_single_unpinned(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=3, context_policy="summarize", system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    _add_msgs(p, ["one two three four"])  # total = 6 > 3, only 1 unpinned

    k.memory.enforce(p, k)

    assert [m["content"] for m in p.messages] == ["sys", "goal"]
    assert [m["content"] for m in p.swap] == ["one two three four"]
    assert p.evictions == 1
    assert events(k, "EVICT")[0]["policy"] == "summarize"


def test_m3_max_context_tokens_keeps_peak(tmp_path):
    k = make_kernel(tmp_path, {}, context_tokens=10, system_prompt="sys")
    k.spawn("a", "goal", [])
    p = k.find("a")
    _add_msgs(p, ["w1 w2 w3 w4 w5 w6"])  # total = 8
    k.memory.enforce(p, k)
    assert p.max_context_tokens == 8

    # Evict down to a smaller size (2 tokens); peak must remain 8
    k.memory.capacity = 2
    k.memory.enforce(p, k)
    assert p.max_context_tokens == 8


def test_m3_recall_bad_argument(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("a", "goal", [])
    p = k.find("a")
    p.swap = [{"role": "tool", "content": "one"}]

    for bad_k in (0, -1, -10):
        res = k.memory.recall(p, bad_k, k)
        assert isinstance(res, Err)
        assert res.error == "bad_argument"

    assert len(p.swap) == 1
    assert p.page_faults == 0
    assert events(k, "PAGE_FAULT") == []


def test_m3_recall_empty_swap_and_more_than_available(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("a", "goal", [])
    p = k.find("a")

    # Empty swap still counts a page fault and returns empty list
    res_empty = k.memory.recall(p, 2, k)
    assert res_empty == Ok({"recalled": []})
    assert p.page_faults == 1
    assert events(k, "PAGE_FAULT")[-1]["returned"] == 0

    # k larger than swap size returns all items oldest first and empties swap
    p.swap = [{"role": "tool", "content": c} for c in ("first", "second")]
    res_all = k.memory.recall(p, 5, k)
    assert res_all == Ok({"recalled": ["first", "second"]})
    assert p.swap == []
    assert p.page_faults == 2
    pf = events(k, "PAGE_FAULT")[-1]
    assert pf["k"] == 5 and pf["returned"] == 2


def test_m3_recall_removes_most_recent_and_preserves_remaining_swap(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("a", "goal", [])
    p = k.find("a")
    p.swap = [{"role": "tool", "content": c} for c in ("m1", "m2", "m3", "m4")]

    res = k.memory.recall(p, 2, k)
    assert res == Ok({"recalled": ["m3", "m4"]})
    assert [m["content"] for m in p.swap] == ["m1", "m2"]
    assert p.page_faults == 1
