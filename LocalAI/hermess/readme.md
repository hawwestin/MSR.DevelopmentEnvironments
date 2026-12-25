# prerequirements
```bash
ansible-galaxy collection install community.general ansible.posix
```


# New VM

```bash
export PROXMOX_TOKEN_SECRET="SecretToken"
ansible-playbook LocalAI/hermess/create_vm_hermes.yml -e "vm_id=113 vm_name=Apollo vm_cores=2 vm_memory_mb=2048"
```

# Provisioning
```bash
ansible-playbook LocalAI/hermess/setup_debian_docker_rootless.yml
```


Disk name /dev/sdb: With two VirtIO SCSI disks in Debian, scsi0 is almost always /dev/sda, and scsi1 is /dev/sdb. It is worth checking with lsblk once before running the playbook for certainty.

Log rotation (log-opts): I immediately added a limit of 10m x 3 files per container in daemon.json - adopting a safety first approach protects even the 64 GB /srv partition from silent filling by a chatty container.

Ports 80/443: The last task sets net.ipv4.ip_unprivileged_port_start=80, allowing rootless Docker to easily expose Traefik, Caddy, or Nginx Proxy Manager on standard ports without root.