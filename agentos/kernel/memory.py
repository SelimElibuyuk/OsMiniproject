"""Context memory (M3): the context window is the agent's RAM.

pcb.messages is the context. The first PINNED messages (system prompt and
goal) are never evicted. pcb.swap holds evicted messages, oldest first.
"""

from .syscalls import Ok, Err
from ..tokens import count_tokens

PINNED = 2          # messages[0] = system prompt, messages[1] = goal
POLICIES = ("fifo", "summarize")


class ContextManager:  # INTERFACE
    def __init__(self, capacity_tokens=None, policy="fifo"):
        if policy not in POLICIES:
            raise ValueError(f"unknown policy {policy!r}, use one of {POLICIES}")
        self.capacity = capacity_tokens   # None = unlimited
        self.policy = policy

    # ------------------------------------------------------------ GIVEN

    @staticmethod
    def tokens(pcb) -> int:
        return sum(count_tokens(m["content"]) for m in pcb.messages)

    @staticmethod
    def summarize(a: dict, b: dict) -> dict:
        """Merge two messages into one shorter message (GIVEN)."""
        head = lambda m: " ".join(str(m["content"]).split()[:6])
        return {"role": "system", "content": f"[summary] {head(a)} | {head(b)}", "summary": True}

    # ------------------------------------------------------------ M3: YOUR CODE

    def enforce(self, pcb, kernel) -> None:  # INTERFACE
        """Make the context fit in self.capacity tokens (no-op if None).

        While the context is too big and an unpinned message exists:
          fifo:      move the oldest unpinned message to pcb.swap
          summarize: if there are at least two unpinned messages, replace the
                     two oldest with self.summarize(a, b) and move a and b to
                     pcb.swap - but only if the summary is smaller than a and
                     b together; otherwise (or with one unpinned message)
                     fall back to the fifo step.
        Each step counts as one eviction: pcb.evictions += 1 and
        kernel.log("EVICT", pcb, policy=self.policy, tokens=<tokens after the step>).
        Afterwards update pcb.max_context_tokens with the final size.
        """
        if self.capacity is not None:
            while self.tokens(pcb) > self.capacity and len(pcb.messages) > PINNED:
                summarized = False
                if self.policy == "summarize" and len(pcb.messages) >= PINNED + 2:
                    a = pcb.messages[PINNED]
                    b = pcb.messages[PINNED + 1]
                    summary = self.summarize(a, b)
                    if count_tokens(summary["content"]) < count_tokens(a["content"]) + count_tokens(b["content"]):
                        pcb.messages[PINNED:PINNED + 2] = [summary]
                        pcb.swap.extend([a, b])
                        summarized = True

                if not summarized:
                    evicted = pcb.messages.pop(PINNED)
                    pcb.swap.append(evicted)

                pcb.evictions += 1
                kernel.log("EVICT", pcb, policy=self.policy, tokens=self.tokens(pcb))

        pcb.max_context_tokens = max(pcb.max_context_tokens, self.tokens(pcb))

    def recall(self, pcb, k, kernel):  # INTERFACE
        """The recall(k) system call: a page fault.

        k < 1 -> Err("bad_argument"). Otherwise take the k most recently
        swapped messages (fewer if swap is shorter) out of pcb.swap, count one
        page fault (pcb.page_faults += 1), log
        kernel.log("PAGE_FAULT", pcb, k=k, returned=<how many>)
        and return Ok({"recalled": [their contents, oldest first]}).
        The kernel appends the result to the context and calls enforce again.
        """
        if k < 1:
            return Err("bad_argument")

        start = max(0, len(pcb.swap) - k)
        recalled_msgs = pcb.swap[start:]
        del pcb.swap[start:]

        pcb.page_faults += 1
        kernel.log("PAGE_FAULT", pcb, k=k, returned=len(recalled_msgs))
        return Ok({"recalled": [m["content"] for m in recalled_msgs]})
