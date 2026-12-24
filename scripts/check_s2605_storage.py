#!/usr/bin/python3
"""Diagnose s2605's root SSD, with an explicit mounted-filesystem trim mode."""

import argparse
import json
from pathlib import Path
import re
import socket
import subprocess
import time


def run(argv):
    return subprocess.check_output(argv, text=True, errors="replace").strip()


def events(lines, since):
    counts = dict(timeouts=0, resets=0, errors=0)
    for line in lines.splitlines():
        match = re.match(r"^\[\s*([0-9.]+)\]", line)
        if not match or float(match[1]) < since:
            continue
        if "nvme nvme0:" in line and re.search(
                r"\b(?:reset(?:ting)? (?:the )?controller|controller reset|will reset|controller is down)\b",
                line, re.IGNORECASE):
            counts["resets"] += 1
        elif "nvme nvme0:" in line and "timeout" in line:
            counts["timeouts"] += 1
        elif re.search(r"EXT4-fs error.*nvme0n1p2\b|I/O error,? (?:on )?dev nvme0n1(?:p2)?\b", line):
            counts["errors"] += 1
    return counts


def rate(before, after):
    writes = after[4] - before[4]
    return {
        "written_mib": (after[6] - before[6]) / 2048,
        "write_await_ms": round((after[7] - before[7]) / writes, 2) if writes else None,
    }


def read(path):
    return Path(path).read_text().strip()


def inspect():
    device, fstype, options = run(["findmnt", "-rn", "-o", "SOURCE,FSTYPE,OPTIONS", "-M", "/"]).split()
    health = json.loads(run(["smartctl", "-j", "-A", "/dev/nvme0"]))["nvme_smart_health_information_log"]
    return dict(
        host=socket.gethostname(), device=device, fstype=fstype, options=options,
        model=read("/sys/class/nvme/nvme0/model"),
        firmware=read("/sys/class/nvme/nvme0/firmware_rev"),
        controller=read("/sys/class/nvme/nvme0/state"),
        fs_errors=int(read("/sys/fs/ext4/nvme0n1p2/errors_count")),
        critical_warning=health["critical_warning"], media_errors=health["media_errors"],
        temperature_c=health["temperature"], endurance_used_pct=health["percentage_used"],
        nr_requests=int(read("/sys/block/nvme0n1/queue/nr_requests")),
    )


def trim(state, invoke):
    expected = dict(
        host="shion-ubuntu-2605", device="/dev/nvme0n1p2", fstype="ext4",
        model="SPCC M.2 PCIe SSD", controller="live",
        fs_errors=0, critical_warning=0, media_errors=0,
        retained_events={"timeouts": 0, "resets": 0, "errors": 0},
    )
    if ("rw" not in state["options"].split(",")
            or any(state.get(k) != v for k, v in expected.items())):
        raise RuntimeError("Unexpected host, mount or disk health. Refusing TRIM.")
    return invoke(["/usr/bin/ionice", "-c", "3", "/usr/sbin/fstrim", "-v", "-m", "1M", "/"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trim-root", action="store_true")
    args = parser.parse_args()
    start = time.monotonic()
    report = inspect()
    if args.trim_root:
        # A reset can return the controller to "live" with clean SMART counters.
        # Check the kernel again here, independently of any Ansible preview.
        kernel = run(["dmesg", "--color=never"])
        if not re.search(r"^\[\s*\d+(?:\.\d+)?\]", kernel, re.MULTILINE):
            raise RuntimeError("No kernel history available. Refusing TRIM.")
        report["retained_events"] = events(kernel, 0)
        report["trim_result"] = trim(report, run)
    samples = []
    for disk in ("nvme0n1", "sda"):
        path = "/sys/block/" + disk + "/stat"
        samples.append((disk, path, list(map(int, read(path).split()))))
    time.sleep(5)
    for disk, path, before in samples:
        report[disk] = rate(before, list(map(int, read(path).split())))
    kernel = run(["dmesg", "--color=never"])
    report["retained_events"] = events(kernel, 0)
    report["new_events"] = events(kernel, start)
    print(json.dumps(report))
    if any(report["new_events"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
