import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROLE = Path(__file__).resolve().parents[1]


class LocalFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        playbook = cls.root / "render.yml"
        playbook.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars_files:
                - {ROLE / 'defaults/main.yml'}
              tasks:
                - name: Render callback variants
                  ansible.builtin.template:
                    src: "{ROLE / 'templates/upssched-cmd-client.sh.j2'}"
                    dest: "{cls.root}/{{{{ item.name }}}}"
                  vars:
                    nut_ups_name: test-ups
                    nut_monitor_target_host: 192.0.2.10
                    nut_local_fallback_runtime_seconds: 240
                    nut_local_fallback_enabled: "{{{{ item.enabled }}}}"
                    nut_monitor_test_mode: "{{{{ item.test_mode }}}}"
                  loop:
                    - {{name: normal, enabled: true, test_mode: false}}
                    - {{name: test, enabled: true, test_mode: true}}
                    - {{name: disabled, enabled: false, test_mode: false}}
                - name: Render fallback units
                  ansible.builtin.template:
                    src: "{ROLE / 'templates'}/local-fallback.{{{{ item }}}}.j2"
                    dest: "{cls.root}/nut-local-fallback.{{{{ item }}}}"
                  loop:
                    - service
                    - timer
            """))
        env = os.environ.copy()
        env.update({"ANSIBLE_NOCOLOR": "1", "ANSIBLE_CONFIG": str(cls.root / "ansible.cfg")})
        (cls.root / "ansible.cfg").write_text("[defaults]\n")
        result = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", str(playbook)],
            capture_output=True, text=True, env=env,
        )
        if result.returncode:
            cls.temp.cleanup()
            raise RuntimeError(result.stdout + result.stderr)

        cls.bin = cls.root / "bin"
        cls.bin.mkdir()
        cls.write_command("upsc", """\
            printf 'upsc %s %s\\n' "$1" "$2" >> "$CALL_LOG"
            case "$2" in
              ups.status)
                if [ -n "${RECHECK_STATUS:-}" ] && grep -q '^upsc .* battery.runtime$' "$CALL_LOG"; then
                  [ "${RECHECK_ERROR:-0}" = 0 ] || exit 1
                  printf '%s\\n' "$RECHECK_STATUS"
                  exit 0
                fi
                [ "${STATUS_ERROR:-0}" = 0 ] || exit 1
                printf '%s\\n' "$UPS_STATUS"
                ;;
              battery.runtime)
                [ "${RUNTIME_ERROR:-0}" = 0 ] || exit 1
                printf '%s\\n' "$UPS_RUNTIME"
                ;;
              *) exit 1 ;;
            esac
            printf 'harmless upsc diagnostic\\n' >&2
        """)
        cls.write_command("logger", 'printf "logger %s\\n" "$*" >> "$CALL_LOG"\n')
        cls.write_command("wall", 'printf "wall %s\\n" "$*" >> "$CALL_LOG"\n')
        cls.write_command("shutdown-wrapper", """\
            printf 'shutdown %s\\n' "$*" >> "$CALL_LOG"
            [ "${SHUTDOWN_ERROR:-0}" = 0 ] || { echo failed >&2; exit 1; }
        """)
        for variant in ("normal", "test", "disabled"):
            path = cls.root / variant
            content = path.read_text()
            if variant == "normal":
                assert "/usr/local/sbin/nut-pve-control shutdown-local" in content
            path.write_text(content.replace(
                "/usr/local/sbin/nut-pve-control", str(cls.bin / "shutdown-wrapper")
            ))
            path.chmod(0o700)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @classmethod
    def write_command(cls, name, body):
        path = cls.bin / name
        path.write_text("#!/bin/sh\n" + textwrap.dedent(body))
        path.chmod(0o700)

    def setUp(self):
        self.log = self.root / "calls"
        self.log.write_text("")

    def run_callback(self, variant="normal", event="runtime-fallback", **values):
        env = os.environ.copy()
        env.update({
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALL_LOG": str(self.log),
            "UPS_STATUS": "OB",
            "UPS_RUNTIME": "240",
        })
        env.update(values)
        result = subprocess.run(
            [str(self.root / variant), event], capture_output=True, text=True, env=env
        )
        return result, self.log.read_text()

    def test_on_battery_runtime_at_or_below_threshold_requests_local_shutdown(self):
        for runtime in ("0", "239", "240"):
            with self.subTest(runtime=runtime):
                self.log.write_text("")
                result, calls = self.run_callback(UPS_RUNTIME=runtime, UPS_STATUS="OB LB")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("upsc test-ups@192.0.2.10 ups.status", calls)
                self.assertIn("shutdown shutdown-local", calls)
                self.assertNotIn("fsd", calls.lower())

    def test_online_and_above_threshold_do_not_shutdown(self):
        for values in ({"UPS_STATUS": "OL"}, {"UPS_RUNTIME": "241"}):
            with self.subTest(values=values):
                self.log.write_text("")
                result, calls = self.run_callback(**values)
                self.assertEqual(result.returncode, 0)
                self.assertNotIn("shutdown shutdown-local", calls)

    def test_invalid_or_unavailable_telemetry_logs_failure(self):
        for values, expected in (
            ({"STATUS_ERROR": "1"}, "cannot read UPS status"),
            ({"RUNTIME_ERROR": "1"}, "cannot read battery runtime"),
            ({"UPS_RUNTIME": ""}, "invalid battery runtime"),
            ({"UPS_RUNTIME": "-1"}, "invalid battery runtime"),
            ({"UPS_RUNTIME": "1.5"}, "invalid battery runtime"),
            ({"UPS_RUNTIME": "999999999999999999999"}, "invalid battery runtime"),
        ):
            with self.subTest(values=values):
                self.log.write_text("")
                result, calls = self.run_callback(**values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, calls)
                self.assertNotIn("shutdown shutdown-local", calls)

    def test_shutdown_failure_is_reported(self):
        result, calls = self.run_callback(SHUTDOWN_ERROR="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("shutdown request failed: failed", calls)

    def test_power_restoration_or_status_failure_before_shutdown_blocks_action(self):
        for values, expected, code in (
            ({"RECHECK_STATUS": "OL"}, "shutdown cancelled", 0),
            ({"RECHECK_STATUS": "OB", "RECHECK_ERROR": "1"}, "cannot recheck UPS status", 1),
        ):
            with self.subTest(values=values):
                self.log.write_text("")
                result, calls = self.run_callback(**values)
                self.assertEqual(result.returncode, code)
                self.assertIn(expected, calls)
                self.assertNotIn("shutdown shutdown-local", calls)

    def test_test_mode_and_disabled_fallback_do_not_shutdown(self):
        for variant, message in (
            ("test", "suppressing shutdown"),
            ("disabled", "fallback is disabled"),
        ):
            with self.subTest(variant=variant):
                self.log.write_text("")
                result, calls = self.run_callback(variant=variant)
                self.assertEqual(result.returncode, 0)
                self.assertIn(message, calls)
                self.assertNotIn("shutdown shutdown-local", calls)

    def test_shutdown_notification_does_not_invoke_local_fallback(self):
        result, calls = self.run_callback(event="shutdowncritical")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Shutdown-critical notification received", calls)
        self.assertNotIn("shutdown shutdown-local", calls)

    def test_rendered_shell_and_units_are_valid(self):
        for variant in ("normal", "test", "disabled"):
            result = subprocess.run(
                ["sh", "-n", str(self.root / variant)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        if not shutil.which("systemd-analyze"):
            self.skipTest("systemd-analyze is not installed")
        service = self.root / "nut-local-fallback.service"
        service.write_text(service.read_text().replace(
            "/etc/nut/upssched-cmd", str(self.root / "normal")
        ))
        result = subprocess.run(
            ["systemd-analyze", "verify", str(service),
             str(self.root / "nut-local-fallback.timer")],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_timer_is_skipped_in_check_mode(self):
        task_file = (ROLE / "tasks/local_fallback.yml").read_text()
        tasks = {}
        for task in task_file.split("\n- name: ")[1:]:
            tasks[task.splitlines()[0]] = "- name: " + task
        selected = "\n".join(tasks[name].rstrip() for name in (
            "Check whether local fallback timer exists for check mode",
            "Explain skipped local fallback timer check",
            "Set local fallback timer enablement and runtime state",
        ))
        selected = selected.replace(
            "/etc/systemd/system/nut-local-fallback.timer",
            str(self.root / "missing.timer"),
        )
        playbook = self.root / "check-mode.yml"
        playbook.write_text(
            "- hosts: localhost\n  connection: local\n  gather_facts: false\n"
            "  vars:\n    nut_local_fallback_enabled: false\n"
            "    nut_monitor_enabled: false\n  tasks:\n"
            + textwrap.indent(selected, "    ") + "\n"
        )
        env = os.environ.copy()
        env.update({"ANSIBLE_NOCOLOR": "1", "ANSIBLE_CONFIG": str(self.root / "ansible.cfg")})
        result = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", str(playbook), "--check"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Local fallback timer does not exist yet", result.stdout)


if __name__ == "__main__":
    unittest.main()
