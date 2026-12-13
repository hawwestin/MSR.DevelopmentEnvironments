# NUT operations and controlled testing

This is an experimental system, not a validated unattended shutdown solution.
See the [deployment guide](deployment.md) for setup and known limitations.
Do not perform a real outage test until the prerequisites below have been
verified on the actual cluster and a recovery plan is ready.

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
when the coordinator is disabled or in dry-run.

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
in [defaults/main.yml](defaults/main.yml), not `runtime_reserve_seconds`.
While on battery, after `nut_upssched_onbatt_timer_seconds` (30 seconds by
default), normal shutdown preparation starts if reported runtime is **below**
the threshold or load is at least `nut_upssched_shutdown_load_percent`.
Both runtime and load telemetry must be valid for this normal trigger.
The coordinator polls periodically, so the transition is not instantaneous.

`nut_runtime_config.runtime_reserve_seconds` is the emergency threshold:
on-battery runtime at or below it bypasses normal preparation and commits
best-effort shutdown. FSD also takes the emergency path. Do not raise this
reserve merely to make a normal test start earlier.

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
- Validate PVE HA status interpretation, Ceph per-OSD `noout` operations,
  quorum, guest shutdown and restoration, and the complete recovery sequence
  in a controlled environment before relying on live automation.
    - Define Test plan, 
- Review logs and durable state after any dry-run. Dry-run suppresses
  coordinator mutations, but it is not an isolated rehearsal: it still
  queries live systems and persists coordinator state. It does not suppress
  independent NUT monitor actions. Do not carry an unexamined test state
  into a real run.
    - Define Test plan, what logs.

Do not enable real automation solely to test a threshold. If a node fails to
shut down or wake, or HA/Ceph health is unexpected, stop the test and use the
manual recovery plan rather than assuming automated recovery succeeded.
