"""Team tests for M4 (IPC, locks, deadlock).

Two kinds of test:
  - unit tests call kernel.ipc directly on spawned agents; when a test needs an
    agent to be waiting, it puts it in the state the kernel would (BLOCKED +
    blocked_on), exactly as Kernel.step does after a Block result;
  - end-to-end tests run scripted agents through the whole kernel.
"""

from _helpers import make_kernel, send, RECV, acq, rel, txt, tool_results, events

from agentos.kernel.process import State
from agentos.kernel.syscalls import Ok, Err, Block
from agentos.kernel.ipc import MAILBOX_CAPACITY


def kernel_with(tmp_path, *names, caps=("ipc", "lock")):
    k = make_kernel(tmp_path, {})
    for n in names:
        k.spawn(n, "g", list(caps))
        k.find(n).state = State.READY
    return k


def block(k, name, on):
    """Put an agent in the state Kernel.step leaves it in after a Block."""
    p = k.find(name)
    p.state, p.blocked_on, p.blocked_since = State.BLOCKED, on, k.clock
    return p


# ------------------------------------------------------------------ send / recv

def test_send_unknown_agent(tmp_path):
    k = kernel_with(tmp_path, "a")
    assert k.ipc.send(k.find("a"), "ghost", "hi") == Err("no_such_agent")


