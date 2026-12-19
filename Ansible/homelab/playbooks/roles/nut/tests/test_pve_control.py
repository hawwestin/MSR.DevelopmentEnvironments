import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


HELPER = Path(__file__).resolve().parents[1] / "files/nut-pve-control.py"
spec = importlib.util.spec_from_file_location("nut_pve_control", HELPER)
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class PveControlTests(unittest.TestCase):
    def test_ceph_unavailable_is_reported_without_losing_other_preflight_data(self):
        with (
            patch.object(control, "get_corosync_status", return_value={"quorate": True, "node_count": 1}),
            patch.object(control, "get_ceph_status", side_effect=control.ControlError("monitors unavailable")),
            patch.object(control, "get_cluster_nodes", return_value=[{"name": "node1", "online": True}]),
            patch.object(control, "get_guests", return_value=[]),
            patch.object(control, "get_active_migrations", return_value=[]),
        ):
            result = control.get_preflight()
        self.assertFalse(result["ok"])
        self.assertTrue(result["quorate"])
        self.assertEqual(result["online_nodes"], ["node1"])
        self.assertFalse(result["ceph_mon_quorum"])
        self.assertIn("monitors unavailable", result["ceph_error"])

    def test_invalid_ceph_response_is_not_reported_as_healthy(self):
        with patch.object(control, "run_json", side_effect=[[], {}]):
            with self.assertRaises(control.ControlError):
                control.get_ceph_status()

    def test_ceph_health_checks_are_exposed_with_quorum(self):
        checks = {"OSDMAP_FLAGS": {"summary": {"message": "noout flag(s) set"}}}
        status = {"health": {"status": "HEALTH_WARN", "checks": checks}}
        quorum = {"monmap": {"mons": [{}, {}, {}]}, "quorum": [0, 1]}
        with patch.object(control, "run_json", side_effect=[status, quorum]):
            result = control.get_ceph_status()
        self.assertTrue(result["monitor_quorum"])
        self.assertEqual(result["health_checks"], checks)

    def test_preflight_detects_active_migrations_across_nodes(self):
        nodes = [
            {"name": "node1", "online": True},
            {"name": "node2", "online": True},
        ]
        tasks = (
            [{"type": "vzdump", "status": "RUNNING"}] * 101
            + [{"type": "qmigrate"}, {"type": "vzmigrate", "status": "RUNNING"}]
        )
        with (
            patch.object(control, "get_corosync_status", return_value={"quorate": True, "node_count": 2}),
            patch.object(control, "get_ceph_status", return_value={"monitor_quorum": True, "health_status": "HEALTH_OK", "health_checks": {}}),
            patch.object(control, "get_cluster_nodes", return_value=nodes),
            patch.object(control, "get_guests", return_value=[]),
            patch.object(control, "run_json", side_effect=[[], tasks]) as run_json,
        ):
            result = control.get_preflight()

        self.assertFalse(result["ok"])
        self.assertIn("A guest migration is active", result["issues"])
        self.assertEqual(len(result["migrations"]), 2)
        self.assertIn("/nodes/node2/tasks", run_json.call_args_list[1].args[0])
        self.assertIn("active", run_json.call_args_list[1].args[0])
        self.assertGreater(int(run_json.call_args_list[1].args[0][6]), 101)

    def test_completed_tasks_do_not_block_preflight_and_invalid_data_fails(self):
        nodes = [{"name": "node1", "online": True}]
        tasks = [{"type": "qmigrate", "status": "OK", "endtime": 1}]
        with patch.object(control, "run_json", return_value=tasks):
            self.assertEqual(control.get_active_migrations(nodes), [])
        with patch.object(control, "run_json", return_value=[{"type": "qmigrate", "status": 1}]):
            with self.assertRaises(control.ControlError):
                control.get_active_migrations(nodes)

    def test_large_valid_guest_ids_are_supported_in_inventory_and_actions(self):
        resource = {"type": "qemu", "vmid": 999999999, "node": "node1"}
        with (
            patch.object(control, "get_ha_resource_ids", return_value=set()),
            patch.object(control, "get_guest_resources", return_value=[resource]),
            patch.object(control, "guest_config", return_value={}),
            patch.object(control, "guest_action", return_value={"status": "requested"}) as action,
        ):
            self.assertEqual(control.get_guests()[0]["id"], "999999999")
            control.dispatch(["guest-stop", "qemu", "999999999"])
            action.assert_called_once_with("guest-stop", "qemu", "999999999")
            with self.assertRaises(control.ControlError):
                control.dispatch(["guest-stop", "qemu", "1000000000"])

    def test_guest_shutdown_submits_async_and_reuses_active_task(self):
        upid = "UPID:node1:1:2:3:qmshutdown:101:root@pam:"
        resource = {"type": "qemu", "vmid": 101, "node": "node1", "status": "running"}
        with (
            patch.object(control, "find_guest", return_value=resource),
            patch.object(control, "run_command", return_value="node1"),
            patch.object(control, "get_active_tasks", return_value=[]) as tasks,
            patch.object(control, "run_json", return_value=upid) as run_json,
        ):
            result = control.guest_action("guest-stop", "qemu", "101")
            self.assertEqual(result["task"], upid)
            self.assertEqual(run_json.call_args.args[0][:3], [
                "pvesh", "create", "/nodes/node1/qemu/101/status/shutdown",
            ])
            tasks.return_value = [{"type": "qmshutdown", "id": "101", "upid": upid}]
            run_json.reset_mock()
            self.assertEqual(control.guest_action("guest-stop", "qemu", "101")["task"], upid)
            run_json.assert_not_called()

    def test_guest_shutdown_status_validates_task_identity_and_failure(self):
        upid = "UPID:node1:1:2:3:vzshutdown:101:root@pam:"
        task = {"node": "node1", "id": "101", "type": "vzshutdown",
                "status": "stopped", "exitstatus": "failed"}
        with (
            patch.object(control, "run_command", return_value="node1"),
            patch.object(control, "run_json", return_value=task),
        ):
            self.assertEqual(control.guest_stop_status("lxc", "101", upid)["exitstatus"], "failed")
            task["id"] = "102"
            with self.assertRaises(control.ControlError):
                control.guest_stop_status("lxc", "101", upid)
