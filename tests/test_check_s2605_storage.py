"""Exercise the December storage incident without touching a block device."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_s2605_storage as storage  # noqa: E402


def test_replayed_timeout_and_controller_reset_are_separate():
    lines = """
[10137.359485] nvme nvme0: I/O tag 19 (7013) opcode 0x1 (I/O Cmd) QID 3 timeout, aborting req_op:WRITE(1) size:262144
[10167.817931] nvme nvme0: I/O tag 19 (7013) opcode 0x1 (I/O Cmd) QID 3 timeout, reset controller
[10167.819000] nvme nvme0: Abort status: 0x0
[10168.819000] nvme nvme1: I/O tag 3 timeout, reset controller
"""
    assert storage.events(lines, 0) == {"timeouts": 1, "resets": 1, "errors": 0}
    assert storage.events(lines, 10150)["resets"] == 1
    assert not any(storage.events(lines, 10170).values())
    assert storage.events("[10180.0] EXT4-fs error (device nvme0n1p2): journal aborted", 0)["errors"] == 1


def test_idle_is_distinct_from_low_latency():
    assert storage.rate([0]*11, [0]*11)["write_await_ms"] is None
    values = [0]*11
    values[4:8] = [4, 0, 2048, 10000]
    assert storage.rate([0]*11, values) == {"written_mib": 1, "write_await_ms": 2500}


@pytest.mark.parametrize("line,kind", [
    ("nvme nvme0: controller is down; will reset: CSTS=0xffffffff", "resets"),
    ("nvme nvme0: resetting controller", "resets"),
    ("nvme nvme0: controller reset", "resets"),
    ("I/O error, dev nvme0n1p2, sector 42", "errors"),
    ("Buffer I/O error on dev nvme0n1p2, logical block 14", "errors"),
    ("I/O error, dev nvme0n1, sector 3", "errors"),
])
def test_standalone_controller_or_io_failure_prevents_discard(monkeypatch, line, kind):
    history = f"[10167.123] {line}"
    failures = storage.events(history, 0)
    assert failures[kind] == 1 and sum(failures.values()) == 1
    assert not any(storage.events(history, 10168).values())
    calls = []
    state = dict(host="shion-ubuntu-2605", device="/dev/nvme0n1p2", model="SPCC M.2 PCIe SSD",
                 fstype="ext4", options="rw,relatime", controller="live", fs_errors=0,
                 critical_warning=0, media_errors=0)
    monkeypatch.setattr(storage, "inspect", lambda: state)
    monkeypatch.setattr(storage, "run", lambda args: calls.append(args) or history)
    monkeypatch.setattr(sys, "argv", ["probe", "--trim-root"])
    with pytest.raises(RuntimeError, match="Refusing TRIM"):
        storage.main()
    assert calls == [["dmesg", "--color=never"]]


def test_unrelated_devices_do_not_count_as_root_errors():
    history = """
[42.123] nvme nvme1: resetting controller
[42.124] I/O error, dev nvme0n10, sector 42
[42.125] EXT4-fs error (device nvme0n1p20): journal aborted
[42.126] I/O error, dev nvme0n1p1, sector 42
"""
    assert not any(storage.events(history, 0).values())


@pytest.mark.parametrize("bad", [
    {"host": "shion-ubuntu-2505"}, {"device": "/dev/sda1"}, {"model": "different"},
    {"fstype": "xfs"}, {"options": "ro,relatime"}, {"controller": "resetting"},
    {"fs_errors": 1}, {"critical_warning": 2}, {"media_errors": 1},
    {"retained_events": {"timeouts": 1, "resets": 0, "errors": 0}},
    {"retained_events": {"timeouts": 0, "resets": 1, "errors": 0}},
    {"retained_events": {"timeouts": 0, "resets": 0, "errors": 1}},
    {"retained_events": {}}, {"retained_events": None},
])
def test_trim_fails_closed(bad):
    state = dict(host="shion-ubuntu-2605", device="/dev/nvme0n1p2", model="SPCC M.2 PCIe SSD",
                 fstype="ext4", options="rw,relatime", controller="live", fs_errors=0,
                 critical_warning=0, media_errors=0,
                 retained_events={"timeouts": 0, "resets": 0, "errors": 0})
    calls = []
    with pytest.raises(RuntimeError):
        storage.trim(state | bad, calls.append)
    assert not calls
    storage.trim(state, calls.append)
    assert calls == [["/usr/bin/ionice", "-c", "3", "/usr/sbin/fstrim", "-v", "-m", "1M", "/"]]


def test_probe_checks_history_before_any_discard(monkeypatch):
    calls = []

    def fake_run(args):
        calls.append(args)
        assert args[0] == "dmesg"
        return "[10167.817931] nvme nvme0: I/O tag 1 timeout, reset controller"

    def refuse(state, invoke):
        assert state["retained_events"] == {"timeouts": 0, "resets": 1, "errors": 0}
        raise RuntimeError("refused")

    monkeypatch.setattr(storage, "inspect", lambda: {})
    monkeypatch.setattr(storage, "run", fake_run)
    monkeypatch.setattr(storage, "trim", refuse)
    monkeypatch.setattr(sys, "argv", ["probe", "--trim-root"])
    with pytest.raises(RuntimeError, match="refused"):
        storage.main()
    assert calls == [["dmesg", "--color=never"]]


@pytest.mark.parametrize("history", ["", "kernel messages unavailable"])
def test_trim_requires_a_readable_kernel_history(monkeypatch, history):
    monkeypatch.setattr(storage, "inspect", lambda: {})
    monkeypatch.setattr(storage, "run", lambda args: history)
    monkeypatch.setattr(sys, "argv", ["probe", "--trim-root"])
    with pytest.raises(RuntimeError, match="No kernel history"):
        storage.main()
