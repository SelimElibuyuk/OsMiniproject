"""Edge cases of the sandbox that the first M1 version got wrong (see README, AI tools used)."""

import json
import os

import pytest

from _helpers import make_kernel, rd, txt


def results(k):
    pcb = next(iter(k.procs.values()))
    return [json.loads(m["content"]) for m in pcb.messages if m["role"] == "tool"]


def test_null_byte_in_path_is_denied_not_a_crash(tmp_path):
    k = make_kernel(tmp_path, {"a": [rd("shared/a\0b"), txt()]})
    k.spawn("a", "g", ["fs.read"])
    report = k.run()
    assert report["agents"][0]["exit_reason"] == "done"
    assert report["agents"][0]["denied"] == 1
    assert results(k)[0]["error"].startswith("denied:")


def test_symlink_loop_does_not_crash_the_kernel(tmp_path):
    k = make_kernel(tmp_path, {"a": [rd("shared/loop/x"), txt()]})
    (tmp_path / "shared").mkdir(exist_ok=True)
    try:
        os.symlink("loop", tmp_path / "shared" / "loop")
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    k.spawn("a", "g", ["fs.read"])
    report = k.run()
    assert report["agents"][0]["exit_reason"] == "done"
    assert results(k)[0]["ok"] is False


@pytest.mark.parametrize("name", [".", "..", "x/../bob"])
def test_agent_name_cannot_widen_its_home(tmp_path, name):
    k = make_kernel(tmp_path, {name: [rd("home/bob/secret.txt"), txt()]})
    (tmp_path / "home" / "bob").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "bob" / "secret.txt").write_text("secret")
    k.spawn(name, "g", ["fs.read"])
    report = k.run()
    assert report["agents"][0]["denied"] == 1
    assert "secret" not in json.dumps(results(k)[0].get("result", ""))
