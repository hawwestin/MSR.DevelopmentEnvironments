#!/usr/bin/python3
"""Durable NUT-to-Proxmox power lifecycle coordinator."""

import argparse
import fcntl
import json
import logging
import os
import re
import socket
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

if __package__:
    from .policy import (
        battery_charge,
        battery_runtime_seconds,
        is_forced_shutdown,
        is_on_battery,
        is_online,
        read_ups,
        shutdown_threshold_met,
        ups_load_percent,
    )
else:
    from policy import (
        battery_charge,
        battery_runtime_seconds,
        is_forced_shutdown,
        is_on_battery,
        is_online,
        read_ups,
        shutdown_threshold_met,
        ups_load_percent,
    )


LOG = logging.getLogger("nut-cluster-manager")
PHASE_RUNNING = "RUNNING"
PHASE_PREPARING = "PREPARING"
PHASE_ROLLING_BACK = "ROLLING_BACK"
PHASE_EMERGENCY = "EMERGENCY_SHUTDOWN"
PHASE_STOPPING_GUESTS = "STOPPING_GUESTS"
PHASE_SHUTTING_NODES = "SHUTTING_NODES"
PHASE_WAIT_ONLINE = "WAIT_FOR_ONLINE"
PHASE_WAIT_NODES = "WAIT_NODES"
PHASE_WAIT_CLUSTER = "WAIT_CLUSTER"
PHASE_DEGRADED = "DEGRADED_RECOVERY"
PHASE_STABILITY = "STABILITY_WINDOW"
PHASE_RECOVERING = "RECOVERING"


class CoordinatorError(RuntimeError):
    pass


class RemoteCommandError(CoordinatorError):
    def __init__(self, node: str, verb: str, returncode: int, stderr: str) -> None:
        self.node = node
        self.verb = verb
        self.returncode = returncode
        super().__init__(
            "PVE command {} on {} failed ({}): {}".format(
                verb, node, returncode, stderr.strip()
            )
        )


def load_config(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as config_file:
            config = json.load(config_file)
    except (OSError, json.JSONDecodeError) as error:
        raise CoordinatorError("Cannot load runtime config {}: {}".format(path, error))
    if not isinstance(config, dict):
        raise CoordinatorError("Runtime config must be a JSON object")
    return config


def validate_config(config: Dict[str, Any]) -> None:
    required = (
        "enabled",
        "dry_run",
        "ups_name",
        "ups_host",
        "nodes",
        "ssh",
        "policy",
        "paths",
    )
    missing = [key for key in required if key not in config]
    if missing:
        raise CoordinatorError("Missing runtime config keys: {}".format(", ".join(missing)))
    if not isinstance(config["enabled"], bool) or not isinstance(config["dry_run"], bool):
        raise CoordinatorError("Runtime enabled and dry_run settings must be booleans")
    for key in ("ups_name", "ups_host"):
        if not isinstance(config[key], str) or not config[key]:
            raise CoordinatorError("{} must be a non-empty string".format(key))
    if not isinstance(config["nodes"], list) or not config["nodes"]:
        raise CoordinatorError("Runtime config must contain at least one PVE node")
    if not isinstance(config["ssh"], dict):
        raise CoordinatorError("Runtime SSH configuration must be an object")
    for key in ("timeout_seconds", "inventory_timeout_seconds"):
        if key in config["ssh"] and (
            type(config["ssh"][key]) is not int or config["ssh"][key] < 1
        ):
            raise CoordinatorError("Runtime SSH {} must be a positive integer".format(key))
    if not isinstance(config["policy"], dict):
        raise CoordinatorError("Runtime policy must be an object")
    required_policy = (
        "onbatt_grace_seconds",
        "shutdown_runtime_threshold_seconds",
        "shutdown_load_threshold_percent",
        "emergency_runtime_reserve_seconds",
        "shutdown_budget_seconds",
        "minimum_restore_charge_percent",
        "ol_stable_seconds",
        "host_boot_timeout_seconds",
        "cluster_stable_seconds",
        "retry_interval_seconds",
        "wol_retry_seconds",
    )
    missing_policy = [key for key in required_policy if key not in config["policy"]]
    if missing_policy:
        raise CoordinatorError(
            "Missing runtime policy keys: {}".format(", ".join(missing_policy))
        )
    for key in required_policy:
        value = config["policy"][key]
        if type(value) is not int or value < 0:
            raise CoordinatorError(
                "Runtime policy {} must be a non-negative integer".format(key)
            )
    positive_policy = (
        "shutdown_runtime_threshold_seconds",
        "emergency_runtime_reserve_seconds",
        "shutdown_budget_seconds",
        "ol_stable_seconds",
        "host_boot_timeout_seconds",
        "cluster_stable_seconds",
        "retry_interval_seconds",
        "wol_retry_seconds",
    )
    if any(config["policy"][key] == 0 for key in positive_policy):
        raise CoordinatorError("Runtime duration and retry settings must be positive")
    if (
        config["policy"]["shutdown_load_threshold_percent"] > 100
        or config["policy"]["minimum_restore_charge_percent"] > 100
    ):
        raise CoordinatorError("Runtime UPS percentages must be between 0 and 100")
    if not isinstance(config["paths"], dict):
        raise CoordinatorError("Runtime paths must be an object")
    required_paths = ("state_file", "lock_file", "events_dir", "maintenance_file")
    missing_paths = [key for key in required_paths if not config["paths"].get(key)]
    if missing_paths:
        raise CoordinatorError(
            "Missing runtime paths: {}".format(", ".join(missing_paths))
        )
    if any(not isinstance(config["paths"][key], str) for key in required_paths):
        raise CoordinatorError("Runtime paths must be strings")
    names = set()
    for node in config["nodes"]:
        if not isinstance(node, dict):
            raise CoordinatorError("Each node entry must be an object")
        for key in ("name", "ip", "mac", "shutdown_rank"):
            if key not in node:
                raise CoordinatorError("Node entry is missing {}".format(key))
        if not isinstance(node["name"], str) or not node["name"]:
            raise CoordinatorError("PVE node name must be a non-empty string")
        if not isinstance(node["ip"], str) or not node["ip"]:
            raise CoordinatorError("PVE node address must be a non-empty string")
        if type(node["shutdown_rank"]) is not int or node["shutdown_rank"] < 1:
            raise CoordinatorError("PVE shutdown rank must be an integer")
        if config["enabled"]:
            mac = str(node["mac"]).replace(":", "").replace("-", "")
            if not re.fullmatch(r"[0-9a-fA-F]{12}", mac):
                raise CoordinatorError(
                    "Invalid WOL MAC for node {}".format(node["name"])
                )
        if node["name"] in names:
            raise CoordinatorError("Duplicate PVE node name: {}".format(node["name"]))
        names.add(node["name"])
    if config["enabled"]:
        ssh = config["ssh"]
        for key in ("user", "identity_file", "known_hosts_file", "wrapper"):
            if not ssh.get(key):
                raise CoordinatorError("Runtime SSH configuration is missing {}".format(key))


class StateStore:
    def __init__(self, state_path: str) -> None:
        self.path = Path(state_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict[str, Any]:
        try:
            with self.path.open("r", encoding="utf-8") as state_file:
                state = json.load(state_file)
        except FileNotFoundError:
            return self.initial()
        except (OSError, json.JSONDecodeError) as error:
            raise CoordinatorError("Cannot read durable state {}: {}".format(self.path, error))
        if not isinstance(state, dict) or state.get("version") != 1:
            raise CoordinatorError("Durable state has an unsupported format")
        phase = state.get("phase")
        if phase not in {
            PHASE_RUNNING,
            PHASE_PREPARING,
            PHASE_ROLLING_BACK,
            PHASE_EMERGENCY,
            PHASE_STOPPING_GUESTS,
            PHASE_SHUTTING_NODES,
            PHASE_WAIT_ONLINE,
            PHASE_WAIT_NODES,
            PHASE_WAIT_CLUSTER,
            PHASE_DEGRADED,
            PHASE_STABILITY,
            PHASE_RECOVERING,
        }:
            raise CoordinatorError("Durable state has invalid phase {!r}".format(phase))
        return state

    @staticmethod
    def initial() -> Dict[str, Any]:
        return {
            "version": 1,
            "phase": PHASE_RUNNING,
            "onbatt_since": None,
            "online_since": None,
            "transaction": None,
        }

    def save(self, state: Dict[str, Any]) -> None:
        temporary_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.path.parent),
                prefix=".state-",
                delete=False,
            ) as state_file:
                temporary_path = state_file.name
                os.fchmod(state_file.fileno(), 0o600)
                json.dump(state, state_file, sort_keys=True, indent=2)
                state_file.write("\n")
                state_file.flush()
                os.fsync(state_file.fileno())
            os.replace(temporary_path, self.path)
            directory_fd = os.open(str(self.path.parent), os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as error:
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)
            raise CoordinatorError("Cannot persist durable state: {}".format(error))


