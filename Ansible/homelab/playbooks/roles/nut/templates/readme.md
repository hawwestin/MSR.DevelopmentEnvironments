# NUT Role Templates

The role configures a NUT server on the UPS-connected host and NUT clients on other hosts. The role currently targets `malina` as the server and `proxmox` as clients.

## Files Deployed

| File | Server | Clients | Purpose |
| --- | --- | --- | --- |
| `nut.conf.j2` | Yes | Yes | Sets NUT mode to `netserver` or `netclient`. |
| `upsmon.conf.j2` | Yes | Yes | Defines the UPS monitor account, role, shutdown command, and event notifications. |
| `upssched.conf.j2` | Yes | Yes | Maps UPS events to timers and callback commands. |
| `upssched-cmd` | Yes | Yes | Handles scheduled events and checks UPS status, runtime, and load. It is rendered as a template so thresholds come from role defaults. |
| `local-fallback.service.j2`, `local-fallback.timer.j2` | No | Yes | Root-run, opt-in local runtime check; the timer is enabled only with the monitor and fallback enabled. |
| `ups.conf.j2` | Yes | No | Configures the physical UPS driver and the QNAP compatibility dummy UPS. |
| `upsd.conf.j2` | Yes | No | Listens on localhost and the configured server address and port. |
| `upsd.users.j2` | Yes | No | Defines the UPS monitor, administrator, and QNAP compatibility accounts. |

The role installs server packages on the server and client packages on clients. It sets deployed configuration files to root ownership and the `nut` group.

## Current Event Behavior

`upsmon.conf.j2` configures the monitor to report events to `upssched`. The server is assigned the primary monitor role; clients use the secondary role. `MONITOR` power value and `MINSUPPLIES` are separate settings.

`upssched.conf.j2` starts an `onbatt` timer when the UPS reports `ONBATT`; `ONLINE` cancels that timer. When the timer expires, the callback logs the event. `LOWBATT`, communication events, and `SHUTDOWN` are sent directly to the callback.

`LOWBATT` is routed to the callback. A shutdown gate is met only when status contains `OB`, both runtime and load are valid non-negative integers, and either runtime is below its configured threshold or load is at or above its configured threshold. Missing or malformed readings fail closed. The callback currently logs a met gate but does not start cluster coordination or request FSD.

`SHUTDOWN` also uses the same logging gate. It does not request FSD or invoke
the local fallback; upsmon's native shutdown decision is independent.

When enabled, the separate timer invokes the client callback's
`runtime-fallback` action as root. It checks the configured UPS for `OB` and
valid runtime at or below `nut_local_fallback_runtime_seconds`, rechecks
status, then invokes the local Proxmox shutdown wrapper. Missing telemetry
blocks this action and is logged. Monitor test mode suppresses the request.
Configure the coordinator's emergency reserve above the fallback threshold to
give it an opportunity to act first. The fallback can still race the coordinator
and bypass cluster preparation; see the
[operations guide](../operations.md#independent-local-runtime-fallback).

## Current Service State

The role enables and starts `nut-monitor` only when `nut_monitor_enabled` is
true; otherwise it stops and disables it. The local fallback timer additionally
requires `nut_local_fallback_enabled`, which defaults to false. Its service
checks that the monitor is active before each invocation.

On the server, the role enables and starts `nut-server`, and starts `nut-driver-enumerator` if its unit is present. On clients, any existing local `nut-server` and `nut-driver-enumerator` services are stopped and disabled.

`nut_monitor_test_mode` defaults to `false`. When enabled, the generated monitor configuration has `MONITOR` power value `0` and a logger-only `SHUTDOWNCMD`; the callback logs to syslog and `wall` and suppresses the local fallback shutdown. Scheduler test events use separate runtime files and a five-second timer. This setting changes configuration only; `nut_monitor_enabled` separately controls whether the monitor service starts.

Do not enable `nut-monitor` or rely on its production shutdown behavior until the Proxmox HA and Ceph shutdown sequence is designed, reviewed, and explicitly approved.

## Credentials

The templates expect `vault_nut_monitor_password`, `vault_nut_admin_password`, and `vault_nut_qnap_admin_password`.



Default messages upsmon.conf
```conf
# --------------------------------------------------------------------------
# NOTIFYMSG - change messages sent by upsmon when certain events occur
#
# You can change the default messages to something else if you like.
#
# NOTIFYMSG <notify type> "message"
#
# NOTIFYMSG ONLINE      "UPS %s on line power"
# NOTIFYMSG ONBATT      "UPS %s on battery"
# NOTIFYMSG LOWBATT     "UPS %s battery is low"
# NOTIFYMSG FSD         "UPS %s: forced shutdown in progress"
# NOTIFYMSG COMMOK      "Communications with UPS %s established"
# NOTIFYMSG COMMBAD     "Communications with UPS %s lost"
# NOTIFYMSG SHUTDOWN    "Auto logout and shutdown proceeding"
# NOTIFYMSG REPLBATT    "UPS %s battery needs to be replaced"
# NOTIFYMSG NOCOMM      "UPS %s is unavailable"
# NOTIFYMSG NOPARENT    "upsmon parent process died - shutdown impossible"
```

NOTIFYMSG Types

```conf
# Possible values for <notify type>:
#
# ONLINE   : UPS is back online
# ONBATT   : UPS is on battery
# LOWBATT  : UPS has a low battery (if also on battery, it's "critical")
# FSD      : UPS is being shutdown by the primary (FSD = "Forced Shutdown")
# COMMOK   : Communications established with the UPS
# COMMBAD  : Communications lost to the UPS
# SHUTDOWN : The system is being shutdown
# REPLBATT : The UPS battery is bad and needs to be replaced
# NOCOMM   : A UPS is unavailable (can't be contacted for monitoring)
# NOPARENT : The process that shuts down the system has died (shutdown impossible)
```