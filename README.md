# Mini Agent OS — starter kit

A small operating-system kernel in Python whose processes are LLM agents.
The full project brief (requirements, deadlines, grading) is on the course page.

## Your group and what you must implement

Groups have 3 or 4 members. The number of required modules equals your group size:

| Group size | Required modules | Plus |
|---|---|---|
| 3 | M1, M2, M3 | M5 experiments (whole group) |
| 4 | M1, M2, M3, M4 | M5 experiments (whole group) |

The grader reads `team.json` to find your group size, so list **every** member there
(name and student ID). A missing or invalid `team.json` means all four modules are graded.
If a member drops the course, tell the instructor at once.

| Deadline | What | Graded by |
|---|---|---|
| Fri Nov 6 | group registered on Canvas | - |
| Fri Nov 13 | proposal: `team.json` + a 1-page plan | feedback only |
| Fri Nov 27, 23:59 | Milestone 1: `team<NN>.zip` | hidden checkpoint tests of M1 and M2 (4%) |
| Fri Dec 18, 23:59 | Milestone 2: `team<NN>.zip` | all hidden tests of your required modules (6%) |
| Mon Dec 28, 23:59 | Final: code, own tests, `M5_report.pdf`, README | tests, report, demo (15%) |

Milestones may be up to 24 hours late with a 25% penalty. The final submission is not accepted late.

## Setup (week 1)

Python 3.10 or newer. Only the standard library is used; install `pytest` for the tests.

```
python -m pip install pytest
python run.py workloads/01_hello.json
```

Until M1 is implemented, `run.py` stops and tells you which TODO it reached first.
That is expected — it is your starting point.

## What is where

```
agentos/
  llm/            mock LLMs (ScriptedLLM, RuleLLM, FaultyLLM) and an optional Ollama example   GIVEN
  kernel/
    kernel.py     the main loop: dispatch, one step, blocking, termination                 GIVEN
    process.py    the process control block (PCB) and states                               GIVEN
    syscalls.py   validate_call, SyscallTable.dispatch                                     M1
    protection.py capabilities and the file-system sandbox                                 M1
    scheduler.py  round-robin, priority, compute_metrics (FCFS is a worked example)        M2
    memory.py     context eviction (fifo, summarize) and recall                            M3
    ipc.py        mailboxes, locks, wait-for graph, deadlock victim                        M4
  workload.py     loads a workload JSON and builds a kernel                                GIVEN
  trace.py        summary table, Gantt chart, event log                                    GIVEN
run.py            command-line runner                                                      GIVEN
workloads/        small example scenarios, one per module
experiments/      the workloads for your M5 report
tests/public/     a sample of the grading tests
tests/team/       put your own tests here
```

Search for `TODO` to find every function you must write. Each one has a docstring
that defines the exact behaviour the hidden tests check. Anything marked
`# INTERFACE` must keep its name and signature.

## Useful commands

```
python run.py workloads/02_scheduling.json --scheduler rr --quantum 1 --gantt
python run.py workloads/03_protection.json --events
python run.py workloads/04_memory.json --context-tokens 40 --policy summarize --events
python run.py workloads/05_ipc_deadlock.json --gantt --events
python run.py workloads/06_rule_demo.json --events          # goals in plain English (RuleLLM)
python run.py experiments/sched_mix.json --scheduler priority --json out.json
python -m pytest tests/public tests/team
```

In the Gantt chart `#` means running on the LLM, `-` blocked and `.` ready but waiting.

## Experiments (M5)

- `experiments/sched_mix.json`: run with `--scheduler fcfs`, `rr --quantum 1`, `rr --quantum 2`,
  `rr --quantum 4` and `priority`; compare average waiting, response and throughput.
- `experiments/memory_pressure.json`: run with `--context-tokens 40`, `80` and `160`, each with
  `--policy fifo` and `--policy summarize`; compare evictions and page faults.

Use `--json` to save each run and build your tables or charts from those files.

## Optional: a real model

