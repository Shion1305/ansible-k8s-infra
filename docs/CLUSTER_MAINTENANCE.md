# Cluster maintenance

Review the target versions and rollout scope in a PR before changing the cluster.
Use `maintenance.yml --tags=health-check` for cluster status and
`maintenance.yml --tags=wireguard-check` for overlay checks. The default
maintenance run performs read-only checks. The `clean-cni` tag is a repair
operation for one explicitly selected worker.

## Preflight

- Match inventory aliases to Kubernetes node names using their WireGuard IPs
  and verify SSH and sudo access. Check `kubectl get --raw=/readyz`, node
  readiness, workload placement, PodDisruptionBudgets, pending pods, and
  Kubernetes events. Record nodes that were already cordoned.
- Restore or account for unavailable nodes before starting disruptions. Check
  Longhorn volume and replica health, recent backups, and remaining replica
  placement. Resolve degraded or stuck volumes and confirm workloads can
  reschedule before draining a node. Check connectivity and DNS across nodes.
- Verify recoverable etcd and application backups and record the restore
  procedure. Keep an independent SSH or console path to the sole control plane
  and schedule an API outage window. Confirm candidate versions with
  `apt-cache policy kubeadm kubelet kubectl` on each target. Check the kubeadm
  plan, add-on compatibility, and current configuration before proceeding.

## Kubernetes

The inventory pin is the exact Debian package version for provisioning. On a
joined node, `site.yml` requires that version to be installed already. Use the
[kubeadm control-plane procedure](https://kubernetes.io/docs/tasks/administer-cluster/kubeadm/kubeadm-upgrade/)
and [Linux worker procedure](https://kubernetes.io/docs/tasks/administer-cluster/kubeadm/upgrading-linux-nodes/)
to change versions.

1. Patch the control plane first. For the 1.35 patch rollout, use
   `1.35.12-1.1` for the packages and `v1.35.12` for the kubeadm target. Install
   and re-hold the pinned kubeadm package, run `kubeadm upgrade plan`, then run
   `kubeadm upgrade apply v1.35.12` after reviewing the plan.
2. Drain the node before upgrading kubelet. Respect PodDisruptionBudgets and
   review local data or unmanaged pods if drain is blocked. Install and re-hold
   the pinned kubelet and kubectl packages, reload systemd, and restart kubelet.
   Confirm the API, control-plane components, and node are healthy. Uncordon
   only if this maintenance cordoned the node.
3. Repeat one worker at a time. Install the pinned kubeadm package and use
   `kubeadm upgrade node` in place of `kubeadm upgrade apply`. Drain, upgrade
   the pinned kubelet and kubectl packages, restart kubelet, and check node,
   workload, Cilium, and Longhorn health before proceeding. Investigate any
   regression before moving to the next node.
4. Validate the complete cluster. Schedule the 1.36 upgrade as a subsequent
   rollout after checking the add-ons. Advance one minor version at a time.

### Kubernetes 1.36 control plane

The control-plane group pins `1.36.8-1.1`. The worker pin stays on 1.35
during this stage. After the Cilium rollout, take and verify a fresh off-node
etcd snapshot and review the package and drain plans.

```bash
uv run ansible-playbook -i inventory.yml upgrade-control-plane.yml --tags=kubeadm-plan
uv run ansible-playbook -i inventory.yml upgrade-control-plane.yml --tags=kubeadm-apply \
  -e kubeadm_snapshot_file=/path/to/verified/etcd.db
```

The apply phase respects the eviction API and disruption budgets. It restores
scheduling only if it cordoned the node itself.

### Kubernetes 1.36 worker rollout

After verifying the 1.36 control plane and recovering the workloads it drained,
upgrade one worker at a time. Start with `cm4` and `s2605`, which are already
cordoned. The play verifies the API version, uses the eviction API, and
preserves any existing cordon.

```bash
uv run ansible-playbook -i inventory.yml upgrade-worker.yml --limit cm4
uv run ansible-playbook -i inventory.yml upgrade-worker.yml --limit s2605
```

Check node, Cilium, and storage health between runs. The remaining workers
keep the 1.35 pin until they can pass the drain and recovery checks.

## OS packages and add-ons

Use the Ubuntu unattended-upgrades policy to preview or install security updates
on one node at a time. Kubernetes packages must already be held. The reboot
step requires the node to be cordoned and uses the Kubernetes eviction API.
When rebooting to activate a kernel, pass `-e os_expected_kernel=<release>`.
This catches a platform booting its previous kernel after a failed trial boot.

```bash
uv run ansible-playbook -i inventory.yml maintain-os.yml --tags=os-preview --limit cm4
uv run ansible-playbook -i inventory.yml maintain-os.yml --tags=os-patch --limit cm4
uv run ansible-playbook -i inventory.yml maintain-os.yml --tags=os-reboot --limit cm4
```

Refresh apt metadata on the selected host and review `apt-get -s upgrade`
and `apt-get -s dist-upgrade`. Review any proposed removals and packages
withheld by the normal upgrade. Keep the Kubernetes packages held while patching
Ubuntu. Review package origins for security updates and check running versus
installed kernel versions, containerd, runc, WireGuard, and the reboot marker.
Use a separate pass from the kubeadm update so regressions can be isolated.

For packages that can restart the runtime or affect networking, and for
reboots, repeat the drain and recovery checks one node at a time. After a reboot,
verify the running kernel, kubelet and containerd, WireGuard connectivity, node
readiness, and workload and storage recovery before moving on.

Update Longhorn and other Argo CD applications in the repository that owns
their manifests. Check Longhorn's supported upgrade path and drain policy
against the live replica placement. Verify the source and installation method
for Cilium before changing it. Follow its
[upgrade guide](https://docs.cilium.io/en/stable/operations/upgrade/) one minor
version at a time, starting from the latest patch of the current minor and
validating the preflight, agents, operator, DNS, and network connectivity after
each step. The standalone CNI binaries under `/opt/cni/bin` have a separate
pin, `cni_version`, in the inventory.

## Security and recovery

- Prioritize fixes using upstream advisories, installed versions, and exposure.
  Kubernetes 1.35.12 fixes
  [CVE-2026-124275](https://discuss.kubernetes.io/t/security-advisory-cve-2026-124275-kube-apiserver-remote-code-execution-via-data-race/35804).
  Track Cilium, Longhorn, containerd, runc, and Ubuntu advisories alongside
  Kubernetes. Review the effective package and image versions after applying
  the patches.
- Verify where the API server, kubelet, and etcd are reachable, including cloud
  firewall rules and WireGuard routes. Confirm least-privilege cluster bindings
  and service accounts, and validate workload network policies and Pod Security
  settings before tightening them.
- Check API audit coverage and Secret encryption at rest. Keep audit logs and
  backups in restricted storage outside the cluster. Test a restore of etcd
  and stateful application data in isolation and document how to recover if the
  control-plane node or storage pool is lost. Recheck the backup target's health
  and restore evidence before relying on it for a rollout.

See the [Kubernetes security checklist](https://kubernetes.io/docs/concepts/security/security-checklist/)
for checks to review in follow-up PRs.
