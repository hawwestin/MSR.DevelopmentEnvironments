import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Ansible.homelab.playbooks.roles.nut.files.manager import (
    CoordinatorError,
    Coordinator,
    PHASE_PREPARING,
    PHASE_RUNNING,
    PHASE_STOPPING_GUESTS,
    PHASE_WAIT_ONLINE,
    PveClient,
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
        self.preflight_overrides = {}
        self.update_guest_state = True
        self.mutations = []
        self.preflight_calls = 0
        self.shutdown_task_status = {"status": "running", "exitstatus": None}

    def preflight(self):
        self.preflight_calls += 1
        result = {
            "ok": self.preflight_ok,
            "issues": [] if self.preflight_ok else ["test preflight block"],
            "quorate": True,
            "online_nodes": ["pve1"],
            "migrations": [],
            "locks": [],
            "ceph_mon_quorum": True,
            "ceph_health_status": "HEALTH_OK",
            "ceph_health_checks": {},
        }
        result.update(self.preflight_overrides)
        return result

    def guests(self):
        return copy.deepcopy(self.guest_state)

    def osds(self):
        return copy.deepcopy(self.osd_state)

    def ha_status(self):
        return {"disarmed": self.disarmed}

    def set_cluster_noout(self):
        self.mutations.append(("set-noout", "cluster"))
        for osd in self.osd_state:
            osd["noout"] = True

    def clear_cluster_noout(self):
        self.mutations.append(("clear-noout", "cluster"))
        for osd in self.osd_state:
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
        if verb == "guest-stop":
            return "UPID:pve1:1:2:3:qmshutdown:101:root@pam:"
        return None

    def guest_stop_status(self, node_name, guest, task):
        return self.shutdown_task_status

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
            ups_reader=lambda *_: self.ups(),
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

    def test_commit_rechecks_ups_and_rolls_back_if_online(self):
        self.pve.disarmed = True
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.ups_reader = lambda *_: self.ups(status="OL")
        self.coordinator.tick(self.ups())
        self.assertEqual(self.coordinator.state["phase"], "ROLLING_BACK")
        self.assertFalse(self.coordinator.state["transaction"]["committed"])
        self.coordinator.tick(self.ups(status="OL"))
        self.assertEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertIn(("clear-noout", "cluster"), self.pve.mutations)

    def test_commit_blocks_on_unavailable_or_incomplete_fresh_telemetry(self):
        self.pve.disarmed = True
        self.coordinator._new_transaction(emergency=False)
        for reading in (OSError("unavailable"), {"ups.status": "OB"}):
            with self.subTest(reading=reading):
                def recheck(*_):
                    if isinstance(reading, Exception):
                        raise reading
                    return reading
                self.coordinator.ups_reader = recheck
                self.coordinator.tick(self.ups())
                self.assertEqual(self.coordinator.state["phase"], PHASE_PREPARING)
                self.assertFalse(self.coordinator.state["transaction"]["committed"])

    def test_commit_recheck_escalates_to_emergency(self):
        self.pve.disarmed = True
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.ups_reader = lambda *_: self.ups(runtime="100")
        self.coordinator.tick(self.ups())
        self.assertEqual(self.coordinator.state["phase"], "EMERGENCY_SHUTDOWN")
        self.assertTrue(self.coordinator.state["transaction"]["emergency"])

    def test_only_verified_owned_noout_warning_is_accepted(self):
        self.coordinator._new_transaction(emergency=False)
        tx = self.coordinator.state["transaction"]
        tx["noout_added"] = ["0"]
        self.pve.osd_state[0]["noout"] = True
        preflight = self.pve.preflight()
        preflight.update({
            "ok": False,
            "issues": ["Ceph is not HEALTH_OK"],
            "ceph_health_status": "HEALTH_WARN",
            "ceph_health_checks": {
                "OSDMAP_FLAGS": {"summary": {"message": "noout flag(s) set"}}
            },
        })
        self.assertTrue(self.coordinator._preflight_allows_commit(preflight))
        preflight["ceph_health_checks"]["OSDMAP_FLAGS"]["summary"]["message"] = "noout,norecover flag(s) set"
        self.assertFalse(self.coordinator._preflight_allows_commit(preflight))
        preflight["ceph_health_checks"]["OSDMAP_FLAGS"]["summary"]["message"] = "noout flag(s) set"
        preflight["ceph_health_checks"]["PG_DEGRADED"] = {}
        self.assertFalse(self.coordinator._preflight_allows_commit(preflight))
        del preflight["ceph_health_checks"]["PG_DEGRADED"]
        tx["noout_added"] = []
        self.assertFalse(self.coordinator._preflight_allows_commit(preflight))
        tx["noout_added"] = ["0"]
        self.pve.osd_state[0]["noout"] = False
        self.assertFalse(self.coordinator._preflight_allows_commit(preflight))

    def test_owned_noout_warning_does_not_block_normal_commit(self):
        self.pve.disarmed = True
        self.coordinator._new_transaction(emergency=False)
        original_preflight = self.pve.preflight

        def preflight():
            result = original_preflight()
            if self.pve.osd_state[0]["noout"]:
                result.update({
                    "ok": False,
                    "issues": ["Ceph is not HEALTH_OK"],
                    "ceph_health_status": "HEALTH_WARN",
                    "ceph_health_checks": {
                        "OSDMAP_FLAGS": {"summary": {"message": "noout flag(s) set"}}
                    },
                })
            return result

        with patch.object(self.pve, "preflight", side_effect=preflight):
            self.coordinator.tick(self.ups())
        self.assertTrue(self.coordinator.state["transaction"]["committed"])
        self.assertEqual(self.coordinator.state["phase"], PHASE_STOPPING_GUESTS)

    def test_rollback_of_interrupted_noout_intent_when_flag_absent(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["noout_intent"] = ["cluster"]
        self.coordinator._set_phase("ROLLING_BACK")
        self.coordinator.tick(self.ups(status="OL"))
        self.assertEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertNotIn(("clear-noout", "cluster"), self.pve.mutations)

    def test_rollback_preserves_intent_if_osd_inventory_is_empty(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["noout_intent"] = ["cluster"]
        self.coordinator._set_phase("ROLLING_BACK")
        self.pve.osd_state = []
        with self.assertRaises(CoordinatorError):
            self.coordinator.tick(self.ups(status="OL"))
        self.assertEqual(self.coordinator.state["transaction"]["noout_intent"], ["cluster"])

    def test_online_before_commit_rolls_back_owned_changes(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.tick(self.ups())
        self.assertEqual(self.coordinator.state["phase"], PHASE_PREPARING)
        self.assertIn(("set-noout", "cluster"), self.pve.mutations)
        self.assertIn(("disarm-ha",), self.pve.mutations)

        self.coordinator.tick(self.ups(status="OL"))
        self.assertNotEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.now[0] += 5
        self.coordinator.tick(self.ups(status="OL"))
        self.now[0] += 5
        self.coordinator.tick(self.ups(status="OL"))

        self.assertEqual(self.coordinator.state["phase"], PHASE_RUNNING)
        self.assertIn(("clear-noout", "cluster"), self.pve.mutations)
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

    def test_degraded_recovery_does_not_start_ceph_or_ha_guests(self):
        tagged = self.pve.guests()[0]
        tagged["tags"] = ["ceph"]
        untagged = dict(tagged, id="102", tags=[])
        ha_guest = dict(tagged, id="103", tags=[], ha=True)
        self.pve.guest_state = [
            dict(tagged, status="stopped"),
            dict(untagged, status="stopped"),
            dict(ha_guest, status="stopped"),
        ]
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["snapshot"] = {
            "guests": [tagged, untagged, ha_guest],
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
            [("guest-start", "102")],
        )
        self.assertEqual(self.pve.guest_state[0]["status"], "stopped")
        self.assertEqual(self.pve.guest_state[2]["status"], "stopped")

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

    def test_degraded_recovery_respects_new_ceph_tag_and_ha_membership(self):
        guest = self.pve.guests()[0]
        self.coordinator._new_transaction(emergency=False)
        self.coordinator.state["transaction"]["snapshot"] = {
            "guests": [guest], "osds": [], "ha_disarmed": False,
        }
        self.pve.guest_state[0]["status"] = "stopped"
        self.pve.guest_state[0]["tags"] = ["ceph"]
        self.coordinator._start_guests(degraded=True)
        self.pve.guest_state[0]["tags"] = []
        self.pve.guest_state[0]["ha"] = True
        self.coordinator._start_guests(degraded=True)
        self.assertNotIn(("guest-start", "101"), self.pve.mutations)

    def test_wol_waits_for_stable_online_and_sufficient_charge(self):
        self.coordinator._new_transaction(emergency=False)
        self.coordinator._set_phase(PHASE_WAIT_ONLINE)

        self.coordinator.tick(self.ups(status="OL", charge="80"))
        self.assertNotIn(("wol",), self.pve.mutations)

        self.now[0] += 120
        self.coordinator.tick(self.ups(status="OL", charge="80"))

        self.assertIn(("wol",), self.pve.mutations)
        self.assertEqual(self.coordinator.state["phase"], "WAIT_NODES")

    def prepare_recovery(self):
        guest = self.pve.guests()[0]
        self.pve.guest_state[0]["status"] = "stopped"
        self.coordinator._new_transaction(emergency=False)
        tx = self.coordinator.state["transaction"]
        tx["snapshot"] = {"guests": [guest], "osds": [], "ha_disarmed": False}
        tx["recovery_online_since"] = self.now[0] - 120
        self.coordinator._set_phase("WAIT_CLUSTER")
        return tx

    def test_ceph_unavailable_allows_only_non_ceph_recovery(self):
        tx = self.prepare_recovery()
        self.pve.disarmed = True
        tx["ha_was_armed"] = True
        self.pve.preflight_overrides = {
            "ok": False,
            "issues": ["Ceph monitor quorum is unavailable", "Ceph is not HEALTH_OK", "Ceph query failed: unavailable"],
            "ceph_mon_quorum": False,
            "ceph_health_status": None,
            "ceph_error": "unavailable",
        }
        self.coordinator.tick(self.ups(status="OL"))
        self.now[0] += 120
        self.coordinator.tick(self.ups(status="OL"))
        self.assertIn(("guest-start", "101"), self.pve.mutations)
        self.assertNotIn(("arm-ha",), self.pve.mutations)
        self.assertEqual(self.coordinator.state["phase"], "DEGRADED_RECOVERY")

    def test_recovery_rechecks_nodes_and_resets_stability_on_failure(self):
        tx = self.prepare_recovery()
        self.coordinator.tick(self.ups(status="OL"))
        self.assertEqual(tx["health_stable_since"], self.now[0])
        self.now[0] += 120
        self.pve.preflight_overrides = {"online_nodes": []}
        self.coordinator.tick(self.ups(status="OL"))
        self.assertIsNone(tx["health_stable_since"])
        self.assertNotIn(("guest-start", "101"), self.pve.mutations)
        self.pve.preflight_overrides = {}
        self.coordinator.tick(self.ups(status="OL"))
        self.assertEqual(tx["health_stable_since"], self.now[0])
        with patch.object(self.pve, "preflight", side_effect=CoordinatorError("offline")):
            self.coordinator.tick(self.ups(status="OL"))
        self.assertIsNone(tx["health_stable_since"])

    def test_recovery_power_loss_requests_ha_disarm_again(self):
        tx = self.prepare_recovery()
        tx["ha_was_armed"] = True
        tx["ha_disarm_requested"] = True
        self.pve.disarmed = False
        self.coordinator.tick(self.ups(status="OB", runtime="100"))
        self.assertIn(("disarm-ha",), self.pve.mutations)
        self.assertEqual(self.coordinator.state["phase"], PHASE_STOPPING_GUESTS)

    def test_degraded_recovery_redisarms_ha_before_starting_guests(self):
        tx = self.prepare_recovery()
        tx["ha_was_armed"] = True
        tx["ha_arm_requested"] = True
        tx["ha_disarm_requested"] = True
        self.pve.preflight_overrides = {
            "ok": False,
            "issues": ["Ceph is not HEALTH_OK"],
            "ceph_health_status": "HEALTH_WARN",
        }
        self.coordinator.tick(self.ups(status="OL"))
        self.assertIn(("disarm-ha",), self.pve.mutations)
        self.assertNotIn(("guest-start", "101"), self.pve.mutations)
        self.coordinator.tick(self.ups(status="OL"))
        self.now[0] += 120
        self.coordinator.tick(self.ups(status="OL"))
        self.assertIn(("guest-start", "101"), self.pve.mutations)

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
        self.assertEqual(self.coordinator.state["phase"], "WAIT_CLUSTER")
        self.assertNotIn(("arm-ha",), self.pve.mutations)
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
            ups_reader=lambda *_: self.ups(),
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

    def test_ssh_timeouts_cover_long_operations_and_are_configurable(self):
        self.config["ssh"].update({"timeout_seconds": 25, "inventory_timeout_seconds": 150})
        client = PveClient(self.config)
        with patch("Ansible.homelab.playbooks.roles.nut.files.manager.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "{}"
            for verb, expected in (("self-test", 25), ("preflight", 150),
                                   ("guest-list", 150), ("guest-stop", 25)):
                client._run(self.config["nodes"][0], verb)
                self.assertEqual(run.call_args.kwargs["timeout"], expected)

    def test_invalid_ssh_timeouts_are_rejected(self):
        for key in ("timeout_seconds", "inventory_timeout_seconds"):
            for value in (0, -1, True, "20"):
                with self.subTest(key=key, value=value):
                    config = copy.deepcopy(self.config)
                    config["ssh"][key] = value
                    with self.assertRaises(CoordinatorError):
                        validate_config(config)

    def test_guest_shutdown_task_is_tracked_and_failed_tasks_are_retried(self):
        self.pve.update_guest_state = False
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": self.pve.guests(), "osds": [], "ha_disarmed": False,
        }
        transaction["shutdown_deadline_at"] = self.now[0] + 180

        self.coordinator._stop_guests()
        self.assertIn("task", transaction["pending_guest_stops"]["qemu:101"])
        self.now[0] += 10
        self.coordinator._stop_guests()
        self.assertEqual(self.pve.mutations.count(("guest-stop", "101")), 1)

        self.pve.shutdown_task_status = {"status": "stopped", "exitstatus": "shutdown failed"}
        self.coordinator._stop_guests()
        self.assertIn("shutdown failed", transaction["last_error"])
        self.assertEqual(self.pve.mutations.count(("guest-stop", "101")), 2)

    def test_guest_shutdown_task_survives_coordinator_restart(self):
        self.pve.update_guest_state = False
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": self.pve.guests(), "osds": [], "ha_disarmed": False,
        }
        transaction["shutdown_deadline_at"] = self.now[0] + 180
        self.coordinator._stop_guests()
        restarted = Coordinator(
            self.config, StateStore(self.config["paths"]["state_file"]),
            self.pve, clock=lambda: self.now[0],
        )
        self.now[0] += 10
        restarted._stop_guests()
        self.assertEqual(self.pve.mutations.count(("guest-stop", "101")), 1)

    def test_ssh_guest_shutdown_task_round_trip(self):
        client = PveClient(self.config)
        upid = "UPID:pve1:1:2:3:qmshutdown:101:root@pam:"
        with patch.object(client, "_run", side_effect=[
            '{"status":"requested","task":"' + upid + '"}',
            '{"status":"stopped","exitstatus":"failed"}',
        ]) as run:
            task = client.guest_action("pve1", "guest-stop", self.pve.guest_state[0])
            result = client.guest_stop_status("pve1", self.pve.guest_state[0], task)
        self.assertEqual(result["exitstatus"], "failed")
        self.assertEqual(run.call_args.args[1:], ("guest-stop-status", "qemu", "101", upid))

    def test_unknown_guest_shutdown_task_does_not_trigger_duplicate(self):
        self.pve.update_guest_state = False
        self.coordinator._new_transaction(emergency=False)
        transaction = self.coordinator.state["transaction"]
        transaction["snapshot"] = {
            "guests": self.pve.guests(), "osds": [], "ha_disarmed": False,
        }
        transaction["shutdown_deadline_at"] = self.now[0] + 180
        self.coordinator._stop_guests()
        self.now[0] += 10
        with patch.object(self.pve, "guest_stop_status", side_effect=CoordinatorError("unavailable")):
            self.coordinator._stop_guests()
        self.assertEqual(self.pve.mutations.count(("guest-stop", "101")), 1)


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
