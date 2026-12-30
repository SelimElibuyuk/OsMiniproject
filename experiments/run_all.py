"""Run every M5 experiment, save the reports in results/ and print the tables.

    python experiments/run_all.py        (from the project folder)
"""
import contextlib
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import run  # noqa: E402

SCHED = [("fcfs", ["--scheduler", "fcfs"])]
SCHED += [(f"rr{q}", ["--scheduler", "rr", "--quantum", str(q)]) for q in (1, 2, 4, 8)]
SCHED += [("priority", ["--scheduler", "priority"])]


def execute(workload, args, name):
    path = f"results/{name}.json"
    with contextlib.redirect_stdout(io.StringIO()):
        if run.main([workload, *args, "--json", path]):
            raise SystemExit(f"{name} failed")
    with open(path) as f:
        return json.load(f)


def main():
    os.makedirs("results", exist_ok=True)
    print(f"{'scheduler':10}{'wait ms':>9}{'resp ms':>9}{'turn ms':>9}{'makespan':>10}{'thr/s':>8}{'disp':>6}{'preempt':>9}")
    for name, args in SCHED:
        r = execute("experiments/sched_mix.json", args, "sched_" + name)
        m, ev = r["metrics"], [e["event"] for e in r["events"]]
        print(f"{name:10}{m['avg_waiting_ms']:9.1f}{m['avg_response_ms']:9.1f}{m['avg_turnaround_ms']:9.1f}"
              f"{m['makespan_ms']:10}{m['throughput_per_s']:8.3f}{ev.count('DISPATCH'):6}{ev.count('PREEMPT'):9}")
    print(f"\n{'tokens':8}{'policy':11}{'agent':10}{'evictions':>10}{'faults':>8}{'returned':>10}{'max ctx':>9}")
    for cap in (40, 80, 160):
        for pol in ("fifo", "summarize"):
            r = execute("experiments/memory_pressure.json",
                        ["--context-tokens", str(cap), "--policy", pol], f"mem_{cap}_{pol}")
            for a in r["agents"]:
                back = sum(e["returned"] for e in r["events"] if e["event"] == "PAGE_FAULT" and e["pid"] == a["pid"])
                print(f"{cap:<8}{pol:11}{a['name']:10}{a['evictions']:10}{a['page_faults']:8}{back:10}{a['max_context_tokens']:9}")


if __name__ == "__main__":
    main()
