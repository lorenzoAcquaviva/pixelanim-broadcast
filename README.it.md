# PixelAnim Broadcast

Palinsesto e trasmissione in tempo reale per le **board LED ESPHome** (matrici 8×8, 16×16, 32×8, 32×16, 32×32, monocromatiche o a colori).

Broadcast non disegna le animazioni da solo e non le salva nella RAM delle board: le **legge da PixelAnim**, le monta in un *palinsesto* (loop di elementi programmati) e le **trasmette in streaming** alle board, insieme a testo, orologio, pause e animazioni generate da **grafi a nodi**.

- Palinsesto per board: animazioni, testo, orologio, pause, grafi
- Messaggi urgenti da altri sistemi (n8n, Home Assistant, script) con priorità sul palinsesto
- Palinsesti API temporanei, multi-board e con priorità, attivabili da eventi esterni
- Editor a nodi per animazioni algoritmiche (tempo, casualità, larghezza del testo, matematica…)
- Monitor per vedere cosa sta mostrando ogni board
- Avvio automatico del palinsesto all'accensione
- Importazione/esportazione dei grafi in JSON ed esportazione come GIF animata
- Accesso con utente e password, gestione degli utenti dalle Impostazioni
- Valori dei sensori di **Home Assistant** nei grafi (temperatura, meteo, stati) e credenziali per le fonti esterne custodite sul server

