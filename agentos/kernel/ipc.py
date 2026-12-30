"""IPC, locks and deadlock handling (M4).

Kernel helpers you will need:
  kernel.find(name)        -> PCB or None (agents by name)
  kernel.procs             -> {pid: PCB}
  kernel.wake(pcb, result) -> unblock a BLOCKED agent; `result` (Ok/Err) is
                              delivered to it as the answer to its waiting call
  kernel.log(event, pcb, **data)
"""

from collections import defaultdict, deque

from .process import State
from .syscalls import Ok, Err, Block

MAILBOX_CAPACITY = 8


class IPC:  # INTERFACE
    def __init__(self, kernel):
        self.kernel = kernel
        self.mailboxes = defaultdict(deque)     # agent name -> deque of {"from", "text"}
        self.lock_owner = {}                    # lock name -> owner pid
        self.lock_waiters = defaultdict(deque)  # lock name -> deque of waiting pids (FIFO)

    # ------------------------------------------------------------ mailboxes

    def send(self, pcb, to, text):  # INTERFACE
        """Unknown agent -> Err("no_such_agent"); terminated -> Err("receiver_exited").
        If the receiver is BLOCKED on "recv", wake it with
        Ok({"from": pcb.name, "text": text}) instead of queueing.
        Otherwise a full mailbox (MAILBOX_CAPACITY) -> Err("mailbox_full"),
        else append. Success -> Ok({"sent": True})."""
        receiver = self.kernel.find(to)
        if receiver is None:
            return Err("no_such_agent")
        if receiver.state == State.TERMINATED:
            return Err("receiver_exited")

        message = {"from": pcb.name, "text": text}
        if receiver.state == State.BLOCKED and receiver.blocked_on == "recv":
            # The receiver is already waiting: hand the message over directly.
            # Its mailbox must be empty (it only blocks on an empty mailbox),
            # so FIFO order is kept.
            self.kernel.wake(receiver, Ok(message))
            return Ok({"sent": True})

        box = self.mailboxes[to]
        if len(box) >= MAILBOX_CAPACITY:
            return Err("mailbox_full")
        box.append(message)
        return Ok({"sent": True})

    def recv(self, pcb):  # INTERFACE
        """Oldest message -> Ok({"from": ..., "text": ...}); empty -> Block("recv")."""
        box = self.mailboxes[pcb.name]
        if box:
            return Ok(box.popleft())
        return Block("recv")

    # ------------------------------------------------------------ locks

    def acquire(self, pcb, name):  # INTERFACE
        """Free -> take it (owner = pcb.pid, add to pcb.locks_held), Ok({"acquired": name}).
        Already held by this agent -> Ok({"acquired": name}).
        Held by another -> add pcb.pid to the FIFO waiters and return Block("lock:" + name)."""
        owner = self.lock_owner.get(name)
        if owner is None:
            self.lock_owner[name] = pcb.pid
            pcb.locks_held.append(name)
            return Ok({"acquired": name})
        if owner == pcb.pid:
            return Ok({"acquired": name})          # re-acquire: no second entry in locks_held
        waiters = self.lock_waiters[name]
        if pcb.pid not in waiters:
            waiters.append(pcb.pid)
        return Block("lock:" + name)

    def release(self, pcb, name):  # INTERFACE
        """Not the owner -> Err("not_owner"). Otherwise remove it from
        pcb.locks_held and hand it to the longest waiter, if any (make it the
        owner, add to its locks_held, wake it with Ok({"acquired": name})).
        Success -> Ok({"released": name})."""
        if self.lock_owner.get(name) != pcb.pid:
            return Err("not_owner")
        if name in pcb.locks_held:
            pcb.locks_held.remove(name)

        waiters = self.lock_waiters.get(name)
        while waiters:
            nxt = self.kernel.procs.get(waiters.popleft())
            # Skip any pid that is no longer waiting for this lock.
            if nxt is None or nxt.state != State.BLOCKED or nxt.blocked_on != "lock:" + name:
                continue
            self.lock_owner[name] = nxt.pid
            nxt.locks_held.append(name)
            self.kernel.wake(nxt, Ok({"acquired": name}))
            break
        else:
            del self.lock_owner[name]              # nobody waits: the lock is free

        if name in self.lock_waiters and not self.lock_waiters[name]:
            del self.lock_waiters[name]
        return Ok({"released": name})

    def release_all(self, pcb):  # INTERFACE
        """Called by the kernel when an agent terminates: release every lock it
        holds (waking waiters) and remove it from every waiter queue."""
        # First leave every waiter queue, so a lock is never handed to an exited agent.
        for name in list(self.lock_waiters):
            queue = self.lock_waiters[name]
            if pcb.pid in queue:
                queue.remove(pcb.pid)
            if not queue:
                del self.lock_waiters[name]
        # Then give back every lock it still owns; release() wakes the next waiter.
        for name in list(pcb.locks_held):
            self.release(pcb, name)
        # Safety net: no lock may stay owned by a terminated agent.
        for name, owner in list(self.lock_owner.items()):
            if owner == pcb.pid:
                pcb.locks_held.append(name)
                self.release(pcb, name)

    # ------------------------------------------------------------ deadlock

    def wait_for_graph(self) -> dict:  # INTERFACE
        """{waiting pid: pid of the owner of the lock it waits for}, for every
        BLOCKED agent whose blocked_on starts with "lock:"."""
        graph = {}
        for pid, p in self.kernel.procs.items():
            if p.state != State.BLOCKED or not (p.blocked_on or "").startswith("lock:"):
                continue
            owner = self.lock_owner.get(p.blocked_on[len("lock:"):])
            if owner is not None:
                graph[pid] = owner
        return graph

    def find_deadlock(self):  # INTERFACE
        """Return the list of pids in a cycle of the wait-for graph, or None.
        Each pid waits for at most one other, so following the edges from any
        start either ends or loops."""
        graph = self.wait_for_graph()
        done = set()                               # nodes already proven to lead to no new cycle
        for start in sorted(graph):
            path, index = [], {}
            node = start
            while node in graph and node not in done and node not in index:
                index[node] = len(path)
                path.append(node)
                node = graph[node]
            if node in index:                      # we came back to our own path: a cycle
                cycle = path[index[node]:]
                k = cycle.index(min(cycle))        # start the cycle at its smallest pid
                return cycle[k:] + cycle[:k]
            done.update(path)
        return None

    def choose_victim(self, cycle) -> int:  # INTERFACE
        """The pid to kill: lowest priority first, then the highest pid (the youngest)."""
        procs = self.kernel.procs
        return min(cycle, key=lambda pid: (procs[pid].priority, -pid))
