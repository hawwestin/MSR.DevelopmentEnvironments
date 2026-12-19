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

Usunięcie manifestu nie usuwa natychmiast jego blobów. Garbage collection
jest operacją destrukcyjną: uruchomienie jej przy działającym zapisie może
uszkodzić równoczesne push. Nie planuj poprzedniego polecenia `docker exec`
jako zadania cron.

Przeprowadź operację ręcznie w oknie serwisowym:

1. Wykonaj kopię danych i konfiguracji rejestru oraz sprawdź sposób odtworzenia.
2. Zablokuj nowe zapisy, poczekaj na zakończenie trwających push i usunięć.
   Zatrzymaj wszystkie instancje rejestru korzystające z tych danych i zapobiegaj
   ich automatycznemu uruchomieniu przez cały czas operacji.
3. Ustal faktycznie używany obraz i wersję rejestru, konfigurację, wolumen oraz
   ścieżkę montowania. Pliki Compose w tym katalogu używają różnych obrazów i
   nazw wolumenów; nie zakładaj, że dane znajdują się w `./registry-data`.
4. Sprawdź dokumentację używanej wersji i uruchom garbage collector w
   jednorazowym kontenerze z **tą samą konfiguracją i danymi**, gdy wszystkie
   instancje serwujące pozostają wyłączone. Przed użyciem opcji usuwania
   nieotagowanych manifestów sprawdź jej skutki.
5. Sprawdź wynik GC, uruchom rejestr pod kontrolą operatora i zweryfikuj
   pobieranie przykładowych istniejących obrazów przed przywróceniem zapisu.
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
Dobra praktyka na koniec: Zamknij plik docker-compose.yml i generowanie pliku
htpasswd w roli Ansible. Garbage collection pozostaw jako kontrolowaną przez
operatora procedurę offline.
. Odtworzenie całego rejestru na świeżym LXC zajmie wtedy kilkanaście sekund.