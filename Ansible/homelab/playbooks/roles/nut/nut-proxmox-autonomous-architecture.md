# NUT + Proxmox — docelowa architektura autonomiczna

Draft projektu autonomicznego wyłączania i włączani HomeLaba 

## Decyzje nadrzędne

1. **WSL jest jedynym Ansible Control Node i źródłem prawdy.** Repozytorium Git, inventory, role, playbooki, collections, Vault i klucze wdrożeniowe pozostają w WSL.
2. **Raspberry Pi nie uruchamia Ansible.** Nie otrzymuje pełnego repozytorium, inventory, playbooków, collections, `ansible.cfg` ani hasła Vault. Otrzymuje mały, wersjonowany pakiet runtime: event handler, koordynator Python/systemd, konfigurację runtime, SSH key runtime i narzędzia WOL.
3. Pi samodzielnie wykonuje automatyczną maszynę stanów: shutdown klastra, oczekiwanie na powrót zasilania, WOL, walidację klastra i recovery. Nie wymaga logowania z WSL.
4. WSL uruchamia playbooki wyłącznie do bootstrapu kont, konfiguracji, aktualizacji runtime package, testów i diagnostyki.
5. Utrata Pi przy ostatnim znanym stanie UPS `OL` oznacza alert i oczekiwanie. Nie wysyłamy lokalnego shutdownu tylko dlatego, że Primary jest niedostępny. Jest to świadomie zaakceptowana luka do czasu dodania niezależnej telemetrii SNMP.
6. Lokalne logi i stan transakcji są na Pi. Logi są dodatkowo forwardowane na QNAP przez TCP syslog. QNAP/NFS nie jest zależnością runtime.

## Podział odpowiedzialności i rozmieszczenie

| Element | WSL | Raspberry Pi | Proxmox |
|---|---:|---:|---:|
| Pełne repo Git / `ansible.cfg` / inventory | TAK | NIE | NIE |
| Ansible roles i playbooki | TAK | NIE | NIE |
| Bootstrap lokalnych kont i kluczy | Uruchamia | Cel | Cel |
| Konfiguracja NUT Primary | Wdraża | Wykonuje | — |
| Konfiguracja NUT Secondary | Wdraża | — | Wykonuje |
| `upssched-cmd-server` | Źródło pliku | Wykonuje | — |
| `upssched-cmd-client` | Źródło pliku | — | Wykonuje |
| Koordynator shutdown/recovery | Źródło i wdrożenie kodu | Wykonuje usługę systemd | Ograniczone komendy SSH |
| Wake-on-LAN | Konfiguruje MAC/IP | Wysyła magic packet | Odbiera WOL |
| Dynamiczne wykrywanie VM/CT | Testuje/konfiguruje | Odczytuje przez zdalny wrapper/API/CLI | Udostępnia bieżące dane PVE |
| Recovery po `ONLINE` | Nie jest wymagane | Wykonuje autonomicznie | Odbiera start/arm |
| Diagnostyka / ręczny maintenance | Uruchamia | Udostępnia status/logi | Udostępnia status |

## Playbooki uruchamiane z WSL
Playbooki do utworzenia dla NUT. To jest Draft do zmiany. 
| Playbook | Przeznaczenie | state |
|---|---|---|
| `nut.yml` | Wdraża NUT Primary na Pi, Secondary na PVE i opcjonalny coordinator | do weryfikacji; runtime domyślnie wyłączony |
| `remote-syslog.yml` | Persistent journald + rsyslog forwarding na QNAP | osobna rola, do testu |
| `validate-nut.yml` | Read-only checks UPS/PVE bez wyłączania | planowane; zadania są w `roles/nut/tasks/validation.yml`, bez osobnej roli |
| `audit-cluster.yml` | Read-only: Corosync, HA, Ceph, PVE resources, WOL prerequisites | istniejący `proxmox_shutdown_preflight.yml` |
| `set-maintenance.yml` | Jawne włączenie/wyłączenie maintenance runtime na czas prac | planowane |



## Role w repozytorium

Wszystkie elementy wdrożenia NUT — konfiguracja Primary i Secondary, event
handler, koordynator, polityka UPS i ograniczony wrapper Proxmox — są
utrzymywane w jednej roli `roles/nut`. Ogólny bootstrap hostów i kont SSH
pozostaje we współdzielonych rolach bootstrap. Podział na pliki `tasks/`,
`templates/` i `files/` porządkuje odpowiedzialności; nie są to osobne role
NUT ani kopie kodu.

