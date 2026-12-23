"""SQLite persistence e configurazione palette di PixelAnim Broadcast."""
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from fastapi import HTTPException

DEVICES_DB = os.getenv("DEVICES_DB", "/data/devices.db")
PALETTE_CACHE_TTL = float(os.getenv("PALETTE_CACHE_TTL", "30"))
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_PALETTE = ["#000000", "#ff6b2b", "#ff2d2d", "#ffd21f", "#39ff14", "#00e5c8",
                   "#2f8bff", "#3a3aff", "#a855f7", "#ff3aa8", "#ffffff", "#ff9d2e",
                   "#9dff2e", "#8a5a2b", "#7a7a7a", "#1d4d2b"]

# ─── DB ──────────────────────────────────────────────────────────────────────

def init_devices_db():
    Path(DEVICES_DB).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DEVICES_DB) as db:
        # WAL: permette letture e scritture concorrenti tra processo principale
        # e processi worker che leggono sottografi dal DB.
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("""CREATE TABLE IF NOT EXISTS devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, host TEXT NOT NULL,
            port INTEGER NOT NULL DEFAULT 6053, api_key TEXT NOT NULL,
            width INTEGER NOT NULL DEFAULT 8, height INTEGER NOT NULL DEFAULT 8,
            color INTEGER NOT NULL DEFAULT 0, rotate INTEGER NOT NULL DEFAULT 0,
            autostart INTEGER NOT NULL DEFAULT 0, shuffle INTEGER NOT NULL DEFAULT 0,
            text_fps INTEGER NOT NULL DEFAULT 10)""")
        cols = {r[1] for r in db.execute("PRAGMA table_info(devices)")}
        if "ip" in cols and "host" not in cols:
            db.execute("ALTER TABLE devices RENAME COLUMN ip TO host")
        for name, ddl in (("width", "INTEGER NOT NULL DEFAULT 8"),
                          ("height", "INTEGER NOT NULL DEFAULT 8"),
                          ("color", "INTEGER NOT NULL DEFAULT 0"),
                          ("rotate", "INTEGER NOT NULL DEFAULT 0"),
                          ("autostart", "INTEGER NOT NULL DEFAULT 0"),
                          ("shuffle", "INTEGER NOT NULL DEFAULT 0"),
                          ("text_fps", "INTEGER NOT NULL DEFAULT 10"),
                          ("icon", "TEXT NOT NULL DEFAULT ''"),
                          # conferma di ricezione dei frame (sperimentale): 0 = si invia senza aspettare
                          ("ack", "INTEGER NOT NULL DEFAULT 0")):
            if name not in cols:
                db.execute(f"ALTER TABLE devices ADD COLUMN {name} {ddl}")

        db.execute("""CREATE TABLE IF NOT EXISTS playlist_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER NOT NULL,
            position INTEGER NOT NULL, animation_id INTEGER NOT NULL,
            duration INTEGER NOT NULL DEFAULT 10, fps INTEGER NOT NULL DEFAULT 8,
            color TEXT NOT NULL DEFAULT '#00ff66', brightness INTEGER NOT NULL DEFAULT 100,
            rotate INTEGER NOT NULL DEFAULT 0, use_palette INTEGER NOT NULL DEFAULT 1,
            type TEXT NOT NULL DEFAULT 'animation', text TEXT NOT NULL DEFAULT '',
            pause_mode TEXT NOT NULL DEFAULT 'hold', graph_id INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1, auto_duration INTEGER NOT NULL DEFAULT 0,
            repeat_x INTEGER NOT NULL DEFAULT 0, transition_id INTEGER NOT NULL DEFAULT 0)""")
        pcols = {r[1] for r in db.execute("PRAGMA table_info(playlist_items)")}
        for name, ddl in (("use_palette", "INTEGER NOT NULL DEFAULT 1"),
                          ("type", "TEXT NOT NULL DEFAULT 'animation'"),
                          ("text", "TEXT NOT NULL DEFAULT ''"),
                          ("pause_mode", "TEXT NOT NULL DEFAULT 'hold'"),
                          ("graph_id", "INTEGER NOT NULL DEFAULT 0"),
                          ("enabled", "INTEGER NOT NULL DEFAULT 1"),
                          ("auto_duration", "INTEGER NOT NULL DEFAULT 0"),
                          ("repeat_x", "INTEGER NOT NULL DEFAULT 0"),
                          ("scale", "INTEGER NOT NULL DEFAULT 1"),
                          ("transition_id", "INTEGER NOT NULL DEFAULT 0"),
                          ("transition_out_id", "INTEGER NOT NULL DEFAULT 0"),
                          # movimento fluido (subpixel) per i grafi: 0 = spento
                          ("subpixel", "INTEGER NOT NULL DEFAULT 0"),
                          # inizio: il palinsesto parte da qui; overlay: sempre sopra agli altri elementi
                          # (al massimo una riga per flag). overlay_mode: 'start' | 'each';
                          # overlay_len: 'always' | 'time' (durata della riga) | 'cycle'
                          # first_mode: 'keep' = dopo l'avvio resta nel giro | 'once' = solo all'avvio
                          ("first_item", "INTEGER NOT NULL DEFAULT 0"),
                          ("first_mode", "TEXT NOT NULL DEFAULT 'keep'"),
                          ("overlay", "INTEGER NOT NULL DEFAULT 0"),
                          ("overlay_mode", "TEXT NOT NULL DEFAULT 'start'"),
                          ("overlay_len", "TEXT NOT NULL DEFAULT 'always'"),
                          # 0 = palinsesto base (sempre valido); >0 = id di una fascia oraria (playlist_slots)
                          ("slot_id", "INTEGER NOT NULL DEFAULT 0")):
            if name not in pcols:
                db.execute(f"ALTER TABLE playlist_items ADD COLUMN {name} {ddl}")
        db.execute("CREATE INDEX IF NOT EXISTS idx_playlist_device "
                   "ON playlist_items(device_id, position)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_playlist_device_slot "
                   "ON playlist_items(device_id, slot_id, position)")

        # Fasce orarie: ogni board può avere più palinsesti, scelti in base all'orario.
        # days = bitmask dei giorni (bit0 = lunedì ... bit6 = domenica); start/end = 'HH:MM'.
        db.execute("""CREATE TABLE IF NOT EXISTS playlist_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER NOT NULL,
            name TEXT NOT NULL DEFAULT '', start_time TEXT NOT NULL DEFAULT '00:00',
            end_time TEXT NOT NULL DEFAULT '00:00', days INTEGER NOT NULL DEFAULT 127,
            enabled INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL DEFAULT 0)""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_slots_device ON playlist_slots(device_id, position)")

        db.execute("""CREATE TABLE IF NOT EXISTS graphs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            data TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            archived INTEGER NOT NULL DEFAULT 0)""")
        # archived = 1: fuori dai menu (editor, palinsesti, nodo Grafo), ma ancora riproducibile da chi lo usa già
        if "archived" not in {r[1] for r in db.execute("PRAGMA table_info(graphs)")}:
            db.execute("ALTER TABLE graphs ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        # Font a pixel creati dall'utente: glyphs = JSON {carattere: [colonne]}, bit r della colonna = riga r
        db.execute("""CREATE TABLE IF NOT EXISTS fonts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            height INTEGER NOT NULL DEFAULT 7, spacing INTEGER NOT NULL DEFAULT 1,
            glyphs TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

        # Palinsesti attivati da API: configurazione indipendente dal palinsesto ciclico.
        db.execute("""CREATE TABLE IF NOT EXISTS api_playlists (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0,
            boards_json TEXT NOT NULL DEFAULT '[]', items_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.commit()


def device_db():
    db = sqlite3.connect(DEVICES_DB)
    db.row_factory = sqlite3.Row
    return db


def public_device(row):
    return {"id": row["id"], "name": row["name"], "host": row["host"],
            "port": row["port"], "has_key": bool(row["api_key"]),
            "width": row["width"], "height": row["height"],
            "color": bool(row["color"]), "rotate": bool(row["rotate"]),
            "autostart": bool(row["autostart"]),
            "shuffle": bool(row["shuffle"]) if "shuffle" in row.keys() else False,
            "text_fps": row["text_fps"],
            "ack": bool(row["ack"]) if "ack" in row.keys() else False,
            "icon": (row["icon"] if "icon" in row.keys() else "") or ""}


def autostart_devices():
    with device_db() as db:
        return db.execute("SELECT id, name FROM devices WHERE autostart=1 AND api_key != '' "
                          "AND EXISTS (SELECT 1 FROM playlist_items WHERE device_id=devices.id)").fetchall()


def get_device(device_id):
    with device_db() as db:
        return db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()


def item_dict(row):
    return {"animation_id": row["animation_id"], "duration": row["duration"],
            "fps": row["fps"], "color": row["color"], "brightness": row["brightness"],
            "rotate": bool(row["rotate"]), "use_palette": bool(row["use_palette"]),
            "type": row["type"], "text": row["text"], "pause_mode": row["pause_mode"],
            "graph_id": row["graph_id"], "enabled": bool(row["enabled"]),
            "auto_duration": bool(row["auto_duration"]), "repeat_x": row["repeat_x"],
            "scale": row["scale"] if "scale" in row.keys() else 1,
            "transition_id": row["transition_id"] if "transition_id" in row.keys() else 0,
            "transition_out_id": row["transition_out_id"] if "transition_out_id" in row.keys() else 0,
            "subpixel": bool(row["subpixel"]) if "subpixel" in row.keys() else False,
            "first_item": bool(row["first_item"]), "first_mode": row["first_mode"], "overlay": bool(row["overlay"]),
            "overlay_mode": row["overlay_mode"], "overlay_len": row["overlay_len"]}


def playlist_items(device_id, slot_id=0):
    """Elementi del palinsesto base (slot_id=0) o di una fascia oraria."""
    with device_db() as db:
        rows = db.execute(
            "SELECT * FROM playlist_items WHERE device_id=? AND slot_id=? ORDER BY position",
            (device_id, int(slot_id or 0))).fetchall()
    return [item_dict(r) for r in rows]


def has_any_playlist_items(device_id):
    """True se la board ha elementi nel palinsesto base o in una qualsiasi fascia."""
    with device_db() as db:
        return db.execute("SELECT 1 FROM playlist_items WHERE device_id=? LIMIT 1",
                          (device_id,)).fetchone() is not None


def save_playlist(device_id, items, slot_id=0):
    slot_id = int(slot_id or 0)
    with device_db() as db:
        db.execute("DELETE FROM playlist_items WHERE device_id=? AND slot_id=?", (device_id, slot_id))
        db.executemany(
            "INSERT INTO playlist_items(device_id,position,animation_id,duration,fps,color,"
            "brightness,rotate,use_palette,type,text,pause_mode,graph_id,enabled,"
            "auto_duration,repeat_x,scale,transition_id,transition_out_id,subpixel,slot_id,"
            "first_item,overlay,overlay_mode,overlay_len,first_mode) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(device_id, pos, it["animation_id"], it["duration"], it["fps"], it["color"],
              it["brightness"], int(it["rotate"]), int(it["use_palette"]), it["type"],
              it["text"], it["pause_mode"], it["graph_id"], int(it["enabled"]),
              int(it["auto_duration"]), int(it.get("repeat_x", 0)), int(it.get("scale", 1) or 1),
              int(it.get("transition_id", 0) or 0), int(it.get("transition_out_id", 0) or 0),
              int(bool(it.get("subpixel", False))), slot_id,
              int(bool(it.get("first_item"))), int(bool(it.get("overlay"))),
              it.get("overlay_mode") or "start", it.get("overlay_len") or "always",
              it.get("first_mode") or "keep")
             for pos, it in enumerate(items)])
        db.commit()


# ─── Fasce orarie dei palinsesti ─────────────────────────────────────────────
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ALL_DAYS = 127


def _local_now():
    return datetime.now(ZoneInfo(os.getenv("TZ") or "Europe/Rome"))


def slot_dict(row):
    return {"id": row["id"], "device_id": row["device_id"], "name": row["name"],
            "start": row["start_time"], "end": row["end_time"], "days": row["days"],
            "enabled": bool(row["enabled"]), "position": row["position"]}


def slot_rows(device_id):
    with device_db() as db:
        rows = db.execute("SELECT * FROM playlist_slots WHERE device_id=? ORDER BY position, id",
                          (device_id,)).fetchall()
    return [slot_dict(r) for r in rows]


def get_slot(slot_id):
    with device_db() as db:
        row = db.execute("SELECT * FROM playlist_slots WHERE id=?", (slot_id,)).fetchone()
    return slot_dict(row) if row else None


def create_slot(device_id, data):
    with device_db() as db:
        pos = db.execute("SELECT COALESCE(MAX(position)+1, 0) FROM playlist_slots WHERE device_id=?",
                         (device_id,)).fetchone()[0]
        cur = db.execute(
            "INSERT INTO playlist_slots(device_id,name,start_time,end_time,days,enabled,position) "
            "VALUES(?,?,?,?,?,?,?)",
            (device_id, data["name"], data["start"], data["end"], int(data["days"]),
             int(data["enabled"]), pos))
        db.commit()
        new_id = cur.lastrowid
    return get_slot(new_id)


def update_slot(slot_id, data):
    with device_db() as db:
        db.execute("UPDATE playlist_slots SET name=?, start_time=?, end_time=?, days=?, enabled=? WHERE id=?",
                   (data["name"], data["start"], data["end"], int(data["days"]),
                    int(data["enabled"]), slot_id))
        db.commit()
    return get_slot(slot_id)


def delete_slot(slot_id):
    """Elimina la fascia e i suoi elementi."""
    with device_db() as db:
        cur = db.execute("DELETE FROM playlist_slots WHERE id=?", (slot_id,))
        db.execute("DELETE FROM playlist_items WHERE slot_id=?", (slot_id,))
        db.commit()
        return cur.rowcount > 0


def reorder_slots(device_id, ids):
    with device_db() as db:
        for pos, sid in enumerate(ids):
            db.execute("UPDATE playlist_slots SET position=? WHERE id=? AND device_id=?", (pos, sid, device_id))
        db.commit()


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def slot_matches(slot, now):
    """True se la fascia è valida all'istante `now`.

    Inizio incluso, fine esclusa. Se fine < inizio la fascia attraversa la mezzanotte (i giorni valgono
    per il giorno in cui la fascia INIZIA). Inizio == fine = tutto il giorno."""
    if not slot["enabled"]:
        return False
    days = int(slot["days"])
    t = now.hour * 60 + now.minute
    start, end = _minutes(slot["start"]), _minutes(slot["end"])
    today_ok = bool(days & (1 << now.weekday()))
    yesterday_ok = bool(days & (1 << ((now.weekday() - 1) % 7)))
    if start == end:
        return today_ok
    if start < end:
        return today_ok and start <= t < end
    return (today_ok and t >= start) or (yesterday_ok and t < end)


def active_slot(device_id, now=None):
    """Fascia attiva adesso (la prima in elenco che combacia), oppure None = vale il palinsesto base."""
    now = now or _local_now()
    for slot in slot_rows(device_id):
        if slot_matches(slot, now):
            return slot
    return None


def active_playlist(device_id, now=None):
    """(slot_id, nome, elementi) del palinsesto da mandare in onda adesso.

    Una fascia attiva ma senza elementi non blocca la board: si ricade sul palinsesto base."""
    slot = active_slot(device_id, now)
    if slot is not None:
        items = playlist_items(device_id, slot["id"])
        if items:
            return slot["id"], slot["name"], items
    return 0, "", playlist_items(device_id, 0)


def current_slot_id(device_id, now=None):
    """Solo l'id del palinsesto attivo (0 = base); leggero, per i controlli periodici del runner."""
    slot = active_slot(device_id, now)
    if slot is not None:
        with device_db() as db:
            if db.execute("SELECT 1 FROM playlist_items WHERE device_id=? AND slot_id=? LIMIT 1",
                          (device_id, slot["id"])).fetchone():
                return slot["id"]
    return 0


def api_playlist_rows():
    with device_db() as db:
        rows = db.execute("SELECT * FROM api_playlists ORDER BY name COLLATE NOCASE").fetchall()
    return [{"id": r["id"], "name": r["name"], "priority": r["priority"],
             "boards": json.loads(r["boards_json"]), "items": json.loads(r["items_json"]),
             "created_at": r["created_at"], "updated_at": r["updated_at"]} for r in rows]


def get_api_playlist(playlist_id):
    with device_db() as db:
        row = db.execute("SELECT * FROM api_playlists WHERE id=?", (playlist_id,)).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "name": row["name"], "priority": row["priority"],
            "boards": json.loads(row["boards_json"]), "items": json.loads(row["items_json"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def save_api_playlist(data):
    with device_db() as db:
        db.execute("""INSERT INTO api_playlists(id,name,priority,boards_json,items_json)
            VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, priority=excluded.priority, boards_json=excluded.boards_json,
            items_json=excluded.items_json, updated_at=CURRENT_TIMESTAMP""",
            (data["id"], data["name"], int(data["priority"]),
             json.dumps(data["boards"]), json.dumps(data["items"])))
        db.commit()
    return get_api_playlist(data["id"])


def delete_api_playlist(playlist_id):
    with device_db() as db:
        cur = db.execute("DELETE FROM api_playlists WHERE id=?", (playlist_id,))
        db.commit()
        return cur.rowcount > 0


def normalize_palette(palette):
    if len(palette) != 16 or not all(COLOR_RE.match(c) for c in palette):
        raise HTTPException(400, "La palette deve avere 16 colori nel formato #rrggbb")
    return ["#000000"] + [c.lower() for c in palette[1:]]


# ─── Cache palette ───────────────────────────────────────────────────────────
_palette_cache = {"value": None, "ts": 0.0}
_palette_cache_stats = {
    "hits": 0, "misses": 0, "expired": 0,
    "loads": 0, "invalidations": 0,
}


def get_palette():
    now = time.time()
    if _palette_cache["value"] is not None:
        if now - _palette_cache["ts"] < PALETTE_CACHE_TTL:
            _palette_cache_stats["hits"] += 1
            return _palette_cache["value"]
        _palette_cache_stats["expired"] += 1
    _palette_cache_stats["misses"] += 1
    with device_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='palette'").fetchone()
    if row:
        try:
            val = normalize_palette(json.loads(row["value"]))
        except (ValueError, HTTPException):
            val = DEFAULT_PALETTE[:]
    else:
        val = DEFAULT_PALETTE[:]
    _palette_cache["value"] = val
    _palette_cache["ts"] = now
    _palette_cache_stats["loads"] += 1
    return val


def _invalidate_palette_cache():
    _palette_cache_stats["invalidations"] += 1
    _palette_cache["value"] = None
    _palette_cache["ts"] = 0.0


