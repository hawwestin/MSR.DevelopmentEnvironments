# NUT homelab configuration and deployment

For operational checks and controlled-test prerequisites, see the
[operations guide](operations.md).

This is an educational example, **not a validated autonomous power system**.
The inventory contains addresses and settings from one lab, not universal
defaults. No real outage/recovery or PVE 9.2 HA/Ceph integration test has
been completed. Recovery does not yet predict UPS runtime under the expected
post-WOL load. Review the switches in
[nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml) and
the [post-deployment test runbook](test-deployed.md); test settings do not
provide normal automatic shutdown protection.

The role can change services and system configuration even with the
coordinator disabled. `nut-monitor` can independently shut down a host on a
critical UPS event; coordinator dry-run does not suppress that native behavior.
Review existing monitor services and the entire plan before deploying or
simulating any power event.

## What to adapt

1. Edit [hosts.yml](../../../inventories/hosts.yml): set exactly one host in
   `nut_primary`, put the Proxmox hosts in `nut_secondary`, and replace example
   host names, `ansible_host` addresses, users and key paths. The Proxmox
   inventory host names must match the node names reported by PVE. Other
   containers and VMs are examples in [inventory.yml](../../../inventories/inventory.yml).
2. In [host_vars](../../../inventories/host_vars), create a directory for each
   PVE inventory name and set `nut_wol_mac` to the MAC address of its
   WOL-enabled NIC and `nut_shutdown_rank` to a positive integer (lower shuts
   down    first). Replace any `REPLACE` MAC placeholders. Enable and test WOL on
   each node and ensure the Pi can reach the broadcast network.
3. First review the service and safety switches in
   [nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml).
   Then check [NUT group settings](../../../inventories/group_vars/all/nut_runtime.yml):
   set `nut_ups_name`, `wol_broadcast` and the policy values for your UPS and
   cluster. `ups_host: 127.0.0.1` assumes the coordinator and NUT server run
   on the same host. The Pi address is derived from the first primary host's
   `ansible_host`; this example assumes exactly one primary. The address must
   be assigned to a network interface on the Pi: `upsd` listens on it and on
   loopback, independently of the primary monitor's `localhost` target.
4. Review the UPS hardware defaults in [defaults/main.yml](defaults/main.yml):
   the driver, USB vendor/product IDs and description describe the example
   CyberPower device. Override them for your hardware; provide the matching
   `vault_nut_ups_serial` in an encrypted Ansible Vault. Never commit secrets.
   The primary additionally needs `vault_nut_monitor_password`,
   `vault_nut_admin_password`, and `vault_nut_qnap_admin_password` for the
   configured NUT accounts. Review the always-configured QNAP compatibility
   device and account in [ups.conf.j2](templates/ups.conf.j2) and
   [upsd.users.j2](templates/upsd.users.j2), even if you have no QNAP.
5. Review [primary settings](../../../inventories/group_vars/nut_primary/vars.yml)
   and [Proxmox settings](../../../inventories/group_vars/proxmox/vars.yml).
   [Pi host override](../../../inventories/host_vars/rpi_ups/vars.yml)
   sets `nut_RUN_AS_USER: nut`; verify that the existing `nut` account has the
   necessary permissions before deployment. No custom `nutuser` account is
   configured by this example.
6. Review the separate `remote_syslog` role, which the NUT playbook also
   applies: its [defaults](../remote_syslog/defaults/main.yml) point to the
   example QNAP address. Set a suitable destination or adapt the playbook
   before running it. The unused QNAP fields formerly inside
   `nut_coordinator_config` did not configure syslog.
7. Bootstrap `ansible_mgr` and the restricted `ansible_nut` Linux account
   and its sudo policy using the existing
   [PVE bootstrap playbook](../../bootstrap-ansible-pve.yml). The NUT role
   installs the wrapper and, when runtime is enabled, adds the runtime public
   key; it does not create that account or sudo policy.

## Variable map and audit

Ansible combines inventory groups, `group_vars`, and `host_vars`; host variables
override group variables and role defaults. Variables set directly on the
role in [nut.yml](../../nut.yml), such as `nut_server` and `nut_mode`, take
precedence over inventory values. Extra vars take still higher precedence.
`group_vars/all` is visible to every inventory host; the coordinator is
rendered only on the primary, but `nut_coordinator_enabled` must also reach the
secondaries to install their runtime public key.

All remaining entries in [defaults/main.yml](defaults/main.yml) have a code
consumer, including references between defaults:

| Default variables | Consumer / purpose |
| --- | --- |
| `nut_server`, `nut_mode` | Role selection, mode checks, `nut.conf`. |
| `nut_monitor_enabled`, `nut_coordinator_enabled`, `nut_coordinator_dry_run`, `nut_monitor_test_mode` | Example inventory switches in [nut_controls.yml](../../../inventories/group_vars/all/nut_controls.yml). Role defaults provide fallbacks. These settings control different components; see the [role guide](readme.md#two-different-testing-switches). |
| `nut_RUN_AS_USER`, `nut_monitor_target_host`, `nut_monitor_user`, `nut_monitor_role`, `nut_monitor_power_value`, `nut_monitor_minsupplies`, `nut_monitor_shutdowncmd`, `nut_monitor_notifycmd` | `upsmon.conf`, monitor service; user/role also configure `upsd.users`. |
| `nut_server_port` | `upsd.conf` listener; the monitor template does not specify a non-default port, so a custom port needs further configuration. |
| `nut_ups_name`, `nut_ups_driver`, `nut_ups_port`, `nut_ups_vendor_id`, `nut_ups_product_id`, `nut_ups_serial`, `nut_ups_description`, `nut_ups_maxretry`, `nut_ups_sdorder` | UPS driver configuration; name also selects the driver and monitor target. |
| `nut_monitor_service`, `nut_server_service`, `nut_server_packages`, `nut_client_packages` | Package and service tasks/handlers. |
| `nut_monitor_deadtime_seconds`, `nut_monitor_finaldelay_seconds`, `nut_monitor_hostsync_seconds` | `upsmon.conf`; group settings select the primary/Proxmox HOSTSYNC values in `nut_runtime.yml`. `nut_monitor_shutdownexit` is an optional group setting. |
| `nut_coordinator_version` | Coordinator release path. The coordinator switches are listed above; `nut_coordinator_dry_run` does not protect the native NUT monitor or make Ansible deployment a preview. |
| `nut_coordinator_ssh_user`, `nut_coordinator_ssh_private_key_src`, `nut_coordinator_ssh_public_key_src`, `nut_coordinator_ssh_known_hosts_src` | Runtime SSH account and controller-side key/known-host sources. |
| `nut_coordinator_ssh_identity_file`, `nut_coordinator_ssh_known_hosts_file`, `nut_coordinator_wrapper`, `nut_coordinator_state_file`, `nut_coordinator_events_dir` | Rendered runtime paths; some also drive install/event tasks. These paths are coupled to hard-coded service, wrapper and tmpfiles paths; do not assume changing them alone relocates everything. |
| `nut_test_shutdowncmd`, `nut_test_upssched_dir`, `nut_test_upssched_pipe`, `nut_test_upssched_lock`, `nut_test_upssched_onbatt_timer_seconds` | Test-mode monitor/scheduler configuration controlled by `nut_monitor_test_mode`. This is not a substitute for an isolated test system. |
| `nut_local_fallback_enabled`, `nut_local_fallback_runtime_seconds` | Opt-in secondary local shutdown timer and independently configurable runtime threshold. The timer also requires `nut_monitor_enabled`; see the [operations guide](operations.md#independent-local-runtime-fallback). |
| `nut_upssched_pipe`, `nut_upssched_lock`, `nut_upssched_cmd`, `nut_upssched_onbatt_timer_seconds`, `nut_upssched_shutdown_runtime_seconds`, `nut_upssched_shutdown_load_percent` | Scheduler config/callbacks and coordinator thresholds. Scheduler paths are coupled to installed directories and callback paths. |




The runtime template normally builds `nodes` from `nut_secondary`, using each
host's inventory name, `ansible_host`, `nut_wol_mac` and
`nut_shutdown_rank`. For an existing custom inventory, an explicit
`nut_coordinator_config.nodes` list still takes precedence, as does an explicit
`nut_coordinator_config.ups_name`; avoid these overrides in new inventories to
keep a single source of truth.

## Policy and runtime SSH

Tune the example's NUT timing and threshold values together in
[nut_runtime.yml](../../../inventories/group_vars/all/nut_runtime.yml). Role
defaults remain as fallbacks for other inventories, and host/group overrides
can take precedence. The example's 30-second battery grace, 300-second
runtime threshold and 70% load threshold apply to both the coordinator and
the secondary scheduler. The runtime starts normal shutdown
when on battery after the grace period and either runtime is below the
threshold or load is at/above its threshold. The 240-second emergency reserve,
180-second guest shutdown budget after COMMIT, 50% minimum restore charge,
120-second stable-online delay, boot timeout, cluster stability delay and
retry interval are examples in `nut_coordinator_config`, not UPS guarantees.
The SSH timeout covers the entire remote wrapper command, not just connection
setup; longer PVE operations can time out even if they continue remotely. The
WOL retry interval is separate from the coordinator's polling interval.
The internal command timeouts, SSH connection options and service restart
delay are implementation limits and are not configured in this inventory file.
Measure your own shutdown and boot times and leave appropriate battery reserve.
The guest budget is **not** a deadline for the entire cluster to power off.

The default runtime identity is `~/.ssh/id_ansible_nut` on the Ansible
controller, with a matching `.pub`; it is copied to the primary only when
runtime is enabled. It must work non-interactively as `nutcoord`.
Provision a dedicated identity securely and protect its private key. The
controller's dedicated `~/.ssh/nut_known_hosts` is copied to the primary by default;
the general SSH `~/.ssh/known_hosts` is not copied. For each node,
verify node host-key fingerprints out of band and ensure entries use the
PVE inventory names, because runtime SSH uses those names as `HostKeyAlias`
while connecting to `ansible_host`. Never disable host-key checking.

On the WSL controller, from the repository root, preview the keys and then
enroll them under the inventory names (no SSH account password is needed):

```bash
python3 Ansible/homelab/enroll-host-keys.py --inventory Ansible/homelab/inventories/hosts.yml --group nut_secondary --inventory-alias --known-hosts "$HOME/.ssh/nut_known_hosts" --dry-run
python3 Ansible/homelab/enroll-host-keys.py --inventory Ansible/homelab/inventories/hosts.yml --group nut_secondary --inventory-alias --known-hosts "$HOME/.ssh/nut_known_hosts"
```

Compare **every** displayed fingerprint against each node's console or another
trusted source before confirming. For example, on a node's console use
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`, and use the equivalent
file for each other displayed key type. The helper does not independently
authenticate scanned keys. If a previously trusted key matches, additional
key types are reported but not added. The helper refuses changed trusted keys
or scans with no matching trusted key; investigate and handle legitimate
rotations manually.
Alias mode supports port 22 only, matching the current coordinator. A custom
`nut_coordinator_config.nodes` list must use matching inventory names and
addresses or its host keys must be enrolled separately.

The helper defaults to the controller's general `~/.ssh/known_hosts`, so
always pass the coordinator's path using `--known-hosts`. If you override
`nut_coordinator_ssh_known_hosts_src`, use that path instead. Copying an existing
entry into the dedicated file preserves its existing trust; it does not
independently verify the key. After host keys change, reapply the relevant
role when authorized to refresh the Pi's copy. The helper's default mode
without `--inventory-alias` remains address-based for other Ansible uses.

## Review before any deployment

From the repository root, use the actual YAML inventory:

```bash
export ANSIBLE_CONFIG="$PWD/Ansible/homelab/ansible.cfg"
ansible-inventory -i Ansible/homelab/inventories/hosts.yml --graph
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --syntax-check
python3 -m unittest discover -s Ansible/homelab/playbooks/roles/nut/tests -v
ansible-playbook -i localhost, Ansible/homelab/playbooks/roles/nut/tests/inventory.yml
```

These are local checks, not proof of correct host behavior. After configuring
Vault, SSH and the hosts, review check mode on selected hosts before any
deployment. Check mode may still connect to hosts and is not a substitute for
a safe test environment; `--diff` or inventory output may expose credentials.
Do not run a real UPS event or enable monitoring/coordinator automation until
you have verified the NUT configuration, the native critical-battery path,
SSH identities and host keys, PVE HA status parsing, cluster-wide Ceph `noout`
semantics, quorum behavior, WOL, and recovery under controlled conditions.
Tag every Ceph-dependent VM/LXC `ceph` and review native `onboot` behavior as
described in the [operations guide](operations.md#ceph-dependent-guests-and-degraded-recovery).
The `upsmon.conf` and `upsd.users` tasks suppress diff and log output because
their rendered templates contain passwords.


# Deployment
Main content in general readme.md along this file. Make sure to add any relevant notes or updates. 
```bash
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_secondary  --diff
ansible-playbook -i Ansible/homelab/inventories/hosts.yml Ansible/homelab/playbooks/nut.yml --limit nut_primary  --diff
```
# Next readme
For test deployment see [test-deployed.md](test-deployed.md)

For operational checks and see the [operations guide](operations.md).
