"""Exercise the link guard with recorded device identities and event shapes."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_s2505_hdd as check  # noqa: E402


def valid():
    return {
        "policy": check.BASELINE,
        "smart_ok": True,
        "ata_errors": 0,
        "kernel": {"recent": 0},
        "interrupted_commands": 327,
        "media_and_crc": {"199": 0},
    }


def test_retained_reset_and_recent_failure_are_distinct():
    sample = """[7977073.669] ata8: SError: { PHYRdyChg CommWake }
[7977073.670] ata8: hard resetting link
[7977273.670] ata7: hard resetting link
[7977273.672] Buffer I/O error on dev sdak, logical block 99"""
    assert check.events(sample, 7977274) == {
        "resets": 1,
        "wake_signals": 1,
        "recent": 0,
    }
    assert (
        check.events(
            sample + "\n[7977273.9] Buffer I/O error on dev sda1, block 0", 7977274
        )["recent"]
        == 1
    )


def test_wrong_disk_and_mount_are_never_eligible():
    correct = [
        "/sys/devices/pci0000:00/0000:00:17.0/ata8/host7/target7:0:0/7:0:0:0",
        ["/dev/sda1", check.MOUNT, "xfs", "rw,noatime"],
        "ST20000DM001-3Y3103",
        20_000_588_955_648,
        check.BASELINE,
    ]
    check.verify(*correct)
    for idx, replacement in enumerate(
        [
            "/sys/devices/other",
            ["/dev/sda1", "/", "xfs", "rw"],
            "unrelated",
            1,
            "min_power",
        ]
    ):
        bad = deepcopy(correct)
        bad[idx] = replacement
        with pytest.raises(SystemExit):
            check.verify(*bad)


def test_longhorn_recovery_blocks_the_trial():
    item = {
        "metadata": {},
        "spec": {"diskSelector": ["hdd"], "nodeID": "worker"},
        "status": {
            "state": "attached",
            "currentNodeID": "worker",
            "robustness": "healthy",
        },
    }
    assert check.volume_health([item]) == 1
    degraded = deepcopy(item)
    degraded["spec"]["diskSelector"] = ["hdd-ha"]
    degraded["status"]["robustness"] = "degraded"
    untagged = deepcopy(degraded)
    untagged["spec"]["diskSelector"] = []
    idle = {
        "metadata": {},
        "spec": {"nodeID": ""},
        "status": {"state": "detached", "robustness": "unknown", "currentNodeID": ""},
    }
    assert check.volume_health([item, idle]) == 1
    faulted = deepcopy(idle)
    faulted["status"]["robustness"] = "faulted"
    for data in ([], [item, degraded], [degraded], [item, untagged], [item, faulted]):
        with pytest.raises(SystemExit):
            check.volume_health(data)


@pytest.mark.parametrize(
    "change",
    [
        {"smart_ok": False},
        {"ata_errors": 1},
        {"kernel": {"recent": 1}},
        {"media_and_crc": {"5": 1}},
    ],
)
def test_bad_health_blocks_writes(change):
    with pytest.raises(SystemExit):
        check.healthy(valid() | change)


def test_default_noop_trial_and_rollback(monkeypatch, tmp_path):
    policy = tmp_path / "policy"
    policy.write_text(check.BASELINE)
    monkeypatch.setattr(check, "POLICY", policy)
    monkeypatch.setattr(
        check, "inspect", lambda: valid() | {"policy": policy.read_text().strip()}
    )
    monkeypatch.setattr(check.time, "sleep", lambda _: None)
    for args, target in [
        ([], check.BASELINE),
        (["--trial"], check.TRIAL),
        (["--trial"], check.TRIAL),
        (["--restore"], check.BASELINE),
    ]:
        monkeypatch.setattr(sys, "argv", ["prog", *args])
        check.main()
        assert policy.read_text().strip() == target


def test_changed_command_counter_is_a_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(check, "POLICY", tmp_path / "policy")
    checks = iter(
        [valid(), valid() | {"interrupted_commands": 328, "policy": check.TRIAL}]
    )
    monkeypatch.setattr(check, "inspect", lambda: next(checks))
    monkeypatch.setattr(check.time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["prog", "--trial"])
    with pytest.raises(SystemExit):
        check.main()
