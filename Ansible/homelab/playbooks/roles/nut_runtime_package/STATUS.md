# Implementation review gates

This package is an Ansible/NUT configuration baseline and runtime polling scaffold. It does **not** implement the actual autonomous power-cycle yet. Do not turn `nut_runtime_enabled` on for unattended production shutdown.

Missing before live operation:
- transaction state machine and durable/idempotent phase transitions, process lock, restart recovery;
- complete dynamically discovered VM/CT manifest with node, HA status, original onboot/start order and stop/start validation;
- COMMIT boundary and rollback on OL before COMMIT;
- per-OSD noout discovery, prior-state check, transaction ownership, cleanup;
- safe sequential node shutdown and WOL start, timeout, quorum/Ceph stability gate;
- guest recovery that starts only pre-outage non-HA guests and leaves HA resources to HA;
- OB during recovery immediately cancels startup and completes shutdown;
- runtime reserve calibration and low-battery thresholds tested under actual load;
- secure Pi SSH known_hosts, `ansible_nut` key, sudo-wrapper negative tests;
- validate QNAP TCP syslog listener and queue persistence;
- verify CP1600EPFCLCD USB driver/device IDs and power-on-after-AC-return settings.

Current wrapper verbs are narrowly allowlisted; arbitrary shell arguments are rejected. `guest-stop` checks current VM location to reduce migration races. The wrapper is not yet a full privileged API. Audit sudoers and the script before granting its command to the coordinator account.

Use HA `disarm-ha freeze` for this lifecycle, not `ignore`; restore with `arm-ha` only after cluster health checks. Consider setting cluster HA shutdown policy to `freeze` so normal node poweroff does not trigger guest relocation.