`agentos/llm/ollama_adapter.py` shows how a real model plugs in behind the same interface
(`--llm ollama --model llama3.2:3b`). It earns no points and is never used by the tests.
Never commit API keys.

## Submitting

Zip the whole project folder as `team<NN>.zip`, keeping this layout. Before you submit:

1. `python -m pytest tests/public` passes.
2. `team.json` lists every member (3 or 4 entries, real names and student IDs).
3. `README.md` ends with a short "AI tools used" section.
4. Final only: `M5_report.pdf` is in the top folder and README has a short design section.

---

## Final status

All four required modules are implemented: M1 (system calls and protection), M2
(scheduling), M3 (memory) and M4 (IPC and deadlocks). `python -m pytest tests/public tests/team`
passes: 60 passed, 0 failed. Our own tests are in `tests/team/` (`test_team_example.py` and `test_m1_edge_cases.py` for M1,
`test_m2_scheduler.py`, `test_m3_memory.py`, `test_m4.py`).

M5 is in `M5_report.pdf`. `python experiments/run_all.py` repeats every run, saves the
reports in `results/` and prints the tables of the report. The prediction for our own
experiment is in `results/own_experiment_prediction.txt`.

## Design

### M1 - System calls and protection (owner: Caner Kibaroğlu, backup: Muhammet Tokuç)

`SyscallTable.dispatch` handles each call in a fixed order: validate the call, check
protection, then route it to the file service, IPC or memory. A call that fails at any
stage never reaches a service. `validate_call` compares the argument keys with the tool's
parameter set exactly, so a missing key and an extra key are both rejected, and it rejects
`bool` where an `int` is expected (in Python `bool` is a subclass of `int`, so a plain
`isinstance` check would let `recall(k=True)` through). Protection works in two layers.
The capability check runs first, because a missing capability is the cheaper and more
general refusal. For file tools the path is then turned into an absolute path. Absolute
paths are rejected before anything else, including Windows drive letters and leading
backslashes. Next the path is joined to the sandbox root and passed through
`Path.resolve()`, which collapses `..` and follows symbolic links. Only then is it checked
to lie inside `shared/` or `home/<own name>/`. Checking after resolution is what stops
symlink escapes: a link inside `shared/` that points to `/etc` resolves outside the root
and is denied. Each denial increments `pcb.denied` and writes a `DENIED` event.
**What we would do differently:** the path is resolved twice, once in `check` and again
in `FileService`, which leaves a small time-of-check/time-of-use window if a symlink is
swapped in between. We would resolve once and pass the checked `Path` to the service.

### M2 - Scheduling (owner: Muhammet Tokuç, backup: Selim Elibüyük)

Both schedulers pick with `min()` over a sort key instead of keeping their own queue.
The kernel already stores `ready_since` for every ready agent and resets it when an
agent is preempted or wakes up, so `(ready_since, pid)` is the FIFO order of the ready
queue. Round robin uses that key and returns the quantum on every dispatch, so a
preempted agent goes to the back of the queue. The constructor rejects quanta below 1.
Priority scheduling is non-preemptive (quantum `None`) and uses the key
`(-priority, ready_since, pid)`: the highest priority wins, and ties go first to the
agent that has waited longer, then to the lower pid. That makes every run deterministic.
`compute_metrics` follows the docstring definitions. Waiting time is turnaround minus
service minus blocked time, so time spent blocked on a lock or a message is not counted
as scheduler waiting. An empty process list returns zeros, and a zero makespan gives a
throughput of 0 instead of dividing by zero. **What we would do differently:** an agent
with no `finish_ms` or `start_ms` (e.g. a run cut short) quietly falls back to `end_ms`.
That keeps the averages finite but hides the problem. We would report such agents
separately.

### M3 - Memory (owner: Hakan Gündoğ, backup: Caner Kibaroğlu)

