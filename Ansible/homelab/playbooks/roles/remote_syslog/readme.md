# remote_syslog

This Ansible role configures rsyslog on a target system to forward system logs to a remote QNAP syslog server and ensures persistent systemd journaling is enabled.

## Variables

| Variable | Description | Default Value |
|---|---|---|
| qnap_syslog_host | IP address of the remote QNAP syslog server. | 192.168.50.247 |
| qnap_syslog_port | Port for TCP syslog forwarding. | 514 |

## Usage

To use this role, include it in your playbook:

```yaml
- name: Configure remote syslog and persistent journal
  hosts: your_target_hosts
  roles:
    - remote_syslog
```

## Role Structure

- tasks/main.yml: Installs rsyslog, configures log forwarding to the QNAP using templates, and enables persistent journal.
- defaults/main.yml: Defines default variables (qnap_syslog_host, qnap_syslog_port).
- handlers/: Contains handlers to restart rsyslog and journald after configuration changes.
- templates/: Contains configuration templates, notably forward.conf.j2.

**Assumptions:**
* The target system uses apt (Debian/Ubuntu based).
* A forward.conf.j2 template exists in the templates/ directory, which handles the specific log forwarding syntax.

The rsyslog restart handler is skipped in check mode. On a first installation,
check mode does not actually install the service, so it cannot validate the
restart; a normal deployment still runs the handler and reports failures.
