import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


TASKS = Path(__file__).resolve().parents[1] / "tasks" / "validation.yml"


class ValidationTests(unittest.TestCase):
    def test_quorum_validation_accepts_padding_and_rejects_no(self):
        body = TASKS.read_text().split(
            "\n- name: Require Proxmox Corosync quorum\n", 1
        )[1].split("\n- name: ", 1)[0]
        task = "- name: Require Proxmox Corosync quorum\n" + body
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            play = root / "play.yml"
            play.write_text(
                "- hosts: localhost\n"
                "  connection: local\n"
                "  gather_facts: false\n"
                "  vars:\n"
                "    nut_server: false\n"
                "    nut_validation_corosync:\n"
                "      stdout: \"Quorate:          {{ quorum }}\"\n"
                "  tasks:\n"
                + textwrap.indent(task, "    ")
            )
            config = root / "ansible.cfg"
            config.write_text("[defaults]\n")
            env = os.environ.copy()
            env.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"})
            for value, expected_success in (("Yes", True), ("No", False)):
                with self.subTest(quorum=value):
                    result = subprocess.run(
                        ["ansible-playbook", "-i", "localhost,", str(play),
                         "-e", "quorum=" + value],
                        capture_output=True, text=True, env=env,
                    )
                    self.assertEqual(result.returncode == 0, expected_success, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
