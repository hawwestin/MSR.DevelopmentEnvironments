# prerequirements
```bash
ansible-galaxy collection install community.general ansible.posix
```

Nazwa dysku /dev/sdb: Przy dwóch dyskach VirtIO SCSI w Debianie scsi0 to niemal zawsze /dev/sda, a scsi1 to /dev/sdb. Warto dla pewności sprawdzić raz lsblk przed pierwszym puszczeniem playbooka.

Rotacja logów (log-opts): W daemon.json od razu dorzuciłem limit 10m x 3 pliki na kontener - przy podejściu safety first chroni to nawet 64 GB partycję /srv przed cichym zapchaniem przez gadatliwy kontener.

Porty 80/443: Ostatni task ustawia net.ipv4.ip_unprivileged_port_start=80, dzięki czemu rootless Docker może bez problemu wystawić Traefika, Caddy czy Nginx Proxy Manager na standardowych portach bez roota.

# run 

```bash
export PROXMOX_TOKEN_SECRET="SecretToken"
ansible-playbook create_vm_hermes.yml -e "vm_id=113 vm_name=Apollo vm_cores=2 vm_memory_mb=2048"
```