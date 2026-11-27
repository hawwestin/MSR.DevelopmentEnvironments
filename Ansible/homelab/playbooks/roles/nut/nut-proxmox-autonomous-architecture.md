# NUT + Proxmox — docelowa architektura autonomiczna

Dump rozmowy z ChatGPT. Not proven yet in 100% 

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
Playbooki do utworzenia dla NUT 
| Playbook | Przeznaczenie | state |
|---|---|---|
| `deploy-nut.yml` | Wdraża NUT Primary na Pi i Secondary na PVE | probably obsolete |
| `deploy-nut-runtime.yml` | Buduje/kopiuje wyłącznie mały pakiet runtime na Pi, atomowo przełącza wersję i restartuje usługę | Work in progress |
| `deploy-pve-agents.yml` | Wdraża lokalny gate i ograniczony `nut-pve-control` na hostach PVE | Extract to dedicated role or move to nut_sceondary. make role nut_pve_agent? |
| `remote-syslog.yml` | Persistent journald + rsyslog forwarding na QNAP | Done, need testing |
| `validate-nut.yml` | Read-only checks, parser, `upsc`, NUT event testy | to be done. do i need role nut_validation|
| `audit-cluster.yml` | Read-only: Corosync, HA, Ceph, PVE resources, WOL prerequisites | it is proxmox_shutdown_preflight ?  | 
| `set-maintenance.yml` | Jawne wyłączenie/ponowne włączenie runtime automatyki na czas prac manualnych w homelab | To be done |



## Proponowane role w repozytorium (wszystkie pliki źródłowe pozostają w WSL)

```text
roles/
  nut_primary/                 # WSL -> konfiguruje NUT Primary na Pi
  nut_secondary/               # WSL -> konfiguruje NUT Secondary na PVE
  nut_upssched_cmd_server/     # WSL -> instaluje handler eventów na Pi
  nut_upssched_cmd_client/     # WSL -> instaluje handler eventów na PVE
  nut_runtime_package/         # WSL -> wdraża wyłącznie artefakty runtime na Pi
  nut_pve_agent/               # WSL -> instaluje ograniczony wrapper/gate na PVE
  remote_syslog/               # WSL -> konfiguruje journald/rsyslog na Pi i PVE
  nut_validation/              # WSL -> read-only/testy bez wyłączania
```

Role są kodem w repozytorium WSL. Nie kopiujemy katalogów `roles/` na Pi. Rola `nut_runtime_package` wybiera i instaluje tylko pliki wykonywane przez systemd na Pi.

## Co fizycznie znajduje się na Raspberry Pi Koordynator
Do utworzenia pliki dla Raspberry. Obecnie mam mniejszy zakres nie wersjonowanych plików. To jest opis docelowego układu ale nie wiem czy dziś będzie zrealizowany. Być może na kolejny etap. Zderzyć to z obecną rolą nut_runtime_package.
Przykładowy układ instalacji:

```text
/etc/nut/                         # natywna konfiguracja NUT Primary
/etc/nut-cluster/runtime.yml      # renderowana, mała konfiguracja runtime
/etc/nut-cluster/ssh/             # prywatny klucz Pi -> PVE, poza repo
/opt/nut-runtime/releases/<ver>/  # wersjonowane skrypty runtime
/opt/nut-runtime/current          # symlink do aktywnej wersji
/var/lib/nut-cluster/             # stan transakcji, manifest gości, lock
/var/log/journal/                 # persistent journal
```

Pakiet runtime zawiera wyłącznie:

- `upssched-cmd-server` — krótki handler eventów NUT; Work in progress
- `nut-cluster-manager` — Python state machine; TO BE DONE! 
- `nut-ups-policy` — odczyt `upsc` i decyzje progowe; Check policy.py. 
- `nut-pve-remote` — SSH klient ograniczonego wrappera na PVE; TO BE DONE
- `nut-wol` — wysłanie magic packetów do znanych MAC hostów; TO BE DONE
- pliki systemd service/timer i konfigurację runtime.

Nie instalować na Pi Ansible, collections, pełnego inventory, playbooków, ról, repo Git ani Vault. Pakiet aktualizuje WSL przez `deploy-nut-runtime.yml`, z wersjonowaniem i możliwością rollbacku do poprzedniej wersji.

## Konta i klucze

- WSL deployment: obecny użytkownik `ansible_mgr` i klucz `~/.ssh/id_ansible`
  - Done
- Pi runtime: lokalny system user `nutcoord`, tworzony przez WSL. Jego usługa systemd wykonuje koordynację i używa osobnego klucza SSH do PVE.
  - TO BE DONE
- PVE runtime: lokalny Linux user `ansible_nut`, tworzony przez WSL. Ma tylko SSH i `sudo -n /usr/local/sbin/nut-pve-control`; wrapper waliduje dozwolone operacje i argumenty. Nie ma `NOPASSWD: ALL`.
  - done
- Prywatny klucz runtime Pi -> PVE jest osobny od klucza WSL -> hosty. WSL instaluje klucz publiczny na PVE i bezpiecznie dostarcza prywatny klucz runtime na Pi. Żaden klucz prywatny nie trafia do Git.
  - TO be done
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
4. zapisać manifest dynamicznie działających gości do `/var/lib/nut-cluster/transactions/<id>/guests.json`.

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
       └─ preflight OK → CEPH_NOOUT → HA_DISARM_FREEZE
                            → SNAPSHOT_GUESTS → COMMIT
                            → STOP_GUESTS → POWER_OFF_NODES
                            → CLUSTER_OFF / WAIT_FOR_ONLINE

CLUSTER_OFF / WAIT_FOR_ONLINE
  └─ OL stabilne + charge >= 50% + runtime budget OK
       → WOL_ALL_NODES → WAIT_NODES (max 180 s)
       → WAIT_QUORUM_CEPH → STABILITY_WINDOW (120 s)
       → RESTORE_CEPH_FLAGS → ARM_HA
       → START_NON_HA_FROM_MANIFEST → RUNNING

Dowolna faza boot/recovery + ONBATT:
  → CANCEL_STARTUP → EMERGENCY_SHUTDOWN → CLUSTER_OFF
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
- budżet graceful shutdown po powrocie `OB`: 180 s.

Ważne rozróżnienie elektryczne: jeżeli UPS jest w stanie `OL`, pierwsze 3 minuty bootowania i 2 minuty stabilizacji są zasilane z sieci, a nie z baterii. Dlatego nie należy automatycznie wymagać 8 minut pracy bateryjnej tylko dlatego, że cały cykl ma 8 minut. W chwili, gdy pojawi się `OB`, potrzebne jest co najmniej 180 s rzeczywistego runtime przy aktualnym/oczekiwanym obciążeniu plus bezpieczny margines. Koordynator ma ponownie sprawdzać ten warunek w trakcie bootowania, gdy obciążenie rośnie.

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