The context window is treated as RAM and `pcb.swap` as the backing store. The first two
messages (system prompt and goal) are pinned, like kernel pages that are never swapped
out. `enforce` evicts one step at a time until the context fits. With `fifo` the oldest
unpinned message moves to swap. With `summarize` the two oldest unpinned messages are
replaced by their summary and moved to swap, but only if the summary is actually smaller
than the two together. Otherwise, or if only one unpinned message is left, it falls back
to the fifo step, so every step frees space and the loop always ends. Every step counts
as one eviction and is logged with the size after the step. `recall(k)` is the page
fault: it takes the k most recently swapped messages (fewer if swap is shorter), returns
them oldest first and counts one page fault per call. **What we would do differently:**
with a very small capacity, recalled messages can be evicted again on the very next
`enforce`, which is thrashing. We would consider pinning recalled messages for one step.

### M4 - IPC and deadlocks (owner: Selim Elibüyük, backup: Hakan Gündoğ)

`ipc.py` keeps three structures: one FIFO mailbox per agent name, a `lock_owner` map
(lock name to owner pid) and one FIFO waiter queue per lock. `send` hands a message
directly to a receiver that is already blocked on `recv` instead of queueing it. This is
safe because an agent only blocks on an empty mailbox, so message order is kept. Otherwise
the message is appended, up to `MAILBOX_CAPACITY`. Locks are granted in FIFO order, and a
re-acquire by the owner is a no-op. On `release` the lock passes straight to the longest
waiter, which becomes the owner before it is woken, so no third agent can take the lock in
between. Waiters that have exited or stopped waiting are skipped. `release_all` first removes
the exiting agent from every waiter queue and only then releases its locks, so a lock is
never handed to a terminated process. The wait-for graph has one edge per agent blocked on
a lock, pointing to that lock's owner. Each node has at most one outgoing edge, so
`find_deadlock` just follows edges from each start node and stops at a node it has already
seen. It returns the cycle rotated to begin at its smallest pid, so the output is
deterministic. The victim is the agent with the lowest priority, with ties going to the
highest (youngest) pid, which keeps the older, longer-running work alive. **What we would
do differently:** deadlock is detected and then broken by killing the victim. Acquiring
locks in a global order (prevention) or giving the victim a chance to roll back instead of
terminating would lose less work.

## AI tools used

**Tools:** Google Gemini and Claude.

**What for:**

- Claude: M4 (`ipc.py` and `tests/team/test_m4.py`), merging the module branches, checking the
  code against the docstrings, the three M1 fixes below with their tests, the first draft of the Design section above, and M5
  (`experiments/run_all.py`, the prediction for our own experiment, and the draft of the report).
- Gemini: support while writing M1 (`syscalls.py`, `protection.py`) and M2 (`scheduler.py`).

**Cases where AI-generated code was wrong:**

All three are in `Protection.resolve` (M1), which was written with AI support. The public tests
and our first own tests passed, so nobody noticed them. We found them on 28 December, in a final
check with Claude that ran agents with unusual paths and names. For each one we first wrote a test in
`tests/team/test_m1_edge_cases.py`, saw it fail, and then fixed the code.

1. **A null byte in a path stopped the whole kernel.** `read_file("shared/a\0b")` ended the run with
   `ValueError: embedded null byte`, because `check` catches only `PermissionError`. One bad call by
   one agent killed all agents. Test: `test_null_byte_in_path_is_denied_not_a_crash`. Fix: such a path
   is now denied as invalid.
2. **A symbolic-link loop stopped the kernel.** With a link `shared/loop` that points to itself,
   `Path.resolve()` raised `RuntimeError: Symlink loop` (Python 3.10). Test:
   `test_symlink_loop_does_not_crash_the_kernel`. Fix: errors of `resolve()` become a denial.
3. **An agent could read another agent's home through its own name.** The code allowed everything
   inside `home/<name>/`. For an agent named `.` that folder is `home/` itself, so it could read
   `home/bob/secret.txt`. Test: `test_agent_name_cannot_widen_its_home`. Fix: a name that is `.` or
   `..`, or contains a slash, gets no home folder.
