# NUT post-deployment test runbook

Use this runbook to check the deployed monitor and coordinator on the real
hosts without interrupting UPS power. Commands are run by the operator. The
examples assume `CBSups`, primary `rpi_ups` at `192.168.50.20`, and PVE
secondaries `pve2`, `opti3040`, and `opti3050`; substitute your actual values.
The [deployment guide](deployment.md) covers installation and prerequisites;
the [operations guide](operations.md) explains the shutdown policy.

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


## 1. Choose the test settings

Start with [nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml):

```yaml
nut_monitor_enabled: true
nut_monitor_test_mode: true
nut_local_fallback_enabled: false
nut_coordinator_enabled: true
nut_coordinator_dry_run: true
```

These are **test settings**, not an unattended shutdown configuration:

- The monitor starts, but test mode renders `MONITOR` power value `0`,
  `MINSUPPLIES 0` and a logger-only shutdown command. The scheduler uses test
  paths and a five-second timer. Normal automatic shutdown protection is not
  being tested or provided by these settings.
- The secondary fallback timer is disabled. If enabled separately, test-mode
  callback configuration suppresses its shutdown request; coordinator dry-run
  alone does not. Other UPS clients, including QNAP, are not protected by
  these settings and may still shut down independently.
- Coordinator dry-run suppresses its mutations and durable state writes, but
  can read the real UPS and query the real cluster. It does not protect the
  native monitor, and neither switch makes Ansible a preview.

Before deploying, verify UPS health, existing service configurations, all
independent UPS clients, backups and recovery access. Stop if reduced shutdown
protection or service interruption is unacceptable. A deployment changes
packages and services, can temporarily stop monitors, and also applies the
remote-syslog role. Check effective host and extra variables; inventory values
alone do not prove what is running. Do not unplug the UPS, inject event files,
change UPS settings, or trigger FSD for this test.

## 2. Local tests and deployment review

From the repository root, the unit tests use fake UPS/PVE backends and do not
contact the homelab:

```bash
python3 -m unittest discover -s Ansible/homelab/playbooks/roles/nut/tests -v
ansible-playbook -i localhost, Ansible/homelab/playbooks/roles/nut/tests/inventory.yml
```

The rendering test uses role defaults and explicit test values, not the live
inventory controls. It checks generated configuration only and does not prove
that the deployed configuration is safe.

Review the playbook's proposed changes from the controller:

```bash
export ANSIBLE_CONFIG="$PWD/Ansible/homelab/ansible.cfg"
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_secondary --check --diff
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_primary --check --diff
```

Review `--diff` privately: it can contain credentials. First-install check
mode skips some coordinator and timer checks. After reviewing the output and
confirming SSH keys, host-key trust, Vault access and the syslog destination,
the operator can deploy:

```bash
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml
```

Do not continue on a failed or partial deployment. Confirm services restarted
successfully with the deployed files; file contents alone do not prove a
running process reloaded them.

## 3. Check every monitor

On the primary and **each** secondary:

```bash
systemctl is-active nut-monitor
systemctl is-enabled nut-monitor
sudo -A awk '$1 == "MONITOR" {print "MONITOR target=" $2, "power=" $3, "role=" $6} $1 == "MINSUPPLIES" || $1 == "SHUTDOWNCMD" {print}' /etc/nut/upsmon.conf
sudo -A grep -E '^(PIPEFN|LOCKFN|CMDSCRIPT|AT ONBATT)' /etc/nut/upssched.conf
journalctl -u nut-monitor --since "15 minutes ago" --no-pager
```

Expect active and enabled; the primary role is `primary` and each PVE role is
`secondary`. Expect `power=0`, `MINSUPPLIES 0`, a `SHUTDOWNCMD` using
`/usr/bin/logger`, test pipe and lock under `/run/nut/upssched-test`, and
`AT ONBATT * START-TIMER onbatt 5`. The awk command deliberately omits the
monitor password. Investigate authentication, connectivity, failed service or
unexpected configuration before testing. The five-second timer is the
scheduler timer, not the coordinator's 30-second battery grace.

