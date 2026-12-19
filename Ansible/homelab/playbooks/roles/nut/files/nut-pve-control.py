#!/usr/bin/python3
"""Restricted, machine-readable Proxmox control API for the NUT coordinator."""

import json
import re
import subprocess
import sys
from typing import Any, Dict, List


GUEST_ID_PATTERN = r"[1-9][0-9]{0,8}"
UPID_PATTERN = r"UPID:[A-Za-z0-9_.@:-]{1,250}"


class ControlError(RuntimeError):
    pass


def run_command(arguments: List[str], timeout: int = 30) -> str:
    try:
        result = subprocess.run(
            arguments,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as error:
        message = error.stderr.strip() or error.stdout.strip()
        raise ControlError(
            "{} failed with exit code {}: {}".format(
                arguments[0], error.returncode, message
            )
        ) from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ControlError("{} failed: {}".format(arguments[0], error)) from error
    return result.stdout.strip()


def run_json(arguments: List[str], timeout: int = 30) -> Any:
    output = run_command(arguments, timeout)
    try:
        return json.loads(output)
    except json.JSONDecodeError as error:
        raise ControlError(
            "{} returned invalid JSON".format(arguments[0])
        ) from error


def get_cluster_nodes() -> List[Dict[str, Any]]:
    result = run_json(["pvesh", "get", "/cluster/status", "--output-format", "json"])
    if not isinstance(result, list):
        raise ControlError("Cluster status did not return an array")
    return [
        {
            "name": item.get("name"),
            "online": item.get("type") == "node" and item.get("online") == 1,
        }
        for item in result
        if item.get("type") == "node"
    ]


def get_corosync_status() -> Dict[str, Any]:
    output = run_command(["pvecm", "status"])
    quorate_match = re.search(r"^\s*Quorate:\s*(Yes|No)\s*$", output, re.MULTILINE)
    nodes_match = re.search(r"^\s*Nodes:\s*(\d+)\s*$", output, re.MULTILINE)
    if not quorate_match or not nodes_match:
        raise ControlError("Could not parse Corosync quorum status")
    return {
        "quorate": quorate_match.group(1) == "Yes",
        "node_count": int(nodes_match.group(1)),
    }


def get_ceph_status() -> Dict[str, Any]:
    status = run_json(["ceph", "-s", "--format", "json"])
    quorum = run_json(["ceph", "quorum_status", "--format", "json"])
    if not isinstance(status, dict) or not isinstance(quorum, dict):
        raise ControlError("Ceph status response is not an object")
    health = status.get("health", {})
    monmap = quorum.get("monmap", {})
    if not isinstance(health, dict) or not isinstance(monmap, dict):
        raise ControlError("Ceph status response is incomplete")
    health_status = health.get("status")
    checks = health.get("checks")
    monitors = monmap.get("mons")
    members = quorum.get("quorum")
    if not isinstance(monitors, list) or not isinstance(members, list):
        raise ControlError("Ceph quorum response is incomplete")
    monitor_count = len(monitors)
    quorum_count = len(members)
    if not isinstance(health_status, str) or not isinstance(checks, dict) or monitor_count < 1:
        raise ControlError("Ceph status response is incomplete")
    return {
        "health_status": health_status,
        "health_checks": checks,
        "monitor_quorum": quorum_count > monitor_count // 2,
        "monitor_count": monitor_count,
        "quorum_count": quorum_count,
    }


def get_guest_resources() -> List[Dict[str, Any]]:
    resources = run_json(
        [
            "pvesh",
            "get",
            "/cluster/resources",
            "--type",
            "vm",
            "--output-format",
            "json",
        ]
    )
    if not isinstance(resources, list):
        raise ControlError("Cluster guest inventory did not return an array")
    return resources


def get_ha_resource_ids() -> set:
    resources = run_json(
        ["pvesh", "get", "/cluster/ha/resources", "--output-format", "json"]
    )
    if not isinstance(resources, list):
        raise ControlError("HA resource inventory did not return an array")
    return {
        str(resource.get("sid"))
        for resource in resources
        if resource.get("sid")
    }


def guest_config(node: str, guest_type: str, vmid: str) -> Dict[str, Any]:
    endpoint_type = "qemu" if guest_type == "qemu" else "lxc"
    result = run_json(
        [
            "pvesh",
            "get",
            "/nodes/{}/{}/{}/config".format(node, endpoint_type, vmid),
            "--output-format",
            "json",
        ]
    )
    if not isinstance(result, dict):
        raise ControlError("Guest configuration did not return an object")
    return result


def parse_tags(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, list):
        tags = value
    elif isinstance(value, str):
        tags = value.split(";")
    else:
        raise ControlError("Guest tags have an unsupported format")
    return [tag.strip() for tag in tags if isinstance(tag, str) and tag.strip()]


def parse_startup_order(value: Any) -> int:
    if not value:
        return 0
    match = re.search(r"(?:^|,)order=(\d+)(?:,|$)", str(value))
    return int(match.group(1)) if match else 0


def get_guests() -> List[Dict[str, Any]]:
    ha_ids = get_ha_resource_ids()
    guests = []
    for resource in get_guest_resources():
        guest_type = resource.get("type")
        vmid = str(resource.get("vmid", ""))
        node = resource.get("node")
        if guest_type not in ("qemu", "lxc") or not re.fullmatch(GUEST_ID_PATTERN, vmid):
            raise ControlError("Cluster guest inventory contains an invalid entry")
        if not isinstance(node, str) or not node:
            raise ControlError("Guest {} has no current node".format(vmid))
        config = guest_config(node, guest_type, vmid)
        sid = "{}:{}".format("vm" if guest_type == "qemu" else "ct", vmid)
        guests.append(
            {
                "id": vmid,
                "type": guest_type,
                "name": str(resource.get("name", "")),
                "node": node,
                "status": resource.get("status"),
                "ha": sid in ha_ids or bool(resource.get("hastate")),
                "onboot": str(config.get("onboot", "0")) in ("1", "true", "yes"),
                "startup_order": parse_startup_order(config.get("startup")),
                "tags": parse_tags(config.get("tags", resource.get("tags"))),
                "lock": config.get("lock", resource.get("lock")),
            }
        )
    return guests


def get_active_tasks(node: str) -> List[Dict[str, Any]]:
    tasks = run_json([
        "pvesh", "get", "/nodes/{}/tasks".format(node),
        "--source", "active", "--limit", "2147483647",
        "--output-format", "json",
    ])
    if not isinstance(tasks, list):
        raise ControlError("Active task inventory did not return an array")
    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("type"), str):
            raise ControlError("Active task inventory contains an invalid entry")
        if task.get("status") is not None and not isinstance(task["status"], str):
            raise ControlError("Active task inventory contains an invalid status")
    return [task for task in tasks if not task.get("endtime")]


