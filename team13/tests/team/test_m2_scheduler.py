from types import SimpleNamespace
import pytest
from agentos.kernel.scheduler import (
    RoundRobin,
    PriorityScheduler,
    compute_metrics,
)


def make_pcb(
    pid,
    name,
    priority=0,
    arrival_ms=0,
    ready_since=0,
    start_ms=0,
    finish_ms=10,
    service_ms=5,
    blocked_ms=0,
):
    return SimpleNamespace(
        pid=pid,
        name=name,
        priority=priority,
        arrival_ms=arrival_ms,
        ready_since=ready_since,
        start_ms=start_ms,
        finish_ms=finish_ms,
        service_ms=service_ms,
        blocked_ms=blocked_ms,
    )


def test_rr_quantum_validation():
    with pytest.raises(ValueError):
        RoundRobin(quantum=0)
    with pytest.raises(ValueError):
        RoundRobin(quantum=-2)

    rr = RoundRobin(quantum=3)
    assert rr.quantum(make_pcb(1, "a")) == 3


def test_rr_pick_next_and_ties():
    rr = RoundRobin(quantum=2)
    p1 = make_pcb(pid=2, name="b", ready_since=10)
    p2 = make_pcb(pid=1, name="a", ready_since=10)
    p3 = make_pcb(pid=3, name="c", ready_since=5)

    # En erken ready_since kazanır
    assert rr.pick_next([p1, p2, p3], now_ms=15) is p3
    # ready_since eşitse küçük pid kazanır
    assert rr.pick_next([p1, p2], now_ms=15) is p2


def test_rr_empty_ready():
    rr = RoundRobin(quantum=2)
    assert rr.pick_next([], now_ms=0) is None


def test_priority_pick_next_and_ties():
    sched = PriorityScheduler()
    low = make_pcb(pid=1, name="low", priority=1, ready_since=0)
    high_late = make_pcb(pid=2, name="high_late", priority=5, ready_since=10)
    high_early_pid3 = make_pcb(pid=3, name="high_early_3", priority=5, ready_since=5)
    high_early_pid1 = make_pcb(pid=1, name="high_early_1", priority=5, ready_since=5)

    # En yüksek öncelik (5), eşitlikte en erken ready_since (5), yine eşitlikte en küçük pid (1)
    assert sched.pick_next([low, high_late, high_early_pid3, high_early_pid1], now_ms=20) is high_early_pid1
    assert sched.quantum(low) is None


def test_priority_empty_ready():
    sched = PriorityScheduler()
    assert sched.pick_next([], now_ms=0) is None


def test_compute_metrics_standard():
    # Agent A: arrival=10, start=10, finish=40, service=20, blocked=5
    # turnaround = 30, waiting = 30 - 20 - 5 = 5, response = 0
    a = make_pcb(1, "a", arrival_ms=10, start_ms=10, finish_ms=40, service_ms=20, blocked_ms=5)

    # Agent B: arrival=20, start=30, finish=60, service=15, blocked=0
    # turnaround = 40, waiting = 40 - 15 - 0 = 25, response = 10
    b = make_pcb(2, "b", arrival_ms=20, start_ms=30, finish_ms=60, service_ms=15, blocked_ms=0)

    m = compute_metrics([a, b], end_ms=60)

    assert m["per_agent"]["a"] == {"turnaround_ms": 30, "waiting_ms": 5, "response_ms": 0}
    assert m["per_agent"]["b"] == {"turnaround_ms": 40, "waiting_ms": 25, "response_ms": 10}
    assert m["avg_turnaround_ms"] == 35.0
    assert m["avg_waiting_ms"] == 15.0
    assert m["avg_response_ms"] == 5.0
    # makespan = 60 - 10 = 50 ms -> throughput = 2 / 0.05 = 40.0
    assert m["makespan_ms"] == 50
    assert m["throughput_per_s"] == pytest.approx(40.0)


def test_compute_metrics_edge_cases():
    # Boş liste
    empty = compute_metrics([], end_ms=0)
    assert empty["per_agent"] == {}
    assert empty["makespan_ms"] == 0
    assert empty["throughput_per_s"] == 0.0

    # makespan == 0 (sıfıra bölme olmamalı)
    p = make_pcb(1, "a", arrival_ms=10, start_ms=10, finish_ms=10, service_ms=0, blocked_ms=0)
    zero_span = compute_metrics([p], end_ms=10)
    assert zero_span["makespan_ms"] == 0
    assert zero_span["throughput_per_s"] == 0.0