On **each secondary**, also check:

```bash
systemctl is-active nut-local-fallback.timer
systemctl is-enabled nut-local-fallback.timer
upsc CBSups@192.168.50.20 ups.status
```

With the settings above, the timer should be `inactive` and `disabled`. A
non-active/non-enabled `systemctl` check returns a nonzero exit status; compare
the displayed state rather than treating that alone as a failure. `upsc`
should return the live UPS status, normally containing `OL` while on mains.
Replace the UPS name and address as required.

## 4. Simulate a secondary callback

This optional check writes journal messages and broadcasts them to logged-in
users via `wall`. It does **not** simulate the monitor, scheduler timer, UPS,
fallback timer or coordinator. It runs only the secondary callback. Do not run
it on the primary: the primary uses a different callback that writes event
files.

On one secondary, after section 3 succeeds, check the deployed callback is
the test-mode client callback and inspect its thresholds:

```bash
sudo -A grep -E '^(RUNTIME_THRESHOLD|LOAD_THRESHOLD)=' /etc/nut/upssched-cmd
sudo -A grep -F 'Test mode: shutdown condition met; suppressing forced shutdown.' /etc/nut/upssched-cmd
```

Stop if the suppression text is absent or the installed script differs from
the reviewed role template. With the example positive runtime threshold, run:

```bash
sudo -A env UPSNAME=CBSups@192.168.50.20 NUT_TEST_UPS_STATUS=OB NUT_TEST_BATTERY_RUNTIME=0 NUT_TEST_UPS_LOAD=100 /etc/nut/upssched-cmd shutdowncritical
sudo -A env UPSNAME=CBSups@192.168.50.20 NUT_TEST_UPS_STATUS=OL NUT_TEST_BATTERY_RUNTIME=0 NUT_TEST_UPS_LOAD=100 /etc/nut/upssched-cmd shutdowncritical
journalctl -t upssched-cmd --since "5 minutes ago" --no-pager
```

For `OB`, expect `Test mode: shutdown condition met; suppressing forced
shutdown.` For `OL`, expect `No shutdown triggered: runtime/load below
approved policy.` The callback uses these test variables only when rendered
in monitor test mode. This does not test the independent fallback: its
`runtime-fallback` path always reads real UPS telemetry.

Test results 
```bash
root@opti3040:~# sudo -A env UPSNAME=CBSups@192.168.50.20 NUT_TEST_UPS_STATUS=OB NUT_TEST_BATTERY_RUNTIME=0 NUT_TEST_UPS_LOAD=100 /etc/nut/upssched-cmd shutdowncritical
root@opti3040:~# sudo -A env UPSNAME=CBSups@192.168.50.20 NUT_TEST_UPS_STATUS=OL NUT_TEST_BATTERY_RUNTIME=0 NUT_TEST_UPS_LOAD=100 /etc/nut/upssched-cmd shutdowncritical
root@opti3040:~# journalctl -t upssched-cmd --since "5 minutes ago" --no-pager
Dec 23 22:49:09 opti3040 upssched-cmd[1764563]: event=shutdowncritical upsname=CBSups@192.168.50.20 notifytype=shutdowncritical status=OB runtime=0s load=100%
Dec 23 22:49:09 opti3040 upssched-cmd[1764565]: Shutdown-critical notification received. status=OB runtime=0s load=100%
Dec 23 22:49:09 opti3040 upssched-cmd[1764567]: Test mode: shutdown condition met; suppressing forced shutdown.
Dec 23 22:49:14 opti3040 upssched-cmd[1764664]: event=shutdowncritical upsname=CBSups@192.168.50.20 notifytype=shutdowncritical status=OL runtime=0s load=100%
Dec 23 22:49:14 opti3040 upssched-cmd[1764666]: Shutdown-critical notification received. status=OL runtime=0s load=100%
Dec 23 22:49:14 opti3040 upssched-cmd[1764668]: No shutdown triggered: runtime/load below approved policy.
```

## 5. Check the coordinator and UPS

On the primary:

