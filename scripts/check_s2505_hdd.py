#!/usr/bin/python3
"""One reversible SATA power-policy trial on the S2505 Longhorn HDD."""

import argparse
import json
from pathlib import Path
import re
import socket
import subprocess
import time


HOST = "shion-ubuntu-2505"
MOUNT = "/var/lib/longhorn/longhorn-hdd-202508-20tb"
LINK = Path("/sys/class/scsi_host/host7")
POLICY = LINK / "link_power_management_policy"
BASELINE = "med_power_with_dipm"
TRIAL = "max_performance"


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def run(*argv):
    return subprocess.check_output(argv, text=True, timeout=25).strip()


def volume_health(objects):
    """Avoid changing a shared storage path during attachment or rebuild."""
    active = 0
    tagged = False
    for item in objects:
        status = item["status"]
        require(
            not item["metadata"].get("deletionTimestamp"), "volume deletion in progress"
        )
        if status["state"] == "detached":
            require(
                status["robustness"] == "unknown"
                and status["currentNodeID"] == ""
                and item["spec"]["nodeID"] == "",
                "unsafe detached volume",
            )
            continue
        require(
            status["state"] == "attached"
            and status["robustness"] == "healthy"
            and status.get("currentNodeID")
            and status["currentNodeID"] == item["spec"]["nodeID"],
            "unhealthy, rebuilding or changing volume attachment",
        )
        tagged |= bool(
            {"hdd", "hdd-ha"}.intersection(item["spec"].get("diskSelector") or ())
        )
        active += 1
    require(tagged, "no active HDD volumes")
    return active


def cluster():
    def query(*args):
        return json.loads(
            run(
                "kubectl",
                "--request-timeout=10s",
                "-n",
                "longhorn-system",
                "get",
                *args,
                "-o",
                "json",
            )
        )

    storage = query("nodes.longhorn.io", HOST)
    disk = storage["spec"]["disks"]["hdd-20t"]
    conditions = storage["status"]["diskStatus"]["hdd-20t"]["conditions"]
    require(
        disk["path"] == MOUNT
        and "hdd" in disk["tags"]
        and any(c["type"] == "Ready" and c["status"] == "True" for c in conditions),
        "Longhorn disk missing or not ready",
    )
    return {"healthy_attached": volume_health(query("volumes.longhorn.io")["items"])}


def verify(path, mount, model, capacity, policy):
    require(
        path == "/sys/devices/pci0000:00/0000:00:17.0/ata8/host7/target7:0:0/7:0:0:0"
        and mount[:3] == ["/dev/sda1", MOUNT, "xfs"]
        and "rw" in mount[3].split(",")
        and model == "ST20000DM001-3Y3103"
        and capacity == 20_000_588_955_648,
        "unexpected controller, device or filesystem",
    )
    require(policy in (BASELINE, TRIAL), "unexpected link policy")


def events(lines, now):
    values = {"resets": 0, "wake_signals": 0, "recent": 0}
    for line in lines.splitlines():
        match = re.match(r"^\[\s*(\d+(?:\.\d+)?)\]\s+(.*)", line)
        if not match:
            continue
        message = match[2]
        reset = "ata8: hard resetting link" in message
        wake = "ata8: SError: { PHYRdyChg CommWake }" in message
        values["resets"] += reset
        values["wake_signals"] += wake
        if now - float(match[1]) <= 180 and (
            reset
            or wake
            or "ata8.00: failed command:" in message
            or re.search(r"I/O error.*\bsda1?\b|XFS \(sda1\).*error", message, re.I)
        ):
            values["recent"] += 1
    return values


def inspect():
    require(socket.gethostname() == HOST, "unexpected host")
    require((LINK / "proc_name").read_text().strip() == "ahci", "unexpected driver")
    require(
        (LINK / "link_power_management_supported").read_text().strip() == "1",
        "link power management is unsupported",
    )
    require(
        [p.name for p in (LINK / "device").glob("target*/*/block/*")] == ["sda"],
        "not a dedicated SATA port",
    )
    source = str(Path("/sys/class/block/sda/device").resolve(strict=True))
    mount = run(
        "findmnt", "-n", "-o", "SOURCE,TARGET,FSTYPE,OPTIONS", "-T", MOUNT
    ).split()
    policy = POLICY.read_text().strip()
    # Use smartctl's documented JSON field for commands interrupted by reset.
    info = json.loads(run("smartctl", "-j", "-a", "-l", "devstat", "/dev/sda"))
    verify(source, mount, info["model_name"], info["user_capacity"]["bytes"], policy)
    require(
        (LINK / "device").resolve(strict=True) == Path(source).parents[1],
        "AHCI host does not own the expected disk",
    )
    raw = {a["id"]: a["raw"]["value"] for a in info["ata_smart_attributes"]["table"]}
    (resets,) = [
        row["value"]
        for page in info["ata_device_statistics"]["pages"]
        if page["number"] == 4
        for row in page["table"]
        if row["offset"] == 16 and row["flags"]["valid"]
    ]
    lines = run("dmesg", "--color=never")
    require(
        re.search(r"^\[\s*[0-9.]+\]", lines, re.M), "missing timestamped kernel log"
    )
    return {
        "policy": policy,
        "smart_ok": info["smart_status"]["passed"],
        "temperature_c": info["temperature"]["current"],
        "ata_errors": info["ata_smart_error_log"]["summary"]["count"],
        "interrupted_commands": resets,
        "media_and_crc": {str(i): raw[i] for i in (5, 187, 197, 198, 199)},
        "kernel": events(lines, time.clock_gettime(time.CLOCK_MONOTONIC)),
    }


def healthy(report):
    require(
        report["smart_ok"]
        and report["ata_errors"] == 0
        and not any(report["media_and_crc"].values())
        and report["kernel"]["recent"] == 0,
        "inspect disk or kernel before changing policy",
    )


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--cluster-ready", action="store_true")
    modes.add_argument("--trial", action="store_true")
    modes.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    if args.cluster_ready:
        print(json.dumps(cluster()))
        return
    before = inspect()
    report = {"before": before, "changed": False}
    if args.trial or args.restore:
        target = TRIAL if args.trial else BASELINE
        healthy(before)
        if before["policy"] != target:
            # Sysfs is asynchronous. Re-read counters and echo the requested policy.
            with POLICY.open("w", encoding="ascii") as out:
                out.write(target + "\n")
            time.sleep(3)
            after = inspect()
            report.update(changed=True, after=after)
            print(json.dumps(report), flush=True)
            healthy(after)
            require(
                after["policy"] == target
                and after["interrupted_commands"] == before["interrupted_commands"],
                "verify the link after the runtime change",
            )
            return
    print(json.dumps(report))


if __name__ == "__main__":
    main()