class PveClient:
    def __init__(self, config: Dict[str, Any]) -> None:
        self.nodes = config["nodes"]
        self.nodes_by_name = {node["name"]: node for node in self.nodes}
        self.ssh = config["ssh"]
        self.timeout = int(self.ssh.get("timeout_seconds", 20))
        self.inventory_timeout = int(self.ssh.get("inventory_timeout_seconds", 120))

    def _run(
        self,
        node: Dict[str, Any],
        verb: str,
        *arguments: str,
        allow_disconnect: bool = False
    ) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", verb):
            raise CoordinatorError("Invalid PVE wrapper verb")
        for argument in arguments:
            if not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,255}", argument):
                raise CoordinatorError("Invalid PVE wrapper argument")
        command = [
            "ssh",
            "-i",
            self.ssh["identity_file"],
            "-o",
            "BatchMode=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "UserKnownHostsFile={}".format(self.ssh["known_hosts_file"]),
            "-o",
            "GlobalKnownHostsFile=/dev/null",
            "-o",
            "ConnectTimeout=6",
            "-o",
            "ServerAliveInterval=5",
            "-o",
            "ServerAliveCountMax=2",
            "-o",
            "HostName={}".format(node["ip"]),
            "-o",
            "HostKeyAlias={}".format(node["name"]),
            "{}@{}".format(self.ssh["user"], node["name"]),
            "sudo",
            "-n",
            self.ssh["wrapper"],
            verb,
        ]
        command.extend(arguments)
        try:
            timeout = self.timeout
            if verb in ("preflight", "guest-list"):
                timeout = max(timeout, self.inventory_timeout)
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            if allow_disconnect:
                return ""
            raise CoordinatorError(
                "PVE command {} on {} timed out".format(verb, node["name"])
            ) from error
        if result.returncode:
            if allow_disconnect and result.returncode == 255:
                return ""
            raise RemoteCommandError(
                node["name"], verb, result.returncode, result.stderr
            )
        return result.stdout.strip()

    def _run_any(self, verb: str, *arguments: str) -> str:
        errors: List[str] = []
        for node in self.nodes:
            try:
                return self._run(node, verb, *arguments)
            except CoordinatorError as error:
                errors.append(str(error))
        raise CoordinatorError(
            "No PVE node completed {}: {}".format(verb, " | ".join(errors))
        )

    def _json_any(self, verb: str, *arguments: str) -> Any:
        output = self._run_any(verb, *arguments)
        try:
            return json.loads(output)
        except json.JSONDecodeError as error:
            raise CoordinatorError(
                "PVE command {} returned invalid JSON".format(verb)
            ) from error

    def preflight(self) -> Dict[str, Any]:
        result = self._json_any("preflight")
        if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
            raise CoordinatorError("PVE preflight returned an invalid response")
        return result

    def guests(self) -> List[Dict[str, Any]]:
        result = self._json_any("guest-list")
        if not isinstance(result, list):
            raise CoordinatorError("PVE guest-list did not return a JSON array")
        guests: List[Dict[str, Any]] = []
        for guest in result:
            if not isinstance(guest, dict):
                raise CoordinatorError("PVE guest-list contains an invalid entry")
            for key in ("id", "type", "node", "status", "ha", "startup_order", "tags"):
                if key not in guest:
                    raise CoordinatorError("Guest entry is missing {}".format(key))
            if guest["type"] not in ("qemu", "lxc"):
                raise CoordinatorError("Guest entry has unknown type")
            if guest["node"] not in self.nodes_by_name:
                raise CoordinatorError("Guest entry references an unknown node")
            if guest["status"] not in ("running", "stopped"):
                raise CoordinatorError("Guest entry has an unknown runtime state")
            guests.append(guest)
        return guests

    def osds(self) -> List[Dict[str, Any]]:
        result = self._json_any("ceph-osds")
        if not isinstance(result, list):
            raise CoordinatorError("PVE ceph-osds did not return a JSON array")
        for osd in result:
            if not isinstance(osd, dict) or not isinstance(osd.get("noout"), bool):
                raise CoordinatorError("Ceph OSD state is incomplete")
            if not re.fullmatch(r"[0-9]+", str(osd.get("id", ""))):
                raise CoordinatorError("Ceph OSD state has an invalid ID")
        return result

    def ha_status(self) -> Dict[str, Any]:
        result = self._json_any("ha-status")
        if not isinstance(result, dict) or not isinstance(result.get("disarmed"), bool):
            raise CoordinatorError("PVE HA status response is invalid")
        return result

    def set_cluster_noout(self) -> None:
        self._run_any("ceph-set-noout")

    def clear_cluster_noout(self) -> None:
        self._run_any("ceph-clear-noout")

    def disarm_ha(self) -> None:
        self._run_any("ha-disarm-freeze")

    def arm_ha(self) -> None:
        self._run_any("ha-arm")

    def guest_action(
        self, node_name: str, verb: str, guest: Dict[str, Any]
    ) -> Optional[str]:
        if verb not in ("guest-stop", "guest-start"):
            raise CoordinatorError("Unsupported guest action")
        node = self.nodes_by_name[node_name]
        output = self._run(node, verb, guest["type"], str(guest["id"]))
        if verb == "guest-start":
            return None
        try:
            response = json.loads(output)
        except json.JSONDecodeError as error:
            raise CoordinatorError("Guest shutdown returned invalid JSON") from error
        if isinstance(response, dict) and response.get("status") == "stopped":
            return None
        if (
            not isinstance(response, dict)
            or response.get("status") != "requested"
            or not isinstance(response.get("task"), str)
            or not re.fullmatch(r"UPID:[A-Za-z0-9_.@:-]{1,250}", response["task"])
        ):
            raise CoordinatorError("Guest shutdown returned an invalid task ID")
        return response["task"]

    def guest_stop_status(
        self, node_name: str, guest: Dict[str, Any], task: str
    ) -> Dict[str, Any]:
        if node_name not in self.nodes_by_name:
            raise CoordinatorError("Guest shutdown task references an unknown node")
        output = self._run(
            self.nodes_by_name[node_name], "guest-stop-status",
            guest["type"], str(guest["id"]), task,
        )
        try:
            result = json.loads(output)
        except json.JSONDecodeError as error:
            raise CoordinatorError("Guest shutdown status returned invalid JSON") from error
        if (
            not isinstance(result, dict)
            or result.get("status") not in ("running", "stopped")
            or (result["status"] == "stopped" and not isinstance(result.get("exitstatus"), str))
        ):
            raise CoordinatorError("Guest shutdown status is invalid")
        return result

    def node_online(self, node_name: str) -> bool:
        node = self.nodes_by_name[node_name]
        try:
            response = json.loads(self._run(node, "self-test"))
            return isinstance(response, dict) and response.get("ok") is True
        except (CoordinatorError, json.JSONDecodeError):
            return False

    def request_node_shutdown(self, node_name: str) -> None:
        node = self.nodes_by_name[node_name]
        self._run(node, "shutdown-local", allow_disconnect=True)

    def send_wol(self) -> None:
        broadcast = self.ssh.get("wol_broadcast", "255.255.255.255")
        port = int(self.ssh.get("wol_port", 9))
        packets = []
        for node in self.nodes:
            mac = str(node["mac"]).replace(":", "").replace("-", "")
            if not re.fullmatch(r"[0-9a-fA-F]{12}", mac):
                raise CoordinatorError(
                    "Invalid WOL MAC for node {}".format(node["name"])
                )
            packets.append(bytes.fromhex("FF" * 6 + mac * 16))
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                for packet in packets:
                    sender.sendto(packet, (broadcast, port))
        except OSError as error:
            raise CoordinatorError("Cannot send Wake-on-LAN packets: {}".format(error)) from error


