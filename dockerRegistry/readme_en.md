### Migration Plan

1. `Data Backup (Action on QNAP)`: Identify the actual physical location of the `registry-data` volume on your QNAP. Use Docker commands (e.g., `docker volume inspect registry-data`) to find the mount point. Copy this entire volume data to a secure backup location (e.g., a local network share, external drive).
2. `Service Definition`: The existing `docker-compose.yml` is suitable for Portainer stacks. We will use this configuration directly, ensuring the volume definition is included.
3. `Deployment`: On the target host, ensure the necessary Docker environment is active. Create a new volume with the `exact same name` (`registry-data`) and restore the backed-up data into it.
4. `Portainer Stack`: Use the contents of `docker-compose.yml` as the stack definition within Portainer. This will recreate the services, which will then connect to the pre-populated `registry-data` volume.
5. `Validation`: Verify that services are running and images/data are accessible.

Registry Data Volume Mounts:
| Host/volume | Path in container | 
| :--- | :--- |
| `registryui_registry-data` | `/data/registry` |
| `f9918b0374c3cafbf95b6a2cee378bf8fa7d9c989364e9827795c18c2e70024d` | `/var/lib/registry` | 

Redis cache data volume mounts:
| Host/volume | Path in container |
| :--- | :--- |
| `da151cb3b8ab24a9b5099aad1dd840a81421aceb47f31f21f7cb963fca7989e7` | `/data` |

web ui registry data volume mounts:
| Host/volume | Path in container |
| :--- | :--- |
| `/etc/docker/tls/server-cert.pem` | `/etc/ssl/certs/docker-registry` | 
| `/etc/docker/tls/server-key.pem` | `/etc/ssl/private/docker-registry` |

# Cleanup 
`Start Garbage Collection (Critical if DELETE_ENABLED is set)`

Deleting manifests does not immediately remove their blobs. Garbage collection
is destructive: running it against a writable registry can corrupt concurrent
pushes. Do not schedule the old `docker exec` command as a cron job.

Use an operator-controlled maintenance window:

1. Back up the registry data and configuration, and verify how to restore them.
2. Block new writes and drain all in-flight pushes and deletes. Stop every
   registry instance using this storage, and prevent automatic restarts for the
   entire operation.
3. Identify the deployed registry image/version, effective configuration and
   exact data volume and mount path. The two Compose files in this directory use
   different images and volume names; do not assume `./registry-data` is used.
4. Consult that version's registry documentation and run its garbage collector
   in a one-off container with the **same configuration and storage**, while
   all serving instances remain stopped. Review the impact before using any
   option that deletes untagged manifests.
5. Check the GC result, restart the registry under operator control, and verify
   representative existing images can be pulled before reopening writes.
# Access Security (`htpasswd` / Basic Auth)
Currently, anyone in your local network who accesses the registry address can push or delete images. Even in a home lab, it is worthwhile to impose authorization—especially since image deletion is enabled in the UI.

1. Generate a password file (e.g., using the `htpasswd` tool from the `apache2-utils` package or a temporary container):
```bash
mkdir -p ./auth
docker run --rm --entrypoint htpasswd httpd:2 -Bbn michal YourStrongPassword > ./auth/htpasswd
```
2. Mount the `./auth:/auth` volume in the registry container and add environment variables:
```bash
REGISTRY_AUTH: htpasswd
REGISTRY_AUTH_HTPASSWD_REALM: Registry Realm
REGISTRY_AUTH_HTPASSWD_PATH: /auth/htpasswd
```
Verification: Attempting `docker push` without prior `docker login docker.local.hawwestin.net` will be rejected with an `unauthorized: authentication required` error.

# Redis Cache Functionality Verification
Since the goal was to offload the filesystem burden using Redis, it is important to ensure that Registry v3 actually saves keys there during image pulling (`pull`).

Diagnostic command:
```bash
docker exec cache redis-cli INFO keyspace
```
Verification: After performing at least one `docker pull` from the local registry, the `# Keyspace` section should show an entry like `db0:keys=X,...` (where `X > 0`). If you see an empty output, keys are not being saved to Redis, and you should monitor live traffic using `docker exec cache redis-cli MONITOR`.

# Enabling Pull-Through Cache Mode (Optional — Proxy for Docker Hub)

If you build images based on public images (e.g., `alpine`, `python`, `debian`), you can configure the registry to cache images from Docker Hub (or run a second registry container in proxy mode). This allows you to:

- Avoid query limits (`Rate Limits`) imposed by Docker Hub,

- Subsequent image builds in the lab (or on other Proxmox nodes) pull base layers at local network speed instead of over the internet.

(This requires adding the environment variable `REGISTRY_PROXY_REMOTEURL: [https://registry-1.docker.io]` to a separate registry instance, as a single registry with proxy enabled enters read-only mode for local pushes).

# Next TODO
Good practice: Consolidate this entire `docker-compose.yml` file and the
`htpasswd` file generation into an Ansible role. Keep garbage collection an
operator-controlled offline maintenance procedure.
. Restoring the entire registry on a fresh `LXC` will then take only a few seconds.