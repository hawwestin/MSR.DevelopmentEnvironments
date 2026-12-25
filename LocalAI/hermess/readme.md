# run 

```bash
export PROXMOX_TOKEN_SECRET="SecretToken"
ansible-playbook create_vm_hermes.yml -e "vm_id=113 vm_name=Apollo vm_cores=2 vm_memory_mb=2048"
```