class PveBackend(Protocol):
    nodes: List[Dict[str, Any]]
    nodes_by_name: Dict[str, Dict[str, Any]]

    def preflight(self) -> Dict[str, Any]: ...

    def guests(self) -> List[Dict[str, Any]]: ...

    def osds(self) -> List[Dict[str, Any]]: ...

    def ha_status(self) -> Dict[str, Any]: ...

    def set_cluster_noout(self) -> None: ...

    def clear_cluster_noout(self) -> None: ...

    def disarm_ha(self) -> None: ...

    def arm_ha(self) -> None: ...

    def guest_action(
        self, node_name: str, verb: str, guest: Dict[str, Any]
    ) -> Optional[str]: ...

    def guest_stop_status(
        self, node_name: str, guest: Dict[str, Any], task: str
    ) -> Dict[str, Any]: ...

    def node_online(self, node_name: str) -> bool: ...

    def request_node_shutdown(self, node_name: str) -> None: ...

    def send_wol(self) -> None: ...


class Coordinator:
    def __init__(
        self,
        config: Dict[str, Any],
        store: StateStore,
        pve: PveBackend,
        clock=time.time,
        ups_reader=read_ups,
    ) -> None:
        self.config = config
        self.store = store
        self.pve = pve
        self.clock = clock
        self.ups_reader = ups_reader
        self.policy = config["policy"]
        self.state = store.load()
        self.dry_run = bool(config["dry_run"])
        self.events_dir = Path(config["paths"]["events_dir"])

    def _save(self) -> None:
        if not self.dry_run:
            self.store.save(self.state)

    def _set_phase(self, phase: str) -> None:
        self.state["phase"] = phase
        self._save()
        LOG.info("state transition: %s", phase)

    def _mutate(self, description: str, operation) -> Any:
        if self.dry_run:
            LOG.warning("DRY-RUN: %s", description)
            return None
        return operation()

    def _drain_events(self) -> List[str]:
        events: List[str] = []
        try:
            event_files = sorted(self.events_dir.iterdir())
        except OSError as error:
            raise CoordinatorError(
                "Cannot read NUT event directory {}: {}".format(self.events_dir, error)
            ) from error
        for event_file in event_files:
            if event_file.name not in {
                "onbatt",
                "online",
                "lowbatt",
                "fsd",
                "commbad",
                "commok",
                "upsgone",
                "shutdowncritical",
                "replacebatt",
            }:
                continue
            events.append(event_file.name)
        if events:
            LOG.info("NUT event(s): %s", ", ".join(events))
        return events

    def _ack_events(self, events: List[str]) -> None:
        for event in events:
            try:
                (self.events_dir / event).unlink()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise CoordinatorError(
                    "Cannot acknowledge NUT event {}: {}".format(event, error)
                ) from error

    def _new_transaction(self, emergency: bool) -> None:
        now = self.clock()
        self.state["transaction"] = {
            "id": uuid.uuid4().hex,
            "started_at": now,
            "emergency": emergency,
            "committed": False,
            "snapshot": None,
            "noout_intent": [],
            "noout_added": [],
            "ha_was_armed": None,
            "ha_disarm_requested": False,
            "ha_disarm_last_attempt_at": None,
            "ha_arm_requested": False,
            "ha_arm_last_attempt_at": None,
            "shutdown_deadline_at": None,
            "unconfirmed_guests": [],
            "stopped_guests": [],
            "started_guests": [],
            "pending_guest_stops": {},
            "pending_guest_starts": {},
            "shutdown_nodes": {},
            "recovery_online_since": None,
            "recovery_onbatt_since": None,
            "boot_started_at": None,
            "health_stable_since": None,
            "health_mode": None,
            "last_wol_at": 0,
            "last_error": None,
        }
        self.state["onbatt_since"] = None
        self._set_phase(PHASE_EMERGENCY if emergency else PHASE_PREPARING)

    def _emergency_due(self, ups: Dict[str, str], events: List[str]) -> bool:
        if is_forced_shutdown(ups) or "fsd" in events:
            return True
        runtime = battery_runtime_seconds(ups)
        return (
            is_on_battery(ups)
            and runtime is not None
            and runtime <= int(self.policy["emergency_runtime_reserve_seconds"])
        )

    def _shutdown_triggered(self, ups: Dict[str, str], now: float) -> bool:
        if not is_on_battery(ups):
            self.state["onbatt_since"] = None
            self._save()
            return False
        if self.state["onbatt_since"] is None:
            self.state["onbatt_since"] = now
            self._save()
            return False
        elapsed = now - float(self.state["onbatt_since"])
        return elapsed >= int(self.policy["onbatt_grace_seconds"]) and shutdown_threshold_met(
            ups,
            int(self.policy["shutdown_runtime_threshold_seconds"]),
            int(self.policy["shutdown_load_threshold_percent"]),
        )

    def tick(self, ups: Optional[Dict[str, str]]) -> None:
        events = self._drain_events()
        self._process_tick(ups, events)
        self._ack_events(events)

    def _process_tick(self, ups: Optional[Dict[str, str]], events: List[str]) -> None:
        now = self.clock()
        phase = self.state["phase"]
        emergency = self._emergency_due(ups or {}, events)

        if phase == PHASE_RUNNING:
            if emergency:
                self._new_transaction(emergency=True)
            elif Path(self.config["paths"]["maintenance_file"]).exists():
                return
            elif ups and self._shutdown_triggered(ups, now):
                self._new_transaction(emergency=False)
            else:
                return
            phase = self.state["phase"]

        if phase == PHASE_PREPARING:
            if emergency:
                self.state["transaction"]["emergency"] = True
                self._save()
                self._set_phase(PHASE_EMERGENCY)
                phase = PHASE_EMERGENCY
            elif ups and is_online(ups):
                self._set_phase(PHASE_ROLLING_BACK)
                phase = PHASE_ROLLING_BACK
            elif not ups or not is_on_battery(ups):
                LOG.warning("UPS telemetry unavailable or not on battery; COMMIT blocked")
                return
            else:
                self._prepare()
                return

        if phase == PHASE_ROLLING_BACK:
            self._rollback()
            return

        if phase == PHASE_EMERGENCY:
            tx = self.state["transaction"]
            tx["committed"] = True
            tx["shutdown_deadline_at"] = now + int(
                self.policy["shutdown_budget_seconds"]
            )
            self._save()
            self._best_effort_prepare()
            self._set_phase(PHASE_STOPPING_GUESTS)
            phase = PHASE_STOPPING_GUESTS

        if phase == PHASE_STOPPING_GUESTS:
            self._stop_guests()
            return

        if phase == PHASE_SHUTTING_NODES:
            self._shutdown_nodes(now)
            return

        if phase in (PHASE_WAIT_ONLINE, PHASE_WAIT_NODES, PHASE_WAIT_CLUSTER,
                     PHASE_DEGRADED, PHASE_STABILITY, PHASE_RECOVERING):
            self._recover(ups, now, emergency)

    def _prepare(self) -> None:
        tx = self.state["transaction"]
        try:
            preflight = self.pve.preflight()
            if not self._preflight_allows_commit(preflight):
                tx["last_error"] = "; ".join(preflight.get("issues", []))
                self._save()
                LOG.warning("preflight blocked COMMIT: %s", tx["last_error"])
                return

            if tx["snapshot"] is None:
                ha = self.pve.ha_status()
                tx["snapshot"] = {
                    "guests": self.pve.guests(),
                    "osds": self.pve.osds(),
                    "ha_disarmed": ha["disarmed"],
                }
                tx["ha_was_armed"] = not ha["disarmed"]
                self._save()

            snapshot_osds = tx["snapshot"]["osds"]
            if not snapshot_osds:
                raise CoordinatorError("Ceph OSD inventory is empty")
            snapshot_ids = {str(osd["id"]) for osd in snapshot_osds}
            if not snapshot_ids.issubset(
                {str(osd["id"]) for osd in self.pve.osds()}
            ):
                raise CoordinatorError("Ceph OSD inventory changed during pre-commit")

            if not all(bool(osd["noout"]) for osd in snapshot_osds):
                current_osds = self.pve.osds()
                if not all(bool(osd["noout"]) for osd in current_osds):
                    tx["noout_intent"] = ["cluster"]
                    self._save()
                    self._mutate(
                        "set cluster-wide Ceph noout",
                        self.pve.set_cluster_noout,
                    )
                    if not self.dry_run:
                        if not all(
                            bool(osd["noout"]) for osd in self.pve.osds()
                        ):
                            raise CoordinatorError(
                                "Ceph did not confirm cluster-wide noout"
                            )
                    tx["noout_added"] = sorted(snapshot_ids, key=int)
                    tx["noout_intent"] = []
                    self._save()

            if tx["ha_was_armed"]:
                ha = self.pve.ha_status()
                if not ha["disarmed"]:
                    last_attempt = tx["ha_disarm_last_attempt_at"]
                    if (
                        self.dry_run
                        or last_attempt is None
                        or self.clock() - float(last_attempt)
                        >= int(self.policy["retry_interval_seconds"])
                    ):
                        tx["ha_disarm_requested"] = True
                        tx["ha_disarm_last_attempt_at"] = self.clock()
                        self._save()
                        try:
                            self._mutate("disarm HA in freeze mode", self.pve.disarm_ha)
                        except CoordinatorError:
                            tx["ha_disarm_requested"] = False
                            tx["ha_disarm_last_attempt_at"] = None
                            self._save()
                            raise
                    if not self.dry_run:
                        LOG.info("waiting for HA to reach disarmed state")
                        return

            final_preflight = self.pve.preflight()
            if not self._preflight_allows_commit(final_preflight):
                tx["last_error"] = "; ".join(final_preflight.get("issues", []))
                self._save()
                LOG.warning("final preflight blocked COMMIT: %s", tx["last_error"])
                return

            try:
                latest_ups = self.ups_reader(
                    self.config["ups_name"], self.config["ups_host"]
                )
            except (OSError, subprocess.SubprocessError) as error:
                LOG.error("UPS recheck before COMMIT failed: %s", error)
                return
            if self._emergency_due(latest_ups, []):
                tx["emergency"] = True
                self._set_phase(PHASE_EMERGENCY)
                return
            if is_online(latest_ups):
                self._set_phase(PHASE_ROLLING_BACK)
                return
            if (
                not is_on_battery(latest_ups)
                or battery_runtime_seconds(latest_ups) is None
                or ups_load_percent(latest_ups) is None
            ):
                LOG.warning("UPS recheck before COMMIT is incomplete; COMMIT blocked")
                return

            tx["committed"] = True
            tx["shutdown_deadline_at"] = self.clock() + int(
                self.policy["shutdown_budget_seconds"]
            )
            self._set_phase(PHASE_STOPPING_GUESTS)
        except CoordinatorError as error:
            tx["last_error"] = str(error)
            self._save()
            LOG.exception("pre-commit operation failed; will retry")

    def _ceph_healthy(self, preflight: Dict[str, Any]) -> bool:
        if not preflight.get("ceph_mon_quorum"):
            return False
        if preflight.get("ceph_health_status") == "HEALTH_OK":
            return True
        tx = self.state["transaction"]
        checks = preflight.get("ceph_health_checks")
        if (
            preflight.get("ceph_health_status") != "HEALTH_WARN"
            or not tx["noout_added"]
            or not isinstance(checks, dict)
            or set(checks) != {"OSDMAP_FLAGS"}
        ):
            return False
        check = checks["OSDMAP_FLAGS"]
        if not isinstance(check, dict) or not isinstance(check.get("summary"), dict):
            return False
        if check["summary"].get("message") != "noout flag(s) set":
            return False
        osds = self.pve.osds()
        return bool(osds) and all(osd["noout"] for osd in osds)

    def _preflight_allows_commit(self, preflight: Dict[str, Any]) -> bool:
        return (
            self._non_ceph_preflight_ok(preflight)
            and self._ceph_healthy(preflight)
        )

    def _non_ceph_preflight_ok(self, preflight: Dict[str, Any]) -> bool:
        online = preflight.get("online_nodes")
        issues = preflight.get("issues")
        return (
            preflight.get("quorate") is True
            and isinstance(online, list)
            and all(isinstance(node, str) for node in online)
            and set(self.pve.nodes_by_name).issubset(set(online))
            and preflight.get("migrations") == []
            and preflight.get("locks") == []
            and isinstance(issues, list)
            and all(
                isinstance(issue, str)
                and (
                    issue in ("Ceph monitor quorum is unavailable", "Ceph is not HEALTH_OK")
                    or issue.startswith("Ceph query failed: ")
                )
                for issue in issues
            )
        )

    def _best_effort_prepare(self) -> None:
        tx = self.state["transaction"]
        if tx["snapshot"] is None:
            try:
                tx["snapshot"] = {
                    "guests": self.pve.guests(),
                    "osds": [],
                    "ha_disarmed": False,
                }
                self._save()
            except CoordinatorError:
                LOG.exception(
                    "emergency guest snapshot failed; node shutdown will continue"
                )
        try:
            ha = self.pve.ha_status()
            if tx["ha_was_armed"] is None:
                tx["ha_was_armed"] = not ha["disarmed"]
                self._save()
            if not ha["disarmed"] and not tx["ha_disarm_requested"]:
                tx["ha_disarm_requested"] = True
                self._save()
                self._mutate("emergency best-effort HA disarm", self.pve.disarm_ha)
        except CoordinatorError:
            LOG.exception("emergency best-effort HA disarm failed")

    def _rollback(self) -> None:
        tx = self.state["transaction"]
        uncertain = set(tx["noout_intent"])
        owned = set(tx["noout_added"]) | uncertain
        if owned and not self.dry_run:
            current_osds = {
                str(osd["id"]): osd["noout"]
                for osd in self.pve.osds()
            }
            if not current_osds:
                raise CoordinatorError("Cannot verify cluster noout with an empty OSD inventory")
            if any(current_osds.values()):
                self._mutate(
                    "clear transaction-owned cluster-wide noout",
                    self.pve.clear_cluster_noout,
                )
                tx["noout_added"] = []
                tx["noout_intent"] = []
                self._save()
        elif owned:
            self._mutate(
                "clear transaction-owned cluster-wide noout",
                self.pve.clear_cluster_noout,
            )
        if tx["ha_was_armed"]:
            ha = self.pve.ha_status()
            if ha["disarmed"]:
                last_attempt = tx["ha_arm_last_attempt_at"]
                if (
                    not tx["ha_arm_requested"]
                    or last_attempt is None
                    or self.clock() - float(last_attempt)
                    >= int(self.policy["retry_interval_seconds"])
                ):
                    tx["ha_arm_requested"] = True
                    tx["ha_arm_last_attempt_at"] = self.clock()
                    self._save()
                    try:
                        self._mutate(
                            "re-arm HA after pre-COMMIT rollback", self.pve.arm_ha
                        )
                    except CoordinatorError:
                        tx["ha_arm_requested"] = False
                        tx["ha_arm_last_attempt_at"] = None
                        self._save()
                        raise
                if not self.dry_run:
                    return
        if uncertain:
            LOG.critical(
                "rollback included OSD flag operations interrupted before confirmation: %s",
                ", ".join(sorted(uncertain)),
            )
        self.state = self.store.initial()
        self._save()

    def _running_guests(self) -> List[Dict[str, Any]]:
        snapshot = self.state["transaction"]["snapshot"]
        if not snapshot:
            return []
        return [
            guest for guest in snapshot["guests"]
            if guest["status"] == "running"
        ]

    def _stop_guests(self) -> None:
        tx = self.state["transaction"]
        deadline = tx.get("shutdown_deadline_at")
        if deadline is not None and self.clock() >= float(deadline):
            pending_guests = [
                guest
                for guest in self._running_guests()
                if "{}:{}".format(guest["type"], guest["id"])
                not in tx["stopped_guests"]
            ]
            try:
                current = self.pve.guests()
            except CoordinatorError:
                LOG.exception("cannot confirm guest state after shutdown budget expired")
                current = []
            current_by_id = {
                (str(guest["id"]), guest["type"]): guest
                for guest in current
            }
            tx["unconfirmed_guests"] = [
                "{}:{}".format(guest["type"], guest["id"])
                for guest in pending_guests
                if current_by_id.get(
                    (str(guest["id"]), guest["type"]), {}
                ).get("status")
                != "stopped"
            ]
            if tx["unconfirmed_guests"]:
                LOG.critical(
                    "guest shutdown budget expired; proceeding to node shutdown "
                    "with unconfirmed guests: %s",
                    ", ".join(tx["unconfirmed_guests"]),
                )
                self._save()
            self._set_phase(PHASE_SHUTTING_NODES)
            return
        try:
            current = self.pve.guests()
        except CoordinatorError:
            if tx["emergency"]:
                LOG.exception("cannot list guests during emergency shutdown")
                self._set_phase(PHASE_SHUTTING_NODES)
                return
            LOG.exception("guest inventory unavailable; will retry")
            return
        current_by_id = {
            (str(guest["id"]), guest["type"]): guest
            for guest in current
        }
        pending = [
            guest for guest in self._running_guests()
            if "{}:{}".format(guest["type"], guest["id"])
            not in tx["stopped_guests"]
        ]
        pending.sort(
            key=lambda guest: (
                int(guest["startup_order"]),
                int(self.pve.nodes_by_name[guest["node"]]["shutdown_rank"]),
            ),
            reverse=True,
        )
        if not pending:
            self._set_phase(PHASE_SHUTTING_NODES)
            return
        guest = pending[0]
        identity = (str(guest["id"]), guest["type"])
        guest_key = "{}:{}".format(guest["type"], guest["id"])
        latest = current_by_id.get(identity)
        if latest is None:
            if tx["emergency"]:
                LOG.error("guest %s disappeared during emergency shutdown", identity)
                tx["stopped_guests"].append(guest_key)
                self._save()
                return
            raise CoordinatorError("Guest {} disappeared before shutdown".format(identity))
        if latest["status"] == "stopped":
            tx["stopped_guests"].append(guest_key)
            tx["pending_guest_stops"].pop(guest_key, None)
            self._save()
            return
        pending_stop = tx["pending_guest_stops"].get(guest_key)
        if isinstance(pending_stop, dict):
            try:
                status = self.pve.guest_stop_status(
                    pending_stop["node"], latest, pending_stop["task"]
                )
            except CoordinatorError:
                LOG.exception("cannot confirm shutdown task for %s; will retry", guest_key)
                return
            if status["status"] == "running":
                return
            if status["exitstatus"] != "OK":
                tx["last_error"] = "Guest {} shutdown failed: {}".format(
                    guest_key, status["exitstatus"]
                )
                LOG.error("%s", tx["last_error"])
                self._save()
            else:
                LOG.warning("shutdown task for %s finished but guest is still running", guest_key)
            last_attempt = pending_stop["at"]
        else:
            # Existing transactions may contain a timestamp from the older wrapper.
            last_attempt = pending_stop
        if last_attempt is not None and self.clock() - float(last_attempt) < int(
            self.policy["retry_interval_seconds"]
        ):
            return
        try:
            task = self._mutate(
                "stop {} guest {}".format(guest["type"], guest["id"]),
                lambda: self.pve.guest_action(
                    latest["node"], "guest-stop", latest
                ),
            )
            if self.dry_run:
                tx["stopped_guests"].append(guest_key)
            elif task is not None:
                tx["pending_guest_stops"][guest_key] = {
                    "at": self.clock(), "node": latest["node"], "task": task,
                }
            else:
                tx["pending_guest_stops"][guest_key] = self.clock()
            self._save()
        except CoordinatorError:
            if tx["emergency"]:
                LOG.exception("emergency guest stop failed; continuing best effort")
                tx["stopped_guests"].append(guest_key)
                self._save()
            else:
                LOG.exception("guest stop failed; will retry")

    def _shutdown_nodes(self, now: float) -> None:
        tx = self.state["transaction"]
        ordered_nodes = sorted(
            self.pve.nodes,
            key=lambda node: int(node["shutdown_rank"]),
        )
        for node in ordered_nodes:
            name = node["name"]
            if tx["shutdown_nodes"].get(name) == "offline":
                continue
            if self.pve.node_online(name):
                last_attempt = float(tx["shutdown_nodes"].get(name, 0))
                if now - last_attempt < int(self.policy["retry_interval_seconds"]):
                    return
                tx["shutdown_nodes"][name] = now
                self._save()
                try:
                    self._mutate(
                        "power off PVE node {}".format(name),
                        lambda name=name: self.pve.request_node_shutdown(name),
                    )
                except CoordinatorError:
                    LOG.exception("node shutdown request failed; will retry")
                return
            tx["shutdown_nodes"][name] = "offline"
            self._save()
            return
        self._set_phase(PHASE_WAIT_ONLINE)

    def _recovery_power_loss(self, ups: Optional[Dict[str, str]], now: float) -> bool:
        tx = self.state["transaction"]
        if not ups or not is_on_battery(ups):
            tx["recovery_onbatt_since"] = None
            self._save()
            return False
        if tx.get("recovery_onbatt_since") is None:
            tx["recovery_onbatt_since"] = now
            self._save()
        elapsed = now - float(tx["recovery_onbatt_since"])
        return elapsed >= int(self.policy["onbatt_grace_seconds"]) and shutdown_threshold_met(
            ups,
            int(self.policy["shutdown_runtime_threshold_seconds"]),
            int(self.policy["shutdown_load_threshold_percent"]),
        )

    def _recover(
        self,
        ups: Optional[Dict[str, str]],
        now: float,
        emergency: bool,
    ) -> None:
        if emergency or self._recovery_power_loss(ups, now):
            tx = self.state["transaction"]
            tx["committed"] = True
            tx["shutdown_deadline_at"] = now + int(
                self.policy["shutdown_budget_seconds"]
            )
            tx["health_stable_since"] = None
            tx["health_mode"] = None
            tx["stopped_guests"] = []
            tx["started_guests"] = []
            tx["pending_guest_stops"] = {}
            tx["pending_guest_starts"] = {}
            tx["shutdown_nodes"] = {}
            tx["boot_started_at"] = None
            tx["emergency"] = True
            tx["ha_disarm_requested"] = False
            tx["ha_disarm_last_attempt_at"] = None
            self._save()
            self._best_effort_prepare()
            self._set_phase(PHASE_STOPPING_GUESTS)
            return
        if Path(self.config["paths"]["maintenance_file"]).exists():
            self.state["transaction"]["health_stable_since"] = None
            self.state["transaction"]["health_mode"] = None
            self._save()
            return
        if not ups or not is_online(ups):
            self.state["transaction"]["recovery_online_since"] = None
            self.state["transaction"]["health_stable_since"] = None
            self.state["transaction"]["health_mode"] = None
            self._save()
            return
        tx = self.state["transaction"]
        charge = battery_charge(ups)
        if charge is None or charge < float(self.policy["minimum_restore_charge_percent"]):
            tx["recovery_online_since"] = None
            tx["health_stable_since"] = None
            tx["health_mode"] = None
            self._save()
            return
        if tx["recovery_online_since"] is None:
            tx["recovery_online_since"] = now
            self._save()
            return
        if now - float(tx["recovery_online_since"]) < int(
            self.policy["ol_stable_seconds"]
        ):
            return
        if self.state["phase"] == PHASE_WAIT_ONLINE:
            self._mutate("send WOL to all PVE nodes", self.pve.send_wol)
            tx["last_wol_at"] = now
            self._set_phase(PHASE_WAIT_NODES)
            return
        if self.state["phase"] == PHASE_WAIT_NODES:
            missing = [
                node["name"] for node in self.pve.nodes
                if not self.pve.node_online(node["name"])
            ]
            if missing:
                if tx["boot_started_at"] is None:
                    tx["boot_started_at"] = now
                    self._save()
                if now - float(tx["boot_started_at"]) >= int(
                    self.policy["host_boot_timeout_seconds"]
                ):
                    LOG.error(
                        "node boot timeout; recovery remains blocked: %s",
                        ", ".join(missing),
                    )
                if now - float(tx["last_wol_at"]) >= int(
                    self.policy["wol_retry_seconds"]
                ):
                    self._mutate("retry WOL for missing nodes", self.pve.send_wol)
                    tx["last_wol_at"] = now
                    self._save()
                return
            self._set_phase(PHASE_WAIT_CLUSTER)
        try:
            preflight = self.pve.preflight()
            non_ceph_ok = self._non_ceph_preflight_ok(preflight)
            healthy = self._ceph_healthy(preflight) if non_ceph_ok else False
        except CoordinatorError:
            LOG.exception("cluster health query failed; recovery remains blocked")
            tx["health_stable_since"] = None
            tx["health_mode"] = None
            self._save()
            return
        if not non_ceph_ok:
            LOG.warning("non-Ceph recovery preflight blocked: %s", preflight.get("issues"))
            tx["health_stable_since"] = None
            tx["health_mode"] = None
            self._save()
            return
        if preflight.get("ceph_error"):
            LOG.warning("Ceph unavailable during recovery: %s", preflight["ceph_error"])
        if not healthy:
            try:
                if not self.pve.ha_status()["disarmed"]:
                    if tx["ha_arm_requested"]:
                        tx["ha_disarm_requested"] = False
                        tx["ha_disarm_last_attempt_at"] = None
                        tx["ha_arm_requested"] = False
                        self._save()
                    last_attempt = tx["ha_disarm_last_attempt_at"]
                    if last_attempt is None or now - float(last_attempt) >= int(
                        self.policy["retry_interval_seconds"]
                    ):
                        tx["ha_disarm_requested"] = True
                        tx["ha_disarm_last_attempt_at"] = now
                        self._save()
                        self._mutate("disarm HA during degraded recovery", self.pve.disarm_ha)
                    tx["health_stable_since"] = None
                    tx["health_mode"] = None
                    self._save()
                    LOG.warning("waiting for HA to be disarmed before degraded recovery")
                    return
            except CoordinatorError:
                tx["health_stable_since"] = None
                tx["health_mode"] = None
                self._save()
                LOG.exception("cannot confirm HA disarm; degraded recovery blocked")
                return
        health_mode = "healthy" if healthy else "degraded"
        if tx["health_mode"] != health_mode:
            tx["health_mode"] = health_mode
            tx["health_stable_since"] = now
            self._save()
            if healthy:
                self._set_phase(PHASE_STABILITY)
            else:
                self._set_phase(PHASE_WAIT_CLUSTER)
            return
        if not healthy and self.state["phase"] == PHASE_DEGRADED:
            self._start_guests(degraded=True)
            return
        if not healthy and self.state["phase"] != PHASE_DEGRADED:
            if tx["health_stable_since"] is None:
                tx["health_stable_since"] = now
                self._save()
                return
            if now - float(tx["health_stable_since"]) < int(
                self.policy["cluster_stable_seconds"]
            ):
                return
            self._start_guests(degraded=True)
            self._set_phase(PHASE_DEGRADED)
            return
        if healthy:
            if self.state["phase"] == PHASE_RECOVERING:
                self._finish_recovery()
                return
            if self.state["phase"] != PHASE_STABILITY:
                tx["health_stable_since"] = now
                self._set_phase(PHASE_STABILITY)
                return
            if now - float(tx["health_stable_since"]) < int(
                self.policy["cluster_stable_seconds"]
            ):
                return
            self._set_phase(PHASE_RECOVERING)
            self._finish_recovery()

    def _start_guests(self, degraded: bool) -> bool:
        tx = self.state["transaction"]
        current = self.pve.guests()
        current_by_id = {
            (str(guest["id"]), guest["type"]): guest
            for guest in current
        }
        eligible = []
        for guest in self._running_guests():
            identity = (str(guest["id"]), guest["type"])
            if guest["ha"]:
                continue
            eligible.append(guest)
        eligible.sort(
            key=lambda guest: (
                int(guest["startup_order"]),
                int(self.pve.nodes_by_name[guest["node"]]["shutdown_rank"]),
            )
        )
        complete = True
        for guest in eligible:
            identity = (str(guest["id"]), guest["type"])
            guest_key = "{}:{}".format(guest["type"], guest["id"])
            latest = current_by_id.get(identity)
            if latest is None:
                raise CoordinatorError(
                    "Guest {} disappeared during recovery".format(identity)
                )
            if latest["ha"]:
                continue
            if degraded and ("ceph" in guest["tags"] or "ceph" in latest["tags"]):
                continue
            if latest["status"] not in ("running", "stopped"):
                raise CoordinatorError(
                    "Guest {} has unknown state during recovery".format(identity)
                )
            if latest["status"] == "running":
                if guest_key not in tx["started_guests"]:
                    tx["started_guests"].append(guest_key)
                tx["pending_guest_starts"].pop(guest_key, None)
                self._save()
                continue
            last_attempt = tx["pending_guest_starts"].get(guest_key)
            if last_attempt is not None and self.clock() - float(last_attempt) < int(
                self.policy["retry_interval_seconds"]
            ):
                complete = False
                continue
            self._mutate(
                "start {} guest {}".format(guest["type"], guest["id"]),
                lambda latest=latest: self.pve.guest_action(
                    latest["node"], "guest-start", latest
                ),
            )
            if self.dry_run:
                tx["started_guests"].append(guest_key)
            else:
                tx["pending_guest_starts"][guest_key] = self.clock()
                complete = False
            self._save()
        return complete

    def _finish_recovery(self) -> None:
        tx = self.state["transaction"]
        if tx is None:
            return
        try:
            owned = set(tx["noout_added"]) | set(tx["noout_intent"])
            if owned:
                current_osds = self.pve.osds()
                if any(bool(osd["noout"]) for osd in current_osds):
                    self._mutate(
                        "restore cluster-wide noout state",
                        self.pve.clear_cluster_noout,
                    )
                    if not self.dry_run:
                        if any(bool(osd["noout"]) for osd in self.pve.osds()):
                            return
                tx["noout_added"] = []
                tx["noout_intent"] = []
                tx["health_stable_since"] = None
                tx["health_mode"] = None
                self._set_phase(PHASE_WAIT_CLUSTER)
                return
            if tx["ha_was_armed"]:
                if self.pve.ha_status()["disarmed"]:
                    last_attempt = tx["ha_arm_last_attempt_at"]
                    if (
                        not tx["ha_arm_requested"]
                        or last_attempt is None
                        or self.clock() - float(last_attempt)
                        >= int(self.policy["retry_interval_seconds"])
                    ):
                        tx["ha_arm_requested"] = True
                        tx["ha_arm_last_attempt_at"] = self.clock()
                        self._save()
                        try:
                            self._mutate("re-arm HA after recovery", self.pve.arm_ha)
                        except CoordinatorError:
                            tx["ha_arm_requested"] = False
                            tx["ha_arm_last_attempt_at"] = None
                            self._save()
                            raise
                    if not self.dry_run:
                        LOG.info("waiting for HA to reach armed state")
                        return
            if not self._start_guests(degraded=False):
                return
            LOG.info("transaction %s recovered", tx["id"])
            self.state = self.store.initial()
            self._save()
        except CoordinatorError:
            LOG.exception("recovery finalization failed; transaction remains durable")


def acquire_lock(lock_path: str):
    lock_file = open(lock_path, "a", encoding="utf-8")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        lock_file.close()
        raise CoordinatorError("Another coordinator instance holds the lock") from error
    return lock_file


def run(config_path: str) -> None:
    config = load_config(config_path)
    validate_config(config)
    paths = config["paths"]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    with acquire_lock(paths["lock_file"]):
        if not config["enabled"]:
            LOG.warning("Coordinator is disabled in runtime configuration")
            return
        store = StateStore(paths["state_file"])
        pve = PveClient(config)
        coordinator = Coordinator(config, store, pve)
        _run_loop(config, coordinator)


def _run_loop(config: Dict[str, Any], coordinator: Coordinator) -> None:
    while True:
        try:
            ups = read_ups(config["ups_name"], config["ups_host"])
        except (OSError, subprocess.SubprocessError) as error:
            LOG.error("UPS query failed: %s", error)
            ups = None
        try:
            coordinator.tick(ups)
        except CoordinatorError:
            LOG.exception("Coordinator step failed; durable state is retained")
        time.sleep(int(config["policy"]["retry_interval_seconds"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        run(args.config)
    except CoordinatorError as error:
        logging.basicConfig(level=logging.ERROR)
        LOG.error("%s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
