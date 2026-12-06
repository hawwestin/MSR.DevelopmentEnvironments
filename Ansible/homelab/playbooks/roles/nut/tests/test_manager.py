import copy
import tempfile
import unittest
from pathlib import Path

from Ansible.homelab.playbooks.roles.nut.files.manager import (
    CoordinatorError,
    Coordinator,
    PHASE_PREPARING,
    PHASE_RUNNING,
    PHASE_STOPPING_GUESTS,
    PHASE_WAIT_ONLINE,
    StateStore,
    validate_config,
)
from Ansible.homelab.playbooks.roles.nut.files.policy import shutdown_threshold_met


class FakePve:
    def __init__(self):
        self.nodes = [
            {
                "name": "pve1",
                "ip": "192.0.2.10",
                "mac": "00:11:22:33:44:55",
                "shutdown_rank": 1,
            }
        ]
        self.nodes_by_name = {node["name"]: node for node in self.nodes}
        self.guest_state = [
            {
                "id": "101",
                "type": "qemu",
                "node": "pve1",
                "status": "running",
                "ha": False,
                "startup_order": 1,
                "tags": [],
            }
        ]
        self.osd_state = [{"id": 0, "noout": False}]
        self.disarmed = False
        self.preflight_ok = True
        self.update_guest_state = True
        self.mutations = []
        self.preflight_calls = 0

    def preflight(self):
        self.preflight_calls += 1
        return {
            "ok": self.preflight_ok,
            "issues": [] if self.preflight_ok else ["test preflight block"],
            "quorate": True,
            "ceph_mon_quorum": True,
            "ceph_health_status": "HEALTH_OK",
        }

    def guests(self):
        return copy.deepcopy(self.guest_state)

    def osds(self):
        return copy.deepcopy(self.osd_state)

    def ha_status(self):
        return {"disarmed": self.disarmed}

    def set_osd_noout(self, osd_id):
        self.mutations.append(("set-noout", osd_id))
        for osd in self.osd_state:
            if str(osd["id"]) == osd_id:
                osd["noout"] = True

    def clear_osd_noout(self, osd_id):
        self.mutations.append(("clear-noout", osd_id))
        for osd in self.osd_state:
            if str(osd["id"]) == osd_id:
                osd["noout"] = False

    def disarm_ha(self):
        self.mutations.append(("disarm-ha",))
        self.disarmed = True

    def arm_ha(self):
        self.mutations.append(("arm-ha",))
        self.disarmed = False

    def guest_action(self, node_name, verb, guest):
        if node_name not in self.nodes_by_name:
            raise ValueError("unknown fake PVE node")
        self.mutations.append((verb, str(guest["id"])))
        for item in self.guest_state:
            if item["id"] == str(guest["id"]) and item["type"] == guest["type"]:
                if self.update_guest_state:
                    item["status"] = "stopped" if verb == "guest-stop" else "running"

    def node_online(self, node_name):
        return node_name in self.nodes_by_name

    def request_node_shutdown(self, node_name):
        self.mutations.append(("shutdown-node", node_name))

    def send_wol(self):
        self.mutations.append(("wol",))


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.events = self.root / "events"
        self.events.mkdir()
        self.now = [1000.0]
        self.config = {
            "enabled": True,
            "dry_run": False,
            "ups_name": "testups",
            "ups_host": "127.0.0.1",
            "nodes": [
                {
                    "name": "pve1",
                    "ip": "192.0.2.10",
                    "mac": "00:11:22:33:44:55",
                    "shutdown_rank": 1,
                }
            ],
            "ssh": {
                "user": "nutcoord",
                "identity_file": "/unused/key",
                "known_hosts_file": "/unused/known_hosts",
                "wrapper": "/unused/wrapper",
            },
            "policy": {
                "onbatt_grace_seconds": 30,
                "shutdown_runtime_threshold_seconds": 300,
                "shutdown_load_threshold_percent": 70,
                "emergency_runtime_reserve_seconds": 240,
                "shutdown_budget_seconds": 180,
                "minimum_restore_charge_percent": 50,
                "ol_stable_seconds": 120,
                "host_boot_timeout_seconds": 180,
                "cluster_stable_seconds": 120,
                "retry_interval_seconds": 5,
                "wol_retry_seconds": 10,
            },
            "paths": {
                "state_file": str(self.root / "state.json"),
                "lock_file": str(self.root / "manager.lock"),
                "events_dir": str(self.events),
                "maintenance_file": str(self.root / "maintenance"),
            },
        }
        self.pve = FakePve()
        self.coordinator = Coordinator(
            self.config,
            StateStore(self.config["paths"]["state_file"]),
            self.pve,
            clock=lambda: self.now[0],
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def ups(self, status="OB", runtime="2000", load="40", charge="80"):
        return {
            "ups.status": status,
            "battery.runtime": runtime,
            "ups.load": load,
            "battery.charge": charge,
        }

    def test_precommit_waits_for_live_ups_telemetry(self):
        self.coordinator._new_transaction(emergency=False)
        self.assertEqual(self.coordinator.state["phase"], PHASE_PREPARING)

        self.coordinator.tick(None)

        self.assertEqual(self.pve.preflight_calls, 0)
        self.assertEqual(self.coordinator.state["phase"], PHASE_PREPARING)

    def test_guest_shutdown_deadline_starts_at_commit(self):
        self.pve.disarmed = True
        self.coordinator._new_transaction(emergency=False)

        self.coordinator.tick(self.ups())

        transaction = self.coordinator.state["transaction"]
        self.assertTrue(transaction["committed"])
        self.assertEqual(transaction["shutdown_deadline_at"], self.now[0] + 180)
        self.assertEqual(self.coordinator.state["phase"], PHASE_STOPPING_GUESTS)

    def test_online_before_commit_rolls_back_owned_changes(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.tick(self.ups())
        self.assertEqual(self.coordinator.state["phase"], PHASE_PREPARING)
        self.assertIn(("set-noout", "0"), self.pve.mutations)
        self.assertIn(("disarm-ha",), self.pve.mutations)

        self.coordinator.tick(self.ups(status="OL"))
        self.assertNotEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.now[0] += 5
        self.coordinator.tick(self.ups(status="OL"))
        self.now[0] += 5
        self.coordinator.tick(self.ups(status="OL"))

        self.assertEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertIn(("clear-noout", "0"), self.pve.mutations)
        self.assertIn(("arm-ha",), self.pve.mutations)

    def test_emergency_preparation_records_ha_ownership(self):
        self.coordinator._new_transaction(emergency=True)

        self.coordinator.tick(self.ups(status="OB", runtime="200"))

        transaction = self.coordinator.state["transaction"]
        self.assertTrue(transaction["emergency"])
        self.assertTrue(transaction["ha_was_armed"])
        self.assertTrue(transaction["ha_disarm_requested"])
        self.assertIn(("disarm-ha",), self.pve.mutations)

    def test_fsd_bypasses_maintenance_and_enters_emergency_path(self):
        Path(self.config["paths"]["maintenance_file"]).touch()
        fsd_event = self.events / "fsd"
        fsd_event.touch()

        self.coordinator.tick(self.ups(status="OL"))

        self.assertTrue(self.coordinator.state["transaction"]["emergency"])
        self.assertIn(("disarm-ha",), self.pve.mutations)
        self.assertFalse(fsd_event.exists())

    def test_online_after_commit_does_not_rollback(self):
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": self.pve.guests(),
            "osds": self.pve.osds(),
            "ha_disarmed": False,
        }
        transaction["committed"] = True
        self.coordinator._set_phase(PHASE_STOPPING_GUESTS)

        self.coordinator.tick(self.ups(status="OL"))

        self.assertNotEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertNotIn(("clear-noout", "0"), self.pve.mutations)
        self.assertNotIn(("arm-ha",), self.pve.mutations)

    def test_guest_shutdown_deadline_proceeds_to_nodes(self):
        self.pve.update_guest_state = False
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": self.pve.guests(),
            "osds": [],
            "ha_disarmed": False,
        }
        transaction["committed"] = True
        transaction["shutdown_deadline_at"] = self.now[0] + 180
        self.coordinator._set_phase(PHASE_STOPPING_GUESTS)

        self.coordinator.tick(self.ups())
        self.assertIn(("guest-stop", "101"), self.pve.mutations)

        self.now[0] += 180
        self.coordinator.tick(self.ups())

        self.assertEqual(self.coordinator.state["phase"], "SHUTTING_NODES")
        self.assertEqual(
            self.coordinator.state["transaction"]["unconfirmed_guests"],
            ["qemu:101"],
        )

    def test_degraded_recovery_starts_only_tagged_guests(self):
        tagged = self.pve.guests()[0]
        tagged["tags"] = ["nut-degraded-ok"]
        untagged = dict(tagged, id="102", tags=[])
        self.pve.guest_state = [
            dict(tagged, status="stopped"),
            dict(untagged, status="stopped"),
        ]
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["snapshot"] = {
            "guests": [tagged, untagged],
            "osds": [],
            "ha_disarmed": False,
        }

        complete = self.coordinator._start_guests(degraded=True)

        self.assertFalse(complete)
        self.now[0] += 5
        complete = self.coordinator._start_guests(degraded=True)
        self.assertTrue(complete)
        self.assertEqual(
            [call for call in self.pve.mutations if call[0] == "guest-start"],
            [("guest-start", "101")],
        )
        self.assertEqual(self.pve.guest_state[1]["status"], "stopped")

    def test_recovery_does_not_duplicate_started_guest_records(self):
        guest = self.pve.guests()[0]
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["snapshot"] = {
            "guests": [guest],
            "osds": [],
            "ha_disarmed": False,
        }

        self.assertTrue(self.coordinator._start_guests(degraded=False))
        self.assertTrue(self.coordinator._start_guests(degraded=False))

        self.assertEqual(
            self.coordinator.state["transaction"]["started_guests"],
            ["qemu:101"],
        )

    def test_wol_waits_for_stable_online_and_sufficient_charge(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator._set_phase(PHASE_WAIT_ONLINE)

        self.coordinator.tick(self.ups(status="OL", charge="80"))
        self.assertNotIn(("wol",), self.pve.mutations)

        self.now[0] += 120
        self.coordinator.tick(self.ups(status="OL", charge="80"))

        self.assertIn(("wol",), self.pve.mutations)
        self.assertEqual(self.coordinator.state["phase"], "WAIT_NODES")

    def test_recovery_restores_only_owned_ceph_and_ha_changes(self):
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": [],
            "osds": [{"id": 0, "noout": False}],
            "ha_disarmed": False,
        }
        transaction["noout_added"] = ["0"]
        transaction["ha_was_armed"] = True
        self.pve.osd_state[0]["noout"] = True
        self.pve.disarmed = True

        self.coordinator._finish_recovery()
        self.now[0] += 5
        self.coordinator._finish_recovery()
        self.now[0] += 5
        self.coordinator._finish_recovery()

        self.assertEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertFalse(self.pve.osd_state[0]["noout"])
        self.assertFalse(self.pve.disarmed)
        self.assertEqual(
            [call for call in self.pve.mutations if call[0] == "arm-ha"],
            [("arm-ha",)],
        )

    def test_dry_run_never_executes_mutations(self):
        self.config["dry_run"] = True
        self.coordinator = Coordinator(
            self.config,
            StateStore(self.config["paths"]["state_file"]),
            self.pve,
            clock=lambda: self.now[0],
        )
        self.coordinator._new_transaction(emergency=False)

        self.coordinator.tick(self.ups())

        self.assertEqual(self.pve.mutations, [])
        self.assertEqual(
            StateStore(self.config["paths"]["state_file"]).load()["phase"],
            PHASE_RUNNING,
        )

    def test_runtime_enablement_rejects_placeholder_wol_macs(self):
        config = copy.deepcopy(self.config)
        config["nodes"][0]["mac"] = "REPLACE"

        with self.assertRaises(CoordinatorError):
            validate_config(config)

        config["enabled"] = False
        validate_config(config)


class PolicyTests(unittest.TestCase):
    def test_shutdown_threshold_requires_ob_and_strict_runtime_or_load(self):
        self.assertTrue(
            shutdown_threshold_met(
                {"ups.status": "OB", "battery.runtime": "299", "ups.load": "40"},
                300,
                70,
            )
        )
        self.assertFalse(
            shutdown_threshold_met(
                {"ups.status": "OB", "battery.runtime": "300", "ups.load": "40"},
                300,
                70,
            )
        )
        self.assertFalse(
            shutdown_threshold_met(
                {"ups.status": "OL", "battery.runtime": "100", "ups.load": "90"},
                300,
                70,
            )
        )
        self.assertFalse(
            shutdown_threshold_met(
                {"ups.status": "OB", "battery.runtime": "invalid", "ups.load": "40"},
                300,
                70,
            )
        )


if __name__ == "__main__":
    unittest.main()
