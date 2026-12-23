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
        self.runtime = self.root / "runtime"
        self.release = self.runtime / "1.0.0"
        self.link = self.runtime / "current"
        self.unit = self.root / "nut-cluster-manager.service"
        self.source = self.root / "source"
        self.source.mkdir()
        self.tasks = {}
        for task in TASKS_FILE.read_text().split("\n- name: "):
            task = task.removeprefix("- name: ")
            self.tasks[task.splitlines()[0]] = "- name: " + task

    def run_tasks(self, names, check_mode):
        task_text = "\n".join(self.tasks[name].rstrip() for name in names)
        task_text = task_text.replace(
            "/opt/nut-runtime/{{ nut_coordinator_version }}", str(self.release)
        ).replace(
            "/opt/nut-runtime/current", str(self.link)
        ).replace(
            "/opt/nut-runtime", str(self.runtime)
        ).replace(
            "/etc/nut-cluster", str(self.root / "etc")
        ).replace(
            "/var/lib/nut-cluster", str(self.root / "state")
        ).replace(
            "/etc/systemd/system/nut-cluster-manager.service", str(self.unit)
        ).replace(
            "owner: root", f"owner: {getpass.getuser()}"
        ).replace(
            "group: root", f"group: {grp.getgrgid(os.getgid()).gr_name}"
        ).replace(
            "owner: \"{{ item.owner | default('nutcoord') }}\"",
            f"owner: {getpass.getuser()}"
        ).replace(
            "group: \"{{ item.group | default('nutcoord') }}\"",
            f"group: {grp.getgrgid(os.getgid()).gr_name}"
        ).replace(
            "group: nut,", f"group: {grp.getgrgid(os.getgid()).gr_name},"
        ).replace(
            'src: "{{ item }}"', f'src: "{self.source}/{{{{ item }}}}"'
        )
        playbook = self.root / "playbook.yml"
        playbook.write_text(
            "- hosts: localhost\n"
            "  connection: local\n"
            "  gather_facts: false\n"
            "  vars:\n"
            "    nut_coordinator_enabled: false\n"
            f"    nut_coordinator_events_dir: {self.root / 'events'}\n"
            "  handlers:\n"
            "    - name: Restart NUT coordinator\n"
            "      ansible.builtin.debug:\n"
            "        msg: coordinator restart notified\n"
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
        self.release.mkdir(parents=True)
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

    def test_release_directories_are_traversable_and_repair_existing_permissions(self):
        names = ["Create coordinator directories"]
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for directory in (self.runtime, self.release):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
            directory.chmod(0o750)
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for directory in (self.runtime, self.release):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("changed=0", result.stdout)

    def test_python_code_change_notifies_restart(self):
        self.release.mkdir(parents=True)
        for name in ("manager.py", "policy.py"):
            (self.source / name).write_text("original\n")
        names = ["Install coordinator Python modules"]
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("coordinator restart notified", result.stdout)
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("coordinator restart notified", result.stdout)
        (self.source / "policy.py").write_text("updated\n")
        result = self.run_tasks(names, check_mode=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("coordinator restart notified", result.stdout)


if __name__ == "__main__":
    unittest.main()
