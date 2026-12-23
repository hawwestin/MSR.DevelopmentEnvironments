The provisioned `ansible_mgr` uses passwordless sudo; LXC inventory entries
must use `ansible_become_method: sudo`. The Proxmox validation uses the
private key matching its configured `ansible_mgr` public key. For minimal
Debian/Ubuntu VMs bootstrapped with `su`, the VM playbook first installs
Python and sudo through the raw preparation role, then validates the `vm`
group. Review and approve bootstrap changes before applying them.

Proxmox
```bash

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-pve.yml --list-hosts
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-pve.yml --syntax-check
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-pve.yml --tags bootstrap_preflight --limit opti3040 

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-pve.yml --check --limit opti3040  --diff
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-pve.yml  --diff --limit opti3040

```

LXC 
```bash

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml --list-hosts
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml --syntax-check
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml --tags bootstrap_preflight --limit TestDebian 

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml --check --limit TestDebian  --diff
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml  --diff --limit TestDebian
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-lxc.yml  --diff --limit AnsibleForDevops

```

vm 
```bash

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-vm.yml --list-hosts
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-vm.yml --syntax-check
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-vm.yml --tags bootstrap_preflight --limit TestDebian 

ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-vm.yml --check --limit TestDebian  --diff
ansible-playbook Ansible/homelab/playbooks/bootstrap-ansible-vm.yml  --diff --limit TestDebian

```