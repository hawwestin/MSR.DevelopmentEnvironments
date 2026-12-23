# NUT operations and diagnostics

This is an experimental system, not a validated unattended shutdown solution.
See the [deployment guide](deployment.md) for setup and known limitations, and
the [post-deployment test runbook](test-deployed.md) for initial deployment and
release verification. This guide also covers normal, non-test operation and
diagnostics. Do not perform a real outage test until the prerequisites below
have been verified and a recovery plan is ready.

## What the testing switches do

`nut_coordinator_dry_run` and `nut_monitor_test_mode` control different paths:

- With coordinator enabled and `nut_coordinator_dry_run: false`, the
  coordinator can perform real HA/Ceph, guest, host and WOL actions according
  to its policy. With dry-run `true`, it logs intended mutations instead and
  does not save its simulated state. It still reads live systems and consumes
  event files. Dry-run does not protect the native NUT monitor.
- With `nut_monitor_test_mode: false`, the monitor uses its configured normal
  power value, minimum supplies and shutdown command. The independent
  secondary fallback can also request a real local shutdown when enabled and
  its threshold is met. With test mode `true`, test monitor/scheduler settings
  and a logger-only shutdown command are rendered, and the fallback callback
  suppresses its shutdown request.
- `nut_monitor_enabled` controls whether the monitor is enabled and running;
  test mode does not start or stop it. `nut_coordinator_enabled` independently
  controls the coordinator service.

