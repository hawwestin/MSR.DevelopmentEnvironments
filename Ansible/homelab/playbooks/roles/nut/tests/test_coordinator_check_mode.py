import getpass
import grp
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


TASKS_FILE = Path(__file__).resolve().parents[1] / "tasks" / "coordinator.yml"


class CoordinatorCheckModeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.release = self.root / "1.0.0"
        self.link = self.root / "current"
        self.unit = self.root / "nut-cluster-manager.service"
        self.tasks = {}
        for task in TASKS_FILE.read_text().split("\n- name: "):
            task = task.removeprefix("- name: ")
            self.tasks[task.splitlines()[0]] = "- name: " + task

    def run_tasks(self, names, check_mode):
        task_text = "\n".join(self.tasks[name].rstrip() for name in names)
        task_text = task_text.replace(
            "/opt/nut-runtime/{{ nut_runtime_version }}", str(self.release)
        ).replace(
            "/opt/nut-runtime/current", str(self.link)
        ).replace(
            "/etc/systemd/system/nut-cluster-manager.service", str(self.unit)
        ).replace(
            "owner: root", f"owner: {getpass.getuser()}"
        ).replace(
            "group: root", f"group: {grp.getgrgid(os.getgid()).gr_name}"
        )
        playbook = self.root / "playbook.yml"
        playbook.write_text(
            "- hosts: localhost\n"
            "  connection: local\n"
            "  gather_facts: false\n"
            "  vars:\n"
            "    nut_runtime_enabled: false\n"
            "  tasks:\n"
            + textwrap.indent(task_text, "    ") + "\n"
        )
        command = ["ansible-playbook", "-i", "localhost,", str(playbook)]
        if check_mode:
            command.append("--check")
        config = self.root / "ansible.cfg"
        config.write_text("[defaults]\n")
        env = os.environ.copy()
        env.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"})
        return subprocess.run(command, capture_output=True, text=True, env=env)

    def test_missing_release_and_unit_are_reported_and_skipped_in_check_mode(self):
        result = self.run_tasks([
            "Check whether coordinator release exists for check mode",
            "Explain skipped release link check",
            "Point coordinator current release to configured version",
            "Check whether coordinator service unit exists for check mode",
            "Explain skipped coordinator service check",
            "Set coordinator service enablement and runtime state",
        ], check_mode=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("cannot validate the current-release link", result.stdout)
        self.assertIn("cannot inspect its enablement", result.stdout)
        self.assertFalse(self.link.exists())

    def test_existing_release_is_checked_and_installed_normally(self):
        self.release.mkdir()
        names = [
            "Check whether coordinator release exists for check mode",
            "Explain skipped release link check",
            "Point coordinator current release to configured version",
        ]
        result = self.run_tasks(names, check_mode=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("changed: [localhost]", result.stdout)
        self.assertFalse(self.link.exists())
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.link.resolve(), self.release)

    def test_real_deployment_rejects_missing_release(self):
        result = self.run_tasks([
            "Check whether coordinator release exists for check mode",
            "Explain skipped release link check",
            "Point coordinator current release to configured version",
        ], check_mode=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("src file does not exist", result.stdout + result.stderr)
        self.assertFalse(self.link.exists())


if __name__ == "__main__":
    unittest.main()
