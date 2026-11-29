"""Your own tests go in this folder (3 of the code-quality points).

Copy this pattern: build a kernel with scripted agents, run it, check what
happened. With latency=(100, 100) every call takes exactly 100 ms, so you can
work out the expected times by hand.
"""

from pathlib import Path
import pytest

from _helpers import make_kernel, rd, ls, wr, send, RECV, acq, rel, recall, txt, tool_results, events


def test_example_single_agent_finishes(tmp_path):
    k = make_kernel(tmp_path, {"a": [ls("shared"), txt("bye")]})
    k.spawn("a", "List the shared folder.", ["fs.read"])
    k.run()
    a = k.find("a")
    assert a.exit_reason == "done"
    assert a.answer == "bye"
    assert a.finish_ms == 200


# ---------------------------------------------------------------- M1 Team Tests

def test_m1_validate_call_comprehensive():
    from agentos.kernel import validate_call

    # All valid tools
    assert validate_call("list_dir", {"path": "shared"}) is None
    assert validate_call("read_file", {"path": "shared/a.txt"}) is None
    assert validate_call("write_file", {"path": "shared/a.txt", "content": "hello"}) is None
    assert validate_call("send", {"to": "bob", "text": "hi"}) is None
    assert validate_call("recv", {}) is None
    assert validate_call("acquire", {"name": "L1"}) is None
    assert validate_call("release", {"name": "L1"}) is None
    assert validate_call("recall", {"k": 3}) is None

    # Invalid tool names / types
    for bad_tool in ["unknown", "", None, 123, ["read_file"]]:
        err = validate_call(bad_tool, {})
        assert isinstance(err, str) and err.startswith("malformed:")

    # Non-dict args
    for bad_args in [None, "shared", ["shared"], 42]:
        err = validate_call("read_file", bad_args)
        assert isinstance(err, str) and err.startswith("malformed:")

    # Missing or extra keys
    assert validate_call("write_file", {"path": "shared/a.txt"}).startswith("malformed:")
    assert validate_call("read_file", {"path": "shared/a.txt", "extra": "1"}).startswith("malformed:")
    assert validate_call("recv", {"extra": 1}).startswith("malformed:")

    # Wrong parameter types & bool-is-not-int check
    assert validate_call("recall", {"k": True}).startswith("malformed:")
    assert validate_call("recall", {"k": False}).startswith("malformed:")
    assert validate_call("recall", {"k": "2"}).startswith("malformed:")
    assert validate_call("write_file", {"path": "shared/a.txt", "content": 123}).startswith("malformed:")


