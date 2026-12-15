# NUT operations and controlled testing

This is an experimental system, not a validated unattended shutdown solution.
See the [deployment guide](deployment.md) for setup and known limitations.
Do not perform a real outage test until the prerequisites below have been
verified on the actual cluster and a recovery plan is ready.

## What the testing switches do

`nut_coordinator_dry_run` and `nut_monitor_test_mode` apply to separate components:

- `nut_coordinator_dry_run: true` tells the optional cluster coordinator not to
  perform its cluster mutations or save state. It only matters when
  `nut_coordinator_enabled: true`; it does not protect NUT's native monitor or
  make an Ansible deployment a preview.
- `nut_monitor_test_mode: true` renders test-oriented NUT monitor and scheduler
  settings, including a logger-only shutdown command and separate scheduler
  paths. It does not start or stop `nut-monitor`; that is controlled by
  `nut_monitor_enabled`. If the monitor is running, it still communicates with
  the configured UPS and can produce logs.

Start with the local unit and inventory-rendering checks in the
[role guide](readme.md#local-tests). For live event testing, use an
isolated test host and UPS, review the rendered configuration and service state
first, and follow the test procedure there. Never infer that a real UPS test is
safe just because either switch is enabled.

For the example inventory, the switches are grouped in
[nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml).
Review the deployed service state separately; changing inventory values does
not show what is currently running on a host.

## Check the running system

Inventory variables on the Ansible controller are not necessarily the
configuration currently deployed to the Pi. On the primary, inspect the
service states and the non-secret coordinator settings:

```bash
systemctl is-active nut-server nut-monitor nut-cluster-manager
systemctl is-enabled nut-server nut-monitor nut-cluster-manager
systemctl status nut-cluster-manager --no-pager -l
sudo -A python3 -c 'import json; c=json.load(open("/etc/nut-cluster/runtime.json")); print({k:c[k] for k in ("enabled", "dry_run", "policy")})'
```

`active` describes the current process; `enabled` describes startup
configuration. An inactive coordinator cannot shut down or wake the cluster.
An active coordinator with `dry_run: false` may make real changes. An active
`nut-monitor` can independently invoke its configured shutdown command even
when the coordinator is disabled or `nut_coordinator_dry_run` is true. The
coordinator setting does not affect that native monitor path.

On the primary, inspect NUT telemetry and its listening addresses:

```bash
ss -lnt '( sport = :3493 )'
upsc CBSups@127.0.0.1 ups.status
upsc CBSups@127.0.0.1 battery.runtime
upsc CBSups@127.0.0.1 battery.charge
upsc CBSups@127.0.0.1 ups.load
```

Replace `CBSups` and the address in these examples for your installation.
Each Proxmox node should be able to query the primary, for example:

```bash
upsc CBSups@192.168.50.20 ups.status
systemctl is-active nut-monitor
systemctl is-enabled nut-monitor
```

If the connection is refused, check `nut-server`, the Pi's interface address,
and `/etc/nut/upsd.conf`: the server needs a listener on the reachable Pi
address as well as loopback. `upsc -l` without a server address queries the
local machine, not necessarily the Pi.

For investigation, inspect recent logs and the durable phase on the Pi:

```bash
journalctl -u nut-server -u nut-cluster-manager -n 100 --no-pager
sudo -A python3 -c 'import json; print(json.load(open("/var/lib/nut-cluster/state.json")).get("phase"))'
```

The state file may not exist before the coordinator has run. Do not delete or
edit it to force recovery; investigate its phase and errors first. Review
logs for sensitive information before sharing them.

If the service cannot open `manager.py` with `Permission denied`, inspect
every component of its path with `namei -l /opt/nut-runtime/current/manager.py`.
The `nutcoord` service account needs to traverse the runtime directories and
read the program. Before correcting permissions or redeploying, stop the
service and review the deployed `enabled` and `dry_run` settings: restoring
access may allow an automatically restarting service to start real automation.

## Shutdown and recovery settings

The normal shutdown threshold is `nut_upssched_shutdown_runtime_seconds`
in [nut_runtime.yml](../../../inventories/group_vars/all/nut_runtime.yml), not
`runtime_reserve_seconds`. The role defaults provide fallback values.
While on battery, after `nut_upssched_onbatt_timer_seconds` (30 seconds by
default), normal shutdown preparation starts if reported runtime is **below**
the threshold or load is at least `nut_upssched_shutdown_load_percent`.
Both runtime and load telemetry must be valid for this normal trigger.
The coordinator polls periodically, so the transition is not instantaneous.

`nut_coordinator_config.runtime_reserve_seconds` is the emergency threshold:
on-battery runtime at or below it bypasses normal preparation and commits
best-effort shutdown. FSD also takes the emergency path. Do not raise this
reserve merely to make a normal test start earlier.

### Independent local runtime fallback

The secondary Proxmox nodes have an optional last-resort local shutdown path,
independent of the coordinator's SSH access. It is disabled by default. To
enable it, set `nut_local_fallback_enabled: true` and
`nut_monitor_enabled: true` for the intended nodes, after reviewing the
effective inventory and local shutdown behavior. The root-run systemd timer
checks the configured UPS on startup and then approximately every 15 seconds
after a check completes; each check only runs while `nut-monitor` is active.

The fallback requires `OB` status and a valid integer `battery.runtime` at or
below `nut_local_fallback_runtime_seconds`, initially 240 seconds. It rechecks
`OB` immediately before invoking `/usr/local/sbin/nut-pve-control
shutdown-local`. Missing or invalid telemetry and failed shutdown requests
are logged; telemetry failure does not itself trigger the fallback. A NUT
server communication failure prevents this telemetry-based check from working.
The existing upsmon native shutdown path remains independent and may still
shut down the host on a critical UPS condition or FSD.

Set the coordinator's `nut_coordinator_config.runtime_reserve_seconds` higher
than `nut_local_fallback_runtime_seconds` to give it an opportunity to act
first. The example inventory uses 300 and 240 seconds respectively: a
60-second difference in reported runtime. Equal thresholds can cause the
two paths to race. Even with a gap, runtime estimates can change suddenly,
and polling, SSH, guest and host shutdowns take time; the difference does not
guarantee the coordinator will finish first. In particular, the example
180-second guest shutdown budget exceeds the 60-second gap.

Local shutdown may interrupt guests and bypass coordinated HA/Ceph preparation.
Size both thresholds and their gap for measured on-battery behavior, coordinator
and host shutdown times, polling latency, and an adequate safety margin. A
lower fallback threshold allows more time for coordination but leaves less
runtime for local shutdown. Coordinator dry-run does **not** disable this fallback.
`nut_monitor_test_mode: true` suppresses its shutdown request, but is not a
substitute for an isolated test host and UPS. Review timer and monitor state
before deployment or testing, and do not induce a real outage for these checks.

For a future controlled test, an example normal threshold of 2100 seconds may
trigger early if actual **on-battery** runtime remains below it. A mains
reading of 1875 seconds does not guarantee that: UPS estimates and load can
change. Choose a test threshold above observed on-battery runtime, while
leaving ample shutdown reserve. Restore the original threshold after testing,
review the deployment, and verify the resulting effective runtime policy.
The 180-second guest budget is not the time needed to shut down the cluster.
UPS runtime and `ups.load` are estimates, not a guarantee of available energy.

Before COMMIT, power returning can cause rollback. After COMMIT, the
coordinator proceeds through shutdown and then waits for online power,
`min_restore_charge_percent` (50% in the example inventory), and
`ol_stable_seconds` (120 seconds) before sending WOL. Recovery does not yet
predict whether the UPS can support the load after hosts restart.

## Prerequisites for a real outage test

- Verify recent backups and a manual recovery plan, including physical access
  to every node. Allow a maintenance window and expect service interruption.
    - Done. PBS backup everynight
- Ensure the Pi and network equipment remain powered and connected throughout
  shutdown and recovery. If testing loss of mains, interrupt only the UPS
  **input** supply, never its battery-backed output to the running cluster.
    - Done, As planed.
- Test WOL individually from the Pi to each fully shut-down host using the
  configured MAC and broadcast network. A packet sent from another device to
  one node does not validate the coordinator's path to all nodes.
    - 3040 Done, 3050 Done , Pve2 toptone Done
- Verify the coordinator's deployed configuration, SSH key and host-key
  trust, wrapper permissions, NUT telemetry, and service state. Review the
  behavior of every native `nut-monitor`, including its shutdown command.
    - Done on primary Test SSH key and host-key trust, 
    - TODO on primary wrapper permissions,
    - Done on secondary every native `nut-monitor`, including its shutdown command
    - Done on primary NUT telemetry
- Note: Ceph exposes `noout` only as a cluster-wide flag (`ceph osd dump` →
  `flags_set`), so the wrapper reports and sets/clears it cluster-wide. If you
  already run with `noout` set, the coordinator leaves it untouched.
- Validate PVE HA status interpretation, Ceph `noout` operations,
  quorum, guest shutdown and restoration, and the complete recovery sequence
  in a controlled environment before relying on live automation.
    - Test plan and read-only commands are below. Production HA/Ceph mutations
      and end-to-end recovery remain unverified in an isolated environment.
- Review the coordinator's local logs after a dry-run, and inspect durable
  state before or after a real run. Dry-run suppresses coordinator mutations,
  still queries live systems, and keeps its simulated state only in memory:
  it does **not** save that state to disk. It does not suppress independent
  NUT monitor actions. QNAP forwarding is a useful copy, not the source of
  truth; review the Pi's journal first.
    - Log and state commands are below. QNAP forwarding is a separate check.

Do not enable real automation solely to test a threshold. If a node fails to
shut down or wake, or HA/Ceph health is unexpected, stop the test and use the
manual recovery plan rather than assuming automated recovery succeeded.

### Cluster preflight and test plan

Run these read-only commands on a Proxmox node before any test and save the
results with the maintenance record. They show a point-in-time baseline; they
do not test shutdown, `noout` mutation, HA disarm/re-arm, or recovery:

```bash
pvecm status
pvesh get /cluster/status --output-format json
ha-manager status --verbose
ceph -s
ceph quorum_status --format json
ceph osd dump --format json
pvesh get /cluster/resources --type vm --output-format json
pvesh get /cluster/ha/resources --output-format json
```

Confirm Corosync quorum, all expected nodes online, Ceph `HEALTH_OK` and
monitor quorum, expected per-OSD `noout` flags, and the guest/HA inventory.
Compare the actual output with the data the coordinator uses; an output that
looks healthy does not verify its parser. The restricted wrapper's
`preflight`, `ha-status`, `ceph-osds`, and `guest-list` commands are also
read-only, but invoking them through SSH is still a live-cluster query. To
compare the installed wrapper's parsed view with the commands above, run on a
Proxmox node:

```bash
sudo /usr/local/sbin/nut-pve-control preflight
sudo /usr/local/sbin/nut-pve-control ha-status
sudo /usr/local/sbin/nut-pve-control ceph-osds
sudo /usr/local/sbin/nut-pve-control guest-list
```

The preflight should report `ok: true`, quorum, all nodes online, Ceph monitor
quorum, `HEALTH_OK`, and no active migration or guest locks. Compare the OSD
IDs/flags and guest/HA entries to the native command output. These checks test
read/parse behavior only; they do not test how this cluster responds to
shutdown or recovery.

The repo's unit tests use fake PVE and UPS backends. Run them locally before
deployment:

```bash
python3 -m unittest discover -s Ansible/homelab/playbooks/roles/nut/tests -v
```

To validate actual HA/Ceph command semantics and the full sequence, use an
isolated test cluster with representative PVE/Ceph versions and disposable
guests. Record expected initial and final HA state, every OSD's flags, guest
states, node states, WOL arrivals, and recovery health. Do not manually issue
`ceph osd ...`, `ha-manager crm-command ...`, guest start/stop, or host
shutdown commands on the production cluster as a substitute for that test.
A coordinator dry-run only logs the requested mutations; it does not prove
that those mutations succeed or that recovery works.

### Inspect coordinator logs, dry-run, and state

The coordinator writes its normal logs to the Pi's systemd journal. On the
Pi, watch or inspect them with:

```bash
journalctl -u nut-cluster-manager --since "30 minutes ago" --no-pager
journalctl -u nut-cluster-manager -f
```

check config
```bash
sudo -A python3 -c 'import json; c=json.load(open("/etc/nut-cluster/runtime.json")); print({k:c[k] for k in ("enabled", "dry_run", "policy")})'
```

For a dry-run, first verify the **deployed** runtime config says
`enabled: true` and `dry_run: true`, verify native `nut-monitor` behavior, and
confirm the cluster is healthy. Do **not** create a real UPS outage just to
exercise dry-run on a production cluster: it will not shut down hosts, but it
also will not protect them from battery depletion. Use the fake-backend unit
tests or an isolated test system for a triggered dry-run. Never change to
`dry_run: false` merely to see if the path works. Expected journal evidence
includes UPS events and state transitions, preflight results, and
`DRY-RUN: ...` messages for intended mutations. No such log proves that the
underlying mutation would succeed.

Dry-run's in-memory simulated phase is not written to the state file. The
file may be absent, or it may still contain an older state from a previous
non-dry-run execution. Inspect a compact summary without dumping the entire
file:

```bash
sudo -A python3 -c '
import json
from pathlib import Path
p = Path("/var/lib/nut-cluster/state.json")
if not p.exists():
    print("state file absent")
else:
    state = json.loads(p.read_text())
    transaction = state.get("transaction")
    keys = ("committed", "emergency", "last_error", "noout_added", "unconfirmed_guests")
    print({
        "phase": state.get("phase"),
        "onbatt_since": state.get("onbatt_since"),
        "transaction": {key: transaction.get(key) for key in keys} if transaction else None,
    })
'
```

Before any real run, confirm whether that durable state is current and
understand any non-`RUNNING` phase or transaction. Do not delete or edit the
state file to force a desired phase. If it is unexpected, keep the service
stopped and investigate before continuing.

### QNAP syslog forwarding check

Remote syslog is separate from coordinator state and is not required for
shutdown/recovery. To check forwarding from the Pi, first validate the
configuration and service:

```bash
sudo -A rsyslogd -N1
systemctl is-active rsyslog
journalctl -u rsyslog --since "30 minutes ago" --no-pager
```

Then send a uniquely tagged test message from the Pi and find that exact tag
in the QNAP syslog viewer. This specifically tests rsyslog forwarding; it
does not review coordinator behavior:

```bash
logger -p user.notice -t nut-syslog-test "forwarding-check-$(date -Is)"
```

This verifies the test message path; it does not prove every coordinator
message arrived. The Pi journal remains authoritative if the QNAP is
unreachable. The role filters configured sudo/cron session noise from remote
forwarding, but should forward the coordinator's service logs.
