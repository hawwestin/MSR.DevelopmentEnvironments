### Migration Plan

1. __Data Backup (Action on QNAP):__ Identify the actual physical location of the `registry-data` volume on your QNAP. Use Docker commands (e.g., `docker volume inspect registry-data`) to find the mount point. Copy this entire volume data to a secure backup location (e.g., a local network share, external drive).
2. __Service Definition:__ The existing `docker-compose.yml` is already suitable for Portainer stacks. We will use this configuration directly, ensuring the volume definition is included.
3. __Deployment:__ On the target host (where Portainer stacks will run), ensure the necessary Docker environment is active. Create a new volume with the __exact same name__ (`registry-data`) and restore the backed-up data into it.
4. __Portainer Stack:__ Use the contents of the `docker-compose.yml` as the stack definition within Portainer. This will recreate the services, which will then connect to the pre-populated `registry-data` volume.
5. __Validation:__ Verify that services are running and images/data are accessible.

Registry Data Volume Mounts:
| Host/volume	| Path in container| 
| ---| ---|
|registryui_registry-data	|/data/registry|
|f9918b0374c3cafbf95b6a2cee378bf8fa7d9c989364e9827795c18c2e70024d	| /var/lib/registry| 

Redis cache data volume mounts:
| Host/volume	| Path in container| 
|---| ---|
|da151cb3b8ab24a9b5099aad1dd840a81421aceb47f31f21f7cb963fca7989e7	| /data |

web ui registry data volume mounts:
| Host/volume	| Path in container |
| ---| ---|
|/etc/docker/tls/server-cert.pem	| /etc/ssl/certs/docker-registry| 
|/etc/docker/tls/server-key.pem | 	/etc/ssl/private/docker-registry |

# Cleanup 
Uruchomienie Garbage Collection (Krytyczne przy DELETE_ENABLED)

Włączyłeś REGISTRY_STORAGE_DELETE_ENABLED: "true" oraz DELETE_IMAGES=true w UI. W Docker Registry usunięcie obrazu przez API lub UI kasuje tylko manifest (tag), ale nie usuwa fizycznych warstw (blobów) z dysku ./registry-data. Bez regularnego odśmiecania katalog będzie rósł w nieskończoność.

```bash
docker exec registry registry garbage-collect /etc/distribution/config.yml --delete-untagged
```
Weryfikacja: Polecenie wypisze listę oznaczonych blobów (marking blobs) oraz liczbę usuniętych warstw (blobs marked, X blobs and Y manifests eligible for deletion), zwalniając miejsce w ./registry-data.

Automatyzacja: Podepnij to polecenie jako cykliczne zadanie cron (np. w niedzielę o 3:00 w nocy) lub task w Twoim playbooku Ansible utrzymującym ten host. (Uwaga: podczas GC warto na chwilę zatrzymać push, aby uniknąć wyścigu przy świeżo wysyłanych warstwach).
# Zabezpieczenie dostępu (htpasswd / Basic Auth)
Obecnie każdy w Twojej sieci lokalnej, kto trafi na adres rejestru, może wypchnąć (push) lub skasować obraz. Nawet w domowym labie warto nałożyć autoryzację — tym bardziej że w UI masz włączone usuwanie obrazów.

1. Wygeneruj plik haseł (np. narzędziem htpasswd z pakietu apache2-utils lub jednorazowym kontenerem):
```bash
mkdir -p ./auth
docker run --rm --entrypoint htpasswd httpd:2 -Bbn michal TwojeSilneHaslo > ./auth/htpasswd
```
2. Zamontuj wolumen ./auth:/auth w kontenerze registry i dodaj zmienne środowiskowe:
```bash
REGISTRY_AUTH: htpasswd
REGISTRY_AUTH_HTPASSWD_REALM: Registry Realm
REGISTRY_AUTH_HTPASSWD_PATH: /auth/htpasswd
```
Weryfikacja: Próba wykonania docker push bez wcześniejszego docker login docker.local.hawwestin.net zostanie odrzucona błędem unauthorized: authentication required.

# Weryfikacja działania cache'u Redis
Skoro celem było odciążenie systemu plików przez Redisa, warto upewnić się, że Registry v3 faktycznie zapisuje tam klucze podczas pobierania (pull) obrazów.

Komenda diagnostyczna:
```bash
docker exec cache redis-cli INFO keyspace
```
Weryfikacja: Po wykonaniu przynajmniej jednego docker pull z lokalnego rejestru, w sekcji # Keyspace pojawi się wpis db0:keys=X,... (gdzie X > 0). Jeśli zobaczysz puste wyjście, klucze nie trafiają do Redisa i warto podejrzeć ruch na żywo przez docker exec cache redis-cli MONITOR.

# Włączenie trybu Pull-Through Cache (Opcjonalnie — proxy dla Docker Hub)

Jeśli budujesz obrazy na bazie publicznych obrazów (np. alpine, python, debian), możesz skonfigurować rejestr tak, aby przy okazji buforował obrazy z Docker Huba (lub uruchomić drugi kontener registry w trybie proxy). Dzięki temu:

- unikasz limitów zapytań (Rate Limits) narzucanych przez Docker Hub,

- kolejne przebudowy obrazów w labie (lub na innych węzłach Proxmoxa) pobierają warstwy bazowe z prędkością sieci lokalnej zamiast z internetu.

(Wymaga to dodania zmiennej REGISTRY_PROXY_REMOTEURL: [https://registry-1.docker.io](https://registry-1.docker.io) w osobnej instancji rejestru, ponieważ pojedynczy rejestr z włączonym proxy przechodzi w tryb tylko do odczytu dla lokalnych pushy).

# Next TODO
Dobra praktyka na koniec: Zamknij cały ten plik docker-compose.yml, generowanie pliku htpasswd oraz zadanie cron dla garbage-collect w jedną rolę Ansible — dokładnie tak, jak robisz to z pozostałymi usługami w swoim labie
. Odtworzenie całego rejestru na świeżym LXC zajmie wtedy kilkanaście sekund.