```text
roles/nut/
  tasks/
    main.yml                   # Wspólny przepływ i wybór Primary/Secondary
    nut_common.yml             # Wspólne pakiety i konfiguracja NUT
    nut_primary.yml            # NUT Primary na Raspberry Pi
    nut_secondary.yml          # NUT Secondary na hostach Proxmox
    coordinator.yml            # Runtime, konto, konfiguracja i usługa na Pi
    proxmox_agent.yml          # Ograniczony wrapper i klucz publiczny na PVE
    validation.yml             # Opcjonalne, read-only checks
  files/
    manager.py                 # Autonomiczna maszyna stanów
    policy.py                  # Odczyt UPS i progi decyzji
    nut-pve-control.py         # Ograniczony interfejs operacji PVE
  templates/
    runtime.json.j2            # Renderowana konfiguracja runtime
    manager.service.j2         # Usługa systemd koordynatora
    upssched-cmd-server.sh.j2  # Event handler NUT na Pi
```

Role niezwiązane bezpośrednio z NUT pozostają osobne:

```text
  remote_syslog/               # WSL -> konfiguruje journald/rsyslog na Pi i PVE
  set-maintenance/             # WSL -> włącza/utwierdza maintenance w homelab
  audit-cluster/               # WSL -> testy diagnostyczne Proxmox 
```

Kod i szablony pozostają w repozytorium WSL. Na Pi wdrażane są tylko potrzebne
pliki runtime oraz konfiguracja — nigdy katalog `roles/`, inventory, playbooki,
collections ani Vault. Walidacje NUT należy dodawać jako osobne zadania lub
playbook korzystający z roli `nut`, a nie jako drugą rolę NUT.

## Co fizycznie znajduje się na Raspberry Pi Koordynator
Przykładowy układ instalacji wynikający z obecnej roli:

```text
/etc/nut/                         # natywna konfiguracja NUT Primary
/etc/nut-cluster/runtime.json    # renderowana, mała konfiguracja runtime
/etc/nut-cluster/ssh/             # prywatny klucz Pi -> PVE, poza repo
/opt/nut-runtime/<ver>/           # skrypty runtime wdrażane przez rolę nut
/opt/nut-runtime/current          # symlink do skonfigurowanej wersji
/var/lib/nut-cluster/state.json   # trwały stan i manifest transakcji/gości
/var/lib/nut-cluster/manager.lock # blokada pojedynczej instancji
/run/nut-cluster/events/           # zdarzenia NUT; telemetria UPS pozostaje źródłem prawdy
/var/log/journal/                 # persistent journal
```

Rola `nut` wdraża na Pi koordynator Python, moduł polityki, handler zdarzeń,
konfigurację JSON, plik systemd oraz dedykowany klucz SSH runtime. Wysyłanie
WOL jest częścią koordynatora. `nut_coordinator_enabled` domyślnie pozostaje
wyłączone, a `nut_coordinator_dry_run` włączone; wdrożenie tych plików nie oznacza
zgody na uruchomienie automatyki.

Obecna implementacja jest etapem developmentu, nie gotowym rozwiązaniem
produkcyjnym. Nie zweryfikowano jeszcze na PVE 9.2 rzeczywistych odpowiedzi
HA/Ceph ani semantyki per-OSD `noout`; adresy MAC WOL są placeholderami.
Nie zaimplementowano jeszcze prognozowania runtime po WOL pod przewidywanym
obciążeniem. Nie włączaj runtime ani nie wdrażaj go na hosty przed testem tych
elementów.

## Konta i klucze

- WSL deployment: obecny użytkownik `ansible_mgr` i klucz `~/.ssh/id_ansible`
  - Done
- Pi runtime: lokalny system user `nutcoord`, tworzony przez WSL. Jego usługa systemd wykonuje koordynację i używa osobnego klucza SSH do PVE.
  - Tworzony przez zadania koordynatora w roli `nut`
- PVE runtime: lokalny Linux user `ansible_nut`, tworzony przez ogólny bootstrap hosta. Ma tylko SSH i `sudo -n /usr/local/sbin/nut-pve-control`; wrapper waliduje dozwolone operacje i argumenty. Nie ma `NOPASSWD: ALL`.
  - Rola `nut` instaluje wrapper i warunkowo dodaje klucz publiczny runtime