🌐 **[Sito di PixelAnim Broadcast](https://www.lorenzoacquaviva.it/pixelanim-broadcast/it/)**: guida per iniziare, galleria di grafi da copiare e incollare nell'editor e firmware ESPHome di esempio per una matrice 32×8.

![Editor a nodi con il grafo Plasma e l'anteprima a colori](docs/screenshots/it/nodi-plasma.png)

---

## Come funziona

```
┌────────────┐  HTTP: elenco animazioni e frame   ┌────────────────────┐
│  PixelAnim │◄───────────────────────────────────│  PixelAnim         │
│  (:9900)   │                                    │  Broadcast (:9910) │
└────────────┘                                    │                    │
┌────────────┐  API nativa ESPHome (noise, :6053) │  SQLite (/data)    │
│ Board LED  │◄───────────────────────────────────│                    │
└────────────┘                                    └─────────▲──────────┘
                                                            │  browser / n8n / curl
                                                        UI + API REST
```

Da PixelAnim Broadcast legge solo le animazioni; i frame li invia **direttamente alle board**, con un processo dedicato che li fa partire a tempo anche mentre l'applicazione lavora. Grafi, testo e orologio vanno quindi in onda anche se PixelAnim è spento. Le board sono definite in Broadcast (IP o nome host, porta, chiave `noise_psk`, dimensioni, colore, rotazione) e devono essere raggiungibili dal container sulla porta dell'API ESPHome (6053).

---

## Requisiti

- Python 3.12+ (usa `zoneinfo`, `pydantic` v2 e `math.lcm`)
- Un'istanza di **PixelAnim** raggiungibile via rete
- Una o più board ESPHome con il firmware compatibile (servizi di streaming) e la chiave `noise_psk`
- Dimensioni supportate dal firmware: **8×8, 32×8, 16×16, 32×16, 32×32** (vedi `FIRMWARE_DIMS` in `core.py`)

Dipendenze Python: `fastapi`, `uvicorn`, `httpx`, `aioesphomeapi`, `websockets`, `pydantic`, `tzdata`.

---

## Struttura del progetto

Il diagramma dell'[architettura](docs/architettura.png) (anche in [PDF](docs/architettura.pdf)) mostra come i dati passano dalle sorgenti alle board.

```
.
├── main.py              # avvio dell'applicazione FastAPI
├── api.py               # endpoint REST
├── core.py              # renderer, grafi e gestione palinsesti
├── database.py          # accesso al database SQLite
├── fonts.py             # font a pixel creati nella scheda Font
├── esp_client.py        # comandi al processo di invio
├── esp_stream.py        # processo di invio dei frame alle board
├── backup.py            # backup automatico del database su FTP/FTPS o SFTP
├── credentials.py       # credenziali delle fonti esterne (data/credentials.json)
├── VERSION              # versione installata (vedi CHANGELOG.md)
├── static/
│   ├── index.html       # interfaccia web
│   ├── app.js           # logica frontend
│   ├── i18n.js          # gestione lingue
│   ├── i18n/
│   │   ├── it.json      # italiano
│   │   └── en.json      # inglese
│   ├── style.css
│   └── favicon.svg
├── data/                # dati persistenti, esclusi da Git
├── Dockerfile
├── compose.yml
└── requirements.txt
```

`main.py` avvia FastAPI e monta la cartella `static/`. Non è necessaria una fase di build del frontend.

---

## Installazione

### Docker (consigliato)

Clona il repository, crea il file di configurazione locale e avvia il servizio:

```bash
git clone https://github.com/lorenzoAcquaviva/pixelanim-broadcast.git
cd pixelanim-broadcast
cp .env.example .env
docker compose up -d --build
```

Il servizio espone la porta `9910`. In `.env` imposta `PIXELANIM_URL` con l'indirizzo HTTP del backend PixelAnim.

Esempio di backend su un altro server della LAN:

```dotenv
PIXELANIM_URL=http://192.168.1.50:9900
# Token segreto per scrivere gli input esterni (genera un valore casuale)
INPUT_API_TOKEN=INSERISCI_UN_TOKEN_LUNGO_E_CASUALE
PLAYLIST_API_TOKEN=INSERISCI_UN_ALTRO_TOKEN_LUNGO_E_CASUALE
```

Il backend deve essere raggiungibile e risolvibile **dal container Broadcast**, non soltanto dal browser o dal computer da cui apri la pagina.

I dati persistenti (database e log) sono salvati in `./data`, che non deve essere pubblicata nel repository.

#### Installazione dietro Traefik o altro reverse proxy

Non modificare il Compose principale per inserire domini e middleware personali. Crea un override locale, escluso da Git:

```bash
cp compose.local.example.yml compose.local.yml
```

Personalizza `compose.local.yml`, poi avvia con entrambi i file:

```bash
docker compose -f compose.yml -f compose.local.yml up -d --build
```

`compose.local.yml` è escluso da `.gitignore`: contiene esclusivamente le personalizzazioni dell'installazione.

### Senza Docker

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install fastapi "uvicorn[standard]" httpx websockets pydantic tzdata
export DEVICES_DB=./data/devices.db
export PIXELANIM_URL=http://localhost:9900
export INPUT_API_TOKEN="$(openssl rand -hex 32)"
uvicorn main:app --host 0.0.0.0 --port 9910
```

Apri `http://localhost:9910`.

---

## Input esterni globali

Il nodo **Input esterno** legge un valore numerico condiviso da tutti i grafi e da tutte le board. Può essere collegato alle porte numeriche blu, anche agli ingressi `in1` e `in2` del nodo Algoritmico. Nel grafo vengono salvati soltanto la chiave, il valore predefinito e il timeout: i valori ricevuti dall'API restano esclusivamente in RAM e vengono persi al riavvio. Quando il valore cambia durante la riproduzione, il nuovo rendering viene riallineato al frame temporale corrente, senza ripartire dal primo frame.

Configura `INPUT_API_TOKEN` in `.env` (un token lungo e casuale, generabile con `openssl rand -hex 32`). Se la variabile è vuota, gli endpoint di scrittura restano disabilitati. Per usare gli esempi `curl`, esporta nel terminale lo stesso token configurato in `.env`. Gli aggiornamenti richiedono `Authorization: Bearer <token>`.

Invio di un singolo valore:

```bash
curl -X POST http://localhost:9910/api/inputs/temperatura_sala \
  -H "Authorization: Bearer $INPUT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value":23.5}'
```

Invio di più valori in un'unica richiesta:

```bash
curl -X POST http://localhost:9910/api/inputs \
  -H "Authorization: Bearer $INPUT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"temperatura_sala":23.5,"umidita":62,"luminosita":80}'
```

`GET /api/inputs` restituisce le chiavi, gli orari di aggiornamento e la revisione del registro, senza esporre i valori numerici. Le chiavi ammesse contengono lettere, numeri, `_`, `.`, `:` e `-`; i valori devono essere numeri finiti compresi tra -1.000.000 e 1.000.000. Il limite è 256 chiavi globali e 100 valori per richiesta.

Il timeout è configurabile in ogni nodo: `0` significa nessuna scadenza. Quando il dato scade viene usato il valore predefinito. L'anteprima controlla gli aggiornamenti periodicamente; le board in riproduzione ricalcolano il grafo quando arriva un nuovo dato o quando un valore scade, mantenendo la fase temporale dell'animazione invece di ripartire dal primo frame. I grafi con input esterni non usano la cache dei render.

## Home Assistant e credenziali

Il nodo **Home Assistant** legge lo stato di un'entità (un sensore, il meteo, una porta…) e lo porta nel grafo come valore numerico, da collegare alle porte blu come un Input esterno: per esempio per scrivere la temperatura con un nodo Testo o per scegliere un'icona con un nodo Se.

1. In **⚙ Impostazioni → Credenziali** crea una credenziale di tipo **Home Assistant**: indirizzo (per esempio `http://homeassistant.local:8123`) e **token di accesso a lungo termine** (in Home Assistant: il tuo profilo → Sicurezza → Token di accesso a lungo termine). Con **Prova** verifichi che la connessione funzioni.
2. Nell'editor aggiungi il nodo **Home Assistant** (gruppo dei nodi valore), scegli la **Connessione** e scrivi l'**Entità**: il campo propone le entità di Home Assistant con nome e stato attuale.
3. Facoltativi: **Attributo** legge un attributo invece dello stato (per esempio `temperature` di `weather.casa`; il campo propone gli attributi numerici dell'entità); **Testo → numero** converte gli stati di testo, per esempio `sunny=1, cloudy=2, rainy=3` per il meteo (separati da virgole, decimali con il punto). Gli stati `on`/`off` e simili (`home`/`not_home`, `open`/`closed`) valgono già 1 e 0.
4. **Aggiorna ogni (s)** è la cadenza delle letture (da 10 a 3600 secondi, 60 di default). Sotto i campi il nodo mostra l'ultimo valore letto con l'ora, oppure l'errore (token non valido, entità non trovata, stato non numerico…).

Broadcast interroga Home Assistant dal server, e solo per i nodi che servono: quelli di un grafo aperto nell'editor o in onda su una board (le letture si fermano 15 minuti dopo l'ultimo uso). Quando il valore cambia, l'anteprima e le board si aggiornano come per gli Input esterni; se non cambia non si ridisegna nulla. Se Home Assistant non risponde il nodo tiene l'ultimo valore per 3 letture (almeno 5 minuti), poi torna al **Valore predefinito**.

Le **credenziali** possono essere anche di tipo *API HTTP* (indirizzo, intestazione e token), *Database* o *Altro*: per ora le usa solo il nodo Home Assistant, le altre sono pronte per le prossime fonti. Quelle di tipo *FTP / FTPS* e *SFTP* servono per il [backup del database](#backup-del-database). Token e password stanno sul server in `data/credentials.json` (permessi 600, escluso da Git e dai backup del database) e non tornano mai al browser: in modifica il campo resta vuoto e, se non lo riempi, il segreto resta quello di prima. Le credenziali le vedono e le modificano solo gli amministratori.

## Backup del database

Broadcast può inviare da solo una copia del database (`devices.db`: board, palinsesti, grafi, impostazioni) a un server **FTP/FTPS** o **SFTP**.

1. In **⚙ Impostazioni → Credenziali** crea una credenziale di tipo **FTP / FTPS** oppure **SFTP**. Il server si scrive come `host` o `host:porta`, poi servono utente e password.
   - **FTP**: spunta **Usa FTPS** se il server lo supporta, così password e dati viaggiano cifrati. Il certificato viene verificato, a meno che non togli la spunta.
   - **SFTP**: invece della password puoi usare **Importa chiave…** e scegliere il file della chiave privata (Ed25519, ECDSA o RSA, formato OpenSSH o PEM). Se la chiave è protetta da passphrase, scrivila nel campo della password. Al primo collegamento Broadcast memorizza l'**impronta del server** (`SHA256:…`, come la mostrano `ssh` e `ssh-keyscan -p PORTA HOST | ssh-keygen -lf -`) e ai collegamenti successivi la controlla: se cambia, il backup si ferma con un errore finché non la aggiorni o la svuoti nella credenziale.
   - Con **Prova** verifichi l'accesso: per SFTP è anche il momento in cui viene memorizzata l'impronta.
2. In **⚙ Impostazioni → Backup del database** scegli la **Destinazione**, ogni quanto **controllare** se il database è cambiato (da 5 minuti a 1 giorno), la **Cartella remota** (relativa alla cartella iniziale dell'utente, oppure assoluta se inizia con `/`; viene creata se manca) e quante **copie tenere** (0 = tutte).

A ogni controllo Broadcast fa una copia consistente del database e la confronta con l'ultima inviata: se il contenuto è uguale non manda nulla, altrimenti carica `devices-AAAAMMGG-HHMMSS.db` (prima con il suffisso `.part`, rinominato a invio finito) e cancella le copie più vecchie oltre il numero da tenere. Anche cambiare destinazione o cartella fa partire un invio. **Esegui backup ora** invia subito una copia anche se il database non è cambiato. Sotto i campi trovi l'ora dell'ultimo invio, dell'ultimo controllo e l'eventuale ultimo errore, che finisce anche nel log. Se un invio non riesce, si riprova al controllo successivo.

Il file delle credenziali (`data/credentials.json`) non fa parte del backup, quindi non lascia mai il server: dopo un ripristino le credenziali vanno create di nuovo. Per ripristinare basta fermare il container e mettere la copia scaricata al posto di `data/devices.db`.

## Configurazione

Tutto si regola con variabili d'ambiente:

| Variabile | Default | Descrizione |
|---|---|---|
| `PIXELANIM_URL` | Obbligatoria | Indirizzo HTTP del backend PixelAnim, raggiungibile dal container Broadcast |
| `STREAM_SERVICE` · `COLOR_SERVICE` · `STOP_SERVICE` | `mostra_frame` · `mostra_frame_colore` · `ferma_stream` | Nomi delle azioni nel firmware delle board; da cambiare solo se il firmware ne usa altri |
| `ACK_TIMEOUT` | `2.0` | Secondi di attesa della conferma di un frame (con la *Conferma di ricezione dei frame*) |
| `STREAM_VIA_PIXELANIM` | `0` | Temporanea: con `1` i frame passano dal WebSocket di PixelAnim, come nelle versioni precedenti |
| `PIXELANIM_WS` | derivata da `PIXELANIM_URL` + `/api/esp/stream` | Indirizzo di quel WebSocket; serve solo con `STREAM_VIA_PIXELANIM=1` |
| `INPUT_API_TOKEN` | vuota (API disabilitata) | Token Bearer obbligatorio per aggiornare gli input esterni |
| `PLAYLIST_API_TOKEN` | vuota (API disabilitata) | Token Bearer obbligatorio per attivare i palinsesti API |
| `ADMIN_USERNAME` · `ADMIN_PASSWORD` | vuote | Se impostate e non esiste ancora nessun utente, all'avvio viene creato questo amministratore (vedi *Utenti e accesso*) |
| `SESSION_TTL_DAYS` | `30` | Giorni di inattività dopo cui una sessione scade e bisogna accedere di nuovo |
| `DEVICES_DB` | `/data/devices.db` | Percorso del database SQLite |
| `TZ` | `Europe/Rome` | Fuso orario usato dall'orologio |
| `BROADCAST_PORT` | `9910` | Porta pubblicata sull'host Docker |
| `RENDER_WORKERS` | `2` | Numero di processi worker per il rendering |
| `RENDER_MP_METHOD` | `fork` | Metodo multiprocessing |
| `RENDER_CACHE_DISABLED` | `0` | Imposta `1` per disattivare la cache dei render |
| `RENDER_RESULT_MAX` | `8` | Numero massimo di risultati nella cache |
| `RENDER_RESULT_MAX_FRAMES` | `24000` | Limite complessivo dei frame in cache (un frame 32×32 vale 4) |
| `PALETTE_CACHE_TTL` | `30` | Durata in secondi della cache delle palette |
| `LOG_FILE` | `/data/pixelanim.log` | Percorso del file di log |

Il database contiene board, palinsesti, grafi e impostazioni (palette). Montare `/data` come volume per non perderli.

**Cache dei render.** I risultati dei grafi stanno in RAM (`RENDER_RESULT_MAX`) e, per i grafi statici (senza orologio, input esterni, animazioni di PixelAnim né transizioni), anche su disco in `/data/render-cache` (al massimo 64 MB; oltre si eliminano quelli usati meno di recente). La cache su disco sopravvive ai riavvii; può essere cancellata in qualsiasi momento. Quando si salva un grafo, e all'avvio, Broadcast prepara in background il render dei grafi statici usati nei palinsesti, con le dimensioni e gli FPS di ogni riga, così la riproduzione parte senza attese. La chiave della cache comprende anche i grafi incorporati: modificarne uno non svuota la cache degli altri.

### Utenti e accesso

Pagine e API richiedono l'accesso con utente e password. Al **primo avvio**, se non esiste nessun utente, la pagina di accesso chiede di creare l'**amministratore** (in alternativa lo crea all'avvio la coppia `ADMIN_USERNAME`/`ADMIN_PASSWORD`). Finché l'amministratore non è stato creato, chiunque raggiunga la pagina può farlo: crealo subito dopo l'installazione.

- **⚙ Impostazioni → Il mio account**: cambio della propria password (le altre sessioni dello stesso utente vengono chiuse).
- **⚙ Impostazioni → Credenziali** (solo amministratori): accessi alle fonti esterne, come Home Assistant (vedi [Home Assistant e credenziali](#home-assistant-e-credenziali)).
- **⚙ Impostazioni → Utenti** (solo amministratori): crea, modifica, disattiva ed elimina utenti e reimposta le loro password. Deve restare sempre almeno un amministratore attivo; non puoi disattivare o eliminare il tuo utente.
- Per ora c'è un solo ruolo, **Amministratore**, con accesso completo.
- **Esci**, in alto a destra, chiude la sessione. La sessione dura `SESSION_TTL_DAYS` giorni dall'ultimo utilizzo.
- Le password sono salvate con scrypt; la sessione è un cookie `HttpOnly` (`Secure` quando la pagina è in HTTPS, anche dietro proxy con `X-Forwarded-Proto`). Dopo 5 tentativi falliti in 10 minuti (per IP o per nome utente) l'accesso viene bloccato temporaneamente.
- Restano raggiungibili **senza accesso**, per i sistemi esterni: `POST /api/inputs` e `POST /api/inputs/{key}` (con `INPUT_API_TOKEN`), `POST /api/api-playlists/{id}/activate` (con `PLAYLIST_API_TOKEN`) e `POST /api/message` (libero, come prima).

Password dimenticata, con un solo amministratore: ferma il container ed elimina gli utenti dal database (`sqlite3 data/devices.db "DELETE FROM users; DELETE FROM sessions;"`); al riavvio la pagina di accesso chiede di nuovo di creare l'amministratore.

> **Sicurezza.** Il database contiene le chiavi `noise_psk` delle board: proteggi la cartella `/data`. Se esponi l'app fuori dalla LAN usa HTTPS (per esempio dietro Traefik), così password e cookie non viaggiano in chiaro.

---

## Uso

La pagina ha quattro sezioni, in alto:

| Sezione | A cosa serve |
|---|---|
| **⚙ Impostazioni** | Definisci le board (nome, IP o nome host, porta, `noise_psk`, dimensioni, colore, rotazione 180°) e la palette a 16 colori |
| **☰ Palinsesto** | Costruisci il loop di elementi per ogni board, con avvio/arresto e avvio automatico |
| **◈ Nodi** | Editor dei grafi per le animazioni algoritmiche |
| **📺 Monitor** | Anteprima di ciò che sta mostrando ogni board |

Dalla pagina principale puoi anche riprodurre direttamente un'animazione di PixelAnim su una board (colore, luminosità, FPS, loop, ripetizione orizzontale).

### Board

- Indirizzo: IP **oppure** nome host (es. `ledboard.local`).
- Colore: le board a colori usano la **palette a 16 colori** (modificabile in Impostazioni); quelle monocromatiche un solo colore + luminosità.
- Rotazione 180°: per board montate al contrario.
- Icona: una delle 12 icone predefinite (matrice, casa, soggiorno, camera, cucina, ufficio, vetrina, giardino, cameretta, cuore, musica, orologio) oppure un PNG proprio, ridotto a 64×64. Cambiare solo nome o icona non interrompe la trasmissione.

Palette predefinita: `#000000 #ff6b2b #ff2d2d #ffd21f #39ff14 #00e5c8 #2f8bff #3a3aff #a855f7 #ff3aa8 #ffffff #ff9d2e #9dff2e #8a5a2b #7a7a7a #1d4d2b`.

### Palinsesto

Ogni board ha il suo palinsesto (fino a **100 elementi**), eseguito in loop. La board si sceglie con i **pulsanti** in alto (icona, nome, dimensione); il pallino verde indica le board in onda e il comando **▶ Avvia / ■ Ferma** sotto ogni pulsante avvia o ferma il palinsesto di quella board senza doverla selezionare (per la board selezionata salva prima le modifiche).

<img src="docs/screenshots/it/palinsesto.png" width="720" alt="Palinsesto della board NEON">

Tipi di elemento:

| Tipo | Contenuto |
|---|---|
| **Animazione** | Un'animazione di PixelAnim (anche con ripetizione orizzontale) |
| **Testo** | Testo fisso o scorrevole (max 120 caratteri) |
| **Orologio** | Ora corrente |
| **Pausa** | Ferma l'animazione per il tempo impostato (vedi sotto) |
| **Grafo** | Un grafo a nodi salvato |

Parametri comuni: durata (1 s – 24 h), FPS (1–30), colore, luminosità (1–100), rotazione, uso della palette, durata automatica in base al contenuto e il flag **Attivo** per saltare temporaneamente un elemento senza cancellarlo.

**Transizioni:** ogni riga (tranne le pause) ha una **transizione in ingresso** e una **in uscita**, scelte tra le transizioni create nell'editor dei nodi. Il pulsante **→** tra i due menu copia l'ingresso sull'uscita. Al cambio di elemento comanda l'**ingresso** di quello che entra: con *Nessuna* in ingresso l'elemento parte senza transizione, anche se quello che finisce ne ha una in uscita (utile con la riproduzione casuale, dove non si sa quale elemento precede). Con il solo ingresso si passa direttamente dall'uno all'altro con quella transizione; con ingresso e uscita, prima l'uscita porta l'elemento che finisce allo schermo spento e poi l'ingresso fa apparire il successivo. Prima di una pausa *Schermo spento* o *Libera la board* l'uscita sfuma verso la board spenta. Il riquadro **Per tutte le righe**, sopra l'elenco, imposta in un colpo la stessa transizione in ingresso o in uscita su tutte le righe e il **subpixel** su tutte le righe Grafo (mostra *Diverse* quando le righe non coincidono); c'è anche nei palinsesti API.

**Subpixel (movimento fluido):** sulle righe Grafo, quando qualcosa si sposta di frazioni di pixel per frame (nodi **Tempo** collegati a X/Y, **Muovi** con velocità decimali, **Ruota**, **Scala**), i LED vicini si accendono a luminosità parziale invece di far saltare l'immagine di un pixel intero. Ogni frame è la media di 4 sotto-frame calcolati a istanti intermedi, quindi il render costa circa 2–4 volte tanto; lampeggi, frame delle bitmap, valori casuali e script Algoritmici restano netti. I colori disegnati dai nodi restano esatti e le sfumature usano gli slot rimasti della palette a 16 colori. Funziona solo sulle **board a colori** (su quelle monocromatiche i LED sono solo accesi o spenti) e non cambia nulla nei grafi senza movimento.

**Board non raggiungibile:** se una board smette di rispondere in rete (spenta, fuori dalla Wi-Fi, in riavvio), Broadcast sospende il suo palinsesto: non invia e non prepara più niente e riprova a collegarsi una volta al minuto. Il riquadro della board ha il pallino arancione e lo stato del palinsesto dice quando sarà il prossimo tentativo. Appena la board risponde, il palinsesto riparte dall'inizio (dall'elemento **Inizio**, se c'è). Una chiave sbagliata o un firmware senza le azioni giuste non contano come board irraggiungibile: restano segnalati come errore.

**Inizio e overlay:** due flag facoltativi, che può avere al massimo una riga per palinsesto (anche la stessa per entrambi).

- **Inizio**: il palinsesto parte da quell'elemento, all'avvio e al cambio di fascia oraria, anche con la riproduzione casuale. Poi il giro prosegue nell'ordine dell'elenco. **Dopo l'avvio** sceglie se l'elemento *Resta nel giro* con gli altri oppure *Non torna più*: in quel caso va in onda solo all'avvio e al cambio di fascia, come una sigla di apertura (se è l'unico elemento attivo, si ripete comunque).
- **Overlay**: l'elemento esce dal giro e resta sovrapposto a tutti gli altri, transizioni comprese; i suoi pixel spenti sono trasparenti. **Overlay visibile** può essere *Sempre*, *Per la durata (s)* della riga o *Un ciclo* (una volta tutta l'animazione o lo scorrimento del testo; se il contenuto è fermo, come un testo corto o l'orologio, vale la durata). Negli ultimi due casi **Overlay appare** sceglie se mostrarlo *Solo all'avvio* o *A ogni elemento*. La posizione nell'elenco non conta.
- **Inizio + Overlay** sulla stessa riga: l'elemento apre il palinsesto da solo, per la sua durata, poi resta sovrapposto agli altri.

Le due immagini si dividono i 15 colori della board: se insieme ne hanno di più, i più simili vengono uniti. Sulle board monocromatiche l'overlay prende il colore dell'elemento sotto. L'overlay non copre i messaggi urgenti, non si vede con la pausa `release` e non è disponibile con `STREAM_VIA_PIXELANIM=1`. Se è l'unico elemento attivo va in onda normalmente.

Il pulsante **Solo** serve per una prova veloce: le righe in Solo (anche più di una, anche con modifiche non salvate) vanno subito in onda in ciclo sulla board, con le loro transizioni, al posto del palinsesto. Non viene salvato niente: togliendo tutti i Solo, cambiando board o sezione o ricaricando la pagina il test finisce e la board torna com'era (se il palinsesto era in onda riparte, altrimenti resta ferma). Se la pagina viene chiusa senza avvisare, il test scade da solo dopo 15 secondi. **▶ Avvia** e **■ Ferma** chiudono il test.

**Modalità di pausa:**

- `hold` – blocca l'ultimo frame
- `blank` – schermo spento
- `release` – rilascia la board (chiude il collegamento)

Altre funzioni:

- **Avvio automatico**: per ogni board puoi far partire il palinsesto quando Broadcast si avvia.
- **Importa da un'altra board**: copia il palinsesto di una board su un'altra (sostituendo o aggiungendo).

#### Fasce orarie (più palinsesti per board)

Oltre al **palinsesto base** una board può avere fino a **24 fasce orarie**, ognuna con il proprio palinsesto. Ogni fascia ha un nome, un orario (**dalle / alle**), i **giorni della settimana** in cui vale e un interruttore **attiva**.

- Il palinsesto base va in onda quando nessuna fascia è attiva.
- Inizio incluso, fine esclusa. `22:00–06:00` attraversa la mezzanotte e vale per il giorno in cui **inizia**; `00:00–00:00` significa tutto il giorno.
- Se più fasce coincidono vince quella più in alto nell'elenco (pulsanti ▲▼).
- Il cambio avviene da solo, anche nel mezzo di un elemento lungo (controllo ogni ~2 s), e rispetta la transizione dell'elemento in ingresso. Una fascia attiva ma senza elementi lascia in onda il palinsesto base.
- Se il palinsesto base è vuoto, fuori dalle fasce la board viene rilasciata e il runner resta in attesa della prossima fascia. Per tenerla spenta usa un elemento **Pausa** `blank` nel base.
- Con la **riproduzione casuale** vanno in onda tutti gli elementi attivi, in ordine mescolato, prima che uno si ripeta; a giro finito si rimescola.
- Shuffle, pausa periodica e avvio automatico restano impostazioni della board e valgono per tutti i palinsesti. I palinsesti API continuano ad avere la precedenza.
- L'orario è quello del fuso `TZ` del container (default `Europe/Rome`).

API: `GET/POST /api/devices/{id}/slots`, `PUT/DELETE /api/devices/{id}/slots/{slot_id}`, `PUT /api/devices/{id}/slots/order`; gli endpoint `/playlist` accettano `?slot_id=` (0 = base).

### Conferma di ricezione dei frame (sperimentale)

L'opzione **Conferma di ricezione dei frame**, nel palinsesto di ogni board, sceglie come si inviano i frame. Si può cambiare mentre la board trasmette, per confrontare i due modi:

- **Spenta** (default): i frame partono a tempo fisso, senza aspettare. Se la rete rallenta non si perdono, ma restano in coda e arrivano in ritardo, tutti insieme.
- **Accesa**: parte un frame alla volta e si aspetta la risposta della board; i frame che nel frattempo scadono si saltano, così l'animazione resta a tempo. Se la board non risponde entro `ACK_TIMEOUT` (2 s) il collegamento viene riaperto.

Nella pagina **Statistiche**, riquadro *Trasmissione alle board*, compaiono per ogni board collegata FPS effettivi, frame confermati, saltati, rifiutati o senza risposta e tempi di risposta (anche in `streams`, dentro `GET /api/stats`, e in `stream`, dentro `GET /api/playlists/status`). Una conferma dice che la board ha ricevuto e accettato il frame, non che i LED lo hanno mostrato. Serve ESPHome 2025.12 o successivo con `supports_response` e `api.respond` sulle azioni `mostra_frame` / `mostra_frame_colore`; altrimenti si trasmette come con l'opzione spenta e la pagina lo segnala.

### Messaggi urgenti (n8n, Home Assistant, script)

`POST /api/message` accoda un testo scorrevole su una board con **priorità sul palinsesto**: appena possibile il messaggio passa davanti, poi il palinsesto riprende. La coda tiene al massimo 20 messaggi per board (oltre: HTTP 429).

```bash
curl -X POST http://localhost:9910/api/message \
  -H 'Content-Type: application/json' \
  -d '{"device": "Salotto", "text": "Citofono!", "repeat": 2, "color": "#ff2d2d"}'
```

| Campo | Default | Note |
|---|---|---|
| `device` | – | **id** oppure **nome** della board (senza distinzione di maiuscole) |
| `text` | – | 1–200 caratteri |
| `duration` | calcolata | secondi (1–3600); se omessa dipende da lunghezza del testo, `repeat` e `fps` |
| `repeat` | `1` | quante volte scorre (1–20) |
| `fps` | `10` | 1–30 |
| `color` | `#ffffff` | esadecimale `#rrggbb` |
| `brightness` | `100` | 1–100 |
| `rotate` | impostazione della board | `true`/`false` |

In n8n basta un nodo **HTTP Request** (POST, body JSON) verso questo indirizzo.

---

## Editor a nodi

Con **◈ Nodi** crei animazioni generate da un grafo. Ogni grafo si salva col suo nome e poi si usa come elemento di tipo **Grafo** nel palinsesto. A destra c'è l'anteprima fissa, con scelta di dimensione della board e FPS.

![Grafo con un Testo e un Rettangolo animati con i keyframe, e la timeline](docs/screenshots/it/nodi-testo.png)

Il nodo **Viewport** riceve una sorgente più grande del display e ne ritaglia una finestra delle dimensioni dell'uscita corrente. La sorgente può essere un Grafo salvato, un'Animazione, una Bitmap oppure **qualunque generatore o modificatore** (Linea, Testo, Pixel, Ripetizioni…): in quest'ultimo caso il Viewport li disegna su una tela propria, impostabile con **Tela largh.** e **Tela alt.** (0 = automatico: 4 volte la larghezza e 4 volte l'altezza del display, così X e Y hanno sempre spazio per muoversi; gli elementi si posizionano con le coordinate della tela). Un testo posto a X=40 su un display da 32 colonne, per esempio, diventa visibile spostando la finestra. Aumentando Y la finestra scende e il contenuto sale. Con l'opzione **Libero** (attiva nei nodi nuovi) la finestra può uscire dai bordi della sorgente: X e Y possono essere negativi e le zone fuori dalla sorgente restano vuote; senza l'opzione i valori restano nei limiti della sorgente (comportamento dei grafi esistenti). Le coordinate **X** e **Y** possono essere collegate ai nodi valore (Tempo, Casuale, Matematica o uscite Algoritmico), così un grafo più grande (per esempio 16×16 o 32×8) può scorrere dinamicamente su una board più piccola.

### Muoversi e organizzare

- La palette a sinistra raggruppa i nodi in categorie comprimibili. Clicca un nodo per aggiungerlo oppure trascinalo sul canvas per posizionarlo.
- Trascina lo sfondo per spostarti, **rotella** per lo zoom (sfondo a punti per capire la scala). La tela si estende anche sopra e a sinistra dell'origine (X da −3000 a 6000, Y da −2000 a 4000), quindi c'è spazio per i nodi in ogni direzione.
- Trascinando un nodo (o una selezione) vicino al bordo, la vista **scorre da sola**.
- Su schermi larghi l'editor occupa tutta l'altezza della finestra, senza scorrere la pagina. La guida rapida (comandi e significato delle porte) si apre col pulsante **? Guida** nella barra in alto e si chiude con **×** o **Esc**.
- **Selezione multipla**: Maiusc/Ctrl + clic sull'intestazione di un nodo lo aggiunge o lo toglie dalla selezione; Maiusc/Ctrl + trascinamento sullo sfondo disegna un rettangolo di selezione. Trascinando un nodo selezionato si sposta tutto il gruppo. Un clic sullo sfondo deseleziona.
- **Scorciatoie**: Ctrl+A seleziona tutto, Canc elimina i nodi selezionati, Ctrl+D li duplica (mantenendo i collegamenti fra loro), Esc deseleziona, Ctrl+S salva il grafo, **Ctrl+Z** annulla l'ultima modifica e **Ctrl+Y** (o Ctrl+Maiusc+Z) la ripristina (fino a 100 passi, ricominciano da capo aprendo un altro grafo; sopra l'editor pixel art valgono per i pixel).
- Il menu dei grafi ha una **ricerca** (anche per più parole, senza badare agli accenti), mostra i grafi **recenti** in cima e la data dell'ultima modifica; si naviga con ↑/↓ e Invio.
- L'icona 🗄 accanto a ogni nome **archivia** il grafo o la transizione (per esempio le prove): sparisce dal menu, dai palinsesti e dal nodo Grafo, e si ritrova nel menu **Archivio** lì accanto, da cui si può aprire o ripristinare con ↩. I palinsesti e i grafi che lo usano già continuano a riprodurlo; nei loro selettori compare come «(archiviato)».
- Le **misure** dell'anteprima (8×8, 16×16, 32×8, 32×16, 32×32) si salvano con il grafo e tornano quando lo riapri. Non sono un vincolo: puoi cambiarle quando vuoi e il grafo funziona su qualsiasi board. I grafi salvati in precedenza le memorizzano al prossimo salvataggio.
- **⌖ Inquadra** mostra tutti i nodi.
- Il pannello dell'**anteprima** a destra si allarga o si stringe trascinandone il bordo sinistro (doppio clic: larghezza normale); con **»** si riduce a una striscia per dare più spazio al grafo, con **«** si riapre.
- Ogni nodo si può **comprimere** (▾/▸), **rinominare** (doppio clic sull'intestazione o ✎), **duplicare** (⧉) ed **eliminare** (✕). **Comprimi/Espandi** agisce su tutti i nodi.

### Collegamenti

| Porta | Colore | Cosa fa |
|---|---|---|
| Uscita del nodo → **Uscita** del grafo | verde | Il nodo viene disegnato. L'ordine degli strati (dal fondo alla cima) si cambia dalla lista nel nodo Uscita |
| Uscita → ingresso di un modificatore | arancione | Il modificatore lavora su quel nodo |
| Nodo valore → **porta blu** di un parametro | blu tratteggiato | Il parametro segue il valore (campo in sola lettura, mostra il valore live) |

Doppio clic su una porta per scollegarla: su un ingresso toglie il suo collegamento, su un'uscita tutti quelli che partono da lì (il doppio clic non crea mai collegamenti). I collegamenti che creano **anelli** sono rifiutati.

### Nodi di disegno

| Nodo | Parametri principali |
|---|---|
| **Pixel** | X, Y, ripetizioni (N.x/N.y, Δx/Δy), colore |
| **Linea** | X1, Y1, X2, Y2 (tutti collegabili), spessore, ripetizioni, colore |
| **Rettangolo** | X, Y, Largh., Alt., pieno, ripetizioni, colore |
| **Gradiente** | X, Y, Largh., Alt., direzione, due colori, ripetizioni |
| **Bitmap 8×8** | X, Y, scala (1–16), disegno 8×8, colore |
| **Poligono / Stella** | Forma (poligono regolare o stella), X, Y (centro), raggio, lati o punte (3–10), rotazione in gradi, rientro della stella (raggio interno in % del raggio), pieno, colore; tutti tranne forma e colore sono collegabili (es. Tempo sulla rotazione per farlo girare) |
| **Cerchio / Ellisse** | X, Y, raggio X, raggio Y (0 = cerchio), pieno, colore; i raggi sono collegabili |
| **Arco / Settore** | X, Y (centro), raggio, inizio e ampiezza in gradi (0° in alto, senso orario; 360° = anello completo), spessore verso l'interno, pieno (settore, cioè fetta di torta), colore; tutti tranne pieno e colore sono collegabili (es. Tempo sull'ampiezza per un indicatore di avanzamento, sull'inizio per uno spinner) |
| **Gauge** | Indicatore a quadrante: X, Y, Largh., Alt. del riquadro che contiene il giro completo (il perno è al centro; con misure dispari cade esattamente su un pixel), angolo iniziale e finale in gradi (0° in alto, senso orario; con finale minore dell'iniziale gira in senso antiorario), minimo, massimo e valore corrente (anche decimali; fuori scala si ferma all'estremo), indicatore (linea, freccia, punto, tacca sul bordo, arco riempito) con lunghezza in % del raggio e spessore, arco visibile o no e suo spessore, colori di arco e indicatore; tutti i campi numerici sono collegabili (es. Home Assistant sul valore corrente) |
| **Testo** | testo (statico o collegato a un valore numerico), fisso/scorrevole, allineamento, font (5×7, 3×5 solo cifre, oppure uno della [scheda Font](#font)), X, Y, colore |
| **Ora** | HH:MM, ore, minuti, secondi, HH:MM:SS o ore/minuti alternati; font 5×7, 3×5 oppure uno della [scheda Font](#font) (cifre e due punti presi dal font); due punti lampeggianti; X, Y, colore |
| **Grafo** | Incorpora un **altro grafo salvato** (vedi sotto): grafo, dimensione, X, Y, colori o monocromatico |
| **Animazione** | Inserisce un'**animazione di PixelAnim** (vedi sotto): animazione, X, Y, colori o monocromatico, rallentamento |

### Grafo dentro un grafo

Il nodo **Grafo** inserisce un grafo già salvato come se fosse un'immagine animata, e lo posiziona dove vuoi. Esempio: su una board 32×8 un grafo 8×8 a sinistra e, accanto, un testo scorrevole.

- **Grafo salvato**: sceglie il grafo da incorporare (il grafo che stai modificando non compare nell'elenco).
- **Dimensione del grafo**: la grandezza con cui viene disegnato (8×8, 16×8, 32×8, 8×16, 16×16, 32×16, 32×32). Scegli quella per cui l'avevi progettato.
- **X / Y**: angolo in alto a sinistra; hanno le **porte blu**, quindi si possono muovere con Tempo, Casuale, Larghezza o Matematica. Ciò che esce dalla board viene tagliato.
- **Colori**: *Colori del grafo* mantiene i colori della palette del grafo incorporato; *Monocromatico* colora ogni pixel acceso con il **colore scelto** nel nodo.
- Gira agli stessi FPS del grafo che lo contiene e **in loop**: la durata del ciclo tiene conto di quella del grafo incorporato. Come gli altri nodi di disegno si può combinare con modificatori (Muovi, Ruota, Lampeggia…), rispetta l'intervallo DA/A e può essere misurato dal nodo **Larghezza** (*Pixel accesi* = pixel accesi nel frame, *Ingombro* = larghezza della dimensione scelta).
- Usa la **versione salvata** del grafo incorporato: se lo modifichi, salvalo per vedere il cambiamento. Se un orologio è dentro il grafo incorporato, continua ad aggiornarsi nel palinsesto.
- Si possono annidare fino a **3 livelli**. Un grafo non può incorporare se stesso (nemmeno tramite altri): il salvataggio viene rifiutato. Un grafo incorporato in altri non si può eliminare finché è in uso (l'errore elenca quali).

### Animazione di PixelAnim dentro un grafo

Il nodo **Animazione** inserisce un'animazione di PixelAnim nel grafo, per esempio per metterla a sinistra su una 32×8 e far scorrere un testo a destra.

- **Animazione PixelAnim**: l'elenco viene da PixelAnim. Dimensioni e frame sono quelli dell'animazione.
- **X / Y**: angolo in alto a sinistra, con le **porte blu** (bindabili). Ciò che esce dalla board viene tagliato.
- **Colori**: *Colori della palette* mantiene gli indici di colore dell'animazione (le animazioni monocromatiche usano il colore 1 della palette); *Monocromatico* colora ogni pixel acceso con il **colore scelto** nel nodo.
- **Rallenta ×**: ogni frame dell'animazione dura N frame del grafo (1–60). Di base si avanza di un frame dell'animazione per ogni frame del grafo, in loop; la durata del ciclo del grafo tiene conto di quella dell'animazione.
- Come gli altri nodi di disegno si combina con i modificatori, rispetta l'intervallo DA/A e può essere misurato dal nodo **Larghezza**. Funziona anche dentro un grafo incorporato con il nodo **Grafo**.
- I frame vengono scaricati da PixelAnim e tenuti in memoria per **60 secondi**: una modifica fatta in PixelAnim compare entro un minuto. Se PixelAnim non risponde si usa l'ultima copia; se non ce n'è, il nodo non disegna nulla e l'anteprima mostra un avviso (⚠), per esempio "Animazione #99 non trovata in PixelAnim".
- Limiti: al massimo 1000 frame e 64×64 pixel per animazione.
- Nei file di importazione/esportazione il nodo conserva l'id e il nome dell'animazione: i file vanno importati su un'installazione collegata alla **stessa istanza di PixelAnim**.

### Modificatori

| Nodo | Effetto |
|---|---|
| **Ripetizioni** | Replica l'ingresso su una griglia, con colore iniziale e passo colore. Le copie includono anche le parti dell'ingresso fuori dal bordo del display (per i nodi di disegno, Grafo, Animazione e Algoritmico; un modificatore in ingresso arriva già ritagliato) |
| **Combina** | Unione, sottrazione, intersezione o XOR di due ingressi (A e B) |
| **Se (IF)** | Sceglie in base a una condizione scritta nel nodo. In uscita (porta verde) c'è la grafica collegata all'ingresso **sì** se la condizione è vera, quella su **no** se è falsa; dall'uscita numerica (porta verde chiaro, riga *uscita numerica*) esce *Valore se vera* o *Valore se falsa*. Vedi sotto |
| **Per (FOR)** | Ripete la grafica collegata all'ingresso **in** per ogni valore di **i**, da **Da** ad **A** (inclusi) con **Passo**, e sovrappone i disegni. L'uscita numerica *i* (porta verde chiaro, riga *i = giro in corso*) va collegata alle porte blu dei nodi da ripetere (per esempio X di un Pixel, raggio di un Cerchio, anche tramite Matematica). Vedi sotto |
| **Colora** | Cambia colore. Il **Colore** (indice della palette) si può collegare a un valore: oltre 15 riparte da 1, 0 è spento |
| **Muovi** | Scorrimento continuo o a rimbalzo, con velocità e periodo per asse |
| **Ruota** | Rotazione continua o a pendolo attorno a un centro |
| **Scala** | Ingrandisce/rimpicciolisce attorno a un centro |
| **Specchia** | Orizzontale e/o verticale |
| **Lampeggia** | Frame accesi/spenti e fase |
| **Scia** | Echi dell'immagine nei frame precedenti |

### Nodi valore (porte blu)

| Nodo | Colore | Cosa produce |
|---|---|---|
| **Valore** | rosa | Numero fisso (anche decimale). Serve a condividere lo stesso valore tra più nodi: si cambia in un solo punto. Può cambiare nel tempo con i keyframe (vedi [Timeline e keyframe](#timeline-e-keyframe)) |
| **Tempo** | viola | Valore che cambia nel tempo: cresce, avanti/indietro, sinusoide oppure **una volta** (va da min a max in un periodo, dopo un eventuale **ritardo**, poi resta fermo fino alla fine del ciclo del grafo; **Poi fermo per** allunga il ciclo di quei secondi); periodo, min, max, passo |
| **Casuale** | giallo | Valore casuale tra min e max, cambia ogni N frame; con seed e passo |
| **Larghezza** | azzurro | Misura in pixel ciò che gli arriva (testo, bitmap o qualsiasi nodo) |
| **Matematica** | verde | A + B, A − B, A × B, A ÷ B; A e B sono numeri o si legano ad altri nodi valore |
| **Formato (printf)** | azzurro | Compone un **testo** da un modello printf con A, B e C (numeri, collegamenti o keyframe). L'uscita va al **Testo** di un nodo Testo o ad A, B, C di un altro Formato. Vedi sotto |
| **Home Assistant** | azzurro | Stato o attributo di un'entità di Home Assistant (sensore, meteo…), convertito in numero; vedi [Home Assistant e credenziali](#home-assistant-e-credenziali) |

**Larghezza.** Testo, Ora e Bitmap sono misurati sul contenuto (anche se più larghi della board, anche in modalità scorrevole). *Colora* e *Lampeggia* sono trasparenti. Per gli altri nodi conta il riquadro dei pixel accesi sulla board. Con **Misura** scegli *Pixel accesi* (dal primo all'ultimo pixel) oppure *Ingombro* (colonne vuote comprese; bitmap = 8 × scala). L'**Offset** viene sommato al risultato. Fuori dall'intervallo DA/A del nodo misurato la larghezza è 0.

**Matematica.** La divisione per zero dà 0. Il risultato può essere decimale; quando pilota un parametro in pixel viene arrotondato (.5 verso l'alto).

Ogni nodo ha anche un intervallo **DA/A (secondi)** per limitarne l'attività nel tempo (fuori intervallo non disegna, o vale 0 se è un nodo valore). Un grafo ha al massimo **100 nodi**.

### Esempi

**Due testi in fila.** Testo A → **Larghezza** (Offset = 2) → porta blu **X** del testo B (entrambi allineati a sinistra): B parte sempre subito dopo A, qualunque sia la lunghezza di A.

**Sottolineatura.** Testo → **Larghezza** → porta blu **Largh.** di un **Rettangolo** alto 1 pixel, posizionato sotto al testo.

**Movimento oscillante.** **Tempo** (avanti/indietro) → porta blu **X** di un nodo: si muove da un lato all'altro.

**Movimenti in sequenza.** Due nodi **Tempo** in modo *Una volta*: il primo (periodo 2 s) sulla **Y** di un Viewport, il secondo (ritardo 2 s, periodo 3 s) sulla **X**. Il contenuto sale per 2 secondi, resta fermo in verticale e poi scorre in orizzontale; il ciclo del grafo dura quanto il nodo più lungo (ritardo + periodo + «Poi fermo per»). Per due movimenti in sequenza sullo **stesso asse** (per esempio entra da sinistra ed esce a destra) somma i due nodi Tempo con un nodo **Matematica** (A + B): il primo va da −20 a 8, il secondo, con il ritardo, da 0 a 24.

**Entra e resta.** Un nodo **Tempo** *Una volta* (periodo 2 s, min −20, max 8, **Poi fermo per** 28 s) sulla **X** di una Bitmap e un nodo **Ora** con **DA** = 2 s: l'immagine entra da sinistra in 2 secondi e si ferma, poi compare l'orologio; il ciclo dura 30 s.

**Condizioni (nodo Se).** La condizione usa **A** e **B** (porte blu: valore fisso, collegamento o keyframe), **t** (secondi dall'inizio del ciclo) e **k** (frame, da 0); si scrivono confronti (`>`, `<`, `>=`, `<=`, `==` o `=`, `!=`), operazioni (`+ - * / %`), `and`/`or`/`not` (anche `e`/`o`/`non`) e `abs`, `min`, `max`, `round`. Esempi: `A > B`, `t >= 3`, `A > 5 and B != 0`, `k % 16 < 8`. Sotto il campo si vede se in quel momento la condizione è vera. Collegando un **Input esterno** su A si mostra un'icona diversa secondo il valore ricevuto (per esempio la temperatura); con `t >= 3` si passa da un disegno a un altro dopo 3 secondi.

**Cicli (nodo Per).** *i* va da *Da* ad *A* compresi, a salti di *Passo* (preso in valore assoluto; la direzione è data da Da → A, quindi 7 → 0 conta all'indietro). Con Passo 0 si fa un solo giro; i giri sono al massimo 64. Esempi: un Pixel con X = i e Per 0 → 14 passo 2 accende le colonne pari; tre Cerchi concentrici con raggio = i × 2 tramite Matematica; due Per annidati (uno sulle X, uno sulle Y) disegnano una griglia. Per dare a ogni giro un colore diverso, metti un nodo **Colora** tra la grafica e il Per e collega la *i* al suo **Colore**. Da, A e Passo si possono collegare o animare con i keyframe, ma non alla *i* dello stesso nodo. Fuori dal ciclo *i* vale *Da*; i nodi Algoritmico collegati a *i* non vengono ricalcolati a ogni giro.

**Testi composti (nodo Formato).** Il modello segue le regole di printf: `%d` intero, `%.1f` decimale con una cifra, `%02d` intero su due cifre con lo zero davanti, `%x` esadecimale, `%s` testo, `%%` per il simbolo %; A, B e C si usano nell'ordine, oppure per posizione con `%1$d`, `%2$d`, `%3$d`. Esempi: `Temp %.1f°C` con un Input esterno o Home Assistant su A; `%02d:%02d` con due nodi Tempo; `Giro %d di %d`. Per unire più di tre valori, o due testi, collega un Formato ad A, B o C di un altro (con `%s`). Il testo prodotto è lungo al massimo 120 caratteri.

**Metà della larghezza.** Larghezza → **Matematica** (A ÷ B, B = 2) → porta blu **X**: centra un elemento rispetto al testo misurato.

### Importare ed esportare grafi

Nella barra della vista Nodi:

- **⬇ Esporta**: scarica il grafo aperto (anche non salvato) come `nome.pixelanim-graph.json`.
- **⬇ Tutti**: scarica tutti i grafi salvati in un unico file di backup.
- **⬇ GIF animata**: scarica un ciclo completo del grafo (con le misure e gli FPS dell'anteprima) come GIF in loop. *Ingrandimento* indica quanti pixel della GIF corrispondono a un punto della matrice (al massimo 2048 px per lato); *Griglia LED* lascia un bordo nero attorno a ogni punto, come nell'anteprima (da ingrandimento 4 in su). Per una transizione si esporta la prova con le sorgenti scelte nell'anteprima. Il ciclo è limitato a 2000 frame.
- **⬆ Importa**: carica un file.
  - *File singolo*: il grafo si apre nell'editor come nuovo e **non salvato**; controllalo e premi **Salva**. Accetta anche un JSON con solo `nodes` e `links`.
  - *Backup*: chiede conferma e salva tutti i grafi; i nomi già esistenti diventano "Nome (2)", "Nome (3)"…; i grafi non validi vengono scartati e segnalati. I nodi **Grafo** vengono ricollegati ai grafi importati (per id del file, altrimenti per nome); se il grafo incorporato non esiste l'importazione lo segnala e il nodo resta senza grafo.
- **Incolla**: con **Ctrl+V** nella finestra dei nodi (fuori dai campi di testo) si importa un JSON copiato negli appunti, nello stesso formato del file (grafo singolo, solo `{nodes, links, out}` oppure backup).

Formato dei file:

```jsonc
// singolo grafo
{ "format": "pixelanim-graph", "version": 1, "name": "Mio grafo",
  "graph": { "nodes": [ … ], "links": [ … ], "out": { "x": 620, "y": 30 } } }

// backup
{ "format": "pixelanim-graphs", "version": 1,
  "graphs": [ { "id": 1, "name": "…", "graph": { … } } ] }
```

Ogni nodo è `{ "id", "type", "x", "y", "params": { … } }` (più `name` e `collapsed` opzionali); ogni collegamento è `{ "from", "to", "to_port" }`, con `to: "out"` per l'uscita. I file vengono controllati dal server: tipi di nodo, id duplicati, anelli e posizioni non valide vengono respinti o corretti.

I font personalizzati (vedi sotto) **non** vengono inclusi nel file: prima di esportare un grafo che ne usa, Broadcast lo segnala. All'importazione i font si cercano per nome: se in questa installazione ne esiste uno con lo stesso nome viene usato quello, altrimenti il nodo torna al 5×7 e il messaggio dice quali mancano.

### Font

Nella scheda **🔤 Font** si creano font a pixel per i nodi **Testo** e **Ora**. Sono monocromatici: il colore lo decide il nodo.

- I font di serie **5×7** e **3×5** (solo cifre, due punti, trattino e punto) non si modificano, ma con **Duplica** se ne fa una copia da cui partire. **Nuovo font** parte da zero.
- Ogni font ha un **nome**, un'**altezza** (da 1 a 16 pixel) e uno **spazio tra le lettere** (da 0 a 4 pixel). Abbassando l'altezza, le righe che restano sotto vengono tagliate.
- In **Caratteri** scrivi i simboli da aggiungere e premi **Aggiungi**; con un clic su un carattere lo apri nell'editor: clic o trascinamento accendono e spengono i pixel, **Larghezza** (fino a 32 colonne) aggiunge o toglie colonne a destra, le frecce spostano il disegno, **Svuota**, **Inverti** ed **Elimina carattere** fanno quello che dicono. Massimo 512 caratteri per font.
- **Anteprima** mostra un testo qualsiasi con il font, così come lo scriverà il nodo.
- **Importa TTF…** converte un font TrueType o OpenType (`.ttf`, `.otf`, fino a 10 MB): ogni carattere viene disegnato a pixel senza sfumature all'**altezza** scelta. Con **Dimensione** a 0 si usa la più grande in cui tutte le lettere ASCII stanno nell'altezza; altrimenti è la dimensione del font in pixel. Vengono importati ASCII, `àèéìòù`, `ÀÈÉÌÒÙ`, `°`, `€` e i **caratteri in più** che scrivi (per esempio simboli come ★☀♥). Il risultato è un font nuovo non ancora salvato, da controllare e ritoccare prima di premere Salva; il messaggio dice quali caratteri mancano nel file e quali sono stati tagliati perché non stavano nell'altezza (di solito le maiuscole accentate). Vengono meglio i font nati per i pixel, alla loro dimensione esatta: i font normali sotto i 10–12 pixel perdono dettagli.

Se nel font manca un carattere si prova con la stessa lettera maiuscola o minuscola, poi senza accento, poi con `?`; se manca anche quello, il carattere viene saltato (lo spazio, se non è definito, è largo un terzo dell'altezza). Il nodo Ora usa del font le cifre e i due punti.

Un carattere non deve per forza essere una lettera: un font di **simboli** (sole, nuvola, goccia, frecce…) con un nodo Testo collegato a un valore, per esempio tramite un nodo Se o Formato, diventa un'icona che cambia, disegnata una sola volta e riusabile in tutti i grafi.

Modificare un font aggiorna da solo tutti i grafi che lo usano, anche sulle board in onda. Un font usato da un grafo non si può eliminare: il messaggio dice quali grafi lo usano. I font stanno nel database, quindi finiscono anche nel [backup](#backup-del-database).

---

## Lingue

L'interfaccia supporta italiano e inglese. La lingua viene inizialmente rilevata dalle preferenze del browser; l'utente può cambiarla da **Impostazioni → Lingua**. La scelta viene memorizzata nel browser.

Le traduzioni si trovano in `static/i18n/it.json` e `static/i18n/en.json`. L'italiano è la lingua sorgente: quando si aggiunge un nuovo testo all'interfaccia, va aggiunta la relativa voce in entrambi i file. Le chiavi dei dizionari sono i testi sorgente italiani. Per i messaggi dinamici usa `t('Testo originale in italiano')`, così il testo viene tradotto anche quando è creato dal codice JavaScript.

## Sviluppo e configurazione locale

Il codice applicativo deve rimanere uguale tra installazione pubblica e privata. Le differenze di ambiente vanno mantenute in `.env` e `compose.local.yml`, entrambi esclusi da Git. Per aggiornare l'installazione locale dopo aver pubblicato le modifiche: `git pull` e poi `docker compose -f compose.yml -f compose.local.yml up -d --build`. Prima dell'aggiornamento è consigliato fare un backup della cartella `data`.



## Palinsesti API

I palinsesti API sono indipendenti dal palinsesto ciclico e si configurano dalla sezione **⚡ Palinsesti API**. Ogni configurazione ha un ID stabile, una priorità, una o più board e una sequenza di oggetti (animazioni, grafi, testo, orologio o pausa). La stessa board può appartenere a più palinsesti.

L'attivazione è temporanea: il palinsesto esegue la sequenza una volta e termina automaticamente dopo l'ultimo oggetto. Se sulla stessa board è già in esecuzione un palinsesto API con priorità inferiore, questo viene sospeso; al termine del più prioritario riprende dal frame e dal tempo raggiunti. Se non restano palinsesti API in attesa, riprende il palinsesto ciclico.

Per abilitare l'attivazione, imposta `PLAYLIST_API_TOKEN` nel file `.env` e ricrea il container. L'endpoint di attivazione è:

```http
POST /api/api-playlists/{id}/activate
Authorization: Bearer <PLAYLIST_API_TOKEN>
```

Esempio:

```bash
curl -X POST http://localhost:9910/api/api-playlists/cambio-meteo/activate \
  -H "Authorization: Bearer $PLAYLIST_API_TOKEN"
```

La configurazione si gestisce con `GET/POST /api/api-playlists`, `PUT/DELETE /api/api-playlists/{id}`. Lo stato delle esecuzioni e delle code per board è disponibile su `GET /api/api-playlists/status`.

La priorità più alta prevale; a parità di priorità viene rispettato l'ordine di attivazione. Una seconda attivazione dello stesso ID sulla stessa board mentre è già in coda o in esecuzione non crea un duplicato.

## API REST

La documentazione interattiva generata da FastAPI è su `/docs`.

| Metodo | Percorso | Descrizione |
|---|---|---|
| GET | `/api/auth/status` | Stato dell'accesso e del primo avvio (senza accesso) |
| POST | `/api/auth/setup` · `/api/auth/login` · `/api/auth/logout` | Creazione del primo amministratore / accesso / uscita |
| GET · PUT | `/api/auth/me` · `/api/auth/me/password` | Utente corrente / cambio della propria password |
| GET · POST | `/api/users` | Elenco / creazione utenti (solo amministratori) |
| PUT · DELETE | `/api/users/{id}` | Modifica (ruolo, attivo, password) / eliminazione di un utente (solo amministratori) |
| GET | `/api/version` | Versione installata (la stessa mostrata accanto al titolo) |
| GET | `/api/animations` | Elenco animazioni (da PixelAnim) |
| GET | `/api/animations/{id}/frames` | Frame di un'animazione |
| GET / PUT | `/api/settings` | Palette a 16 colori |
| GET / POST | `/api/devices` | Elenco / creazione board |
| PUT / DELETE | `/api/devices/{id}` | Modifica / eliminazione board |
| PUT | `/api/devices/{id}/autostart` | Avvio automatico del palinsesto |
| PUT | `/api/devices/{id}/ack` | Conferma di ricezione dei frame (`{"enabled": true}` o `false`) |
| GET / PUT | `/api/devices/{id}/playlist` | Lettura / salvataggio del palinsesto |
| POST | `/api/devices/{id}/playlist/import` | Copia il palinsesto da un'altra board (`replace` o `append`) |
| POST | `/api/devices/{id}/playlist/start` · `/stop` | Avvia / ferma il palinsesto |
| GET | `/api/playlists/status` | Stato dei palinsesti in esecuzione |
| GET | `/api/devices/{id}/monitor` | Ultimo frame mostrato dalla board |
| POST | `/api/play` · `/api/stop` | Riproduce un'animazione / ferma una o tutte le board |
| POST | `/api/message` | Messaggio urgente (vedi sopra), senza accesso |
| GET / POST | `/api/graphs` | Elenco / creazione grafi |
| GET / PUT / DELETE | `/api/graphs/{id}` | Lettura / modifica / eliminazione di un grafo |
| PUT | `/api/graphs/{id}/archive` | Archivia o ripristina un grafo (`{"archived": true}` o `false`) |
| POST | `/api/graphs/render` | Anteprima: restituisce i frame di un grafo |
| POST | `/api/graphs/validate` | Controlla e normalizza un grafo senza salvarlo |
| GET | `/api/graphs/export` | Backup di tutti i grafi |
| POST | `/api/graphs/export-gif` | Ciclo di un grafo come GIF animata (`scale`, `grid`) |
| POST | `/api/graphs/import` | Importa più grafi (max 200 per richiesta) |
| POST | `/api/graph/play` | Riproduce un grafo su una board |

---

## Limiti

- Dimensioni board accettate nelle Impostazioni: larghezza 8/16/32, altezza 8/16/32. Il firmware disegna correttamente solo 8×8, 32×8, 16×16, 32×16 e 32×32.
- Sulle board **32×16** `mostra_frame` riceve 128 cifre hex (4 byte per riga) e `mostra_frame_colore` 512, una per pixel, riga per riga dall'alto. Con lo **Zoom** 2× del palinsesto un'animazione 16×8 di PixelAnim occupa tutta la board.
- Sulle board **32×32** i frame sono più lunghi: `mostra_frame` riceve 256 cifre hex e `mostra_frame_colore` 1024, quindi il firmware della board deve accettarli. Le animazioni di PixelAnim arrivano al massimo a 32×8 o 16×16: si usano con lo **Zoom** 2× o 4× del palinsesto. Grafi, testi e orologio si disegnano direttamente a 32×32. Con `STREAM_VIA_PIXELANIM=1` il 32×32 non è disponibile.
- Palinsesto: max 100 elementi. Grafo: max 100 nodi, 200 KB, al massimo 3 livelli di grafi incorporati. Coda messaggi: 20 per board.
- L'anteprima dei grafi mostra al massimo i primi 2000 frame; il ciclo di rendering è limitato a 4000 frame.
- Animazioni PixelAnim nei grafi: max 1000 frame e 64×64 pixel ciascuna.
- Un solo utente alla volta è il caso d'uso previsto: gli account servono solo a limitare l'accesso e hanno tutti il ruolo di amministratore.

---

## Sviluppo

- Il backend è suddiviso in `main.py`, `api.py`, `core.py`, `database.py` e dal processo di invio (`esp_client.py`, `esp_stream.py`); il frontend è una pagina senza build (`static/index.html`) con logica in `static/app.js`.
- Per aggiungere una dimensione di board supportata dal firmware, aggiorna `FIRMWARE_DIMS` in `core.py`.
- Per aggiungere un tipo di nodo servono due modifiche: la definizione lato server (`GRAPH_*_TYPES`, validazione in `check_graph` e rendering) e la voce in `NG_TYPES` del frontend, più il pulsante nel menu **Aggiungi**.
- Il canvas dei nodi ha le stesse dimensioni nel frontend (`NG_CW`, `NG_CH`) e nel backend (`GRAPH_CANVAS_W`, `GRAPH_CANVAS_H`): se le cambi, cambiale in entrambi.
### Timeline e keyframe

Sotto l'editor c'è la **timeline**: trascinando il cursore sul righello ci si sposta su tutti i frame del grafo e l'anteprima mostra quello scelto (▶/⏸ riprende o ferma la riproduzione). Dalla tastiera, con il righello selezionato: frecce ±1 frame, Maiusc+frecce ±10, Inizio, Fine, Spazio. Con ▾ la barra si riduce alla sola riga dei comandi.

Si possono animare il nodo **Valore** e tutti gli ingressi collegabili degli altri nodi (quelli con la porta blu: X, Y, Largh., Raggio, A/B di Matematica…):

1. porta il cursore sul frame di partenza e premi **◆** accanto al campo: il valore resta associato a quel frame;
2. spostati su un altro frame e scrivi un valore diverso: il secondo keyframe viene creato da solo;
3. i valori intermedi vengono calcolati da soli. Prima del primo keyframe e dopo l'ultimo il valore resta fermo.

**Accelerazione e decelerazione**: il tratto tra due ◆ mostra la sua curva; cliccandolo si sceglie **Lineare** (velocità costante), **Accelera** (parte piano), **Rallenta** (arriva piano) o **Dolce** (parte e arriva piano). Con *Tutti i tratti della riga* la scelta vale per l'intero ingresso.

![Timeline con i keyframe e il menu delle curve](docs/screenshots/it/nodi-timeline.png)

Se un ingresso con keyframe viene collegato a un altro nodo vale il collegamento; scollegandolo i keyframe tornano attivi. L'ingresso **Testo** non si interpola: ogni testo resta fino al keyframe successivo (per un numero che scorre collega un nodo Valore). Gli ingressi interi vengono arrotondati al pixel.

Ogni ingresso con keyframe ha una riga nella timeline (clic sul nome per selezionare il nodo): clic su un ◆ per andare al suo frame, trascinamento per spostarlo (se ne trova un altro sullo stesso frame lo sostituisce), doppio clic per eliminarlo. Anche il pulsante ◆ del nodo toglie il keyframe del frame corrente.

**Frame totali** imposta la durata del ciclo; **Auto** la lascia calcolare ai nodi. Il ciclo può risultare più lungo del valore scritto: arriva sempre almeno all'ultimo keyframe collegato e contiene un numero intero di ripetizioni degli altri movimenti. Keyframe e durata sono salvati in secondi: se il palinsesto usa FPS diversi dall'editor, il movimento dura uguale. Massimo 200 keyframe per ingresso.

### Nodo Bitmap

Il nodo Bitmap supporta immagini pixel-art a colori da 1×1 fino a 128×128 pixel e fino a 5 frame. I nuovi frame sono vuoti. Nell'editor sono disponibili pennello continuo, gomma, linea, cerchio, rettangolo, triangolo e onion skin dei frame adiacenti. Il nodo Bitmap può essere collegato direttamente a una Viewport per selezionare la porzione da visualizzare sulla board.

### Importazione GIF e PNG nel nodo Bitmap
Il nodo Bitmap può importare GIF e PNG, anche animati (APNG), tramite il pulsante **⇧ GIF/PNG**. Sono importati tutti i frame fino a un massimo di 1000 (meno per le bitmap grandi, perché il grafo resti entro i 200 KB): se la GIF ne ha di più si importano i primi e l'editor lo segnala. La trasparenza diventa pixel spento e i colori vengono associati alla palette attiva. Le dimensioni vengono ridotte proporzionalmente solo se superano 128×128. Le durate originali sono conservate. I campi IN/OUT permettono di mantenere un intervallo temporale; la durata del singolo frame è modificabile con **Durata frame**. Se l'immagine ha un solo frame e la bitmap ne ha più di uno, con **Destinazione** puoi metterla solo nel frame corrente (alle misure della bitmap) invece di sostituire tutti i frame.

## Licenza

Copyright 2026 Lorenzo Acquaviva. PixelAnim Broadcast è distribuito con la [PolyForm Noncommercial License 1.0.0](LICENSE.md): puoi usarlo, modificarlo e ridistribuirlo gratuitamente per scopi **non commerciali**. Chi lo ridistribuisce, anche modificato, deve includere la licenza e la riga `Required Notice` con il nome dell'autore. Per un uso commerciale serve un accordo con l'autore. Il testo che fa fede è quello di `LICENSE.md`.
