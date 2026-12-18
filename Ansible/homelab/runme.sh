#! /bin/bash
# This script is used to run the ansible playbook for the homelab environment.
# bash /mnt/c/repos/MSR.DevelopmentEnvironments/Ansible/homelab/runme.sh
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
    echo "Copy individual commands; do not source this file." >&2
    return 1
fi
echo "Copy individual commands; do not execute this file." >&2
exit 1

cd '/mnt/c/repos/MSR.DevelopmentEnvironments'

source Ansible/homelab/.env
ansible-galaxy collection install -r Ansible/homelab/requirements.yml

# ssh keys
eval "$(ssh-agent -s)"
ssh-add "$ANSIBLE_PRIVATE_KEY_FILE"
ssh-add -l

# Run ansible ping to test connectivity to sample hosts
ansible new -m ping

# enroll SSH host keys for the proxmox nodes
python3 Ansible/homelab/enroll-host-keys.py --dry-run
python3 Ansible/homelab/enroll-host-keys.py
# enroll SSH host keys for the VMs
python3 Ansible/homelab/enroll-host-keys.py --group new --inventory Ansible/homelab/inventories/inventory.yml --known-hosts "$HOME/.ssh/known_hosts"

python3 Ansible/homelab/enroll-host-keys.py --inventory Ansible/homelab/inventories/hosts.yml --group nut_secondary --inventory-alias --known-hosts "$HOME/.ssh/nut_known_hosts" --dry-run

ansible-playbook Ansible/homelab/playbooks/validate-ansible-access-passwordless.yml --limit new -e automation_validation_hosts=new 