- Prywatny klucz runtime Pi -> PVE jest osobny od klucza WSL -> hosty. WSL instaluje klucz publiczny na PVE i bezpiecznie dostarcza prywatny klucz runtime na Pi. Żaden klucz prywatny nie trafia do Git.
  - Provisionowany warunkowo przez rolę `nut`, gdy `nut_coordinator_enabled` jest włączone
- Nie tworzyć `ansible_nut@pam` ani użytkownika PVE realm, jeśli nie jest potrzebny do API. To konto ma być zwykłym lokalnym użytkownikiem Linux.
  - not to do.


## Dynamiczne odkrywanie gości — bez VMID w konfiguracji
To wymaga prowadzenia manifestów pamięci stanu przed rozpoczęciem wyłączania homelaba. 
Koordynator pobiera przy każdej transakcji bieżący zestaw zasobów, np. poprzez:

```bash
pvesh get /cluster/resources --type vm --output-format json
```

Filtrowanie:

- `type` to `qemu` lub `lxc`;
- `status` to `running`;
- pobrać `vmid`, `node`, `name`, `type`, `hastate`, `tags` i konfigurację `startup`.

Przed zatrzymywaniem:

1. potwierdzić quorum Corosync i brak aktywnych migracji/locków;
2. zatrzymać/rozbroić HA w trybie `freeze` i poczekać na `disarmed`;
3. ponownie pobrać zasoby, aby lokalizacja VM po migracji była aktualna;
4. zapisać manifest dynamicznie działających gości w transakcji w
   `/var/lib/nut-cluster/state.json`.

VMID istnieje wyłącznie w manifeście konkretnej transakcji i jest odczytywany z PVE. Nie występuje w `group_vars`, allowlistach ani wielu plikach. Przed każdym poleceniem aktualna lokalizacja jest ponownie odczytywana z klastra. Wrapper dopuszcza dowolny istniejący VMID po walidacji jego typu, właściciela i stanu — nie ma statycznej listy VMID.

Do kolejności gości używać metadanych w konfiguracji PVE (np. `startup: order/up/down`) lub semantycznych tagów, a nie ID. `startup` PVE definiuje kolejność startu i odwrotną kolejność wyłączania; jego wbudowane działanie jest lokalne dla hosta, więc koordynator musi agregować kolejność między hostami, jeśli ma być globalna.


### Kontrola automatycznego startu gości

Aby goście nie wystartowali przed globalnym sprawdzeniem Corosync/Ceph, runtime musi uwzględnić natywny `onboot` Proxmox:

- w manifeście zapisać dla **wszystkich** VM/CT: stan `running/stopped`, HA-managed czy non-HA, `onboot`, `startup`, `type`, `vmid`, nazwę i aktualny node;
- w fazie przygotowania tymczasowo wyłączyć `onboot` dla non-HA gości, tak aby lokalny `pve-guests` nie uruchomił ich przed decyzją koordynatora;
  - potwierdzić to jeszcze czy potrzeba. 
- zachować oryginalne wartości w transakcji i przy pre-COMMIT rollbacku odtworzyć je automatycznie;
- po WOL i pozytywnej walidacji klastra ręcznie uruchomić tylko non-HA gości, którzy byli `running` w manifeście; użyć aktualnego node z bieżącego odczytu PVE, nie node zapisanego na stałe;
- przywrócić oryginalne ustawienia `onboot` po udanym recovery;
  - to może nie być konieczne. Niech się uruchomią.
- HA-managed goście pozostają w konfiguracji HA podczas `freeze`; po walidacji klastra wykonać `arm-ha`, a HA odtwarza zasoby zgodnie z konfiguracją.

To wymaga testu na PVE 9.2 z Twoimi VM/CT i storages, zanim będzie włączone produkcyjnie. Jeżeli nie chcesz tymczasowo zmieniać `onboot`, alternatywą jest zaakceptowanie, że lokalny Proxmox może uruchomić non-HA gości jeszcze przed końcową walidacją globalnego klastra.
  
  Jest OK jeżeli non-HA uruchomią się odrazu. 

## HA: stosować `freeze`, nie `ignore`

Dla autonomicznego power-cycle i późniejszego re-arm należy użyć:

```bash
ha-manager crm-command disarm-ha freeze
```

`freeze` zachowuje zasoby w HA tracking i wstrzymuje stosowanie zmian, a `ignore` usuwa zasoby z HA tracking na czas ręcznego zarządzania. Przy automatycznym recovery `freeze` jest prostszy, bo po walidacji można wykonać `arm-ha` i HA ponownie przejmuje własne zasoby. Warunek: czekać na `disarmed`, nie tylko na sukces zwrócony przez polecenie. W fazie disarmed HA nie chroni przed fencing/failover.