def test_send_to_terminated_agent(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    k.find("b").state = State.TERMINATED
    assert k.ipc.send(k.find("a"), "b", "hi") == Err("receiver_exited")
    assert len(k.ipc.mailboxes["b"]) == 0


def test_send_queues_and_recv_is_fifo(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    a, b = k.find("a"), k.find("b")
    assert k.ipc.send(a, "b", "1") == Ok({"sent": True})
    assert k.ipc.send(a, "b", "2") == Ok({"sent": True})
    assert k.ipc.recv(b) == Ok({"from": "a", "text": "1"})
    assert k.ipc.recv(b) == Ok({"from": "a", "text": "2"})


def test_recv_empty_blocks(tmp_path):
    k = kernel_with(tmp_path, "a")
    assert k.ipc.recv(k.find("a")) == Block("recv")


def test_send_wakes_blocked_receiver_without_queueing(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    b = block(k, "b", "recv")
    assert k.ipc.send(k.find("a"), "b", "hello") == Ok({"sent": True})
    assert b.state == State.READY and b.blocked_on is None
    assert len(k.ipc.mailboxes["b"]) == 0
    assert tool_results(b)[-1] == {"ok": True, "result": {"from": "a", "text": "hello"}}


def test_send_to_agent_blocked_on_a_lock_is_queued(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    b = block(k, "b", "lock:L")
    k.ipc.send(k.find("a"), "b", "later")
    assert b.state == State.BLOCKED                 # a message must not wake a lock waiter
    assert list(k.ipc.mailboxes["b"]) == [{"from": "a", "text": "later"}]


def test_mailbox_capacity(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    a = k.find("a")
    for i in range(MAILBOX_CAPACITY):
        assert k.ipc.send(a, "b", str(i)) == Ok({"sent": True})
    assert k.ipc.send(a, "b", "overflow") == Err("mailbox_full")
    assert len(k.ipc.mailboxes["b"]) == MAILBOX_CAPACITY
    k.ipc.recv(k.find("b"))                         # one slot frees up
    assert k.ipc.send(a, "b", "fits now") == Ok({"sent": True})


# ------------------------------------------------------------------ locks

def test_acquire_free_lock(tmp_path):
    k = kernel_with(tmp_path, "a")
    a = k.find("a")
    assert k.ipc.acquire(a, "L") == Ok({"acquired": "L"})
    assert k.ipc.lock_owner["L"] == a.pid and a.locks_held == ["L"]


def test_reacquire_own_lock_is_ok_and_not_duplicated(tmp_path):
    k = kernel_with(tmp_path, "a")
    a = k.find("a")
    k.ipc.acquire(a, "L")
    assert k.ipc.acquire(a, "L") == Ok({"acquired": "L"})
    assert a.locks_held == ["L"]


def test_acquire_held_lock_blocks_and_queues_fifo(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a, b, c = k.find("a"), k.find("b"), k.find("c")
    k.ipc.acquire(a, "L")
    assert k.ipc.acquire(b, "L") == Block("lock:L")
    assert k.ipc.acquire(c, "L") == Block("lock:L")
    assert list(k.ipc.lock_waiters["L"]) == [b.pid, c.pid]


def test_release_by_non_owner(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    assert k.ipc.release(k.find("a"), "L") == Err("not_owner")     # nobody holds it
    k.ipc.acquire(k.find("a"), "L")
    assert k.ipc.release(k.find("b"), "L") == Err("not_owner")     # someone else holds it
    assert k.ipc.lock_owner["L"] == k.find("a").pid


def test_release_without_waiters_frees_the_lock(tmp_path):
    k = kernel_with(tmp_path, "a", "b")
    a, b = k.find("a"), k.find("b")
    k.ipc.acquire(a, "L")
    assert k.ipc.release(a, "L") == Ok({"released": "L"})
    assert "L" not in k.ipc.lock_owner and a.locks_held == []
    assert k.ipc.acquire(b, "L") == Ok({"acquired": "L"})


def test_release_hands_over_to_longest_waiter(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a = k.find("a")
    k.ipc.acquire(a, "L")
    for n in ("b", "c"):
        k.ipc.acquire(k.find(n), "L")
        block(k, n, "lock:L")
    b, c = k.find("b"), k.find("c")
    assert k.ipc.release(a, "L") == Ok({"released": "L"})
    assert k.ipc.lock_owner["L"] == b.pid and b.locks_held == ["L"]
    assert b.state == State.READY and c.state == State.BLOCKED
    assert tool_results(b)[-1] == {"ok": True, "result": {"acquired": "L"}}
    assert list(k.ipc.lock_waiters["L"]) == [c.pid]


def test_release_all_frees_locks_and_leaves_queues(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a, b, c = k.find("a"), k.find("b"), k.find("c")
    k.ipc.acquire(a, "L")
    k.ipc.acquire(a, "M")
    k.ipc.acquire(b, "N")
    k.ipc.acquire(c, "L"); block(k, "c", "lock:L")
    k.ipc.acquire(a, "N"); block(k, "a", "lock:N")  # a also waits for N
    a.state = State.TERMINATED
    k.ipc.release_all(a)
    assert a.locks_held == []
    assert k.ipc.lock_owner == {"L": c.pid, "N": b.pid}            # L handed to c, M freed
    assert c.state == State.READY
    assert all(a.pid not in q for q in k.ipc.lock_waiters.values())


def test_exited_waiter_is_skipped_on_handover(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a, b, c = k.find("a"), k.find("b"), k.find("c")
    k.ipc.acquire(a, "L")
    k.ipc.acquire(b, "L"); block(k, "b", "lock:L")
    k.ipc.acquire(c, "L"); block(k, "c", "lock:L")
    k.terminate(b, "killed_deadlock")                # kernel calls release_all(b)
    k.ipc.release(a, "L")
    assert k.ipc.lock_owner["L"] == c.pid and c.state == State.READY


# ------------------------------------------------------------------ deadlock

def test_wait_for_graph_only_lock_waiters(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a, b, c = k.find("a"), k.find("b"), k.find("c")
    k.ipc.acquire(a, "L")
    k.ipc.acquire(b, "L"); block(k, "b", "lock:L")
    block(k, "c", "recv")                            # recv waiters are not edges
    assert k.ipc.wait_for_graph() == {b.pid: a.pid}


def test_no_deadlock_on_a_chain(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c")
    a, b, c = k.find("a"), k.find("b"), k.find("c")
    k.ipc.acquire(a, "L"); k.ipc.acquire(b, "M")
    k.ipc.acquire(b, "L"); block(k, "b", "lock:L")   # b -> a
    k.ipc.acquire(c, "M"); block(k, "c", "lock:M")   # c -> b, a runs: no cycle
    assert k.ipc.find_deadlock() is None


def test_find_three_agent_cycle_and_ignore_tail(tmp_path):
    k = kernel_with(tmp_path, "a", "b", "c", "d")
    a, b, c, d = (k.find(n) for n in "abcd")
    k.ipc.acquire(a, "A"); k.ipc.acquire(b, "B"); k.ipc.acquire(c, "C")
    k.ipc.acquire(a, "B"); block(k, "a", "lock:B")   # a -> b
    k.ipc.acquire(b, "C"); block(k, "b", "lock:C")   # b -> c
    k.ipc.acquire(c, "A"); block(k, "c", "lock:A")   # c -> a  (cycle)
    k.ipc.acquire(d, "A"); block(k, "d", "lock:A")   # d -> a  (a tail into the cycle)
    cycle = k.ipc.find_deadlock()
    assert sorted(cycle) == [a.pid, b.pid, c.pid]
    assert d.pid not in cycle


def test_choose_victim_lowest_priority_then_youngest(tmp_path):
    k = make_kernel(tmp_path, {})
    for n, prio in (("a", 1), ("b", 0), ("c", 0)):
        k.spawn(n, "g", ["lock"], priority=prio)
    a, b, c = (k.find(n) for n in "abc")
    assert k.ipc.choose_victim([a.pid, b.pid, c.pid]) == c.pid   # b, c tie on 0 -> higher pid
    assert k.ipc.choose_victim([a.pid, b.pid]) == b.pid
    assert k.ipc.choose_victim([a.pid]) == a.pid


# ------------------------------------------------------------------ end to end

def test_e2e_consumer_waits_then_gets_messages_in_order(tmp_path):
    k = make_kernel(tmp_path, {"p": [send("c", "x"), send("c", "y"), txt()], "c": [RECV, RECV, txt()]})
    k.spawn("c", "g", ["ipc"])                       # FCFS: c runs first and blocks on recv
    k.spawn("p", "g", ["ipc"])
    k.run()
    c = k.find("c")
    assert [r["result"]["text"] for r in tool_results(c)] == ["x", "y"]
    assert c.exit_reason == "done" and len(events(k, "BLOCK", "c")) == 1


def test_e2e_lock_handover_order(tmp_path):
    k = make_kernel(tmp_path, {"a": [acq("L"), rel("L"), txt()],
                               "b": [acq("L"), rel("L"), txt()],
                               "c": [acq("L"), rel("L"), txt()]}, scheduler="rr", quantum=1)
    for n in "abc":
        k.spawn(n, "g", ["lock"])
    k.run()
    assert all(k.find(n).exit_reason == "done" for n in "abc")
    woken = [e["agent"] for e in events(k, "WAKE")]
    assert woken == ["b", "c"]                       # FIFO hand-over
    assert k.ipc.lock_owner == {}


def test_e2e_deadlock_victim_by_priority(tmp_path):
    k = make_kernel(tmp_path, {"alpha": [acq("A"), acq("B"), rel("B"), rel("A"), txt()],
                               "beta": [acq("B"), acq("A"), rel("A"), rel("B"), txt()]},
                    scheduler="rr", quantum=1)
    k.spawn("alpha", "g", ["lock"], priority=0)      # lower priority: alpha dies even though older
    k.spawn("beta", "g", ["lock"], priority=5)
    k.run()
    assert k.find("alpha").exit_reason == "killed_deadlock"
    assert k.find("beta").exit_reason == "done"
    (d,) = events(k, "DEADLOCK")
    assert d["victim"] == "alpha" and sorted(d["cycle"]) == ["alpha", "beta"]


def test_e2e_receiver_exits_before_send(tmp_path):
    k = make_kernel(tmp_path, {"c": [txt()], "p": [send("c", "late"), txt()]})
    k.spawn("c", "g", ["ipc"])
    k.spawn("p", "g", ["ipc"])
    k.run()
    assert tool_results(k.find("p"))[0] == {"ok": False, "error": "receiver_exited"}