def test_m1_capabilities_and_check(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("minimal", "g", [])
    k.spawn("reader", "g", ["fs.read"])

    minimal = k.find("minimal")
    reader = k.find("reader")

    # recall requires capability=None, so even minimal agent with no capabilities can call it
    assert k.protection.has_capability(minimal, "recall") is True
    assert k.protection.check(minimal, "recall", {"k": 1}) is None

    # Missing capabilities must return a reason string
    assert k.protection.has_capability(minimal, "read_file") is False
    assert k.protection.check(minimal, "read_file", {"path": "shared/a.txt"}) is not None
    assert k.protection.check(reader, "write_file", {"path": "shared/a.txt", "content": "x"}) is not None
    assert k.protection.check(reader, "send", {"to": "minimal", "text": "hi"}) is not None
    assert k.protection.check(reader, "acquire", {"name": "L"}) is not None


def test_m1_sandbox_paths_and_traversal(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("alice", "g", ["fs.read", "fs.write"])
    k.spawn("bob", "g", ["fs.read"])
    alice = k.find("alice")

    # Allowed paths inside shared/ and home/alice/
    p1 = k.protection.resolve(alice, "shared")
    p2 = k.protection.resolve(alice, "shared/a.txt")
    p3 = k.protection.resolve(alice, "./shared/../shared/a.txt")
    p4 = k.protection.resolve(alice, "home/alice/notes.txt", write=True)
    assert p2 == p3
    assert p1.is_relative_to(Path(tmp_path).resolve())
    assert p4.is_relative_to((Path(tmp_path) / "home" / "alice").resolve())

    # Denied paths: root, home root, other agent's home, traversal, absolute paths
    bad_paths = [
        "",
        ".",
        "..",
        "../outside.txt",
        "shared/../../outside.txt",
        "/etc/passwd",
        "\\Windows\\System32",
        "home",
        "home/bob",
        "home/bob/secret.txt",
        "shared/../home/bob/secret.txt",
        "home/alice/../../home/bob/secret.txt",
    ]
    for bad in bad_paths:
        with pytest.raises(PermissionError):
            k.protection.resolve(alice, bad)


def test_m1_symlink_escape(tmp_path):
    k = make_kernel(tmp_path, {})
    k.spawn("alice", "g", ["fs.read"])
    k.spawn("bob", "g", ["fs.read"])
    alice = k.find("alice")

    # Create a secret file in bob's home and a file outside the sandbox root
    bob_secret = Path(tmp_path) / "home" / "bob" / "secret.txt"
    bob_secret.write_text("top secret")
    outside_file = Path(tmp_path).parent / f"outside_{tmp_path.name}.txt"
    outside_file.write_text("outside data")

    link_to_bob = Path(tmp_path) / "shared" / "bob_link.txt"
    link_outside = Path(tmp_path) / "home" / "alice" / "escape_link.txt"
    valid_target = Path(tmp_path) / "shared" / "real.txt"
    valid_target.write_text("ok")
    valid_link = Path(tmp_path) / "home" / "alice" / "ok_link.txt"

    try:
        link_to_bob.symlink_to(bob_secret)
        link_outside.symlink_to(outside_file)
        valid_link.symlink_to(valid_target)
    except OSError:
        outside_file.unlink(missing_ok=True)
        pytest.skip("Symlink creation requires elevated privileges or Developer Mode on Windows")

    try:
        # Symlink pointing inside shared/ is allowed
        assert k.protection.resolve(alice, "home/alice/ok_link.txt") == valid_target.resolve()

        # Symlink pointing to another agent's home or outside sandbox root must be denied
        with pytest.raises(PermissionError):
            k.protection.resolve(alice, "shared/bob_link.txt")
        with pytest.raises(PermissionError):
            k.protection.resolve(alice, "home/alice/escape_link.txt")
    finally:
        outside_file.unlink(missing_ok=True)



def test_m1_end_to_end_fs_and_malformed_streak_reset(tmp_path):
    bad = {"tool": "no_such_tool", "args": {}}
    k = make_kernel(
        tmp_path,
        {
            "worker": [
                bad,                                    # streak = 1
                bad,                                    # streak = 2
                wr("home/worker/note.txt", "hello!"),   # valid call -> streak resets to 0
                bad,                                    # streak = 1
                bad,                                    # streak = 2
                rd("home/worker/note.txt"),             # valid call -> streak resets to 0
                wr("shared/pub.txt", "public"),         # denied (Still resets malformed streak!)
                ls("home/worker"),
                txt("finished"),
            ]
        },
    )
    # Give worker fs.read and fs.write, test valid operations and streak reset
    k.spawn("worker", "g", ["fs.read", "fs.write"])
    k.run()

    w = k.find("worker")
    assert w.exit_reason == "done"
    assert w.answer == "finished"
    assert w.malformed_streak == 0
    assert len(events(k, "MALFORMED", "worker")) == 4

    results = tool_results(w)
    # 3rd call (index 2) wrote 6 chars, 6th call (index 5) read "hello!", 8th call (index 7) listed ["note.txt"]
    assert results[2] == {"ok": True, "result": {"written": 6}}
    assert results[5] == {"ok": True, "result": "hello!"}
    assert results[7] == {"ok": True, "result": ["note.txt"]}

