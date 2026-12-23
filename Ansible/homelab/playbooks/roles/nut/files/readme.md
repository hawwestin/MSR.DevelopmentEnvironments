# NUT role runtime files

The Python coordinator, UPS policy, and restricted Proxmox wrapper in this
directory are source files for `roles/nut`; Ansible installs only the runtime
components required on each host. Do not copy the repository or inventory to
the Raspberry Pi.

The coordinator uses strict SSH host-key checking. Its dedicated private key
and known-hosts file are provisioned from the controller only when
`nut_coordinator_enabled` is explicitly enabled. Never disable host-key checking
or commit private keys, plaintext passwords, or decrypted Vault data.

NUT account credentials belong in the inventory Vault file. Legacy
`users.vault` files are not deployed by the role.
