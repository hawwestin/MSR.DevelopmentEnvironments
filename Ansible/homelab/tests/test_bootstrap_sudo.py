import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROLE_TASKS = (
    Path(__file__).resolve().parents[1]
    / "playbooks/roles/linux_bootstrap_ansible_accounts/tasks/main.yml"
)


class BootstrapSudoTests(unittest.TestCase):
    def test_cleanup_keeps_full_and_restricted_sudo_policies(self):
        task = "- name: Ensure sudo policy removed for users without sudo privileges\n" + ROLE_TASKS.read_text().split(
            "\n- name: Ensure sudo policy removed for users without sudo privileges\n", 1
        )[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("full", "restricted", "none"):
                (root / name).write_text("existing policy\n")
            task = task.replace("/etc/sudoers.d/", str(root) + "/")
            play = root / "play.yml"
            play.write_text(
                "- hosts: localhost\n"
                "  connection: local\n"
                "  gather_facts: false\n"
                "  vars:\n"
                "    linux_bootstrap_users:\n"
                "      - {name: full, sudo: true}\n"
                "      - {name: restricted, sudo: false, sudo_commands: [/usr/local/sbin/nut-pve-control]}\n"
                "      - {name: none, sudo: false}\n"
                "  tasks:\n"
                + textwrap.indent(task, "    ")
            )
            config = root / "ansible.cfg"
            config.write_text("[defaults]\n")
            env = os.environ.copy()
            env.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"})
            result = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(play)],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((root / "full").exists())
            self.assertTrue((root / "restricted").exists())
            self.assertFalse((root / "none").exists())


if __name__ == "__main__":
    unittest.main()