These settings do not cover other UPS clients or make Ansible a preview.
Review the **deployed** configuration and service state below; inventory
values alone do not prove what is running. For test settings and safe initial
checks, see the [test runbook](test-deployed.md#1-choose-the-test-settings).

## Check the running system

Run these commands on the primary Pi:

```bash
systemctl is-active nut-server nut-monitor nut-cluster-manager
systemctl is-enabled nut-server nut-monitor nut-cluster-manager
systemctl status nut-server nut-monitor nut-cluster-manager --no-pager -l
sudo -A python3 -c 'import json; c=json.load(open("/etc/nut-cluster/runtime.json")); print({k:c[k] for k in ("enabled", "dry_run", "policy", "paths")})'
```

`active` describes the current process; `enabled` describes startup
configuration. If the coordinator is active with `enabled: true` and
`dry_run: false`, it may take real actions. A stopped coordinator does not
prevent a running monitor or an enabled fallback from acting independently.
The JSON command displays configuration, not proof the running process has
reloaded a subsequently edited file. Node addresses and SSH settings are also
in `/etc/nut-cluster/runtime.json`; review sensitive details before sharing it.

On the primary and **each secondary**, inspect the monitor without displaying
its password:

```bash
systemctl is-active nut-monitor
systemctl is-enabled nut-monitor
sudo -A awk '$1 == "MONITOR" {print "MONITOR target=" $2, "power=" $3, "role=" $6} $1 == "MINSUPPLIES" || $1 == "SHUTDOWNCMD" {print}' /etc/nut/upsmon.conf
sudo -A grep -E '^(PIPEFN|LOCKFN|CMDSCRIPT|AT ONBATT)' /etc/nut/upssched.conf
```

For normal mode, the role defaults use power `1`, `MINSUPPLIES 1`, a real
shutdown command and the non-test scheduler path; overrides can change these.
An active monitor can invoke its shutdown command on a critical condition or
FSD independently of the coordinator. Test mode instead renders power and
minimum supplies `0`, a logger-only command and separate scheduler paths.
Do not assume either set is deployed without checking it.

On each secondary, inspect the optional fallback timer and its recent checks:

```bash
systemctl is-active nut-local-fallback.timer
systemctl is-enabled nut-local-fallback.timer
systemctl status nut-local-fallback.timer --no-pager -l
journalctl -u nut-local-fallback.service --since "30 minutes ago" --no-pager
```

An inactive/disabled timer makes `systemctl is-active`/`is-enabled` return
nonzero; whether that is expected depends on the chosen configuration.
Read [independent local runtime fallback](#independent-local-runtime-fallback)
before enabling it.

On the primary, check the UPS and its listening addresses:

```bash
ss -lnt '( sport = :3493 )'
upsc CBSups@127.0.0.1 ups.status
upsc CBSups@127.0.0.1 battery.runtime
upsc CBSups@127.0.0.1 battery.charge
upsc CBSups@127.0.0.1 ups.load
```

On each secondary, query the primary, substituting your actual UPS name and IP:

```bash
upsc CBSups@192.168.50.20 ups.status
```

`OL` normally means online power; `OB` means on battery. Readings are
estimates and can be missing or stale. If the connection is refused, check
`nut-server`, the Pi's interface address and `/etc/nut/upsd.conf`: the server
needs a listener on the reachable Pi address as well as loopback. `upsc -l`
without a server address queries the local machine, not necessarily the Pi.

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

### Ceph-dependent guests and degraded recovery

Before enabling the coordinator, tag **every** VM and LXC that depends on
Ceph storage with the Proxmox tag `ceph`. The coordinator uses tags captured
in its shutdown snapshot, not automatic storage detection; it also checks
current tags before starting a guest. An untagged Ceph-dependent guest may
start while its storage is unavailable. Review tags after storage changes.
The former `nut-degraded-ok` tag is not required.

After all configured nodes are online, Corosync has quorum, there are no
migrations or locks, and the recovery stability delay has elapsed, the
coordinator may start previously running non-HA guests without the `ceph`
tag even if Ceph health or monitor quorum is unavailable. Ceph-tagged guests
wait for healthy Ceph. HA remains disarmed during degraded recovery, so even
non-Ceph HA guests wait. Failed non-Ceph health checks reset the stability
window. A verified warning caused solely by the transaction's own cluster-wide
`noout` flag is allowed; other Ceph warnings are degraded. After clearing its
own flag, the coordinator checks stability again before re-arming HA.

The coordinator does not disable Proxmox's native `onboot` behavior. Guests
can therefore start independently of these coordinator checks; configure and
test native startup separately if the Ceph gate is required. If power fails
again during recovery, the coordinator tries to disarm HA again but proceeds
with emergency shutdown even if the request fails.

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
    - Read-only commands are below. Production HA/Ceph mutations and
      end-to-end recovery remain unverified in an isolated environment.
- Review the coordinator's local logs after a dry-run, and inspect durable
  state before or after a real run. Dry-run suppresses coordinator mutations,
  still queries live systems, and keeps its simulated state only in memory:
  it does **not** save that state to disk. It does not suppress independent
  NUT monitor actions. QNAP forwarding is a useful copy, not the source of
  truth; review the Pi's journal first.
    - Log, state and QNAP forwarding commands are below.

Do not enable real automation solely to test a threshold. If a node fails to
shut down or wake, or HA/Ceph health is unexpected, stop the test and use the
manual recovery plan rather than assuming automated recovery succeeded.

## Cluster diagnostics and preflight

For routine diagnosis or before a controlled test, run these read-only
commands on a Proxmox node. Save a baseline with the maintenance record when
planning a test:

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

Check Corosync quorum, the expected online nodes, Ceph `HEALTH_OK` and monitor
quorum, OSD flags, and guest/HA inventory. Compare those results with the
restricted wrapper's read-only parsed view on the same node:

```bash
sudo -A /usr/local/sbin/nut-pve-control preflight
sudo -A /usr/local/sbin/nut-pve-control ha-status
sudo -A /usr/local/sbin/nut-pve-control ceph-osds
sudo -A /usr/local/sbin/nut-pve-control guest-list
```

The preflight should report `ok: true`, quorum, all nodes online, Ceph monitor
quorum, `HEALTH_OK`, and no active migration or guest locks. Compare the OSD
IDs/flags and guest/HA entries with the native output. These checks do not
perform or validate shutdown, HA disarm, Ceph mutation or recovery. A local
wrapper check also does not verify the coordinator's SSH route; the
[test runbook](test-deployed.md#6-read-only-cluster-and-log-checks) shows a
read-only SSH preflight from the Pi.

Preflight queries active tasks on each online node and reads each guest's
configuration. Tune `ssh_inventory_timeout_seconds` in `nut_coordinator_config`
for the cluster size; an incomplete or timed-out query blocks preflight. This
timeout can delay reaction to new UPS events, so measure it in an isolated
environment. Guest shutdown is submitted as a Proxmox task and polled by the
coordinator, so the 180-second guest timeout does not block UPS event handling.
The shutdown budget can expire before a guest stops; unconfirmed guests are
logged before node shutdown proceeds.

To validate actual HA/Ceph command semantics and the full sequence, use an
isolated test cluster with representative PVE/Ceph versions and disposable
guests. Record expected initial and final HA state, every OSD's flags, guest
states, node states, WOL arrivals, and recovery health. Do not manually issue
`ceph osd ...`, `ha-manager crm-command ...`, guest start/stop, or host
shutdown commands on the production cluster as a substitute for that test.
A coordinator dry-run only logs the requested mutations; it does not prove
that those mutations succeed or that recovery works.

## Inspect logs, coordinator configuration and state

On the primary, inspect recent service logs or follow the coordinator:

```bash
journalctl -u nut-server -u nut-monitor -u nut-cluster-manager --since "30 minutes ago" --no-pager
journalctl -u nut-cluster-manager -f
journalctl -t upssched-cmd-server --since "30 minutes ago" --no-pager
```

On a secondary, inspect monitor, callback and fallback logs:

```bash
journalctl -u nut-monitor -u nut-local-fallback.service --since "30 minutes ago" --no-pager
journalctl -t upssched-cmd --since "30 minutes ago" --no-pager
```

Look for communication failures, callback events, coordinator phase
transitions, preflight blocks, and failed actions. A quiet journal on an
online UPS is not proof that the shutdown sequence has been exercised.
`DRY-RUN` entries indicate intended actions only; they do not prove that the
real actions would succeed. Review logs for sensitive information before
sharing them.

On the primary, review the deployed coordinator policy and the names of
pending event files:

```bash
sudo -A python3 -c 'import json; c=json.load(open("/etc/nut-cluster/runtime.json")); print({k:c[k] for k in ("enabled", "dry_run", "policy", "paths")})'
sudo -A ls -la /run/nut-cluster/events
```

An event file is a hint that the coordinator consumes; do not create or
delete files to force a transition. The event directory may be absent if the
runtime is not installed or configured. Paths may differ if overridden.

In normal mode the coordinator persists its state in
`/var/lib/nut-cluster/state.json`. Dry-run loads existing state but does not
write its simulated transitions, so the file may be absent or may describe an
older real transaction. Inspect a compact summary on the primary:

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

Confirm whether durable state is current and understand any non-`RUNNING`
phase or transaction before a real run. Do not edit or delete the file to
force recovery. If state is unexpected, keep the service stopped and
investigate before continuing.

## QNAP syslog forwarding check

Remote syslog is separate from coordinator state and is not required for
shutdown/recovery. On the Pi, check configuration and service logs:

```bash
sudo -A rsyslogd -N1
systemctl is-active rsyslog
journalctl -u rsyslog --since "30 minutes ago" --no-pager
```

Send a uniquely tagged message, then look for the matching tag and timestamp
in the QNAP syslog viewer:

```bash
logger -p user.notice -t nut-syslog-test "forwarding-check-$(date -Is)"
```

This tests that message path, not every coordinator message. The Pi journal
remains the source of truth if QNAP is unreachable.
