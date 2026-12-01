# dreame-robot

Controllo **locale** (in rete LAN, senza app) di un robot aspirapolvere Dreame,
modello `dreame.vacuum.r2338a`, con un **simulatore** integrato per fare pratica
senza il robot vero.

L'obiettivo è imparare i concetti che servono per controllare qualsiasi robot
(compreso il cane robot): leggere lo stato, mandare comandi, impostare parametri,
scrivere una missione automatica che si sorveglia da sola, e guidarlo a mano.

## 1. Installazione

Serve Python 3.9 o più recente.

```bash
pip install -e ".[dev]"
```

(L'unica dipendenza è `cryptography`; il protocollo è implementato in
`dreame_robot/miio.py`, senza librerie esterne.)

## 2. Fare pratica col simulatore (nessun robot necessario)

```bash
python -m dreame_robot --sim shell
```

```
dreame> status
dreame> start
dreame> status            # il tempo simulato scorre 60x
dreame> suction turbo
dreame> rooms 1 3 --suction strong
dreame> w                  # telecomando: avanti (a/s/d = sinistra/indietro/destra)
dreame> home
dreame> exit
```

Il simulatore ha 4 stanze (1 Ufficio, 2 Corridoio, 3 Laboratorio, 4 Sala riunioni),
consuma batteria in base all'aspirazione, rifiuta di partire con batteria scarica
e torna alla base quando ha finito.

Missione automatica d'esempio:

```bash
python examples/missione_pulizia.py --sim 1 2 3 --suction strong
```

### Interfaccia grafica (mappa, joystick, 4 posti)

```bash
python -m dreame_robot --sim gui
```

Poi apri <http://localhost:8080> nel browser.

- **Mappa**: robot (blu), base (verde), posti (viola), griglia da 1 m. Clicca un
  punto per mandarci il robot ("Vai qui") o per salvarlo come uno dei 4 posti.
- **Guida manuale**: tieni premute le frecce (o WASD). Ogni comando vale ~1 secondo:
  se rilasci, o se la pagina si chiude, il robot si ferma da solo. Spazio = STOP.
- **Posti memorizzati**: "Salva qui" memorizza la posizione attuale del robot,
  "Vai" ce lo manda, "Modifica" per rinominare o inserire le coordinate a mano.
  Tasti 1-4 = vai al posto. I posti sono salvati in `places.json`.
- **Vai al punto** (in alto): `cruise` usa il comando nativo "vai al punto";
  `zone` fa una mini-pulizia di 10x10 cm sul punto (funziona su tutti i modelli);
  `auto` prova il primo e, se il robot lo rifiuta, usa il secondo.

Il robot raggiunge i posti con la **sua** navigazione (LiDAR, evita gli ostacoli):
le coordinate sono in millimetri sulla mappa del robot. Se il robot rifà la mappa,
i posti vanno salvati di nuovo.

Per aprirla da telefono/tablet sulla stessa rete: `gui --host 0.0.0.0`. In questo caso
la pagina chiede una **password** (scelta all'avvio, oppure dalla variabile
`DREAME_GUI_PASSWORD`; il nome utente è indifferente). Se il programma gira in una VM
VMware in NAT, aggiungi un inoltro di porta (Virtual Network Editor → VMnet8 → NAT
Settings) e apri la porta nel firewall di Windows; dal telefono usa l'IP del PC host.

## 3. Collegarsi al robot vero

Servono due cose: l'**IP** del robot e il suo **token**.

1. **Stessa rete**: il PC deve stare sulla stessa rete Wi‑Fi/LAN del robot. Le
   reti aziendali con "client isolation" bloccano la comunicazione: in quel caso
   chiedi all'IT o usa una rete dedicata.
2. **IP**: lo trovi nell'app (Impostazioni → Info dispositivo / Rete) o nella
   lista dispositivi del router. Meglio assegnargli un IP fisso dal router.
3. **Token** (32 caratteri esadecimali, è la "password" del robot):
   - **Robot aggiunto con l'app Xiaomi Home / Mi Home**: si estrae con
     [Xiaomi Cloud Tokens Extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor)
     usando le credenziali dell'account Xiaomi.
   - **Robot aggiunto con l'app Dreamehome**: il token locale di solito non è
     ottenibile. Le alternative sono ri-associare il robot con Xiaomi Home (se il
     modello è supportato lì) oppure usare Home Assistant con l'integrazione
     [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum), che
     passa dal cloud Dreame.

   Nota: se il robot viene resettato o ri-associato, il token cambia.

Poi:

```bash
export DREAME_IP=192.168.1.50
export DREAME_TOKEN=0123456789abcdef0123456789abcdef
python -m dreame_robot status
```

