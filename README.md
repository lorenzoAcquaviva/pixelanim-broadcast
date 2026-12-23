# PixelAnim Broadcast

Scheduling and real-time broadcasting for **ESPHome LED boards** (8×8, 16×16, 32×8, 32×16 and 32×32 matrices, monochrome or full-colour).

Broadcast does not create animations itself or store them in the boards' RAM: it **reads them from PixelAnim**, arranges them into a *playlist* (a loop of scheduled items), and **streams them** to the boards, together with text, a clock, pauses and animations generated using **node graphs**.

- Per-board playlists: animations, text, clock, pauses and graphs
- Urgent messages from other systems (n8n, Home Assistant, scripts), with priority over the playlist
- Node editor for algorithmic animations (time, randomness, text width, mathematics, etc.)
- Monitor showing what each board is displaying
- Automatic playlist start when the application starts
- JSON import/export for graphs and export as animated GIF
- Sign-in with username and password, user management from Settings
- **Home Assistant** sensor values in graphs (temperature, weather, states), with credentials for external sources kept on the server

🌐 **[PixelAnim Broadcast website](https://www.lorenzoacquaviva.it/pixelanim-broadcast/en/)**: getting-started guide, a gallery of graphs to copy and paste into the editor, and an example ESPHome firmware for a 32×8 matrix.

[🇮🇹 Leggi in italiano](README.it.md)

![Node editor with the Plasma graph and the colour preview](docs/screenshots/en/nodi-plasma.png)

---

## How it works

```
┌────────────┐  HTTP: animation and frame list    ┌────────────────────┐
│  PixelAnim │◄───────────────────────────────────│  PixelAnim         │
│  (:9900)   │                                    │  Broadcast (:9910) │
└────────────┘                                    │                    │
┌────────────┐  Native ESPHome API (noise, :6053) │  SQLite (/data)    │
│ LED board  │◄───────────────────────────────────│                    │
└────────────┘                                    └─────────▲──────────┘
                                                            │  browser / n8n / curl
                                                        UI + REST API
```

Broadcast only reads animations from PixelAnim; it sends frames **directly to the boards**, using a dedicated process that keeps them on time even while the application is busy. Graphs, text and the clock therefore stay on air even when PixelAnim is off. Boards are configured in Broadcast (IP address or hostname, port, `noise_psk` key, dimensions, colour and rotation) and must be reachable from the container on the ESPHome API port (6053).

---

## Requirements

- Python 3.12+ (uses `zoneinfo`, Pydantic v2 and `math.lcm`)
- A **PixelAnim** instance reachable over the network
- One or more ESPHome boards running compatible firmware (streaming services) and configured with the `noise_psk` key
- Firmware-supported dimensions: **8×8, 32×8, 16×16, 32×16, 32×32** (see `FIRMWARE_DIMS` in `core.py`)

Python dependencies: `fastapi`, `uvicorn`, `httpx`, `aioesphomeapi`, `websockets`, `pydantic`, `tzdata`.

---

## Project structure

The [architecture diagram](docs/architettura.png) (also as [PDF](docs/architettura.pdf), in Italian) shows how data flows from the sources to the boards.

```
.
├── main.py              # FastAPI application entry point
├── api.py               # REST endpoints
├── core.py              # renderer, graphs and playlist management
├── database.py          # SQLite database access
├── fonts.py             # pixel fonts created in the Fonts tab
├── esp_client.py        # commands to the sending process
├── esp_stream.py        # process that sends frames to the boards
├── backup.py            # automatic database backup to FTP/FTPS or SFTP
├── credentials.py       # credentials for external sources (data/credentials.json)
├── VERSION              # installed version (see CHANGELOG.md)
├── static/
│   ├── index.html       # web interface
│   ├── app.js           # frontend logic
│   ├── i18n.js          # language management
│   ├── i18n/
│   │   ├── it.json      # Italian
│   │   └── en.json      # English
│   ├── style.css
│   └── favicon.svg
├── data/                # persistent data, excluded from Git
├── Dockerfile
├── compose.yml
└── requirements.txt
```

`main.py` starts FastAPI and serves the `static/` directory. No frontend build step is required.

---

## Installation

### Docker (recommended)

Clone the repository, create the local configuration file and start the service:

```bash
git clone https://github.com/lorenzoAcquaviva/pixelanim-broadcast.git
cd pixelanim-broadcast
cp .env.example .env
docker compose up -d --build
```

The service exposes port `9910`. In `.env`, set `PIXELANIM_URL` to the HTTP address of the PixelAnim backend.

Example with the backend running on another LAN server:

```dotenv
PIXELANIM_URL=http://192.168.1.50:9900
```

The backend must be reachable and resolvable **from inside the Broadcast container**, not just from the browser or the computer used to open the page.

Persistent data (database and logs) is stored in `./data`, which must not be published in the repository.

#### Running behind Traefik or another reverse proxy

Do not edit the main Compose file to add personal domains or middleware. Create a local override, excluded from Git:

```bash
cp compose.local.example.yml compose.local.yml
```

Customize `compose.local.yml`, then start the service using both files:

```bash
docker compose -f compose.yml -f compose.local.yml up -d --build
```

`compose.local.yml` is excluded by `.gitignore`: it should contain only settings specific to your installation.

### Without Docker

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install fastapi "uvicorn[standard]" httpx websockets pydantic tzdata
export DEVICES_DB=./data/devices.db
export PIXELANIM_URL=http://localhost:9900
export INPUT_API_TOKEN="$(openssl rand -hex 32)"
uvicorn main:app --host 0.0.0.0 --port 9910
```

Open `http://localhost:9910`.

---

## Global external inputs

The **External input** node reads a numeric value shared by all graphs and devices. It can be connected to numeric blue ports, including `in1` and `in2` on Algorithm nodes. A graph stores only the key, fallback value, and timeout. Values received through the API live in RAM only and are cleared when Broadcast restarts.

Set `INPUT_API_TOKEN` in `.env` to a long random secret (generate one with `openssl rand -hex 32`). If empty, write endpoints are disabled. Export the same token in your shell before using the `curl` examples. Updates require `Authorization: Bearer <token>`.

Single value:

```bash
curl -X POST http://localhost:9910/api/inputs/room_temperature \
  -H "Authorization: Bearer $INPUT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value":23.5}'
```

Batch update:

```bash
curl -X POST http://localhost:9910/api/inputs \
  -H "Authorization: Bearer $INPUT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"room_temperature":23.5,"humidity":62,"brightness":80}'
```

`GET /api/inputs` returns input keys, update timestamps and the registry revision (not the numeric values). Keys may contain letters, digits, `_`, `.`, `:` and `-`. Values must be finite numbers between -1,000,000 and 1,000,000. The registry supports up to 256 keys and 100 values per request.

The node timeout is configurable; `0` means no expiry. When a value expires, the node uses its fallback value. The editor preview polls for updates, and active boards re-render when a value changes or expires while preserving the animation's current frame phase instead of jumping back to frame zero. Graphs using external inputs bypass the render cache.

## Home Assistant and credentials

The **Home Assistant** node reads the state of an entity (a sensor, the weather, a door…) and brings it into the graph as a number, to connect to blue ports like an External input: for example to write the temperature with a Text node, or to pick an icon with an If node.

1. In **⚙ Settings → Credentials** create a credential of type **Home Assistant**: address (for example `http://homeassistant.local:8123`) and a **long-lived access token** (in Home Assistant: your profile → Security → Long-lived access tokens). **Test** checks that the connection works.
2. In the editor add the **Home Assistant** node (value nodes group), choose the **Connection** and type the **Entity**: the field suggests Home Assistant's entities with their name and current state.
3. Optional: **Attribute** reads an attribute instead of the state (for example `temperature` of `weather.home`; the field suggests the entity's numeric attributes); **Text → number** converts text states, for example `sunny=1, cloudy=2, rainy=3` for the weather (separated by commas, with a dot for decimals). `on`/`off` and similar states (`home`/`not_home`, `open`/`closed`) already become 1 and 0.
4. **Refresh every (s)** sets how often the value is read (10 to 3600 seconds, 60 by default). Below the fields the node shows the last value read and its time, or the error (invalid token, entity not found, non-numeric state…).

Broadcast queries Home Assistant from the server, and only for the nodes that need it: those in a graph open in the editor or playing on a board (reading stops 15 minutes after the last use). When the value changes, the preview and the boards update as with External inputs; if it does not change nothing is redrawn. If Home Assistant does not answer, the node keeps the last value for 3 readings (at least 5 minutes), then falls back to its **Default value**.

**Credentials** can also be of type *HTTP API* (address, header and token), *Database* or *Other*: for now only the Home Assistant node uses them, the others are ready for future sources. *FTP / FTPS* and *SFTP* credentials are used by the [database backup](#database-backup). Tokens and passwords are stored on the server in `data/credentials.json` (permissions 600, excluded from Git and from database backups) and are never sent back to the browser: when editing, the field stays empty and, if you leave it empty, the secret is kept. Only administrators can see and edit credentials.

## Database backup

Broadcast can upload a copy of its database (`devices.db`: boards, playlists, graphs, settings) to an **FTP/FTPS** or **SFTP** server on its own.

1. In **⚙ Settings → Credentials** create an **FTP / FTPS** or **SFTP** credential. Write the server as `host` or `host:port`, then the user name and password.
   - **FTP**: tick **Use FTPS** if the server supports it, so the password and the data are encrypted. The certificate is verified unless you untick the option.
   - **SFTP**: instead of a password you can use **Import key…** and choose your private key file (Ed25519, ECDSA or RSA, OpenSSH or PEM format). If the key is protected by a passphrase, write it in the password field. On the first connection Broadcast stores the **server fingerprint** (`SHA256:…`, as shown by `ssh` and `ssh-keyscan -p PORT HOST | ssh-keygen -lf -`) and checks it on the following ones: if it changes, the backup stops with an error until you update or clear it in the credential.
   - **Test** checks the login: for SFTP it is also when the fingerprint gets stored.
2. In **⚙ Settings → Database backup** choose the **Destination**, how often to **check** whether the database has changed (5 minutes to 1 day), the **Remote folder** (relative to the user's initial folder, or absolute if it starts with `/`; it is created if missing) and how many **copies to keep** (0 = all).

At each check Broadcast makes a consistent copy of the database and compares it with the last uploaded one: if the content is the same nothing is sent, otherwise it uploads `devices-YYYYMMDD-HHMMSS.db` (first with a `.part` suffix, renamed when the upload is complete) and deletes the oldest copies beyond the number to keep. Changing the destination or the folder also triggers an upload. **Back up now** uploads a copy right away even if the database has not changed. Below the fields you can see the time of the last upload, of the last check and the last error, if any, which also goes to the log. If an upload fails, it is retried at the next check.

The credentials file (`data/credentials.json`) is not part of the backup, so it never leaves the server: after a restore the credentials must be created again. To restore, stop the container and put the downloaded copy in place of `data/devices.db`.

## Configuration

All settings are controlled through environment variables:

| Variable | Default | Description |
|---|---|---|
| `PIXELANIM_URL` | Required | HTTP address of the PixelAnim backend, reachable from the Broadcast container |
| `INPUT_API_TOKEN` | empty (write API disabled) | Bearer token required to update global external inputs |
| `PLAYLIST_API_TOKEN` | empty (API disabled) | Bearer token required to activate API playlists |
| `ADMIN_USERNAME` · `ADMIN_PASSWORD` | empty | If set and no user exists yet, this administrator is created at startup (see *Users and sign-in*) |
| `SESSION_TTL_DAYS` | `30` | Days of inactivity after which a session expires and you must sign in again |
| `STREAM_SERVICE` · `COLOR_SERVICE` · `STOP_SERVICE` | `mostra_frame` · `mostra_frame_colore` · `ferma_stream` | Action names in the board firmware; change them only if your firmware uses different ones |
| `ACK_TIMEOUT` | `2.0` | Seconds to wait for a frame to be confirmed (with *Frame delivery confirmation*) |
| `STREAM_VIA_PIXELANIM` | `0` | Temporary: with `1`, frames go through the PixelAnim WebSocket, as in previous versions |
| `PIXELANIM_WS` | derived from `PIXELANIM_URL` + `/api/esp/stream` | Address of that WebSocket; only used with `STREAM_VIA_PIXELANIM=1` |
| `DEVICES_DB` | `/data/devices.db` | SQLite database path |
| `TZ` | `Europe/Rome` | Time zone used by the clock |
| `BROADCAST_PORT` | `9910` | Port published on the Docker host |
| `RENDER_WORKERS` | `2` | Number of rendering worker processes |
| `RENDER_MP_METHOD` | `fork` | Multiprocessing method |
| `RENDER_CACHE_DISABLED` | `0` | Set to `1` to disable the render cache |
| `RENDER_RESULT_MAX` | `8` | Maximum number of results in the cache |
| `RENDER_RESULT_MAX_FRAMES` | `24000` | Total frame limit in the cache (a 32×32 frame counts as 4) |
| `PALETTE_CACHE_TTL` | `30` | Palette cache lifetime, in seconds |
| `LOG_FILE` | `/data/pixelanim.log` | Log file path |

The database stores boards, playlists, graphs and settings (palette). Mount `/data` as a volume to preserve them.

**Render cache.** Graph results are kept in RAM (`RENDER_RESULT_MAX`) and, for static graphs (no clock, external inputs, PixelAnim animations or transitions), also on disk in `/data/render-cache` (up to 64 MB; beyond that the least recently used are removed). The disk cache survives restarts and can be deleted at any time. When a graph is saved, and at startup, Broadcast pre-renders in the background the static graphs used in playlists, with each row's size and FPS, so playback starts without waiting. The cache key also covers embedded graphs: editing one no longer empties the cache for the others.

### Users and sign-in

Pages and APIs require signing in with a username and password. On **first start**, if no user exists, the sign-in page asks you to create the **administrator** (alternatively, the `ADMIN_USERNAME`/`ADMIN_PASSWORD` pair creates it at startup). Until the administrator has been created, anyone who can reach the page can do it: create it right after installing.

- **⚙ Settings → My account**: change your own password (your other sessions are closed).
- **⚙ Settings → Credentials** (administrators only): access to external sources such as Home Assistant (see [Home Assistant and credentials](#home-assistant-and-credentials)).
- **⚙ Settings → Users** (administrators only): create, edit, disable and delete users and reset their passwords. At least one active administrator must always remain; you cannot disable or delete your own user.
- For now there is a single role, **Administrator**, with full access.
- **Sign out**, top right, ends the session. A session lasts `SESSION_TTL_DAYS` days from its last use.
- Passwords are stored with scrypt; the session is an `HttpOnly` cookie (`Secure` when the page is served over HTTPS, also behind a proxy with `X-Forwarded-Proto`). After 5 failed attempts in 10 minutes (per IP or per username) sign-in is temporarily blocked.
- Still reachable **without signing in**, for external systems: `POST /api/inputs` and `POST /api/inputs/{key}` (with `INPUT_API_TOKEN`), `POST /api/api-playlists/{id}/activate` (with `PLAYLIST_API_TOKEN`) and `POST /api/message` (open, as before).

Forgotten password with a single administrator: stop the container and delete the users from the database (`sqlite3 data/devices.db "DELETE FROM users; DELETE FROM sessions;"`); on restart the sign-in page asks again to create the administrator.

> **Security.** The database stores the boards' `noise_psk` keys: protect the `/data` directory. If you expose the app outside your LAN, use HTTPS (for example behind Traefik) so passwords and cookies do not travel in clear text.

---

## Usage

The page has four sections in the top navigation:

| Section | Purpose |
|---|---|
| **⚙ Settings** | Configure boards (name, IP address or hostname, port, `noise_psk`, dimensions, colour, 180° rotation) and the 16-colour palette |
| **☰ Playlist** | Build the item loop for each board, with start/stop and automatic start |
| **◈ Nodes** | Graph editor for algorithmic animations |
| **📺 Monitor** | Preview what each board is displaying |

From the main page you can also play a PixelAnim animation directly on a board (colour, brightness, FPS, loop and horizontal repeat).

### Boards

- Address: an IP address **or** hostname (e.g. `ledboard.local`).
- Colour: colour boards use the **16-colour palette** (editable in Settings); monochrome boards use a single colour plus brightness.
- 180° rotation: for boards mounted upside down.
- Icon: one of 12 built-in icons (matrix, home, living room, bedroom, kitchen, office, shop window, garden, kids' room, heart, music, clock) or your own PNG, scaled down to 64×64. Changing only the name or icon does not interrupt streaming.

Default palette: `#000000 #ff6b2b #ff2d2d #ffd21f #39ff14 #00e5c8 #2f8bff #3a3aff #a855f7 #ff3aa8 #ffffff #ff9d2e #9dff2e #8a5a2b #7a7a7a #1d4d2b`.

### Playlist

Each board has its own playlist (up to **100 items**), played in a loop. Pick the board with the **buttons** at the top (icon, name, size); a green dot marks boards that are on air, and the **▶ Start / ■ Stop** control under each button starts or stops that board's playlist without selecting it (for the selected board, unsaved changes are saved first).

<img src="docs/screenshots/en/palinsesto.png" width="720" alt="Playlist of the NEON board">

Available item types:

| Type | Content |
|---|---|
| **Animation** | A PixelAnim animation (including horizontal repeat) |
| **Text** | Static or scrolling text (max. 120 characters) |
| **Clock** | Current time |
| **Pause** | Stops the animation for the configured duration (see below) |
| **Graph** | A saved node graph |

Common parameters: duration (1 s – 24 h), FPS (1–30), colour, brightness (1–100), rotation, palette usage, automatic duration based on content, and the **Enabled** flag to temporarily skip an item without deleting it.

**Transitions:** every row (except pauses) has an **incoming** and an **outgoing transition**, chosen from the transitions made in the node editor. The **→** button between the two menus copies the incoming one onto the outgoing one. When items change, the **incoming** transition of the next item decides: with *None* as incoming transition the item starts without a transition, even if the item that ends has an outgoing one (useful with shuffle, where you cannot know which item comes before). With only the incoming transition the board goes straight from one item to the other with it; with both, the outgoing transition first takes the ending item to a blank board, then the incoming transition brings in the next one. Before a *Screen off* or *Release the board* pause, the outgoing transition fades to a blank board. The **For all rows** box above the list sets the same incoming or outgoing transition on every row, and **subpixel** on every Graph row, at once (it shows *Mixed* when the rows differ); API playlists have it too.

**Subpixel (smooth motion):** on Graph rows, when something moves by fractions of a pixel per frame (**Time** nodes linked to X/Y, **Move** with decimal speeds, **Rotate**, **Scale**), the neighbouring LEDs light up at partial brightness instead of the image jumping a whole pixel. Each frame is the average of 4 sub-frames computed at intermediate instants, so rendering costs about 2–4 times as much; blinking, bitmap frames, random values and Algorithmic scripts stay sharp. Colours drawn by the nodes stay exact and the blends use the remaining slots of the 16-colour palette. It works on **colour boards** only (on monochrome boards LEDs are just on or off) and changes nothing in graphs without motion.

**Unreachable board:** if a board stops answering on the network (switched off, out of Wi-Fi range, rebooting), Broadcast pauses its playlist: it no longer sends or prepares anything and tries to reconnect once a minute. The board's tile shows an orange dot and the playlist status says when the next attempt is due. As soon as the board answers, the playlist restarts from the beginning (from the **Start** item, if there is one). A wrong key or a firmware without the right actions does not count as an unreachable board: it is still reported as an error.

**Start and overlay:** two optional flags; at most one row per playlist can have each of them (the same row can have both).

- **Start**: the playlist begins with that item, when it is started and when the time slot changes, even with random playback. The loop then continues in list order. **After start** selects whether the item *Stays in the loop* with the others or *Never comes back*: then it plays only at start and when the time slot changes, like an opening theme (if it is the only active item, it repeats anyway).
- **Overlay**: the item leaves the loop and stays on top of all the others, transitions included; its unlit pixels are transparent. **Overlay visible** can be *Always*, *For the duration (s)* of the row or *One cycle* (the whole animation or text scroll, once; still content such as a short text or the clock uses the duration). In the last two cases **Overlay appears** selects *Only at start* or *On every item*. The position in the list does not matter.
- **Start + Overlay** on the same row: the item opens the playlist on its own, for its duration, then stays on top of the others.

The two images share the board's 15 colours: if together they have more, the closest ones are merged. On monochrome boards the overlay takes the colour of the item below. The overlay does not cover urgent messages, is not shown during a `release` pause and is not available with `STREAM_VIA_PIXELANIM=1`. If it is the only active item, it plays normally.

The **Solo** button is for a quick test: the rows in Solo (more than one is fine, unsaved changes included) go on air right away, looping on the board with their transitions, in place of the playlist. Nothing is saved: removing every Solo, switching board or section, or reloading the page ends the test and the board goes back to how it was (if the playlist was on air it restarts, otherwise the board stays stopped). If the page closes without notice, the test expires by itself after 15 seconds. **▶ Start** and **■ Stop** end the test.

**Pause modes:**

- `hold` – hold the last frame
- `blank` – turn the display off
- `release` – release the board (close the connection)

Other features:

- **Automatic start**: configure each board to start its playlist when Broadcast starts.
- **Random playback**: every active item is shown, in shuffled order, before any of them repeats; the list is then reshuffled.
- **Import from another board**: copy a board's playlist to another board (replace or append).

### Frame delivery confirmation (experimental)

The **Frame delivery confirmation** option, in each board's playlist, selects how frames are sent. It can be changed while the board is streaming, to compare the two modes:

- **Off** (default): frames leave at a fixed pace, without waiting. If the network slows down they are not lost, but they queue up and arrive late, all at once.
- **On**: frames are sent one at a time, waiting for the board to reply; frames that expire meanwhile are skipped, so the animation stays on time. If the board does not reply within `ACK_TIMEOUT` (2 s) the connection is reopened.

The **Statistics** page, under *Streaming to boards*, shows for each connected board the actual FPS, the confirmed, skipped, rejected and unanswered frames, and the reply times (also in `streams`, inside `GET /api/stats`, and in `stream`, inside `GET /api/playlists/status`). A confirmation means the board received and accepted the frame, not that the LEDs displayed it. It requires ESPHome 2025.12 or later with `supports_response` and `api.respond` on the `mostra_frame` / `mostra_frame_colore` actions; otherwise streaming works as with the option off, and the page says so.

### Urgent messages (n8n, Home Assistant, scripts)

`POST /api/message` queues scrolling text on a board with **priority over the playlist**: the message is played as soon as possible, then the playlist resumes. The queue holds up to 20 messages per board (otherwise HTTP 429 is returned).

```bash
curl -X POST http://localhost:9910/api/message \
  -H 'Content-Type: application/json' \
  -d '{"device": "Living room", "text": "Doorbell!", "repeat": 2, "color": "#ff2d2d"}'
```

| Field | Default | Notes |
|---|---|---|
| `device` | – | Board **id** or **name** (case-insensitive) |
| `text` | – | 1–200 characters |
| `duration` | calculated | Seconds (1–3600); if omitted, depends on text length, `repeat` and `fps` |
| `repeat` | `1` | Number of scroll repetitions (1–20) |
| `fps` | `10` | 1–30 |
| `color` | `#ffffff` | Hexadecimal `#rrggbb` |
| `brightness` | `100` | 1–100 |
| `rotate` | board setting | `true`/`false` |

In n8n, use an **HTTP Request** node (POST, JSON body) targeting this endpoint.

---

## Node editor

With **◈ Nodes**, you can create animations generated by a graph. Each graph is saved under its own name and can then be used as a **Graph** item in a playlist. A fixed preview is shown on the right, with board size and FPS selection.

![Graph with a Text and a Rectangle animated with keyframes, and the timeline](docs/screenshots/en/nodi-testo.png)

The **Viewport** node takes a source larger than the display and crops a window matching the current output size. The source can be a saved Graph, an Animation, a Bitmap or **any generator or modifier** (Line, Text, Pixel, Repeat…): in that case the Viewport draws it on its own canvas, set with **Canvas width** and **Canvas height** (0 = automatic: 4 times the display width and 4 times its height, so X and Y always have room to move; items are positioned in canvas coordinates). For example, text placed at X=40 on a 32-column display becomes visible by moving the window. Increasing Y moves the window down, so the content moves up. With the **Free** option (on by default in new nodes) the window can go past the edges of the source: X and Y can be negative and areas outside the source stay blank; without it, values stay within the source bounds (the behaviour of existing graphs). Its **X** and **Y** coordinates can be bound to value nodes (Time, Random, Math or Algorithmic outputs), so a larger graph (for example 16×16 or 32×8) can scroll dynamically across a smaller board.

### Navigation and layout

- The left palette groups nodes into collapsible categories. Click a node to add it, or drag it onto the canvas to choose its position.
- Drag the background to pan; use the **mouse wheel** to zoom (the dotted background helps indicate scale). The canvas also extends above and to the left of the origin (X from −3000 to 6000, Y from −2000 to 4000), so there is room for nodes in every direction.
- When you drag a node (or a selection) near the edge, the view **scrolls automatically**.
- On wide screens the editor fills the whole window height, with no page scrolling. The quick help (controls and port meanings) opens with the **? Help** button in the top bar and closes with **×** or **Esc**.
- **Multiple selection**: Shift/Ctrl + click on a node header adds it to or removes it from the selection; Shift/Ctrl + drag on the background draws a selection rectangle. Dragging a selected node moves the whole group. Clicking the background clears the selection.
- **Shortcuts**: Ctrl+A selects everything, Del deletes the selected nodes, Ctrl+D duplicates them (keeping the links between them), Esc clears the selection, Ctrl+S saves the graph, **Ctrl+Z** undoes the last change and **Ctrl+Y** (or Ctrl+Shift+Z) redoes it (up to 100 steps, reset when another graph is opened; over the pixel art editor they apply to the pixels).
- The graph menu has a **search** box (several words, accent-insensitive), lists **recent** graphs at the top and shows the last-modified date; use ↑/↓ and Enter to navigate.
- The 🗄 icon next to each name **archives** the graph or transition (test graphs, for instance): it disappears from the menu, from playlists and from the Graph node, and is kept in the **Archive** menu next to it, where it can be opened or restored with ↩. Playlists and graphs already using it keep playing it; their selectors show it as “(archived)”.
- The preview **size** (8×8, 16×16, 32×8, 32×16, 32×32) is saved with the graph and restored when you reopen it. It is not a constraint: change it whenever you like, and the graph works on any board. Graphs saved earlier store it the next time you save them.
- **⌖ Frame all** displays all nodes.
- The **preview** panel on the right can be widened or narrowed by dragging its left edge (double-click: default width); **»** collapses it to a thin strip to give the graph more room, **«** opens it again.
- Each node can be **collapsed** (▾/▸), **renamed** (double-click its header or use ✎), **duplicated** (⧉) and **deleted** (✕). **Collapse/Expand** applies to all nodes.

### Connections

| Port | Colour | What it does |
|---|---|---|
| Node output → graph **Output** | green | The node is drawn. Layer order (bottom to top) is changed in the list inside the Output node |
| Output → modifier input | orange | The modifier operates on that node |
| Value node → a parameter's **blue port** | dashed blue | The parameter follows the value (read-only field showing the live value) |

Double-click a port to disconnect it: on an input it removes its connection, on an output every connection starting there (a double-click never creates connections). Connections that create **loops** are rejected.

### Drawing nodes

| Node | Main parameters |
|---|---|
| **Pixel** | X, Y, repetitions (N.x/N.y, Δx/Δy), colour |
| **Line** | X1, Y1, X2, Y2 (all bindable), thickness, repetitions, colour |
| **Rectangle** | X, Y, width, height, filled, repetitions, colour |
| **Gradient** | X, Y, width, height, direction, two colours, repetitions |
| **8×8 Bitmap** | X, Y, scale (1–16), 8×8 drawing, colour |
| **Polygon / Star** | Shape (regular polygon or star), X, Y (centre), radius, sides or points (3–10), rotation in degrees, star inner radius (% of the radius), filled, colour; all but shape and colour can be bound (e.g. Time on rotation to spin it) |
| **Circle / Ellipse** | X, Y, radius X, radius Y (0 = circle), filled, colour; both radii can be bound |
| **Arc / Sector** | X, Y (centre), radius, start and sweep in degrees (0° at the top, clockwise; 360° = full ring), inward thickness, filled (sector, i.e. a pie slice), colour; all but filled and colour can be bound (e.g. Time on the sweep for a progress indicator, on the start for a spinner) |
| **Gauge** | Dial gauge: X, Y, width, height of the box holding the full circle (the pivot is at its centre; with odd sizes it falls exactly on a pixel), start and end angle in degrees (0° at the top, clockwise; an end smaller than the start runs counterclockwise), minimum, maximum and current value (decimals allowed; out-of-range values stop at the end of the scale), indicator (line, arrow, dot, tick on the edge, filled arc) with length in % of the radius and thickness, arc shown or hidden and its thickness, arc and indicator colours; all numeric fields can be bound (e.g. Home Assistant on the current value) |
| **Text** | text (static or bound to a numeric value), static/scrolling, alignment, font (5×7, 3×5 digits only, or one from the [Fonts tab](#fonts)), X, Y, colour |
| **Time** | HH:MM, hours, minutes, seconds, HH:MM:SS or alternating hours/minutes; 5×7, 3×5 or a font from the [Fonts tab](#fonts) (digits and colon taken from the font); blinking colon; X, Y, colour |
| **Graph** | Embeds **another saved graph** (see below): graph, size, X, Y, colours or monochrome |
| **Animation** | Inserts a **PixelAnim animation** (see below): animation, X, Y, colours or monochrome, slowdown |

### Embedding a graph inside another graph

The **Graph** node inserts an already-saved graph as if it were an animated image, which can be positioned wherever you like. For example, on a 32×8 board you can place an 8×8 graph on the left and scrolling text beside it.

- **Saved graph**: selects the graph to embed (the graph currently being edited is not listed).
- **Graph size**: the size at which it is drawn (8×8, 16×8, 32×8, 8×16, 16×16, 32×16, 32×32). Choose the size it was designed for.
- **X / Y**: top-left corner; these have **blue ports**, so they can be controlled by Time, Random, Width or Math nodes. Anything outside the board is clipped.
- **Colours**: *Graph colours* preserves the embedded graph's palette; *Monochrome* colours every lit pixel with the **colour selected** in the node.
- Runs at the same FPS as the graph containing it and **loops**: the containing graph's cycle duration accounts for the embedded graph's duration. Like other drawing nodes, it can be combined with modifiers (Move, Rotate, Blink, etc.), respects the FROM/TO interval and can be measured by the **Width** node (*Lit pixels* = lit pixels in the frame, *Bounding box* = width of the selected size).
- Uses the **saved version** of the embedded graph: save it after editing to see the changes. If the embedded graph contains a clock, it continues to update in the playlist.
- Up to **3 nesting levels** are supported. A graph cannot embed itself, even indirectly through other graphs; saving is rejected. A graph embedded in other graphs cannot be deleted while in use (the error lists which graphs reference it).

### PixelAnim animation inside a graph

The **Animation** node inserts a PixelAnim animation into the graph, for example to place it on the left of a 32×8 board and scroll text on the right.

- **PixelAnim animation**: the list comes from PixelAnim. The animation's dimensions and frames are used.
- **X / Y**: top-left corner, with **blue ports** (can be bound). Anything outside the board is clipped.
- **Colours**: *Palette colours* preserves the animation's colour indexes (monochrome animations use palette colour 1); *Monochrome* colours every lit pixel with the **colour selected** in the node.
- **Slow down ×**: each animation frame lasts N graph frames (1–60). By default, one animation frame advances for every graph frame, in a loop; the graph's cycle duration accounts for the animation's duration.
- Like other drawing nodes, it can be combined with modifiers, respects the FROM/TO interval and can be measured by the **Width** node. It also works inside a graph embedded through the **Graph** node.
- Frames are downloaded from PixelAnim and kept in memory for **60 seconds**: a change made in PixelAnim appears within one minute. If PixelAnim does not respond, the last copy is used; if no copy is available, the node draws nothing and the preview shows a warning (⚠), for example "Animation #99 not found in PixelAnim".
- Limits: at most 1000 frames and 64×64 pixels per animation.
- In import/export files, the node stores the animation ID and name: files must be imported into an installation connected to the **same PixelAnim instance**.

### Modifiers

| Node | Effect |
|---|---|
| **Repeats** | Replicates the input on a grid, with starting colour and colour step. Copies also include the parts of the input beyond the display edge (for drawing nodes, Graph, Animation and Algorithmic; a modifier input arrives already cropped) |
| **Combine** | Union, subtraction, intersection or XOR of two inputs (A and B) |
| **If** | Chooses based on a condition written in the node. Its output (green port) carries the graphics connected to the **yes** input when the condition is true, or the one on **no** when it is false; its number output (light green port, *number output* row) gives *Value if true* or *Value if false*. See below |
| **For** | Repeats the graphics connected to the **in** input for each value of **i**, from **From** to **To** (inclusive) by **Step**, overlaying the drawings. Connect the *i* number output (light green port, *i = current pass* row) to the blue ports of the nodes to repeat (for example a Pixel's X or a Circle's radius, also through Math). See below |
| **Colourize** | Changes colour. Its **Colour** (palette index) can be connected to a value: above 15 it wraps back to 1, 0 is off |
| **Move** | Continuous or bouncing movement, with speed and period per axis |
| **Rotate** | Continuous or pendulum rotation around a centre |
| **Scale** | Scales up/down around a centre |
| **Mirror** | Horizontal and/or vertical mirroring |
| **Blink** | On/off frames and phase |
| **Trail** | Echoes the image in previous frames |

### Value nodes (blue ports)

| Node | Colour | Output |
|---|---|---|
| **Value** | pink | Fixed number (decimals allowed). Use it to share one value between several nodes and change it in a single place. It can change over time with keyframes (see [Timeline and keyframes](#timeline-and-keyframes)) |
| **Time** | purple | Value that changes over time: increasing, forward/backward, sine wave or **once** (goes from min to max over one period, after an optional **delay**, then holds until the end of the graph cycle; **Then hold for** extends the cycle by that many seconds); period, min, max, step |
| **Random** | yellow | Random value between min and max, changes every N frames; with seed and step |
| **Width** | light blue | Measures the pixel width of its input (text, bitmap or any node) |
| **Math** | green | A + B, A − B, A × B, A ÷ B; A and B can be numbers or connected to other value nodes |
| **Format (printf)** | cyan | Builds a **text** from a printf template with A, B and C (numbers, connections or keyframes). Its output goes to the **Text** of a Text node or to A, B, C of another Format node. See below |
| **Home Assistant** | light blue | State or attribute of a Home Assistant entity (sensor, weather…), converted to a number; see [Home Assistant and credentials](#home-assistant-and-credentials) |

**Width.** Text, Time and Bitmap are measured from their content (even when wider than the board, including scrolling mode). *Colourize* and *Blink* are transparent. For other nodes, the bounding box of lit pixels on the board is used. With **Measure**, choose *Lit pixels* (from the first to the last lit pixel) or *Bounding box* (including empty columns; bitmap = 8 × scale). The **Offset** is added to the result. Outside the measured node's FROM/TO interval, width is 0.

**Math.** Division by zero returns 0. The result can be decimal; when driving a pixel parameter it is rounded (0.5 rounds up).

Each node also has a **FROM/TO (seconds)** interval to limit its activity over time (outside the interval it does not draw, or returns 0 for a value node). A graph can contain up to **100 nodes**.

### Examples

**Two text elements in sequence.** Text A → **Width** (Offset = 2) → text B's blue **X** port (both left-aligned): B always starts immediately after A, regardless of A's length.

**Underline.** Text → **Width** → a **Rectangle** node's blue **Width** port, positioned one pixel below the text.

**Oscillating movement.** **Time** (forward/backward) → a node's blue **X** port: it moves from one side to the other.

**Sequential movements.** Two **Time** nodes in *Once* mode: the first (period 2 s) on a Viewport's **Y**, the second (delay 2 s, period 3 s) on its **X**. The content rises for 2 seconds, holds vertically and then scrolls horizontally; the graph cycle lasts as long as the longest node (delay + period + «Then hold for»). For two moves in sequence on the **same axis** (for example enter from the left and leave to the right), add the two Time nodes with a **Math** node (A + B): the first goes from −20 to 8, the second, delayed, from 0 to 24.

**Enter and stay.** A **Time** node in *Once* mode (period 2 s, min −20, max 8, **Then hold for** 28 s) on a Bitmap's **X** and a **Clock** node with **FROM** = 2 s: the image slides in from the left in 2 seconds and stops, then the clock appears; the cycle lasts 30 s.

**Conditions (If node).** The condition uses **A** and **B** (blue ports: fixed value, connection or keyframes), **t** (seconds since the start of the cycle) and **k** (frame, from 0); you can write comparisons (`>`, `<`, `>=`, `<=`, `==` or `=`, `!=`), arithmetic (`+ - * / %`), `and`/`or`/`not` and `abs`, `min`, `max`, `round`. Examples: `A > B`, `t >= 3`, `A > 5 and B != 0`, `k % 16 < 8`. Below the field you can see whether the condition is currently true. Connect an **External input** to A to show a different icon depending on the received value (a temperature, for instance); with `t >= 3` one drawing switches to another after 3 seconds.

**Loops (For node).** *i* runs from *From* to *To* inclusive, in increments of *Step* (taken as an absolute value; the direction follows From → To, so 7 → 0 counts down). A Step of 0 makes a single pass; there are at most 64 passes. Examples: a Pixel with X = i and For 0 → 14 step 2 lights the even columns; three concentric Circles with radius = i × 2 through Math; two nested For nodes (one on X, one on Y) draw a grid. To give each pass a different colour, put a **Colourize** node between the graphics and the For node and connect *i* to its **Colour**. From, To and Step can be connected or animated with keyframes, but not to the *i* of the same node. Outside the loop *i* equals *From*; Algorithmic nodes connected to *i* are not recomputed on each pass.

**Composed text (Format node).** The template follows printf rules: `%d` integer, `%.1f` decimal with one digit, `%02d` two-digit integer with a leading zero, `%x` hexadecimal, `%s` text, `%%` for the % sign; A, B and C are used in order, or by position with `%1$d`, `%2$d`, `%3$d`. Examples: `Temp %.1f°C` with an External input or Home Assistant on A; `%02d:%02d` with two Time nodes; `Pass %d of %d`. To join more than three values, or two texts, connect a Format node to A, B or C of another one (with `%s`). The resulting text is at most 120 characters long.

**Half the width.** Width → **Math** (A ÷ B, B = 2) → blue **X** port: centres an element relative to the measured text.

### Importing and exporting graphs

In the toolbar of the Nodes view:

- **⬇ Export**: downloads the open graph (even if unsaved) as `name.pixelanim-graph.json`.
- **⬇ All**: downloads all saved graphs in a single backup file.
- **⬇ Animated GIF**: downloads one full cycle of the graph (with the preview's size and FPS) as a looping GIF. *Scale* sets how many GIF pixels make up one matrix dot (at most 2048 px per side); *LED grid* leaves a black border around each dot, like the preview (scale 4 and up). For a transition, the test run with the sources chosen in the preview is exported. The cycle is limited to 2000 frames.
- **⬆ Import**: uploads a file.
  - *Single file*: the graph opens in the editor as new and **unsaved**; review it and click **Save**. Also accepts JSON containing only `nodes` and `links`.
  - *Backup*: asks for confirmation and saves all graphs; existing names become "Name (2)", "Name (3)", etc. Invalid graphs are discarded and reported. **Graph** nodes are relinked to imported graphs (by file ID, otherwise by name); if an embedded graph is missing, the import reports it and the node remains without a graph.
- **Paste**: pressing **Ctrl+V** in the node window (outside text fields) imports a JSON copied to the clipboard, in the same format as the file (single graph, bare `{nodes, links, out}` or backup).

File formats:

```jsonc
// single graph
{ "format": "pixelanim-graph", "version": 1, "name": "My graph",
  "graph": { "nodes": [ … ], "links": [ … ], "out": { "x": 620, "y": 30 } } }

// backup
{ "format": "pixelanim-graphs", "version": 1,
  "graphs": [ { "id": 1, "name": "…", "graph": { … } } ] }
```

Each node is `{ "id", "type", "x", "y", "params": { … } }` (with optional `name` and `collapsed`); each connection is `{ "from", "to", "to_port" }`, with `to: "out"` for the output. Files are validated by the server: node types, duplicate IDs, loops and invalid positions are rejected or corrected.

Custom fonts (see below) are **not** included in the file: before exporting a graph that uses them, Broadcast tells you. On import fonts are looked up by name: if this installation has a font with the same name it is used, otherwise the node falls back to 5×7 and the message lists the missing ones.

### Fonts

In the **🔤 Fonts** tab you create pixel fonts for the **Text** and **Clock** nodes. They are monochrome: the colour is set by the node.

- The built-in **5×7** and **3×5** fonts (digits, colon, dash and dot only) cannot be edited, but **Duplicate** makes a copy to start from. **New font** starts from scratch.
- Each font has a **name**, a **height** (1 to 16 pixels) and a **letter spacing** (0 to 4 pixels). Lowering the height cuts the rows that end up below it.
- In **Characters** type the symbols to add and press **Add**; click a character to open it in the editor: click or drag to turn pixels on and off, **Width** (up to 32 columns) adds or removes columns on the right, the arrows move the drawing, **Clear**, **Invert** and **Delete character** do what they say. At most 512 characters per font.
- **Preview** shows any text with the font, as the node will draw it.
- **Import TTF…** converts a TrueType or OpenType font (`.ttf`, `.otf`, up to 10 MB): each character is drawn as pixels without smoothing at the chosen **height**. With **Size** set to 0 the largest size at which every ASCII letter fits the height is used; otherwise it is the font size in pixels. ASCII, `àèéìòù`, `ÀÈÉÌÒÙ`, `°`, `€` and the **extra characters** you type (for example symbols such as ★☀♥) are imported. The result is a new font, not saved yet, to check and touch up before pressing Save; the message lists the characters missing from the file and those cut because they did not fit the height (usually accented capitals). Fonts designed for pixels, at their exact size, work best: regular fonts lose detail below 10–12 pixels.

If a character is missing from the font, Broadcast tries the same letter in upper or lower case, then without accent, then `?`; if that is missing too, the character is skipped (a space, if not defined, is a third of the height wide). The Clock node takes the digits and the colon from the font.

A character does not have to be a letter: a font of **symbols** (sun, cloud, drop, arrows…) with a Text node bound to a value, for example through an If or Format node, becomes an icon that changes, drawn once and reusable in every graph.

Editing a font automatically updates every graph that uses it, on the boards on air too. A font used by a graph cannot be deleted: the message lists the graphs that use it. Fonts live in the database, so they are also part of the [backup](#database-backup).

---

## Languages

The interface supports Italian and English. The language is initially detected from the browser preferences; users can change it under **Settings → Language**. The selection is stored in the browser.

Translations are located in `static/i18n/it.json` and `static/i18n/en.json`. Italian is the source language: whenever new interface text is added, the corresponding entry must be added to both files. For dynamic messages, use `t('Original Italian text')` so that text generated by JavaScript is translated as well.

## Development and local configuration

Application code must remain the same in public and private installations. Environment-specific differences belong in `.env` and `compose.local.yml`, both excluded from Git. To update the local installation after publishing changes: `git pull`, then `docker compose -f compose.yml -f compose.local.yml up -d --build`. Backing up the `data` directory before updating is recommended.

---


## API playlists

API playlists are independent from the cyclic playlist and are configured in **⚡ API Playlists**. Each configuration has a stable ID, a priority, one or more target boards, and an ordered sequence of items (animations, graphs, text, clock, or pause). A board can belong to multiple API playlists.

An activation is temporary: the playlist runs once and ends automatically after its last item. If a higher-priority API playlist is activated on a board, the current one is suspended; when the higher-priority run finishes, the suspended playlist resumes from its saved frame and elapsed time. When no API playlists remain, the cyclic playlist resumes.

Set `PLAYLIST_API_TOKEN` in `.env` to enable activation, then recreate the container. The activation endpoint is:

```http
POST /api/api-playlists/{id}/activate
Authorization: Bearer <PLAYLIST_API_TOKEN>
```

Example:

```bash
curl -X POST http://localhost:9910/api/api-playlists/weather-change/activate \
  -H "Authorization: Bearer $PLAYLIST_API_TOKEN"
```

Manage configurations with `GET/POST /api/api-playlists` and `PUT/DELETE /api/api-playlists/{id}`. Per-board execution and queue status is available at `GET /api/api-playlists/status`.

Higher numeric priorities win; equal priorities are served in activation order. Re-activating an ID that is already queued or running on the same board does not create a duplicate.

## REST API

FastAPI's interactive documentation is available at `/docs`.

| Method | Path | Description |
|---|---|---|
| GET | `/api/auth/status` | Sign-in and first-start status (no sign-in required) |
| POST | `/api/auth/setup` · `/api/auth/login` · `/api/auth/logout` | Create the first administrator / sign in / sign out |
| GET · PUT | `/api/auth/me` · `/api/auth/me/password` | Current user / change your own password |
| GET · POST | `/api/users` | List / create users (administrators only) |
| PUT · DELETE | `/api/users/{id}` | Edit (role, active, password) / delete a user (administrators only) |
| GET | `/api/version` | Installed version (the same shown next to the title) |
| GET | `/api/animations` | Animation list (from PixelAnim) |
| GET | `/api/animations/{id}/frames` | Frames for an animation |
| GET / PUT | `/api/settings` | 16-colour palette |
| GET / POST | `/api/devices` | Board list / creation |
| PUT / DELETE | `/api/devices/{id}` | Edit / delete a board |
| PUT | `/api/devices/{id}/autostart` | Automatic playlist start |
| PUT | `/api/devices/{id}/ack` | Frame delivery confirmation (`{"enabled": true}` or `false`) |
| GET / PUT | `/api/devices/{id}/playlist` | Read / save a playlist |
| POST | `/api/devices/{id}/playlist/import` | Copy a playlist from another board (`replace` or `append`) |
| POST | `/api/devices/{id}/playlist/start` · `/stop` | Start / stop a playlist |
| GET | `/api/playlists/status` | Status of running playlists |
| GET | `/api/devices/{id}/monitor` | Last frame displayed by a board |
| POST | `/api/play` · `/api/stop` | Play an animation / stop one or all boards |
| POST | `/api/message` | Urgent message (see above), no sign-in required |
| GET / POST | `/api/graphs` | Graph list / creation |
| GET / PUT / DELETE | `/api/graphs/{id}` | Read / edit / delete a graph |
| PUT | `/api/graphs/{id}/archive` | Archive or restore a graph (`{"archived": true}` or `false`) |
| POST | `/api/graphs/render` | Preview: returns a graph's frames |
| POST | `/api/graphs/validate` | Validate and normalize a graph without saving it |
| GET | `/api/graphs/export` | Backup of all graphs |
| POST | `/api/graphs/export-gif` | One cycle of a graph as an animated GIF (`scale`, `grid`) |
| POST | `/api/graphs/import` | Import multiple graphs (max. 200 per request) |
| POST | `/api/graph/play` | Play a graph on a board |

---

## Limits

- Board dimensions accepted in Settings: width 8/16/32, height 8/16/32. The firmware correctly draws only 8×8, 32×8, 16×16, 32×16 and 32×32.
- On **32×16** boards `mostra_frame` receives 128 hex digits (4 bytes per row) and `mostra_frame_colore` 512, one per pixel, row by row from the top. With the playlist's 2× **Zoom** a 16×8 PixelAnim animation fills the whole board.
- **32×32** boards receive longer frames: 256 hex digits for `mostra_frame` and 1024 for `mostra_frame_colore`, so the board firmware must accept them. PixelAnim animations go up to 32×8 or 16×16: use them with the playlist's 2× or 4× **Zoom**. Graphs, text and the clock are drawn natively at 32×32. 32×32 is not available with `STREAM_VIA_PIXELANIM=1`.
- Playlist: max. 100 items. Graph: max. 100 nodes, 200 KB and up to 3 levels of embedded graphs. Message queue: 20 per board.
- Graph preview displays at most the first 2000 frames; the rendering cycle is limited to 4000 frames.
- PixelAnim animations inside graphs: max. 1000 frames and 64×64 pixels each.
- The intended use case is one user at a time: accounts only restrict access and all have the administrator role.

---

## Development

- The backend is split into `main.py`, `api.py`, `core.py`, `database.py` and the sending process (`esp_client.py`, `esp_stream.py`); the frontend is a build-free page (`static/index.html`) with logic in `static/app.js`.
- To add a board dimension supported by the firmware, update `FIRMWARE_DIMS` in `core.py`.
- Adding a node type requires two changes: the server-side definition (`GRAPH_*_TYPES`, validation in `check_graph` and rendering) and the entry in the frontend's `NG_TYPES`, plus the button in the **Add** menu.
- The node canvas has the same dimensions in the frontend (`NG_CW`, `NG_CH`) and backend (`GRAPH_CANVAS_W`, `GRAPH_CANVAS_H`): if you change them, update both.
### Timeline and keyframes

Below the editor is the **timeline**: drag the cursor on the ruler to move through all the frames of the graph, and the preview shows the selected one (▶/⏸ resumes or stops playback). From the keyboard, with the ruler focused: arrows ±1 frame, Shift+arrows ±10, Home, End, Space. ▾ collapses the bar to its controls row.

You can animate the **Value** node and every connectable input of the other nodes (those with a blue port: X, Y, Width, Radius, A/B of Math…):

1. move the cursor to the starting frame and press **◆** next to the field: the value is tied to that frame;
2. move to another frame and enter a different value: the second keyframe is created automatically;
3. the values in between are computed for you. Before the first keyframe and after the last one the value holds still.

**Easing**: the segment between two ◆ shows its curve; click it to choose **Linear** (constant speed), **Ease in** (starts slowly), **Ease out** (ends slowly) or **Ease in-out** (starts and ends slowly). With *All segments in the row* the choice applies to the whole input.

![Timeline with keyframes and the easing menu](docs/screenshots/en/nodi-timeline.png)

If an input with keyframes is connected to another node, the connection wins; disconnect it and the keyframes are active again. The **Text** input is not interpolated: each text stays until the next keyframe (for a running number, connect a Value node). Integer inputs are rounded to the pixel.

Each input with keyframes has a row in the timeline (click its name to select the node): click a ◆ to go to its frame, drag it to move it (it replaces any other keyframe on the same frame), double-click to delete it. The node's ◆ button also removes the keyframe on the current frame.

**Total frames** sets the cycle length; **Auto** lets the nodes determine it. The cycle may end up longer than the number entered: it always reaches at least the last connected keyframe and contains a whole number of repetitions of the other movements. Keyframes and length are stored in seconds: if the playlist uses a different FPS from the editor, the movement lasts the same. Maximum 200 keyframes per input.

### Bitmap node

The Bitmap node supports full-colour pixel art from 1×1 up to 128×128 pixels and up to 5 frames. New frames are blank. Its editor includes continuous brush drawing, eraser, line, circle, rectangle, triangle, and onion skin for adjacent frames. Connect a Bitmap directly to a Viewport to select the portion displayed on the board.

With **⇧ GIF/PNG** the Bitmap imports a GIF or PNG image, including animated ones (APNG): all frames up to 1000 (fewer for large bitmaps, so the graph stays within 200 KB), with size, fit (contain, fill with crop, stretch) and resampling filter to choose. Transparency becomes an off pixel and colours are matched to the active palette; original frame durations are kept. If the image has a single frame and the bitmap has more than one, **Destination** lets you put it into the current frame only (at the bitmap's size) instead of replacing all frames.

## License

Copyright 2026 Lorenzo Acquaviva. PixelAnim Broadcast is distributed under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): you may use, modify and redistribute it free of charge for **noncommercial** purposes. Anyone redistributing it, modified or not, must include the license and the `Required Notice` line naming the author. Commercial use requires an agreement with the author. The text of `LICENSE.md` prevails.
