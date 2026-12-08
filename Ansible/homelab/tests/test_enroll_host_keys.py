import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "enroll-host-keys.py"
spec = importlib.util.spec_from_file_location("enroll_host_keys", SCRIPT)
assert spec and spec.loader
enrollment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enrollment)


class EnrollmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key_dir = tempfile.TemporaryDirectory()
        cls.public_keys = []
        for name, key_type in (("first", "ed25519"), ("second", "ed25519"),
                               ("ecdsa", "ecdsa")):
            key = Path(cls.key_dir.name) / name
            subprocess.run(
                ["ssh-keygen", "-q", "-t", key_type, "-N", "", "-f", str(key)],
                check=True,
            )
            cls.public_keys.append(key.with_suffix(".pub").read_text().split()[:2])

    @classmethod
    def tearDownClass(cls):
        cls.key_dir.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.known_hosts = Path(self.temp.name) / "known_hosts"
        self.inventory = {
            "proxmox": {"hosts": ["node1", "node2"]},
            "_meta": {"hostvars": {
                "node1": {"ansible_host": "192.0.2.1"},
                "node2": {"ansible_host": "192.0.2.1"},
            }},
        }
        self.real_run = subprocess.run
        self.key = self.public_keys[0]
        self.additional_keys = []
        self.scanned = []
        self.inventory_output = None
        self.invalid_inventory = False

    def run_command(self, command, **kwargs):
        if command[0] == "ansible-inventory":
            self.inventory_output = Path(command[command.index("--output") + 1])
            self.assertEqual(self.inventory_output.stat().st_mode & 0o777, 0o600)
            self.inventory_output.write_text(
                "not json" if self.invalid_inventory else json.dumps(self.inventory)
            )
            return subprocess.CompletedProcess(command, 0, '{"secret": $REDACTED$}', "")
        if command[0] == "ssh-keyscan":
            self.scanned.append((command[-1], command[command.index("-p") + 1]))
            output = "".join(
                f"{command[-1]} {' '.join(key)}\n"
                for key in [self.key, *self.additional_keys]
            )
            return subprocess.CompletedProcess(command, 0, output, "")
        return self.real_run(command, **kwargs)

    def run_main(self, *args, answers=()):
        argv = ["enroll-host-keys.py", "--group", "proxmox",
                "--known-hosts", str(self.known_hosts), *args]
        with patch.object(sys, "argv", argv), \
             patch.object(enrollment.subprocess, "run", side_effect=self.run_command), \
             patch("builtins.input", side_effect=answers), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            return enrollment.main()

    def test_inventory_aliases_use_inventory_names_and_preserve_shared_endpoint(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        assert self.inventory_output is not None
        self.assertFalse(self.inventory_output.exists())
        self.assertEqual(self.scanned, [("192.0.2.1", "22")] * 2)
        for name in ("node1", "node2"):
            result = self.real_run(
                ["ssh-keygen", "-F", name, "-f", str(self.known_hosts)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn(" ".join(self.key), result.stdout)
        self.assertEqual(self.run_main("--inventory-alias"), 0)

    def test_default_mode_still_uses_address_and_deduplicates(self):
        self.assertEqual(self.run_main(answers=["trust 192.0.2.1"]), 0)
        self.assertEqual(self.scanned, [("192.0.2.1", "22")])
        self.assertTrue(self.known_hosts.read_text().startswith("\n192.0.2.1 "))

    def test_alias_dry_run_and_rejected_confirmation_do_not_write(self):
        self.assertEqual(self.run_main("--inventory-alias", "--dry-run"), 0)
        self.assertFalse(self.known_hosts.exists())
        self.assertEqual(self.run_main("--inventory-alias", answers=["", ""]), 1)
        self.assertFalse(self.known_hosts.exists())

    def test_invalid_inventory_file_fails_without_scanning_and_is_removed(self):
        self.invalid_inventory = True
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertEqual(self.scanned, [])
        assert self.inventory_output is not None
        self.assertFalse(self.inventory_output.exists())

    def test_changed_alias_key_is_refused_without_modifying_file(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        original = self.known_hosts.read_text()
        self.key = self.public_keys[1]
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertEqual(self.known_hosts.read_text(), original)

    def test_additional_key_types_are_ignored_when_trusted_keys_match(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        original = self.known_hosts.read_text()
        self.additional_keys = [self.public_keys[2]]
        self.assertEqual(self.run_main("--inventory-alias", "--dry-run"), 0)
        self.assertEqual(self.run_main("--inventory-alias"), 0)
        self.assertEqual(self.known_hosts.read_text(), original)

    def test_mismatch_within_trusted_key_type_is_refused_even_when_one_matches(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        original = self.known_hosts.read_text()
        self.additional_keys = [self.public_keys[1], self.public_keys[2]]
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertEqual(self.known_hosts.read_text(), original)

    def test_scan_without_a_trusted_key_type_is_refused(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        original = self.known_hosts.read_text()
        self.key = self.public_keys[2]
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertEqual(self.known_hosts.read_text(), original)

    def test_existing_hashed_aliases_are_recognized(self):
        self.assertEqual(self.run_main("--inventory-alias", answers=[
            "trust node1", "trust node2"
        ]), 0)
        self.real_run(
            ["ssh-keygen", "-q", "-H", "-f", str(self.known_hosts)],
            check=True, capture_output=True,
        )
        original = self.known_hosts.read_text()
        self.assertEqual(self.run_main("--inventory-alias"), 0)
        self.assertEqual(self.known_hosts.read_text(), original)

    def test_alias_mode_rejects_nondefault_ssh_port_and_unsafe_alias(self):
        self.inventory["_meta"]["hostvars"]["node1"]["ansible_port"] = 2222
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertFalse(self.known_hosts.exists())
        self.inventory["proxmox"]["hosts"] = ["bad,name"]
        self.inventory["_meta"]["hostvars"]["bad,name"] = {"ansible_host": "192.0.2.1"}
        self.assertEqual(self.run_main("--inventory-alias"), 1)
        self.assertFalse(self.known_hosts.exists())


if __name__ == "__main__":
    unittest.main()
