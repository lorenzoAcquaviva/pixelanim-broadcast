# Changelog

Modifiche rilevanti delle versioni pubblicate su GitHub.
Le versioni seguono il [versionamento semantico](https://semver.org/lang/it/) (`MAGGIORE.MINORE.CORREZIONE`; finché la versione è 0.x il formato dei grafi e del database può ancora cambiare). Le voci in **[Unreleased]** verranno pubblicate con la prossima versione.

## [0.29.0] - 2026-12-23

- Nuova scheda **🔤 Font**: si creano font a pixel monocromatici (altezza da 1 a 16 pixel, spazio tra le lettere, fino a 512 caratteri) disegnando ogni carattere pixel per pixel, con anteprima. I font di serie 5×7 e 3×5 si possono duplicare per partire da lì. Un carattere può essere anche un simbolo, così un font diventa una raccolta di icone riusabili.
- I nodi **Testo** e **Ora** hanno la scelta del font (il nodo Testo prima usava solo il 5×7). Modificare un font aggiorna da solo i grafi che lo usano; un font in uso non si può eliminare.
- **Importa TTF…** nella scheda Font: un font TrueType o OpenType viene convertito in un font a pixel all'altezza scelta (dimensione automatica o manuale, caratteri in più a scelta), da rivedere nell'editor prima di salvarlo.
- Esportando un grafo che usa font personalizzati compare un avviso, perché i font non sono inclusi nel file; all'importazione i font vengono cercati per nome.

## [0.28.0] - 2026-12-23

- **Backup del database**: nelle Impostazioni si sceglie una destinazione FTP/FTPS o SFTP e ogni quanto controllare se il database è cambiato; se è cambiato, Broadcast ne carica una copia con data e ora nel nome e tiene solo le ultime N. C'è anche il pulsante «Esegui backup ora». Le credenziali non fanno parte del backup.
- Credenziali di tipo **FTP / FTPS** e **SFTP**: per SFTP l'accesso può avvenire con password o con una chiave privata importata da file (Ed25519, ECDSA o RSA, anche protetta da passphrase), e l'impronta del server viene memorizzata al primo collegamento e controllata ai successivi. Il pulsante Prova verifica l'accesso.
- Nuova dipendenza Python: `paramiko` (per SFTP), quindi l'immagine Docker va ricostruita.

## [0.27.0] - 2026-12-22

- Nuovo formato **32×16**: si sceglie nelle Impostazioni della board e nell'anteprima dell'editor dei nodi. Il firmware della board deve accettare frame di 128 cifre hex a un colore e 512 a colori.
- Documentazione: diagramma dell'architettura in `docs/architettura.png` e `docs/architettura.pdf`, collegato dai README.

## [0.26.0] - 2026-12-22

- Board non raggiungibili: se una board smette di rispondere in rete, il suo palinsesto si sospende (niente invii né render) e Broadcast riprova a collegarsi una volta al minuto; quando la board torna, il palinsesto riparte dall'inizio. Il riquadro della board ha il pallino arancione e lo stato dice quando è il prossimo tentativo. Prima si riprovava ogni 5 secondi facendo avanzare il palinsesto, e una board caduta durante la trasmissione riprendeva da dove era arrivata.

## [0.25.1] - 2026-12-22

- README: link al [sito di PixelAnim Broadcast](https://www.lorenzoacquaviva.it/pixelanim-broadcast/it/) (guida, galleria di grafi e firmware di esempio) e indirizzo corretto nel comando `git clone`.

## [0.25.0] - 2026-12-22

- Palinsesti: l'elemento **Inizio** può andare in onda solo all'avvio del palinsesto e al cambio di fascia oraria, come una sigla di apertura, senza tornare nel giro: si sceglie con **Dopo l'avvio** → *Non torna più*. Il comportamento di prima (*Resta nel giro*) resta quello predefinito.

## [0.24.1] - 2026-12-21

- Licenza: il progetto ora è distribuito con la **PolyForm Noncommercial 1.0.0** (`LICENSE.md`): uso, modifica e ridistribuzione liberi per scopi non commerciali, conservando la licenza e l'attribuzione all'autore.

## [0.24.0] - 2026-12-21

- Palinsesti: due nuovi flag per riga, anche nei palinsesti API. **Inizio** sceglie l'elemento da cui parte il palinsesto, anche con la riproduzione casuale. **Overlay** tiene un elemento sovrapposto a tutti gli altri (pixel spenti = trasparenti), comprese le transizioni: *Sempre*, *Per la durata* o *Un ciclo*, solo all'avvio oppure a ogni elemento. Si possono dare al massimo a una riga per palinsesto, anche la stessa. La pagina Monitor mostra anche l'overlay.

## [0.23.0] - 2026-12-20

- Nodi: il menu **Archivio** ora sta a sinistra di quello dei grafi, che si trova così accanto al nome.
- Statistiche: nuovo riquadro **Trasmissione alle board** con FPS effettivi, frame confermati, saltati, rifiutati o senza risposta e tempi di risposta di tutte le board collegate. Prima si vedevano solo nel palinsesto, una board alla volta. I dati sono anche in `GET /api/stats`, nel campo `streams`.

## [0.22.0] - 2026-12-20

- Nuovo formato **32×32**: si sceglie nelle Impostazioni della board, nell'anteprima dell'editor dei nodi e come dimensione del nodo Grafo. Il firmware della board deve accettare i frame più lunghi (256 cifre hex a un colore, 1024 a colori).
- Palinsesti: **Zoom 4×**, per mostrare un'animazione 8×8 a tutto schermo su una board 32×32.

## [0.21.0] - 2026-12-19

- I frame vanno **direttamente da Broadcast alle board**, senza più passare da PixelAnim, che serve solo per leggere le animazioni. Grafi, testo e orologio restano in onda anche con PixelAnim spento. Il container deve raggiungere le board sulla porta dell'API ESPHome (6053). Se in PixelAnim avevi cambiato `STREAM_SERVICE`, `COLOR_SERVICE`, `STOP_SERVICE` o `ACK_TIMEOUT`, riporta gli stessi valori in Broadcast. Per tornare temporaneamente al percorso precedente: `STREAM_VIA_PIXELANIM=1`.
- Board: fermando un palinsesto durante una transizione, il collegamento appena aperto poteva restare attivo e continuare a trasmettere insieme alla riproduzione successiva.
- Palinsesti: la **riproduzione casuale** manda in onda tutti gli elementi attivi prima di ripeterne uno, poi rimescola; prima ogni elemento veniva estratto a caso e alcuni potevano tornare più volte mentre altri non comparivano. Il giro prosegue anche dopo l'interruzione di un palinsesto API.
- Palinsesti: corretto il blocco dell'applicazione che poteva verificarsi attivando la riproduzione casuale, o disattivando gli elementi sospesi, mentre un palinsesto API era in onda.

## [0.20.0] - 2026-12-19

- Palinsesti: opzione sperimentale **Conferma di ricezione dei frame** per ogni board (spenta di default). Con la conferma si invia un frame alla volta aspettando la risposta della board e si saltano quelli nel frattempo scaduti. Si cambia anche mentre la board trasmette, e sotto lo stato compaiono le statistiche: FPS effettivi, frame confermati, saltati, rifiutati o senza risposta e tempi di risposta. Serve un PixelAnim recente e, sulla board, ESPHome 2025.12 o successivo con `supports_response`.
- Nodi: con il grafo si salvano anche le **misure** dell'anteprima (8×8, 16×16, 32×8), che vengono riprese quando lo si riapre. Non sono un vincolo: si possono cambiare in ogni momento e il grafo si usa comunque su qualsiasi board.
- Nodi: **Archivio** dei grafi. Con l'icona 🗄 accanto a ogni nome, nel menu dei grafi, un grafo o una transizione sparisce dai menu dell'editor, dai palinsesti e dal nodo Grafo; si ritrova nel nuovo menu **Archivio**, da cui si può aprire o ripristinare con ↩. I palinsesti e i grafi che lo usano già continuano a funzionare. Il backup conserva lo stato di archiviazione.

## [0.19.0] - 2026-12-18

- Nodi: nuovo nodo **Gauge**. Disegna un indicatore a quadrante che posiziona il valore corrente in proporzione tra minimo e massimo, tra un angolo iniziale e uno finale. L'indicatore può essere una linea, una freccia, un punto, una tacca sul bordo o un arco riempito, con colore diverso da quello dell'arco; posizione, dimensioni, angoli, valori, lunghezza e spessori si collegano ad altri nodi o si animano con i keyframe.

## [0.18.0] - 2026-12-18

- Nodi: nuovo nodo **Formato (printf)**. Compone un testo da un modello con le regole di printf (`%d`, `%.1f`, `%02d`, `%s`…) e i valori A, B e C, da collegare al Testo di un nodo Testo: per esempio `Temp %.1f°C` o `%02d:%02d`. Più Formato si concatenano collegandone uno ad A, B o C di un altro.
- Nodi: nuovo nodo **Home Assistant**. Legge lo stato o un attributo di un'entità (sensore, meteo, porta…) e lo porta nel grafo come numero; gli stati di testo si convertono con una tabella (per esempio `sunny=1, rainy=2`). Il campo Entità propone le entità di Home Assistant e il nodo mostra l'ultimo valore letto o l'errore. Le letture avvengono dal server, solo per i grafi in uso, e l'anteprima e le board si aggiornano quando il valore cambia.
- Impostazioni: nuova sezione **Credenziali** (solo amministratori) per gli accessi alle fonti esterne: Home Assistant, API HTTP, database. Token e password restano sul server in `data/credentials.json`, separato dal database, e non vengono mai rimandati al browser; con **Prova** si verifica la connessione.
- Editor dei grafi: l'anteprima non torna più a dati vecchi quando una richiesta lenta risponde dopo una più recente (succedeva, per esempio, all'arrivo del primo valore di un sensore).

## [0.17.0] - 2026-12-17

- Nodi: **Annulla/Ripristina** anche nell'editor dei grafi (**Ctrl+Z**, **Ctrl+Y** o Ctrl+Maiusc+Z, fino a 100 passi): collegamenti e scollegamenti, nodi aggiunti, eliminati o spostati, parametri, keyframe e palette. Le modifiche ravvicinate, come la digitazione in un campo, contano come un solo passo.
- Nodi: il **doppio clic sull'uscita** di un nodo ora scollega sempre tutti i collegamenti che partono da quella porta (anche le uscite numeriche) e non collega mai il nodo all'Uscita o a un altro nodo; un clic senza trascinare non crea collegamenti.
- Editor pixel art: **Annulla/Ripristina** (Ctrl+Z / Ctrl+Y) non perde più la cronologia quando i nodi vengono ridisegnati (per esempio dopo aver collegato o aggiunto un nodo) e il frame aperto resta lo stesso; le scorciatoie funzionano anche con il mouse sopra l'editor senza doverci prima cliccare, e vengono ignorate a metà di un tratto.

## [0.16.0] - 2026-12-17

- Nodi: nuovo nodo **Per (FOR)**. Ripete la grafica collegata all'ingresso per ogni valore di *i* da *Da* ad *A* con *Passo* (al massimo 64 giri) e sovrappone i disegni; l'uscita *i* si collega alle porte blu dei nodi da ripetere, per esempio per disegnare file di pixel, cerchi concentrici o griglie (con due Per annidati).
- Nodi: il **Colore** del nodo **Colora** si può collegare a un valore (per esempio alla *i* di un Per, per un colore diverso a ogni giro); oltre 15 riparte da 1.

## [0.15.0] - 2026-12-17

- Nodi: nuovo nodo **Se (IF)**. Una condizione scritta nel nodo (con A, B, il tempo `t` e il frame `k`, per esempio `A > B` o `t >= 3`) sceglie quale grafica passa tra gli ingressi *sì* e *no*, e quale numero esce tra *Valore se vera* e *Valore se falsa*. A e B si collegano ad altri nodi o si animano con i keyframe.

## [0.14.0] - 2026-12-16

- Nodi: **accelerazione e decelerazione** tra i keyframe. Nella timeline il tratto tra due ◆ mostra la sua curva e, cliccandolo, si sceglie tra *Lineare*, *Accelera*, *Rallenta* e *Dolce*, per il singolo tratto o per tutta la riga.
- Nodi: il nodo **Scia** lascia gli echi anche quando il movimento arriva dai keyframe, da un nodo Tempo o da altri collegamenti (prima solo con Muovi, Ruota e Scala).
- Corretto: con due avvii ravvicinati sulla stessa board (per esempio un doppio clic su *Prova*) una riproduzione poteva restare in onda di nascosto, sovrapporsi al palinsesto e non fermarsi più con *Ferma* fino al riavvio.

## [0.13.0] - 2026-12-16

- Nodi: i **keyframe** si possono usare su tutti gli ingressi collegabili dei nodi (X, Y, misure, raggio, angoli, operandi di Matematica, ingressi dell'Algoritmico…), non solo nel nodo Valore: pulsante ◆ accanto al campo e una riga per ingresso nella timeline. Se l'ingresso è collegato a un altro nodo vale il collegamento. Nell'ingresso Testo il testo cambia a ogni keyframe.
- Nodi: l'ingresso **Spessore** del nodo Linea ora segue il nodo collegato (prima il collegamento veniva ignorato).
- Chrome non propone più le password salvate sul campo FPS dell'editor dei grafi.

## [0.12.0] - 2026-12-16

- Nodi: nuova **timeline** sotto l'editor, riducibile, con un cursore per spostarsi su tutti i frame, riproduzione e pausa, e il campo **Frame totali** per scegliere la durata del ciclo.
- Nodi: il nodo **Valore** si anima con i **keyframe**: si associa un valore a un frame, ci si sposta e se ne scrive un altro; i valori intermedi sono calcolati in modo lineare. Nella timeline i keyframe si trascinano e si eliminano con un doppio clic.
- Nodi: l'anteprima del grafo mostra fino a 2000 frame (prima 400).

## [0.11.0] - 2026-12-15

- Palinsesto: nuova opzione **Subpixel** (movimento fluido) sulle righe Grafo, anche nei palinsesti API e nel riquadro *Per tutte le righe*: quando un elemento si sposta di frazioni di pixel, i LED vicini si accendono a luminosità parziale invece di saltare di un pixel intero. Solo board a colori.
## [0.10.0] - 2026-12-13

- Palinsesto: se l'elemento che entra ha *Nessuna* come transizione in ingresso, parte senza transizione anche quando quello che finisce ne ha una in uscita (prima si usava l'uscita). Con la riproduzione casuale non si sa quale elemento precede, e non tutte le transizioni stanno bene con tutti. L'uscita resta usata prima di un ingresso (passando per lo schermo spento) e prima delle pause che spengono o liberano la board.
- Palinsesto: un grafo con l'orologio non riparte più da capo a ogni cambio di minuto (o di secondo): dopo il nuovo render prosegue dal frame in cui era.
- Nodi: il nodo **Tempo** in modo *Una volta* ha il nuovo campo **Poi fermo per (s)**: dopo aver raggiunto il massimo resta fermo per quei secondi, e il ciclo del grafo si allunga di conseguenza (prima finiva appena terminato il movimento e l'animazione ripartiva subito).
- Nodi: il nodo **Bitmap** importa anche immagini **PNG** (comprese le APNG animate) con lo stesso dialogo delle GIF (misure, adattamento, ritaglio, filtro). Un'immagine a un solo frame si può mettere solo nel frame corrente, senza sostituire gli altri.

## [0.9.0] - 2026-12-13

- **Utenti e accesso**: pagine e API richiedono ora l'accesso con utente e password. Al primo avvio la pagina di accesso chiede di creare l'amministratore (oppure lo crea `ADMIN_USERNAME`/`ADMIN_PASSWORD`). Gli amministratori gestiscono gli utenti da *⚙ Impostazioni → Utenti*; ognuno può cambiare la propria password. Per ora c'è il solo ruolo Amministratore. Restano raggiungibili senza accesso gli endpoint per i sistemi esterni (input e attivazione dei palinsesti API, con i loro token, e `POST /api/message`). Nuove variabili `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SESSION_TTL_DAYS`.

## [0.8.0] - 2026-12-13

- Nodi: nuova esportazione del grafo come **GIF animata** (menu *Esporta / Importa*): un ciclo completo con le misure e gli FPS dell'anteprima, ingrandimento a scelta e griglia LED facoltativa. Funziona anche con le transizioni.
- Nodi: l'importazione di una GIF nel nodo **Bitmap** non si blocca più se la GIF ha troppi frame: vengono importati i primi (massimo 1000, meno per le bitmap grandi, così il grafo resta salvabile) e l'editor indica quanti sono stati scartati.

## [0.7.0] - 2026-12-12

- Render: i grafi statici usati nei palinsesti vengono renderizzati in background al salvataggio del grafo (e all'avvio) e salvati in una cache su disco (`/data/render-cache`, max 64 MB) che sopravvive ai riavvii: la riproduzione parte subito. Salvare un grafo non svuota più la cache degli altri. Le statistiche mostrano anche la cache su disco e i pre-render; l'hit rate conta come hit anche le letture da disco, mentre i pre-render in background non entrano tra le richieste né nella durata media.
- Nodi: un grafo (o un backup) si importa anche incollando il JSON con **Ctrl+V** nella finestra dei nodi.
- Nodi: corretto il nodo **Muovi** in modo *Ciclo* con velocità decimali: in alcuni frame il disegno spariva uscendo dal bordo.
- Nodi: il nodo **Muovi** è circa due volte più veloce da renderizzare (lo spostamento si calcola una volta per riga e colonna invece che per ogni pixel).

## [0.6.0] - 2026-12-12

- Nodi: nuovo nodo **Arco / Settore** (inizio e ampiezza in gradi, spessore, pieno come fetta di torta). Tutti i parametri numerici sono collegabili, per esempio per indicatori di avanzamento o spinner.
- Nodi: nuovo nodo valore **Valore**, un numero fisso (anche decimale) da collegare alle porte blu di più nodi, così lo si cambia in un solo punto.
- Palinsesto: ogni riga ha ora anche una **transizione in uscita**, con un pulsante **→** che copia quella in ingresso. Se al cambio di elemento ci sono tutte e due, l'uscita porta allo schermo spento e poi l'ingresso fa apparire l'elemento successivo; prima di una pausa che spegne o libera la board l'uscita sfuma verso lo schermo spento. Un nuovo riquadro sopra le righe imposta la stessa transizione in ingresso e/o in uscita su tutte le righe (anche nei palinsesti API). Migrazione DB automatica.
- Interfaccia: dopo un aggiornamento il browser scarica subito i file JavaScript e CSS nuovi, senza bisogno di svuotare la cache o forzare il ricaricamento.
- Nodi: l'editor occupa tutta l'altezza della finestra senza far scorrere la pagina (intestazione e margini più compatti); la guida in fondo è ora un pannello che si apre col pulsante **? Guida**.

## [0.5.0] - 2026-12-10

- Palinsesto: la board si sceglie con pulsanti grandi (icona, nome, dimensione, pallino verde se in onda) al posto del menu a tendina; ogni pulsante ha un comando **▶ Avvia / ■ Ferma** per accendere o spegnere il palinsesto di quella board senza selezionarla.
- Board: nelle impostazioni si sceglie un'icona tra 12 predefinite oppure si carica un PNG proprio (ridotto a 64×64). Migrazione DB automatica. Cambiare solo nome o icona non ferma più la trasmissione.
- Palinsesto: **Solo** è ora un test momentaneo che non salva niente nel database. Si può mettere in Solo più di una riga: vanno in onda in ciclo solo quelle, con le transizioni, anche con modifiche non salvate. Il test finisce togliendo i Solo, cambiando board o sezione o ricaricando la pagina, e la board torna com'era. Prima il Solo modificava il flag Attivo delle righe e a volte, dopo un salvataggio, restava attiva solo una riga.
- Nodo Ripetizioni: le copie non vengono più troncate quando l'ingresso esce dal bordo del display (per esempio una figura che passa oltre il bordo sinistro).

## [0.4.0] - 2026-12-08

- Editor dei nodi: il pannello dell'anteprima si ridimensiona trascinandone il bordo e si può ridurre a una striscia; larghezza e stato vengono ricordati.
- Nodi: nuovo generatore **Poligono / Stella**: poligono regolare o stella da 3 a 10 lati/punte, pieno o vuoto; raggio, lati, rotazione e rientro della stella sono collegabili.

## [0.3.0] - 2026-12-08

- Versioni: ogni pubblicazione ha un numero di versione (versionamento semantico) e un tag `vX.Y.Z` su GitHub; la versione installata è mostrata accanto al titolo ed è disponibile in `GET /api/version`.
- Editor dei nodi: il testo di aiuto descrive il Viewport attuale (qualunque sorgente, opzione Libero).
- Nodo Cerchio: ora disegna anche **ellissi**, con un secondo raggio verticale (Raggio Y, collegabile; 0 = cerchio come prima).

## [0.2.1] - 2026-12-08

- Interfaccia in inglese: tradotti anche i segnaposto e i suggerimenti dei campi di testo (es. «Filtra nodi»); screenshot inglesi del README aggiornati.
- Interfaccia in inglese: tradotti i testi rimasti in italiano: parametri e titoli dei nodi, nodi e modelli delle transizioni, fasce orarie, pausa periodica, editor bitmap, statistiche, messaggi di stato e finestre di conferma.

## [0.2.0] - 2026-12-07

- Nodo Tempo: nuova modalità **Una volta** con **ritardo**: il valore va da min a max in un periodo e poi resta fermo, per costruire movimenti in sequenza (es. prima su Y, poi su X). Il ciclo del grafo si allunga di conseguenza, anche quando il nodo è collegato attraverso Matematica.
- README: aggiunti gli screenshot dell'editor a nodi e del palinsesto (in italiano e in inglese).
- Palinsesti: ogni elemento può avere una transizione facoltativa **in ingresso**. La transizione viene eseguita tra il frame effettivamente mostrato dall'elemento precedente e il primo frame del nuovo elemento; funziona nei palinsesti ciclici e in quelli pilotati via API. Migrazione DB automatica (default nessuna transizione).
- Editor transizioni: la palette resta disponibile dopo la cancellazione di un nodo; reinserendo «Da», «A» o «Mix» vengono ripristinati automaticamente i collegamenti strutturali mancanti.
- Palinsesti: nuovo campo «Zoom» (1× / 2×) per ogni elemento (animazione, grafo, testo, orologio), anche nei palinsesti API e nell'API `/api/play` e `/api/graphs/play` (`scale`). Con 2× il contenuto viene prodotto a metà risoluzione (più veloce) e ingrandito pixel per pixel prima dell'invio: 8×8 → 16×16. Con lo zoom le copie orizzontali (Duplica) diventano automatiche. Migrazione DB automatica (default 1×).
- Bitmap a schermo intero: nuova barra in alto con il pulsante evidente «Torna alla finestra compatta» (Esc funziona anche senza aver cliccato sull'editor).
- Bitmap: frecce ◀ ▶ dei frame più grandi e colorate (grigie quando non ci sono frame precedenti/successivi); i tasti ← → funzionano anche nel nodo compatto, basta tenere il mouse sopra l'editor, e vengono ignorati mentre è aperto il popup GIF.
- Bitmap, importazione GIF con «Riempi»: l'originale diventa grande, con riquadro di ritaglio verde (maniglie agli angoli e croce al centro) trascinabile; un clic fuori dal riquadro lo centra in quel punto; i cursori restano per la regolazione fine. Il titolo del popup non viene più schiacciato quando il contenuto è alto.
- Palinsesti: **fasce orarie**. Oltre al palinsesto base, una board può avere fino a 24 fasce orarie (nome, orario dalle/alle, giorni della settimana, attiva/disattiva), ognuna con il proprio palinsesto; il cambio avviene da solo e rispetta la transizione in ingresso.
- Palinsesti: **pausa periodica** (ogni N secondi, con durata e tolleranza): la board si spegne, resta ferma sull'ultimo frame oppure viene rilasciata.
- Transizioni: nuovi grafi di tipo *transizione* (nodi «Da», «A», «Progresso» e «Mix»), con modelli pronti da cui partire.
- Grafi: **palette del grafo**, automatica o bloccata a mano, e colori liberi (#rrggbb) nei parametri colore dei nodi.
- Nodi: nuovo nodo **Linea** (X1/Y1/X2/Y2 collegabili, spessore, ripetizioni).
- Nodo Viewport: accetta come sorgente qualunque generatore o modificatore, disegnato su una tela propria (larghezza e altezza impostabili, automatiche = 4× il display); opzione **Libero** per X/Y negativi e finestra oltre i bordi.
- Editor dei nodi: la tela si estende anche sopra e a sinistra dell'origine; la vista scorre da sola trascinando vicino ai bordi; **selezione multipla** (Maiusc/Ctrl + clic o rettangolo) con spostamento di gruppo; scorciatoie Ctrl+A, Canc, Ctrl+D, Esc, Ctrl+S.
- Editor dei nodi: il menu dei grafi ha la ricerca, i grafi recenti in cima e la data dell'ultima modifica.
- Interfaccia in inglese: i riepiloghi dei nodi nel nodo Uscita sono tradotti.
- Export pubblico: `compose.yml` e `.env.example` includono `PLAYLIST_API_TOKEN`; aggiunto `compose.local.example.yml`.

## [0.1.0] - 2026-11-26

- Bitmap: zoom (rotella sul punto, pulsanti −/+, tasti +/−/0, fino a 32×) e spostamento della vista (strumento ✋, tasto centrale/destro o Spazio+trascina); l'area di disegno a schermo intero ora occupa tutto lo spazio disponibile e viene ridisegnata nitida alla risoluzione dello schermo.
- Bitmap: esportazione GIF animata (pulsante «⇩ GIF») con tutti i frame, durate per frame, loop infinito e ingrandimento a scelta; i punti spenti sono neri.
- Bitmap: con la gomma attiva, cliccando su un pixel spento si torna automaticamente al pennello (simmetrico al passaggio alla gomma cliccando su un pixel acceso).
- Bitmap, importazione GIF: il popup ora sta sopra l'editor a schermo intero, è scorrevole (altezza limitata allo schermo) e i pulsanti Annulla/Importa restano sempre visibili in fondo.
- Bitmap, importazione GIF: logica di ritaglio resa esplicita: sull'originale compare il riquadro verde della parte che resta (trascinabile), i cursori sono attivi solo con «Riempi» e spiegano cosa fanno; l'anteprima si aggiorna da sola (elabora solo il primo frame).
- Bitmap: frecce ← → della tastiera per passare da un frame all'altro (anche a schermo intero); le frecce ‹ › non vengono più tagliate quando i frame sono molti.
- Bitmap: cliccando su un pixel acceso lo si cancella e lo strumento passa automaticamente alla gomma.
- Bitmap: aggiunto annullamento Ctrl+Z con cronologia fino a 20 operazioni, incluse pennellate, forme, ridimensionamento e gestione dei frame; disponibile anche il pulsante Annulla.


- Expanded the Bitmap graph node to editable 1×1–128×128 full-colour pixel art, with blank frames by default.
- Added continuous pointer drawing/erasing, line/circle/rectangle/triangle tools, up to five animated frames, and adjacent-frame onion skin.
- Preserved compatibility with legacy 8×8 bitmap data.

### Added
- Text node can bind its `text` input to a numeric value source.
- Node editor palette redesigned in a Node-RED style, with a search field, collapsible categories, colored node blocks, icons and visible connection ports; nodes can be clicked or dragged onto the canvas.
- Global numeric External Input nodes, fed through authenticated REST endpoints and kept in RAM only.
- Live editor preview and active-board re-rendering when external values change or expire; dynamic graphs bypass render cache.

### Changed
- External input updates re-render from the current animation frame phase instead of jumping back to frame zero.

### Bug Fixes

- Palinsesto (7f486ca)
- 1° play palinsesto (8c8047d)
- Test (bf71721)
- Update container path and file modification time in sync script (1f3531f)
- Collegamento nodo (2cedf21)
- Nodo random ok (bc02c17)
- Modificata la logica di valutazione per il nodo casuale (f5d14e6)
- Ultimo push collegato a pixanim per invio (87572ae)
- Colore32 (32ae16e)
- Clear Stats (b8fec52)

### Features

- La Viewport può ritagliare anche le animazioni PixelAnim, oltre ai grafi incorporati.

- Aggiunto il nodo Viewport con coordinate X/Y bindabili per ritagliare dinamicamente grafi di dimensioni maggiori.

- Enhance device management with color settings and palette support (217f3f3)
- Aggiunto effetto pausa nel palinsesto (bfe3579)
- Aggiunta opzione per partenza automatica (627a6de)
- Gestione avvio automatico (390999f)
- Add nodes view for algorithmic animations and graph management (46a02f1)
- Aggiunti nodi palinsesto (6563616)
- Possibilità di disattivare una riga nel palinsesto (8a3cff2)
- Implement zoom and pan functionality for the canvas (ab4b66e)
- Add auto_duration field to playlist items and enhance UI (76ca53c)
- Aggiunto scroll (34b2a02)
- Nodo orologio OK (b7c2145)
- Nodi gradiente, tempo (dbd4337)
- Enhance node interaction and time evaluation functionality (887eb9b)
- Aggiunta supporto per nodi di ripetizione e miglioramenti all'interfaccia utente (ac7fd70)
- Aggiunta supporto per nodi combinatori e coloratori, miglioramenti all'interfaccia utente (c5478e0)
- Primi palinsesti creati (abf8ce5)
- Aggiunta funzionalità di duplicazione nodo e miglioramenti all'interfaccia utente (eac80b7)
- Aggiunta nuovi nodi di trasformazione e miglioramenti all'interfaccia utente (4eb4ba1)
- Monitor animazioni (bef5787)
- Aggiunti monitor (574146b)
- Migliorata la grafica delle schede monitor e aggiunta funzione per disegnare LED (09062b4)
- Cerchi (9a96dae)
- Aggiunta nuove funzionalità per la gestione dei nodi, inclusi blink, move, rotate, scale e trail (b78998b)
- Matrice su 2432, ma si riavvia (d47fab6)
- Nodo larghezza (0e65813)
- Aggiunta funzionalità di importazione/esportazione per i grafi in formato JSON (eca7473)
- Aggiornamento del README.md con nuove funzionalità e miglioramenti, inclusa la descrizione dettagliata del palinsesto, dei requisiti e delle modalità di utilizzo. Aggiunta la sezione per l'importazione/esportazione dei grafi in JSON e chiarimenti sul funzionamento del sistema. (33d8f95)
- Nodi di nodi, ma molto CPU intenso... (b193d6b)
- Gestione cache animazioni (46c5ec2)
- Statistiche (63cbee9)
- Statistiche dashboard, ma ko (4fe1a8b)
- Aggiunta endpoint per svuotare errori nelle statistiche e aggiornamento della vista delle statistiche (b1b3c9a)
- Nodi algoritmici (3c43e02)
- Nodi algoritmici hanno le variabili in e out (07431bb)



### Added
- Bitmap GIF import with all animation frames (up to 1000), transparency mapped to empty pixels, and colors matched to the active 16-color palette.
- GIF frames are proportionally reduced only when needed to fit the Bitmap 128×128 limit; original frame delays are retained.
- Bitmap timeline supports IN/OUT temporal trimming and per-frame duration editing; animation playback honors individual frame durations.

### Bitmap animation editor improvements
- Added a focused full-screen Bitmap animation workspace.
- Replaced the long frame-button list with a compact neighboring-frame strip centered on the active frame.
- Added redo alongside undo, with a shared 50-step snapshot history; frame deletion is undoable and redoable.
- Added Ctrl+Y and Ctrl+Shift+Z shortcuts for redo (Ctrl/Cmd+Z for undo).
