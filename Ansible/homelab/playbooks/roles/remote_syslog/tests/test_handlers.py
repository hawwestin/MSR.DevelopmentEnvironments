import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


HANDLERS = Path(__file__).resolve().parents[1] / "handlers" / "main.yml"


class RsyslogHandlerTests(unittest.TestCase):
    def run_handler(self, check_mode):
        handler = HANDLERS.read_text().split("- name: Restart journald")[0]
        handler = handler.removeprefix("---\n").replace(
            "name: rsyslog", "name: nut-test-rsyslog-does-not-exist.service"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "ansible.cfg"
            config.write_text("[defaults]\n")
            playbook = root / "playbook.yml"
            playbook.write_text(
                "- hosts: localhost\n"
                "  connection: local\n"
                "  gather_facts: false\n"
                "  tasks:\n"
                "    - name: Simulate changed forwarding configuration\n"
                "      ansible.builtin.debug:\n"
                "        msg: changed\n"
                "      changed_when: true\n"
                "      notify: Restart rsyslog\n"
                "  handlers:\n"
                + textwrap.indent(handler, "    ")
            )
            command = ["ansible-playbook", "-i", "localhost,", str(playbook)]
            if check_mode:
                command.append("--check")
            env = os.environ.copy()
            env.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"})
            return subprocess.run(command, capture_output=True, text=True, env=env)

    def test_missing_rsyslog_does_not_fail_check_mode(self):
        result = self.run_handler(check_mode=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skipping: [localhost]", result.stdout)

    def test_missing_rsyslog_still_fails_normal_deployment(self):
        result = self.run_handler(check_mode=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nut-test-rsyslog-does-not-exist.service", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
