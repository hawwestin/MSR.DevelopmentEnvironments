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

`nut_monitor_enabled` and `nut_runtime_enabled` default to `false`;
`nut_runtime_dry_run` defaults to `true`. Enabling NUT monitoring does not
enable the coordinator, and enabling the coordinator does not make it safe for
production. Keep these defaults until the complete behavior has been safely
tested on the actual hosts.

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

## Local coordinator tests

The focused unit tests use fake UPS/PVE backends and do not contact the
homelab. Run them from the repository root:

```bash
python3 -m unittest discover -s Ansible/homelab/playbooks/roles/nut/tests -v
```

Do not manually create event files in the runtime spool on a live Pi or
generate real UPS events as a test. Event integration still needs a controlled,
isolated NUT test environment.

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