```bash
systemctl is-active nut-server nut-cluster-manager
systemctl is-enabled nut-server nut-cluster-manager
systemctl status nut-cluster-manager --no-pager -l
sudo -A python3 -c 'import json; c=json.load(open("/etc/nut-cluster/runtime.json")); print({k:c[k] for k in ("enabled", "dry_run", "policy")})'
ss -lnt '( sport = :3493 )'
upsc CBSups@127.0.0.1 ups.status
upsc CBSups@127.0.0.1 battery.runtime
upsc CBSups@127.0.0.1 battery.charge
upsc CBSups@127.0.0.1 ups.load
journalctl -u nut-server -u nut-cluster-manager --since "30 minutes ago" --no-pager
```

Expect active and enabled services, `enabled: true`, `dry_run: true`, reachable
UPS telemetry, and no repeated UPS query or coordinator errors. Inspect the
policy against [nut_runtime.yml](../../../inventories/group_vars/all/nut_runtime.yml).
Use `journalctl -u nut-cluster-manager -f` to follow new entries. Normal online
operation need not produce `DRY-RUN` messages; a lack of them is not proof of
failure or of an exercised shutdown path.

Optionally list settings the UPS reports as writable, **without changing
them**:

```bash
upsrw -l CBSups@127.0.0.1
```

