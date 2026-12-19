This project manages a educational homelab with Proxmox cluster.
We are using Ansible to orchestrate configuration and deployment of the cluster and its services.


# Trobleshooting 
If ansible keep stuck on tasks and next execution cannot even start. We may need to clean old sessions
```bash
pkill -f ansible || true
pkill -f ssh || true
```

# SSH manual snippets
## create new key
```bash
ssh-keygen -t ed25519 -C "ansible-homelab" -f ~/.ssh/id_ansible
chmod 700 ~/.ssh
chmod 600 ~/.ssh/id_ansible
chmod 644 ~/.ssh/id_ansible.pub
```

## fetch to known hosts
```bash
ssh-keyscan -H 192.168.100.14 >> ~/.ssh/known_hosts
ssh-keyscan -p 2222 -H 192.168.50.1 >> ~/.ssh/known_hosts
```
## send keys
```bash
ssh-copy-id -i ~/.ssh/id_ansible.pub ansible_mgr@192.168.100.100
ssh-copy-id -i ~/.ssh/id_rsa_windows.pub root@192.168.50.6
```

## load ssh key for ansible
```bash
eval "$(ssh-agent -s)"
ssh-add "$HOME/.ssh/id_ansible"
ssh-add -l
```

## check if your Known_host trust
```bash
ssh-keygen -F pve2
ssh-keygen -F opti3040
ssh-keygen -F opti3050
```
For a missing entry, first obtain its fingerprint independently on the Proxmox node's console:
```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```
Then, from WSL, connect using the inventory name as the host-key alias with correct ssh-key alias:
```bash
ssh -o HostKeyAlias=pve2 -o HostKeyAlgorithms=ssh-ed25519 ansible_mgr@192.168.50.5 -i ~/.ssh/id_rsa_windows
ssh -o HostKeyAlias=opti3040 -o HostKeyAlgorithms=ssh-ed25519 ansible_mgr@192.168.50.6 -i ~/.ssh/id_rsa_windows
ssh -o HostKeyAlias=opti3050 -o HostKeyAlgorithms=ssh-ed25519 ansible_mgr@192.168.50.7 -i ~/.ssh/id_rsa_windows

# or with the full 
ssh -i ~/.ssh/id_rsa_windows \
  -o IdentitiesOnly=yes \
  -o PasswordAuthentication=no \
  -o HostKeyAlias=pve2 \
  ansible_mgr@192.168.50.5
```