**Non mettere mai il token nel codice o su git** (usa variabili d'ambiente).

### Primi passi sul robot vero (in ordine, dal più innocuo)

| Comando | Cosa fa | Rischio |
|---|---|---|
| `status` | legge lo stato | nessuno |
| `consumables` | vita residua di spazzole/filtro/mop | nessuno |
| `scan` | elenca tutte le proprietà che il robot espone | nessuno |
| `locate` | il robot dice "sono qui" | nessuno |
| `suction` / `water` / `mode` | cambia le impostazioni | basso |
| `start` / `pause` / `stop` / `home` | pulizia completa e rientro | si muove |
| `rooms 1 3` | pulisce solo alcune stanze | si muove |
| `move 200` / `move 0 90` | guida manuale, un passo di ~1 secondo | si muove: stai lì vicino |

Gli **ID delle stanze** sono quelli della mappa salvata nel robot (spesso partono
da 1 nell'ordine in cui l'app ha diviso le stanze). Prova `rooms 1` e guarda dove va.

## 3b. Robot su app Dreamehome: passare da Home Assistant

Se il robot è sull'app **Dreamehome** il token non è ottenibile: si passa da Home
Assistant con l'integrazione [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum)
(da Home Assistant 2026.11 si installa dal **Marketplace** integrato, non più da HACS).

1. In Home Assistant crea un **token di accesso a lunga durata** (profilo → Sicurezza).
2. Salvalo in `~/.config/dreame/ha.env` (fuori dal repository) e proteggi il file con `chmod 600`:
   ```
   HA_URL=http://localhost:8123
   HA_TOKEN=...
   ```
3. Usa `--ha` (l'entità predefinita è `vacuum.bomber`; per un altro robot usa `--ha-entity vacuum.<nome>`):
   ```bash
   python -m dreame_robot --ha status
   python -m dreame_robot --ha locate
   python -m dreame_robot --ha gui
   ```

Via Home Assistant la mappa mostra anche le **stanze**, la posizione arriva da
`camera.<nome>_map` (attributo `vacuum_position`) e "vai al punto" usa il servizio
`dreame_vacuum.vacuum_goto` (il metodo lo sceglie l'integrazione). I comandi passano
dal cloud Dreame: aspettati qualche secondo di ritardo, soprattutto sulla posizione,
e usa la guida manuale con calma. Al rilascio dei tasti l'interfaccia manda comunque
"velocità zero".

## 4. Come funziona: MIoT in 30 secondi

Ogni funzione del robot ha un indirizzo numerico:

- **siid** (servizio): 2 = aspirapolvere, 3 = batteria, 4 = funzioni Dreame, 7 = audio, 9‑18 = consumabili
- **piid** (proprietà, da leggere/scrivere): es. `siid 3 / piid 1` = batteria %
- **aiid** (azione): es. `siid 3 / aiid 1` = torna alla base

La mappa completa è in [`dreame_robot/spec.py`](dreame_robot/spec.py). I numeri
vengono dall'integrazione open source Tasshack/dreame-vacuum e valgono per la
gran parte dei Dreame recenti; **verifica sul tuo robot con `scan`**. Per esplorare:

```bash
python -m dreame_robot raw-get 3 1              # batteria
python -m dreame_robot raw-set 4 4 2            # aspirazione = strong
python -m dreame_robot raw-action 7 1           # locate
```

Struttura del codice:

```
dreame_robot/
  miio.py      protocollo UDP cifrato (AES) — come arrivano i byte al robot
  spec.py      mappa siid/piid/aiid e significato dei valori
  backends.py  robot vero (MiioBackend) o finto (SimulatorBackend), stessa interfaccia
  ha.py        robot via Home Assistant (stessi metodi di robot.py)
  simulator.py robot finto che si muove su una mappa (mm), per provare tutto
  position.py  lettura posizione robot/base dal frame di mappa
  robot.py     API "umana": start(), clean_rooms(), go_to(), remote_move(), ...
  places.py    i 4 posti memorizzati (file JSON)
  web.py       server dell'interfaccia grafica
  static/      pagina web (mappa, joystick, posti)
  cli.py       riga di comando e shell interattiva
examples/
  missione_pulizia.py   missione automatica con controlli di sicurezza
tests/                  test con simulatore, finto robot UDP, finto Home Assistant e server web
```

Test:

```bash
python -m pytest
```

## 5. Dal robot aspirapolvere al cane robot

Quello che impari qui si trasferisce direttamente:

| Qui | Sul cane robot |
|---|---|
| leggere `status` / `battery` / `error` | telemetria: stato, batteria, temperature motori, cadute |
| macchina a stati (CHARGING → CLEANING → BACK_HOME) | modalità (seduto, in piedi, cammina, si stende) |
| `remote_move(velocity, rotation)` ripetuto | comandi di velocità `vx, vy, yaw` inviati in continuo |
| missione con controlli e rientro di emergenza | missione con **stop di emergenza** e limiti di velocità |
| simulatore per provare prima | simulatore (es. Gazebo/Isaac/MuJoCo) prima del robot vero |
| backend intercambiabili | stesso codice su simulatore e su robot |

Il protocollo del cane sarà diverso (dipende dalla marca: SDK proprietario, ROS 2,
ecc.), ma l'architettura — backend, API di alto livello, missione sorvegliata,
simulatore — resta la stessa.

## Sicurezza

- Durante la guida manuale stai vicino al robot e parti con velocità basse (`move 150`).
- Sgombra cavi e oggetti a terra; occhio a scale e dislivelli.
- Il token dà pieno controllo del robot: trattalo come una password.