Some UPS models expose no writable variables. `upsrw` without `-s` only lists
them; `upsrw -s` changes device/driver settings and is not a UPS-event
simulator. Do not change settings to force this test. Use `upsc` for telemetry.
See the [NUT upsrw manual](https://networkupstools.org/docs/man/upsrw.html).

Dry-run state is in memory; the durable state file can be absent or contain an
older real transaction, which the coordinator loads at startup. The
coordinator also consumes event files even in dry-run. Do not edit or delete
the state file to force a phase:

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
    print({"phase": state.get("phase"), "onbatt_since": state.get("onbatt_since"),
           "transaction": {key: transaction.get(key) for key in keys} if transaction else None})
'
```

If existing state is unexpected, keep the coordinator stopped and investigate
before real automation. A triggered coordinator dry-run must use fake
backends or an isolated host and test UPS/cluster. `DRY-RUN` messages record
intended actions, not proof that actual HA, Ceph, shutdown or recovery works.

### Optional: timed dummy-UPS sequence on an isolated system

The NUT `dummy-ups` driver can provide a timed sequence without unplugging a
UPS. **Use a separate test host or isolated VM and test NUT server with no
production UPS clients or production PVE targets.** Do not change the
physical UPS's `ups.conf` entry or replace its driver/port: that would break
real monitoring. The production role manages that file and would overwrite
manual changes on redeployment.

In the isolated NUT configuration, save the following as `/etc/nut/test.seq`:

```text
ups.status: OL
battery.charge: 100
battery.runtime: 900
ups.load: 20
TIMER 45
ups.status: OB
battery.charge: 80
battery.runtime: 600
ups.load: 75
TIMER 90
ups.status: OB LB
battery.charge: 10
battery.runtime: 200
ups.load: 75
TIMER 90
ups.status: OL
battery.charge: 100
battery.runtime: 900
ups.load: 20
TIMER 150
```

In **that isolated server's** `/etc/nut/ups.conf`, configure a separate test
device using the `dummy-ups` driver, for example:

```ini
[dummytest]
  driver = dummy-ups
  port = test.seq
  desc = "Isolated NUT test"
```

The sequence must be readable by the driver account. Configure and start the
test driver and NUT server using that environment's service manager, then
observe `upsc dummytest@127.0.0.1 ups.status`, `battery.runtime` and `ups.load`
over a complete cycle. On NUT 2.8 and later, `.seq` selects looping mode; the
last `TIMER` holds the restored state before the loop repeats. See the
[dummy-ups manual](https://networkupstools.org/docs/man/dummy-ups.html) for
driver and version details.

To exercise the coordinator, separately configure an isolated test coordinator
to use `dummytest@127.0.0.1`, `enabled: true`, `dry_run: true`, isolated state
and event paths, and only disposable PVE endpoints or fakes. Configure any
test monitor to use the dummy server and test-mode shutdown settings. Verify
the active settings before starting either service. No production NUT client
should be pointed at this server.

With the example policy, `OB` with load 75% exceeds the 70% normal threshold
after the 30-second battery grace; runtime 200 seconds reaches the 300-second
emergency reserve. The extra runtime/load values are necessary: charge and
status alone do not satisfy the normal coordinator policy. Watch the test
monitor and coordinator journals for events and phase transitions; `DRY-RUN`
actions require a functioning isolated PVE preflight/backend and are not
guaranteed merely by this sequence. Polling, preflight failures, existing
state and recovery timing affect observed transitions. This sequence loops;
stop the isolated test services when finished.

On the isolated dummy device only, `upsrw` can also change existing variables
interactively if authorized; looping sequences can overwrite those values.
Never use `upsrw -s` against the real UPS to simulate an outage.

## 6. Read-only cluster and log checks

On a PVE node, compare cluster status with the wrapper's parsed view:

```bash
pvecm status
pvesh get /cluster/status --output-format json
ha-manager status --verbose
ceph -s
ceph quorum_status --format json
ceph osd dump --format json
pvesh get /cluster/resources --type vm --output-format json
pvesh get /cluster/ha/resources --output-format json
sudo -A /usr/local/sbin/nut-pve-control preflight
sudo -A /usr/local/sbin/nut-pve-control ha-status
sudo -A /usr/local/sbin/nut-pve-control ceph-osds
sudo -A /usr/local/sbin/nut-pve-control guest-list
```

Expect quorum, all intended nodes online, Ceph `HEALTH_OK` and monitor quorum,
the expected OSD flags and guest/HA inventory. The wrapper preflight should
report `ok: true` and no migration or guest locks. These are point-in-time
read-only checks, not a shutdown or remote SSH-path test. Investigate any
differences; do not mutate HA/Ceph to test this runbook.

To also check the coordinator's actual SSH identity, strict host-key trust and
restricted sudo path, run this **read-only** `preflight` from the primary.
The example is for `opti3040`; use the node name and IP from the deployed runtime
configuration for each other node. Substitute the configured user and paths
if customized:

```bash
sudo -A -u nutcoord ssh -i /etc/nut-cluster/ssh/id_ansible_nut \
  -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile=/etc/nut-cluster/ssh/known_hosts \
  -o GlobalKnownHostsFile=/dev/null -o ConnectTimeout=6 \
  -o HostName=192.168.50.6 -o HostKeyAlias=opti3040 \
  ansible_nut@opti3040 sudo -n /usr/local/sbin/nut-pve-control preflight
```

Expect a JSON result with `ok: true`. Authentication, host-key, sudo or
preflight errors must be investigated; do not disable host-key checking.

Optional QNAP forwarding check on the primary:

```bash
sudo -A rsyslogd -N1
systemctl is-active rsyslog
journalctl -u rsyslog --since "30 minutes ago" --no-pager
logger -p user.notice -t nut-syslog-test "forwarding-check-$(date -Is)"
```

Find the unique tag and timestamp in QNAP's syslog viewer. This tests that
message path, not every coordinator message. The primary's journal is the
source of truth. Redact secrets and sensitive host details before sharing logs.

## 7. Separate WOL check

The checks above do not send WOL. Only in an approved maintenance window,
with recovery access and a safely shut-down target, test each host separately
from the primary. This really sends a packet and may start the host. Review
[WOL prerequisites](readme.wol.md) first; do not shut down a production node
solely to exercise the dry-run.

On the primary, using the target's configured MAC, coordinator broadcast
address and port (example shown), with `wakeonlan` installed:

```bash
wakeonlan -i 192.168.50.255 -p 9 AA:BB:CC:DD:EE:FF
```

Replace the example MAC. Confirm the target actually boots, becomes reachable
and rejoins the cluster; a successfully sent packet alone proves none of
these. Repeat for each target when approved. This manual test does not prove
the coordinator sent WOL or that automated recovery succeeds.
