import getpass
import grp
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROLE = Path(__file__).resolve().parents[1]


class SecretOutputTests(unittest.TestCase):
    def test_credential_templates_do_not_expose_diff_or_logs(self):
        tasks = (
            ("nut_common.yml", "Configure upsmon.conf"),
            ("nut_primary.yml", "Deploy template NUT account file"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "template.j2"
            source.write_text("password={{ example_password }}\n")
            for filename, name in tasks:
                with self.subTest(task=name):
                    content = (ROLE / "tasks" / filename).read_text()
                    task = "- name: " + next(
                        part.removeprefix("- name: ")
                        for part in content.split("\n- name: ")
                        if part.removeprefix("- name: ").startswith(name + "\n")
                    )
                    destination = root / filename
                    task = task.replace("src: upsmon.conf.j2", f"src: {source}")
                    task = task.replace("src: upsd.users.j2", f"src: {source}")
                    task = task.replace("dest: /etc/nut/upsmon.conf", f"dest: {destination}")
                    task = task.replace("dest: /etc/nut/upsd.users", f"dest: {destination}")
                    task = task.replace("owner: root", f"owner: {getpass.getuser()}")
                    task = task.replace("group: nut", f"group: {grp.getgrgid(os.getgid()).gr_name}")
                    play = root / "play.yml"
                    play.write_text(
                        "- hosts: localhost\n"
                        "  connection: local\n"
                        "  gather_facts: false\n"
                        "  vars:\n"
                        "    nut_server: true\n"
                        "    example_password: secret-test-canary\n"
                        "  handlers:\n"
                        "    - name: Restart NUT monitor\n"
                        "      ansible.builtin.debug: {msg: notified}\n"
                        "    - name: Restart NUT server\n"
                        "      ansible.builtin.debug: {msg: notified}\n"
                        "  tasks:\n"
                        + textwrap.indent(task, "    ")
                    )
                    config = root / "ansible.cfg"
                    config.write_text("[defaults]\n")
                    env = os.environ.copy()
                    env.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"})
                    result = subprocess.run(
                        ["ansible-playbook", "-i", "localhost,", str(play), "--diff"],
                        capture_output=True, text=True, env=env,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertNotIn("secret-test-canary", result.stdout + result.stderr)
                    self.assertEqual(destination.read_text(), "password=secret-test-canary\n")


if __name__ == "__main__":
    unittest.main()
