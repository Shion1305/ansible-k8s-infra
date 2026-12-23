# S2605 storage under build load

S2605 is a high-throughput worker. Keep it available for parallel jobs. Use the
dedicated SATA mount for disposable build trees and caches. Keep root accessible
for the OS, kubelet, logs and image layers. The [workspace playbook](../prepare-s2605-garm-workspaces.yml)
manages the SATA mount. Runner pod placement and claims belong in
[k8s-GitOps](https://github.com/Shion1305/k8s-GitOps/tree/main/garm-workspaces).
A generic root-backed `emptyDir` still consumes space on the system disk.

## Check before changing anything

From this repository, run the [dedicated check](../check-s2605-storage.yml).
It is independent of `site.yml`. Run it during ordinary heavy work.

```bash
uv run ansible-playbook -i inventory.yml check-s2605-storage.yml
```

The check reads the live root mount, controller and SMART status, ext4 error
counter, kernel ring buffer and five seconds of Linux block statistics. It needs
the host's existing smartmontools and util-linux. `retained_events` counts events
still in the ring buffer. `new_events` counts those since the probe started.
A repeat timeout that requests a controller reset counts as a reset. The probe
exits with an error on any new counted event. A null write latency means no
writes completed. A short quiet sample cannot certify the disk.

On the investigated layout, `nvme0n1p2` is root and `sda1` is the GARM SATA
workspace. Check the current mapping before interpreting the numbers.

```bash
ssh s2605 'lsblk -e7 -o NAME,MODEL,TRAN,FSTYPE,SIZE,MOUNTPOINTS'
ssh s2605 'df -hT / /var/lib/garm-workspaces && cat /proc/pressure/io'
ssh s2605 'iostat -dxmy nvme0n1 sda 2 10'
ssh s2605 'sudo -n journalctl -k -b -g "nvme.*timeout|EXT4-fs error|I/O error" --no-pager'
ssh s2605 'sudo -n journalctl -u fstrim.service -n 12 --no-pager'
```

Check the connected SATA device separately with `smartctl -a`. The playbook
reports SMART for the root NVMe only. Compare rate, queue and latency on each
device with the timing of jobs. Inspect per-device cgroup v2 `io.stat` deltas
for the relevant pod UID to identify writers without collecting job contents.

## One-time recovery on the verified root mount

Check that recovery copies are current. Escalate to maintenance if there are
media errors, a read-only mount, an active controller reset or filesystem errors.
With the controller live and a healthy ext4 mount, an operator can run the same
low-priority free-space trim used in the December incident.

```bash
uv run ansible-playbook -i inventory.yml check-s2605-storage.yml -e s2605_trim_root=true
```

The optional step checks the hostname, root mount, exact model, controller and
health counters again. It invokes `ionice -c 3 fstrim -v -m 1M /` only.
Check mode skips it. No partitioning, formatting, application data removal,
queue tuning or timer changes are part of this playbook. The default weekly
timer remains enabled. [The fstrim manual](https://man7.org/linux/man-pages/man8/fstrim.8.html)
describes the returned size as a potential discard range. It does not measure
space gained by applications. Avoid repeatedly trimming as a benchmark.

Repeat the check after the device settles and during a representative build.
Confirm that jobs finish, there are no new timeout or reset events, latency
stays below the multi-second failure range, and temporary usage returns to its
baseline. Check for recurrence after comparable cumulative writes. If stalls
return, preserve the evidence and schedule maintenance to isolate the SSD,
firmware, PCIe slot, cooling and power. Keep the kernel timeout and write
durability settings intact.

## Incident on 24 December 2026, JST

The root SPCC M.2 PCIe SSD, firmware VF204C82, recorded 24 timed-out writes from
03:57 to 04:31 and a controller reset at 04:31:53. Queues returned five seconds
later. SMART reported zero media errors, 1% endurance used and no critical
warning. Kernel PCIe AER counters were zero. The root volume had over 580 GiB
free. The SATA SSD showed no comparable stalls. CI workspaces and Renovate
both generated root writes. Timeouts continued after the original CI jobs ended.

Reducing the per-queue request limit from 1023 to 32 and temporarily disabling
NVMe autonomous power transitions did not clear the slow writes. A bounded
direct-I/O test on temporary files at one outstanding operation measured
2.9–7.6 MiB/s on root and 438–469 MiB/s on SATA. At 04:39:43 a root-only trim
reported 663.5 GiB of candidate ranges. The initial recovery was uneven.
About one minute later a 32 MiB root write reached 3321 MiB/s. With the
original queue limit and power setting restored, a 512 MiB write and verified
readback reached 3061 and 1593 MiB/s. No persistent kernel change was made.

The most useful lead is internal SSD free-block reclamation under write churn.
The timing and recovery support that hypothesis. They do not establish the
controller's internal state. Background load varied and a short test can fit
in cache. The previous weekly trim had completed on 21 December.
