"""Protection (M1): capabilities and the file-system sandbox.

The sandbox root looks like this:

    <root>/
        shared/          readable and writable by every agent with the capability
        home/<name>/     private to agent <name>

An agent may only touch paths inside home/<its own name>/ or shared/.
"""

from pathlib import Path

from .syscalls import TOOL_SPECS

FS_TOOLS = {"list_dir", "read_file", "write_file"}


class Protection:  # INTERFACE
    def __init__(self, sandbox_root):
        self.root = Path(sandbox_root).resolve()

    def has_capability(self, pcb, tool) -> bool:  # INTERFACE
        """True if the agent may call this tool.

        TOOL_SPECS[tool]["capability"] names the capability needed; None means
        every agent may call it. pcb.capabilities is a set of strings.
        """
        needed_cap = TOOL_SPECS[tool]["capability"]
        if needed_cap is None:
            return True
        return needed_cap in pcb.capabilities

    def resolve(self, pcb, path, write=False) -> Path:  # INTERFACE
        """Turn an agent's path into an absolute Path inside the sandbox, or
        raise PermissionError(reason).

        Must deny (raise PermissionError):
          - absolute paths ("/etc/passwd")
          - anything that ends up outside the root after resolving ".." and
            symlinks (use Path.resolve())
          - anything that is not inside shared/ or home/<pcb.name>/
            (this includes the root itself and home/ alone)
        Paths are relative to the root, so "shared/a.txt" and
        "./shared/../shared/a.txt" are the same file.
        `write` is True for write_file; the rules are the same for reads and writes.
        """
        if not path or not isinstance(path, str) or "\0" in path:
            raise PermissionError("invalid path")

        raw_path = Path(path)

        if raw_path.is_absolute() or bool(raw_path.drive) or path.startswith(("/", "\\")):
            raise PermissionError("absolute paths are not allowed")

        try:
            resolved_path = (self.root / raw_path).resolve()
        except (OSError, RuntimeError, ValueError):   # e.g. a symlink loop
            raise PermissionError("path cannot be resolved") from None

        if not resolved_path.is_relative_to(self.root):
            raise PermissionError("path escapes sandbox root")

        shared_dir = (self.root / "shared").resolve()
        agent_home_dir = (self.root / "home" / pcb.name).resolve()

        in_shared = resolved_path.is_relative_to(shared_dir)
        # A name such as "." or ".." must not turn home/<name> into home/ or the root.
        plain_name = pcb.name not in ("", ".", "..") and not set(pcb.name) & set("/\\")
        in_agent_home = plain_name and resolved_path.is_relative_to(agent_home_dir)

        if not (in_shared or in_agent_home):
            raise PermissionError(f"access outside shared/ and home/{pcb.name}/ is prohibited")

        return resolved_path

    def check(self, pcb, tool, args):  # INTERFACE
        """Return None if the (already validated) call is allowed, else a short
        reason string. Check the capability first, then, for file tools,
        the path (use resolve and catch PermissionError)."""
        # 1. Capability kontrolu
        if not self.has_capability(pcb, tool):
            needed = TOOL_SPECS[tool]["capability"]
            return f"missing capability '{needed}'"

        if tool in FS_TOOLS:
            try:
                self.resolve(pcb, args["path"], write=(tool == "write_file"))
            except PermissionError as e:
                return str(e)

        return None

