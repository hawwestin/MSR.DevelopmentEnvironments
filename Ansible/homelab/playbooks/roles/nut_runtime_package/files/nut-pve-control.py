#!/usr/bin/python3
"""
PVE/HA Command Wrapper Script.

This script acts as a strict wrapper for executing a predefined, allowlisted set
of commands against a Proxmox VE (PVE) cluster. It prevents arbitrary shell 
execution by only accepting commands from a specific list (ALLOWED_COMMANDS).
"""
import sys
import subprocess
import re
import json

# Define the allowed command verbs/actions
ALLOWED_COMMANDS = {
    'guest-list', 
    'guest-stop', 
    'ha-disarm-freeze', 
    'ha-arm', 
    'ceph-status', 
    'cluster-status', 
    'shutdown-local', 
    'self-test'
}

def run_command(args: list) -> subprocess.CompletedProcess:
    """
    Executes a subprocess command and returns the result object.
    """
    return subprocess.run(args, text=True, capture_output=True)

def main():
    """
    Main entry point for the wrapper script. Parses arguments and executes
    the corresponding controlled action.
    """
    # Check if a valid command is provided
    if len(sys.argv) < 2 or sys.argv[1] not in ALLOWED_COMMANDS:
        print('invalid command', file=sys.stderr)
        return 2

    command = sys.argv[1]
    args = sys.argv[2:]

    # --- Command Handlers ---

    # 1. Self-test: Simple wrapper check
    if command == 'self-test':
        print('wrapper ok')
        return 0

    # 2. Guest List: Retrieves all VM resources in JSON format
    if command == 'guest-list':
        try:
            result = run_command(['pvesh', 'get', '/cluster/resources', '--type', 'vm', '--output-format', 'json'])
            print(result.stdout, end='')
            return result.returncode
        except Exception:
            # General error handling for PVE command execution
            return 1

    # 3. Guest Stop: Stops a specific VM (QEMU or LXC)
    if command == 'guest-stop':
        # Validate arguments: (type, vmid)
        if len(args) != 2 or args[0] not in ('qemu', 'lxc') or not re.fullmatch(r'[1-9][0-9]{0,5}', args[1]):
            print('Invalid guest-stop arguments.', file=sys.stderr)
            return 2
        
        # Get all VM resources first
        try:
            resource_result = run_command(['pvesh', 'get', '/cluster/resources', '--type', 'vm', '--output-format', 'json'])
            if resource_result.returncode:
                return resource_result.returncode
            
            resources = json.loads(resource_result.stdout)
        except json.JSONDecodeError:
            return 1 # Failed to parse JSON
        except Exception:
            return 1 # Error fetching resources

        # Find the target VM
        target_vm = next((x for x in resources if str(x.get('vmid')) == args[1] and x.get('type') == args[0]), None)
        
        # Check if VM exists and is running
        if not target_vm or target_vm.get('status') != 'running':
            return 0 # Already stopped or non-existent (success state for the wrapper)
        
        # Security check: Ensure VM is on the local node
        try:
            current_hostname = subprocess.check_output(['hostname'], text=True).strip()
        except Exception:
            return 1 # Cannot determine local node
            
        if target_vm.get('node') != current_hostname:
            # VM is remote; deny execution for security
            return 4 
        
        # Execute shutdown command (qm or pct)
        if args[0] == 'qemu':
            shutdown_cmd = ['qm', 'shutdown', args[1], '--timeout', '180']
        elif args[0] == 'lxc':
            shutdown_cmd = ['pct', 'shutdown', args[1], '--timeout', '180']
        else:
            return 2 # Should not happen

        return run_command(shutdown_cmd).returncode

    # 4. HA-Disarm/Arm
    if command == 'ha-disarm-freeze':
        return run_command(['ha-manager', 'crm-command', 'disarm-ha', 'freeze']).returncode
    if command == 'ha-arm':
        return run_command(['ha-manager', 'crm-command', 'arm-ha']).returncode

    # 5. Ceph Status
    if command == 'ceph-status':
        return run_command(['ceph', '-s']).returncode

    # 6. Cluster Status (Pvecm)
    if command == 'cluster-status':
        return run_command(['pvecm', 'status']).returncode

    # 7. Local Shutdown
    if command == 'shutdown-local':
        return run_command(['/sbin/shutdown', '-h', 'now']).returncode

    # Default handler (should be unreachable if validation is correct)
    return 2

if __name__ == '__main__':
    sys.exit(main())