def get_active_migrations(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    migrations = []
    migration_types = {"qmigrate", "vzmigrate", "qmigrateall"}
    for node in nodes:
        if not node["online"]:
            continue
        name = node["name"]
        if not isinstance(name, str) or not name:
            raise ControlError("Cluster node has no name")
        migrations.extend(
            task for task in get_active_tasks(name) if task["type"] in migration_types
        )
    return migrations


def get_preflight() -> Dict[str, Any]:
    corosync = get_corosync_status()
    try:
        ceph = get_ceph_status()
        ceph_error = None
    except ControlError as error:
        ceph = {"monitor_quorum": False, "health_status": None, "health_checks": None}
        ceph_error = str(error)
    nodes = get_cluster_nodes()
    guests = get_guests()
    migrations = get_active_migrations(nodes)
    locks = [
        "{}:{}".format(guest["type"], guest["id"])
        for guest in guests
        if guest["lock"]
    ]
    online_nodes = [node["name"] for node in nodes if node["online"]]
    issues = []
    if not corosync["quorate"]:
        issues.append("Corosync has no quorum")
    if not nodes or len(online_nodes) != len(nodes):
        issues.append("One or more Proxmox nodes are unavailable")
    if migrations:
        issues.append("A guest migration is active")
    if locks:
        issues.append("One or more guests are locked")
    if not ceph["monitor_quorum"]:
        issues.append("Ceph monitor quorum is unavailable")
    if ceph["health_status"] != "HEALTH_OK":
        issues.append("Ceph is not HEALTH_OK")
    if ceph_error:
        issues.append("Ceph query failed: {}".format(ceph_error))
    return {
        "ok": not issues,
        "issues": issues,
        "quorate": corosync["quorate"],
        "node_count": corosync["node_count"],
        "online_nodes": online_nodes,
        "ceph_mon_quorum": ceph["monitor_quorum"],
        "ceph_health_status": ceph["health_status"],
        "ceph_health_checks": ceph["health_checks"],
        "ceph_error": ceph_error,
        "migrations": migrations,
        "locks": locks,
    }


def get_osds() -> List[Dict[str, Any]]:
    osd_map = run_json(["ceph", "osd", "dump", "--format", "json"])
    osds = osd_map.get("osds")
    if not isinstance(osds, list):
        raise ControlError("Ceph OSD map has no OSD list")
    # Ceph's osd dump exposes only the cluster-wide flag set, so noout is
    # reported identically for every OSD.
    flags = osd_map.get("flags_set")
    if not isinstance(flags, list):
        flags = str(osd_map.get("flags", "")).replace(",", " ").split()
    noout = "noout" in flags
    return [{"id": int(osd["osd"]), "noout": noout} for osd in osds]


def get_ha_status() -> Dict[str, Any]:
    output = run_command(["ha-manager", "status", "--verbose"])
    lower_output = output.lower()
    if "fencing disarmed" in lower_output or "disarmed" in lower_output:
        return {"disarmed": True, "status": output}
    if "fencing armed" in lower_output:
        return {"disarmed": False, "status": output}
    raise ControlError("Could not determine whether the HA stack is disarmed")


def find_guest(guest_type: str, vmid: str) -> Dict[str, Any]:
    for resource in get_guest_resources():
        if str(resource.get("vmid")) == vmid and resource.get("type") == guest_type:
            return resource
    raise ControlError("Guest {}:{} does not exist".format(guest_type, vmid))


def guest_action(verb: str, guest_type: str, vmid: str) -> Dict[str, str]:
    resource = find_guest(guest_type, vmid)
    node = run_command(["hostname", "-s"])
    if resource.get("node") != node:
        raise ControlError("Guest moved; refresh its current node before retrying")
    status = resource.get("status")
    if verb == "guest-stop":
        if status == "stopped":
            return {"status": "stopped"}
        task_types = {"qmshutdown" if guest_type == "qemu" else "vzshutdown", "hastop"}
        for task in get_active_tasks(node):
            if task["type"] in task_types and str(task.get("id")) == vmid:
                upid = task.get("upid")
                if not isinstance(upid, str) or not re.fullmatch(UPID_PATTERN, upid):
                    raise ControlError("Active guest shutdown has an invalid task ID")
                return {"status": "requested", "task": upid}
        upid = run_json([
            "pvesh", "create", "/nodes/{}/{}/{}/status/shutdown".format(
                node, guest_type, vmid
            ),
            "--timeout", "180", "--output-format", "json",
        ])
        if not isinstance(upid, str) or not re.fullmatch(UPID_PATTERN, upid):
            raise ControlError("Guest shutdown returned an invalid task ID")
        return {"status": "requested", "task": upid}
    else:
        if status == "running":
            return {"status": "running"}
        command = ["qm", "start", vmid] if guest_type == "qemu" else ["pct", "start", vmid]
    run_command(command, timeout=190)
    return {"status": "requested"}


def guest_stop_status(guest_type: str, vmid: str, upid: str) -> Dict[str, Any]:
    if not re.fullmatch(UPID_PATTERN, upid):
        raise ControlError("Invalid guest shutdown task ID")
    node = run_command(["hostname", "-s"])
    task = run_json([
        "pvesh", "get", "/nodes/{}/tasks/{}/status".format(node, upid),
        "--output-format", "json",
    ])
    task_types = {"qmshutdown" if guest_type == "qemu" else "vzshutdown", "hastop"}
    if (
        not isinstance(task, dict)
        or str(task.get("id")) != vmid
        or task.get("node") != node
        or task.get("type") not in task_types
        or task.get("status") not in ("running", "stopped")
    ):
        raise ControlError("Guest shutdown task response is invalid")
    if task["status"] == "stopped" and not isinstance(task.get("exitstatus"), str):
        raise ControlError("Guest shutdown task has no exit status")
    return {"status": task["status"], "exitstatus": task.get("exitstatus")}


def dispatch(arguments: List[str]) -> Dict[str, Any]:
    if not arguments:
        raise ControlError("A command is required")
    verb, *params = arguments
    if verb == "self-test" and not params:
        return {"ok": True}
    if verb == "preflight" and not params:
        # Long running operation to perform preflight checks ~30 seconds
        return get_preflight()
    if verb == "guest-list" and not params:
        # Long running operation to fetch the list of guests ~20 seconds
        return get_guests()
    if verb == "ceph-osds" and not params:
        return get_osds()
    if verb == "ha-status" and not params:
        return get_ha_status()
    if verb == "ha-disarm-freeze" and not params:
        run_command(["ha-manager", "crm-command", "disarm-ha", "freeze"])
        # This may take some time to propagate across the cluster ~10 seconds
        return {"requested": True}
    if verb == "ha-arm" and not params:
        run_command(["ha-manager", "crm-command", "arm-ha"])
        return {"requested": True}
    if verb in ("guest-stop", "guest-start") and len(params) == 2:
        guest_type, vmid = params
        if guest_type not in ("qemu", "lxc") or not re.fullmatch(GUEST_ID_PATTERN, vmid):
            raise ControlError("Invalid guest action arguments")
        return guest_action(verb, guest_type, vmid)
    if verb == "guest-stop-status" and len(params) == 3:
        guest_type, vmid, upid = params
        if guest_type not in ("qemu", "lxc") or not re.fullmatch(GUEST_ID_PATTERN, vmid):
            raise ControlError("Invalid guest action arguments")
        return guest_stop_status(guest_type, vmid, upid)
    if verb in ("ceph-set-noout", "ceph-clear-noout") and not params:
        action = "set" if verb == "ceph-set-noout" else "unset"
        run_command(["ceph", "osd", action, "noout"])
        return {"requested": True, "scope": "cluster"}
    if verb == "shutdown-local" and not params:
        run_command(["/sbin/shutdown", "-h", "now"], timeout=5)
        return {"requested": True}
    raise ControlError("Invalid command or arguments")


def main() -> int:
    try:
        response = dispatch(sys.argv[1:])
    except ControlError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(response, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