Po recovery:

```bash
ha-manager crm-command arm-ha
```

## Ceph: dynamiczne OSD i własność flag

Nie wpisywać OSD ID ani CRUSH hostów do konfiguracji. Z `ceph osd tree --format json`/OSD mapy wykrywać OSD aktualnie należące do klastra. Przed zmianą zapisać, które już miały `noout`. Dodać `noout` indywidualnie tylko tym OSD, które go nie miały, i zapisać dokładne ID w manifeście transakcji. Przy recovery usunąć (`ceph osd rm-noout`) wyłącznie flagi dodane przez tę transakcję. Nie czyścić ręcznych flag administratora.

## Maszyna stanów autonomiczna
Najważniejsza sprawa > ma to być autonamiczne.

```text
RUNNING
  └─ ONBATT + próg runtime/load → PREPARING
       ├─ ONLINE przed COMMIT → AUTO_ROLLBACK → RUNNING
       └─ preflight OK → SNAPSHOT_GUESTS → CEPH_NOOUT → HA_DISARM_FREEZE
                            → COMMIT
                            → STOP_GUESTS → POWER_OFF_NODES
                            → CLUSTER_OFF / WAIT_FOR_ONLINE

CLUSTER_OFF / WAIT_FOR_ONLINE
  └─ OL stabilne + charge >= 50% + runtime budget OK
       → WOL_ALL_NODES → WAIT_NODES (max 180 s)
       → WAIT_QUORUM_CEPH → STABILITY_WINDOW (120 s)
       → RESTORE_CEPH_FLAGS → ARM_HA
       → START_NON_HA_FROM_MANIFEST → RUNNING

Dowolna faza boot/recovery + ONBATT spełniające próg shutdown:
  → EMERGENCY_SHUTDOWN → STOP_GUESTS → CLUSTER_OFF
```

### Powrót `OL` przed COMMIT

To musi być automatycznie obsłużone na Pi:

- zatrzymać dalsze etapy;
- usunąć tylko `noout` dodany przez tę transakcję;
- jeśli HA było wcześniej armed i transakcja je rozbroiła, wykonać `arm-ha`;
- potwierdzić quorum i bieżący stan; wyczyścić transakcję jako `ABORTED`.

### Powrót `OL` po COMMIT

Nie próbować cofać częściowego shutdownu. Dokończyć kontrolowane wyłączenie, zapisać stan `CLUSTER_OFF`, a następnie automatycznie przejść do sekwencji WOL/recovery po spełnieniu progów. Dzięki temu nie ma stanu wymagającego ręcznego "dokończenia" z WSL.

Stworzyć playbook który skonfiguruje Proxmox nodes na odbieranie WOL. 

## Automatyczne WOL i recovery

Runtime na Pi ma własny `systemd` service, uruchamiany przy boot oraz reagujący na `ONLINE`. Nie wymaga ręcznego playbooka z WSL.

Warunki rozpoczęcia startu:

- UPS status zawiera `OL` i jest stabilny przez 120 s;
- `battery.charge >= 50`;
- niezależnie musi być spełniony próg szacowanego runtime dla realnego, prognozowanego obciążenia klastra — nie wolno używać samego SoC jako gwarancji czasu pracy;
- brak aktywnej transakcji i brak maintenance mode.

Następnie:

1. wysłać WOL do wszystkich trzech fizycznych hostów w management VLAN `192.168.50.0/24` (MAC NIC są danymi inventory; nie są VMID);
2. powtarzać magic packet według krótkiego interwału, maksymalny czas bootu hostów: 180 s;
3. sprawdzić SSH/IP, Corosync quorum, Ceph MON quorum, OSD i PG;
4. wymagać 120 s ciągłej stabilności i `OL`;
5. usunąć tylko własne `noout`, uzbroić HA (`arm-ha`) i dynamicznie uruchomić gości, którzy byli running przed shutdownem i nie są uruchamiani przez HA.

Przy `ONBATT` w dowolnym momencie bootowania/recovery natychmiast przerwać dalsze startowanie i rozpocząć kontrolowany shutdown. To jest osobna gałąź awaryjna, nie rollback.

### Budżet 3 + 2 + 3 min
Wskazówki do określenia parametrów:

- maksymalny boot hostów po WOL: 180 s;
- stabilizacja/obserwacja po osiągnięciu gotowości klastra: 120 s;
- maksymalny czas graceful shutdown gości od COMMIT: 180 s. Po upływie tego
  czasu koordynator zapisuje gości bez potwierdzonego zatrzymania i przechodzi
  do best-effort wyłączania hostów; gałąź awaryjna zaczyna ten budżet przy
  wejściu w awaryjny COMMIT.

Ważne rozróżnienie elektryczne: jeżeli UPS jest w stanie `OL`, pierwsze 3 minuty bootowania i 2 minuty stabilizacji są zasilane z sieci, a nie z baterii. Dlatego nie należy automatycznie wymagać 8 minut pracy bateryjnej tylko dlatego, że cały cykl ma 8 minut. W chwili COMMIT potrzebne jest co najmniej 180 s rzeczywistego runtime przy aktualnym/oczekiwanym obciążeniu plus bezpieczny margines. Obecny koordynator nie prognozuje jeszcze runtime po wzroście obciążenia i nie gwarantuje tego budżetu; to wymaga dalszej implementacji oraz kalibracji.

`battery.charge >= 50%` jest dolnym progiem SoC, a nie gwarancją 3 minut shutdownu. CP1600EPFCLCD ma deklarowane około 9,7 min przy połowie obciążenia i około 2,6 min przy pełnym obciążeniu. To dane producenta dla obciążenia, nie dla 50% naładowania. Runtime przy 50% SoC będzie krótszy i nie można go liniowo wyliczyć z tych dwóch wartości. Do produkcji potrzebna jest kalibracja rzeczywistego obciążenia homelaba i sprawdzenie `battery.runtime`; jeśli przy 50% SoC nie ma 180 s + marginesu, próg startu musi być wyższy niż 50% albo trzeba ograniczyć obciążenie UPS.

Nie ufaj `battery.runtime` odczytanemu przy wyłączonych hostach jako prognozie runtime po WOL: wtedy UPS widzi małe obciążenie Raspberry Pi. Użyj konserwatywnego profilu przewidywanego obciążenia zapisanego z normalnej pracy i powtórnie weryfikuj runtime po starcie każdego hosta.

## WOL prerequisites

Wskazówki do określenia parametrów:

- Włączyć Wake-on-LAN w BIOS/UEFI każdego PVE hosta (w tym stan S5/soft-off, jeśli sprzęt go obsługuje).
- Włączyć `Wake-on: g` na właściwym interfejsie Ethernet i utrwalić ustawienie po restarcie.
- Zapisać MAC przewodowego interfejsu management każdego hosta w `host_vars`.
- Wysyłać magic packet z Pi w tej samej sieci/VLAN management; nie wymaga to pfSense, jeśli Pi i hosty są w tym samym L2 i nie ma ACL blokujących broadcast.
- Przetestować WOL z pełnego wyłączenia hosta, nie tylko z suspend. Na opti3040 można testować.

## Ograniczenia i fail-closed

- Brak quorum Corosync/Ceph przed COMMIT blokuje rozpoczęcie shutdownu klastrowego; alert i retry/oczekiwanie.
  - W ostateczności i tak trzeba wszystko wyłączyć.
- Nieznany guest state, aktywna migracja, lock, nieoczekiwany zasób albo niezgodność snapshotu blokuje COMMIT.
  - ponowne sprawdzenia i ponawianie wyłączenia gości. 
- Brak jednego hosta przy bootowaniu: nie uzbrajać HA i nie uruchamiać wszystkich workloadów; retry z backoff i alert. Dopuszczenie pracy w trybie degraded wymaga osobnej polityki pool `size/min_size` i testów Ceph.
  - potrzeba będzie oznaczyć LXC/ VM które wymagają cepha by nie właczać ich w takiej sytuacji. 
- NFS/QNAP niedostępny: procedura działa dalej; lokalny journal/state ma pierwszeństwo.
- Utrata Pi przy ostatnim `OL`: alert i oczekiwanie zgodnie z wybraną polityką. To oznacza, że jeśli zanik zasilania nastąpi podczas niedostępności Pi, Secondary mogą nie poznać nowego `OB`; dopiero niezależna telemetria UPS (SNMP) zamknie tę lukę.
- Po awarii Pi lub jego zasilania automatyczny restart usługi runtime odczytuje trwały stan transakcji i wznawia właściwą fazę; nie rozpoczyna drugiej transakcji od zera.
