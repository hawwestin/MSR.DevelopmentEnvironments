# NUT role

For inventory setup, a variable audit, and deployment safety checks, see the
[deployment guide](deployment.md). For service checks, thresholds, and
controlled-test prerequisites, see the [operations guide](operations.md).

## Homelab context

The UPS is connected by USB to the Raspberry Pi, which runs NUT Primary.
Proxmox nodes and the QNAP NAS are NUT clients. The Proxmox cluster has HA and
Ceph, so controlled shutdown must coordinate both rather than letting an
individual monitor make cluster decisions.

Playbooks that change NUT, Proxmox, HA, Ceph, or host power behavior are
user-run only. Do not deploy or induce real UPS events without the user's
explicit authorization.

## Role layout and configuration

All NUT-specific Ansible tasks, templates, runtime code, and the restricted
Proxmox wrapper are maintained under `roles/nut`. `tasks/main.yml` selects
Primary or Secondary configuration, installs the Proxmox agent on Secondary
hosts, and installs the optional coordinator on Primary. Read-only validation
tasks are in `tasks/validation.yml` and are not run by the default role flow.
The separate `remote_syslog` role is not part of NUT.

The role renders the common NUT configuration on server and client hosts. The
Primary additionally receives `ups.conf`, `upsd.conf`, and `upsd.users`.
Required Vault variables are `vault_nut_monitor_password`,
`vault_nut_admin_password`, and `vault_nut_qnap_admin_password`; do not commit
plaintext credentials.

An independent local runtime fallback is available on secondary Proxmox hosts.
It is **disabled by default** (`nut_local_fallback_enabled: false`). When
explicitly enabled alongside the monitor, it can shut down a local host
without coordinator approval; review the [operations guide](operations.md)
before enabling it.

The example inventory keeps `nut_monitor_enabled`, `nut_monitor_test_mode`,
and `nut_coordinator_enabled` false, and `nut_coordinator_dry_run` true, in
[nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml). Start
there to review the service and safety switches. The role defaults remain
fallbacks for other inventories. Enabling NUT monitoring does not enable the
coordinator, and enabling the coordinator does not make it safe for
production. Keep these values until the complete behavior has been safely
tested on the actual hosts.

### Two different testing switches

These settings protect different parts of the system; neither is a general
"make everything safe" switch:

| Setting | What it changes | What it does not change |
| --- | --- | --- |
| `nut_coordinator_dry_run` (default `true`) | The optional cluster coordinator. With `nut_coordinator_enabled: true`, it can evaluate events and report intended actions without carrying out coordinator mutations or saving its state. | It does not enable the coordinator, prevent Ansible from changing host configuration, or stop NUT's own `nut-monitor` from running its native shutdown behavior. |
| `nut_monitor_test_mode` (default `false`) | The NUT monitor and scheduler configuration. When enabled, the generated monitor uses test values and a logger-only shutdown command; the local fallback logs instead of shutting down, and the scheduler uses separate test paths and a shorter timer. | It does not enable or disable `nut-monitor`, simulate a UPS, or protect the coordinator. `nut_monitor_enabled` controls the service separately. |

For a first check, use the local tests below: they do not contact or change the
homelab. The inventory-rendering test checks generated configuration without
deploying it. Use `nut_coordinator_dry_run` when exercising coordinator logic in a
test environment; it only applies when the coordinator is enabled. Use
`nut_monitor_test_mode` to inspect or test monitor/scheduler behavior in an
isolated test setup. It can still read telemetry from the configured UPS and
write logs, so it is not a substitute for an isolated test UPS and host.
`ansible-playbook --check` is a separate Ansible preview and does not replace
either setting.

NUT daemons use the operating-system `nut` account/group. `ansible_mgr` is the
provisioning identity; `ansible_nut` is the restricted Proxmox SSH account.
When runtime is enabled, the role adds a dedicated runtime public key to
`ansible_nut`, installs its private key on the Pi for `nutcoord`, and deploys
strict known-host configuration. Private keys must remain outside Git.

The event callback records allowlisted events under
`/run/nut-cluster/events`. The coordinator polls live `upsc` telemetry and
treats event files only as hints. Missing or malformed telemetry blocks a
normal pre-COMMIT transition; FSD and the configured emergency runtime
reserve use the best-effort shutdown path.
After COMMIT, guest shutdown has a 180-second budget; any unconfirmed guests
are recorded before node shutdown continues.

The read-only preflight run on 2026-11-02 found `nut-monitor` active and
enabled on `pve2` and `opti3050` (inactive and disabled on `opti3040`). These
PVE monitors are secondary clients with power value 1 and `MINSUPPLIES 1`;
NUT's native critical-battery path can invoke `SHUTDOWNCMD` independently of
the callback. This is a point-in-time observation. Verify service state again
before any test or deployment, and do not induce a UPS event until the user
has reviewed the active monitor services.

## Local tests

Start with these local checks from the repository root. The unit tests use
fake UPS/PVE backends; the inventory-rendering test only renders configuration
on localhost. Neither connects to or changes a homelab host:

```bash
python3 -m unittest discover -s Ansible/homelab/playbooks/roles/nut/tests -v
ansible-playbook -i localhost, Ansible/homelab/playbooks/roles/nut/tests/inventory.yml
```

For an isolated coordinator test, the test inventory needs
`nut_coordinator_enabled: true` and `nut_coordinator_dry_run: true`; dry-run has no
effect if the coordinator is disabled. For a monitor/scheduler configuration
test, set `nut_monitor_test_mode: true` and leave `nut_monitor_enabled: false`
to render and review the files without starting the service. Only on a
separate test host with a test UPS should you consider enabling the monitor
service. Confirm the shutdown command, monitor values, service state, and
scheduler paths before generating any test event.

Neither setting stops Ansible from applying host changes or makes a production
UPS event safe. Do not manually create event files in the runtime spool on a
live Pi or induce a real outage as a test.

## Deployment review
Prepare trust ssh-key known-host file
```bash
python3 Ansible/homelab/enroll-host-keys.py --inventory Ansible/homelab/inventories/hosts.yml --group nut_secondary --inventory-alias --known-hosts "$HOME/.ssh/nut_known_hosts"
```


Only the user may run a deployment, after reviewing the diff. For a Proxmox
check-mode review, start `ssh-agent`, add the passphrase-protected key, then
run this from the repository root:

```bash
eval "$(ssh-agent -s)"
ssh-add ~/.ssh/id_rsa_windows

export ANSIBLE_CONFIG="$PWD/Ansible/homelab/ansible.cfg"
export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible/vault-password

ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit opti3040  --diff --check
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_secondary  --diff --check
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_primary  --diff --check
```

On a first install, check mode skips the coordinator release link and service
state checks if their directory or unit does not yet exist. Review the
reported skips; check mode cannot verify those changes until after installation.

Do not run a non-check deployment without the user's explicit authorization.
