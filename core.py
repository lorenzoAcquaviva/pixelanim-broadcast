import logging
from collections import Counter, deque
from logging.handlers import RotatingFileHandler
import ast, asyncio, gzip, hashlib, ipaddress, itertools, json, math, os, random, re, signal, socket, sqlite3, threading, time, unicodedata
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import httpx, websockets
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

import backup, esp_client, fonts as font_store
from database import (
    DEVICES_DB, PALETTE_CACHE_TTL, init_devices_db, device_db, public_device,
    autostart_devices, get_device, item_dict, playlist_items, save_playlist,
    has_any_playlist_items, slot_rows, get_slot, create_slot, update_slot, delete_slot,
    reorder_slots, active_playlist, current_slot_id,
    normalize_palette, get_palette, _invalidate_palette_cache,
    api_playlist_rows, get_api_playlist, save_api_playlist, delete_api_playlist,
    _palette_cache, _palette_cache_stats,
)

try:
    from database import DEFAULT_PALETTE
except ImportError:      # palette di riserva se database.py non la espone
    DEFAULT_PALETTE = ["#000000", "#ff6b2b", "#ff2d2d", "#ffd21f", "#39ff14", "#00e5c8",
                       "#2f8bff", "#3a3aff", "#a855f7", "#ff3aa8", "#ffffff", "#ff9d2e",
                       "#9dff2e", "#8a5a2b", "#7a7a7a", "#1d4d2b"]

BASE_DIR = Path(__file__).resolve().parent
MAX_PLAYLIST_ITEMS = 100

PIXELANIM_URL = os.getenv("PIXELANIM_URL", "http://pixelanim:9900").rstrip("/")
PIXELANIM_WS = os.getenv("PIXELANIM_WS") or (
    PIXELANIM_URL.replace("https://", "wss://").replace("http://", "ws://")
    + "/api/esp/stream"
)
# I frame vanno direttamente alle board; con 1 passano ancora dal WebSocket di PixelAnim
# (percorso precedente, tenuto per confronto: si toglierà insieme a PIXELANIM_WS).
STREAM_VIA_PIXELANIM = os.getenv("STREAM_VIA_PIXELANIM", "0").lower() in ("1", "true", "yes", "on")


FIRMWARE_DIMS = {(8, 8), (32, 8), (16, 16), (32, 16), (32, 32)}

# ─── Opzioni cache (via env) ─────────────────────────────────────────────────
# RENDER_CACHE_DISABLED=1  → disattiva completamente la cache dei render
# RENDER_RESULT_MAX=N      → max voci in cache (default 8)
# RENDER_RESULT_MAX_FRAMES → cap complessivo frame in cache (default 24000; un frame 32×32 vale 4)
RENDER_CACHE_DISABLED     = os.getenv("RENDER_CACHE_DISABLED", "0").lower() in ("1", "true", "yes", "on")
RENDER_RESULT_MAX         = max(1, int(os.getenv("RENDER_RESULT_MAX", "8")))
RENDER_RESULT_MAX_FRAMES  = max(1, int(os.getenv("RENDER_RESULT_MAX_FRAMES", "24000")))

_rev_counter = itertools.count(1)
active_frames: dict = {}

# Input esterni: registro globale volatile, mai persistito nel database.
_EXTERNAL_INPUTS: dict[str, dict] = {}
_EXTERNAL_INPUT_LOCK = threading.RLock()
_EXTERNAL_INPUT_REVISION = 0
MAX_EXTERNAL_INPUTS = 256

def set_external_inputs(values: dict) -> int:
    """Aggiorna in modo atomico il registro globale degli input numerici."""
    global _EXTERNAL_INPUT_REVISION
    now = time.time()
    with _EXTERNAL_INPUT_LOCK:
        if len(_EXTERNAL_INPUTS) + sum(1 for k in values if k not in _EXTERNAL_INPUTS) > MAX_EXTERNAL_INPUTS:
            raise ValueError(f"Massimo {MAX_EXTERNAL_INPUTS} chiavi esterne")
        for key, value in values.items():
            _EXTERNAL_INPUTS[key] = {"value": float(value), "updated_at": now}
        _EXTERNAL_INPUT_REVISION += 1
        return _EXTERNAL_INPUT_REVISION

def get_external_inputs() -> tuple[dict, int]:
    with _EXTERNAL_INPUT_LOCK:
        return ({k: dict(v) for k, v in _EXTERNAL_INPUTS.items()}, _EXTERNAL_INPUT_REVISION)

def external_input_revision() -> int:
    with _EXTERNAL_INPUT_LOCK:
        return _EXTERNAL_INPUT_REVISION


def touch_external_inputs(keys) -> None:
    """Rinnova l'orario di aggiornamento senza cambiare revisione: il valore è lo stesso, niente nuovo render."""
    now = time.time()
    with _EXTERNAL_INPUT_LOCK:
        for key in keys:
            if key in _EXTERNAL_INPUTS:
                _EXTERNAL_INPUTS[key]["updated_at"] = now


# ─── Home Assistant: valori dei sensori per i nodi «ha» ───────────────────────
# I nodi registrano ciò che serve a ogni render (ha_want_graph); un servizio in background interroga
# Home Assistant con la cadenza del nodo e scrive il valore nel registro degli input esterni (chiave
# params.key calcolata da check_graph). Così il ridisegno del palinsesto e dell'anteprima quando il valore
# cambia funziona come per gli Input esterni. Le richieste si fermano HA_WANT_TTL secondi dopo l'ultimo uso.
HA_WANT_TTL = 900
HA_TIMEOUT = 10.0
_HA_WANTED: dict[str, dict] = {}
_HA_WAKE: asyncio.Event | None = None
HA_ENTITY_RE = re.compile(r"[a-z_][a-z0-9_]*\.[a-z0-9_]{1,80}")
HA_ATTR_RE = re.compile(r"[A-Za-z0-9_]{1,60}")
HA_ON = {"on", "true", "home", "open", "yes", "detected", "active", "playing", "unlocked"}
HA_OFF = {"off", "false", "not_home", "closed", "no", "clear", "idle", "inactive", "paused", "locked", "standby"}


def ha_parse_map(text):
    """«sunny=1, rainy=2» → {"sunny": 1.0, "rainy": 2.0} (testo senza distinzione di maiuscole)."""
    out = {}
    for part in re.split(r"[,;\n]", str(text or "")):
        if "=" not in part:
            continue
        k, v = part.rsplit("=", 1)
        k = k.strip().lower()
        try:
            num = float(v.strip().replace(",", "."))
        except ValueError:
            continue
        if k and math.isfinite(num):
            out[k] = max(-1_000_000.0, min(1_000_000.0, num))
    return out


def ha_value(state_obj, attr, mapping):
    """Stato (o attributo) di un'entità → numero. Solleva ValueError con un messaggio leggibile."""
    if not isinstance(state_obj, dict):
        raise ValueError("risposta non valida")
    if attr:
        attrs = state_obj.get("attributes") or {}
        if attr not in attrs:
            raise ValueError(f"attributo «{attr}» non presente")
        raw = attrs[attr]
    else:
        raw = state_obj.get("state")
    text = str(raw).strip().lower() if raw is not None else ""
    if text in mapping:
        return mapping[text]
    if isinstance(raw, bool):
        return 1.0 if raw else 0.0
    if not attr and text in ("unavailable", "unknown", ""):
        raise ValueError("entità non disponibile" if text == "unavailable" else "stato sconosciuto")
    try:
        num = float(text.replace(",", "."))
        if math.isfinite(num):
            return max(-1_000_000.0, min(1_000_000.0, num))
    except ValueError:
        pass
    if text in HA_ON:
        return 1.0
    if text in HA_OFF:
        return 0.0
    raise ValueError(f"valore non numerico «{str(raw)[:40]}»: aggiungi una conversione")


def ha_key(cred, entity, attr, mapping_text):
    key = f"ha:{cred}:{entity}" + (f":{attr}" if attr else "")
    mt = str(mapping_text or "").strip()
    if mt:
        key += "#" + hashlib.sha1(mt.encode("utf-8")).hexdigest()[:8]
    return key


def ha_want_graph(graph, ttl=HA_WANT_TTL):
    """Segna come richiesti i sensori dei nodi «ha» del grafo (sottografi compresi)."""
    now, new = time.time(), False
    for n in _external_nodes_in_graph(graph or {}):
        if n.get("type") != "ha":
            continue
        p = n.get("params") or {}
        key = p.get("key")
        if not key or not p.get("entity") or not p.get("cred"):
            continue
        rec = _HA_WANTED.get(key)
        if rec is None:
            if len(_HA_WANTED) >= MAX_EXTERNAL_INPUTS:
                continue
            rec = _HA_WANTED[key] = {"cred": int(p["cred"]), "entity": p["entity"], "attr": p.get("attr", ""),
                                     "map": ha_parse_map(p.get("map")), "interval": int(p.get("interval", 60)),
                                     "next": 0.0, "error": None, "state": None, "ok_at": 0.0, "value": None}
            new = True
        rec["interval"] = min(rec["interval"], int(p.get("interval", 60)))
        rec["until"] = now + ttl
    if new and _HA_WAKE is not None:
        _HA_WAKE.set()


def ha_status(graph):
    """Stato dei nodi «ha» del grafo per l'editor: ultimo stato letto, errore, ora dell'ultima lettura."""
    out = {}
    for n in (graph or {}).get("nodes", []):
        if isinstance(n, dict) and n.get("type") == "ha":
            p = n.get("params") or {}
            rec = _HA_WANTED.get(p.get("key") or "")
            if not p.get("cred"):
                out[n.get("id")] = {"error": "scegli una connessione Home Assistant"}
            elif not p.get("entity"):
                out[n.get("id")] = {"error": "scrivi l'entità (per esempio sensor.temperatura)"}
            elif not HA_ENTITY_RE.fullmatch(p.get("entity", "")):
                out[n.get("id")] = {"error": "entità non valida (forma dominio.nome, per esempio sensor.temperatura)"}
            elif p.get("attr") and not HA_ATTR_RE.fullmatch(p["attr"]):
                out[n.get("id")] = {"error": "attributo non valido (lettere, numeri e _)"}
            elif rec:
                out[n.get("id")] = {"key": p["key"], "error": rec["error"], "state": rec["state"], "ok_at": rec["ok_at"],
                                    "value": rec.get("value")}
            else:
                out[n.get("id")] = {"key": p.get("key", ""), "error": None, "state": None, "ok_at": 0}
    return out


def ha_status_all():
    """Stato di tutti i sensori richiesti, per chiave (l'editor lo legge con GET /api/inputs)."""
    return {k: {"error": r["error"], "state": r["state"], "ok_at": r["ok_at"], "value": r.get("value")}
            for k, r in list(_HA_WANTED.items())}


async def ha_fetch_state(client, cred, entity):
    r = await client.get(f"{cred['url']}/api/states/{entity}",
                         headers={"Authorization": f"Bearer {cred.get('secret', '')}"})
    if r.status_code == 401:
        raise ValueError("token non valido (401)")
    if r.status_code == 404:
        raise ValueError(f"entità «{entity}» non trovata")
    if r.status_code >= 400:
        raise ValueError(f"Home Assistant ha risposto {r.status_code}")
    return r.json()


async def _ha_poll_cred(cred_id, recs):
    from credentials import get_credential
    cred = get_credential(cred_id)
    if not cred or cred.get("type") != "homeassistant":
        for _, rec in recs:
            rec["error"] = "connessione non trovata nelle Impostazioni"
        return {}, []
    changed, same = {}, []
    current, _ = get_external_inputs()
    try:
        async with httpx.AsyncClient(timeout=HA_TIMEOUT, verify=cred.get("verify_tls", True)) as client:
            states = {}
            for entity in {rec["entity"] for _, rec in recs}:
                try:
                    states[entity] = await ha_fetch_state(client, cred, entity)
                except Exception as exc:
                    states[entity] = exc
    except Exception as exc:
        states = {rec["entity"]: exc for _, rec in recs}
    for key, rec in recs:
        got = states.get(rec["entity"])
        if isinstance(got, Exception):
            msg = str(got) if isinstance(got, ValueError) else f"Home Assistant non raggiungibile ({type(got).__name__})"
            if rec["error"] != msg:
                log.warning(f"[ha] {rec['entity']}: {msg}")
            rec["error"] = msg
            continue
        try:
            value = ha_value(got, rec["attr"], rec["map"])
        except ValueError as exc:
            rec["error"], rec["state"] = str(exc), str((got or {}).get("state", ""))[:60]
            continue
        rec["error"], rec["ok_at"], rec["value"] = None, time.time(), value
        raw = (got.get("attributes") or {}).get(rec["attr"]) if rec["attr"] else got.get("state")
        unit = "" if rec["attr"] else str((got.get("attributes") or {}).get("unit_of_measurement") or "")
        rec["state"] = (str(raw)[:50] + (f" {unit}" if unit else "")).strip()
        if (current.get(key) or {}).get("value") == value:
            same.append(key)
        else:
            changed[key] = value
    return changed, same


async def ha_poller():
    """Servizio in background: interroga Home Assistant per i sensori richiesti dai grafi."""
    global _HA_WAKE
    _HA_WAKE = asyncio.Event()
    while True:
        try:
            _HA_WAKE.clear()                         # prima del giro: una richiesta che arriva durante le letture lo rifà subito
            now = time.time()
            for key in [k for k, rec in _HA_WANTED.items() if rec.get("until", 0) < now]:
                _HA_WANTED.pop(key, None)
            due = [(k, rec) for k, rec in _HA_WANTED.items() if rec["next"] <= now]
            by_cred = {}
            for key, rec in due:
                rec["next"] = now + max(10, rec["interval"])
                by_cred.setdefault(rec["cred"], []).append((key, rec))
            if by_cred:
                results = await asyncio.gather(*(_ha_poll_cred(cid, recs) for cid, recs in by_cred.items()))
                changed = {k: v for ch, _ in results for k, v in ch.items()}
                same = [k for _, sm in results for k in sm]
                if same:
                    touch_external_inputs(same)
                if changed:
                    try:
                        set_external_inputs(changed)
                    except ValueError as exc:
                        log.warning(f"[ha] {exc}")
            nxt = min((rec["next"] for rec in _HA_WANTED.values()), default=now + 30)
            try:
                await asyncio.wait_for(_HA_WAKE.wait(), timeout=max(0.5, min(30.0, nxt - time.time())))
            except asyncio.TimeoutError:
                pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:                     # il servizio non deve mai fermarsi
            log.warning(f"[ha] errore nel servizio: {exc}")
            await asyncio.sleep(5)


def _set_active_frame(device_id, frames, fps, width, height, color, palette, rgb, running=True):
    active_frames[device_id] = {
        "rev": next(_rev_counter), "frames": frames, "fps": fps,
        "width": width, "height": height, "color": color,
        "palette": palette, "rgb": rgb,
        "running": running, "updated_at": time.time(), "frame_index": 0}


def _mark_running(device_id, running):
    active = active_frames.get(device_id)
    if active is None:
        return
    now = time.time()
    if not running and active.get("running"):
        frames = active.get("frames") or []
        if frames:
            fps = max(1, int(active.get("fps", 1)))
            elapsed = max(0.0, now - float(active.get("updated_at", now)))
            active["frame_index"] = int(elapsed * fps) % len(frames)
    elif running:
        active["updated_at"] = now
    active["running"] = running


# ─── Logging su file (per analisi storica) ───────────────────────────────────
LOG_FILE       = os.getenv("LOG_FILE", "/data/pixelanim.log")
LOG_MAX_BYTES  = int(os.getenv("LOG_MAX_BYTES", "5000000"))
LOG_BACKUPS    = int(os.getenv("LOG_BACKUPS", "3"))

log = logging.getLogger("pixelanim")
log.setLevel(logging.INFO)


def _setup_logging():
    """stdout: messaggio nudo (docker logs invariato). File: con timestamp."""
    if log.handlers:
        return
    log.propagate = False
    try:
        Path(LOG_FILE).parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(LOG_FILE, maxBytes=LOG_MAX_BYTES,
                                  backupCount=LOG_BACKUPS, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s",
                                           datefmt="%Y-%m-%d %H:%M:%S"))
        log.addHandler(fh)
    except OSError as exc:
        print(f"[log] impossibile aprire {LOG_FILE}: {exc}", flush=True)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(sh)


# ─── Statistiche runtime (in memoria, sempre accurate) ──────────────────────
_STATS_MAX_DURATIONS = int(os.getenv("STATS_MAX_DURATIONS", "5000"))
_STATS_MAX_ERRORS    = 100

_stats = {
    "started_at": time.time(),
    "render": {
        "total": 0, "hit": 0, "miss": 0, "bypass": 0,
        "durations": deque(maxlen=_STATS_MAX_DURATIONS),
        "by_scope": {},       # static/hour/minute/second/other -> {hit,miss,bypass}
        "by_resolution": {},  # "WxH" -> {hit,miss,bypass}
        "by_fps": {},         # fps (str) -> {hit,miss,bypass}
    },
    "play_item": {
        "total": 0,
        "by_kind": {},        # kind -> count
        "by_device": {},      # device_id (str) -> count
    },
    "errors": deque(maxlen=_STATS_MAX_ERRORS),
}


def _scope_type(scope: str) -> str:
    if scope == "static":
        return "static"
    if len(scope) == 7:      # tHHMMSS
        return "second"
    if len(scope) == 5:      # tHHMM
        return "minute"
    if len(scope) == 3:      # tHH
        return "hour"
    return "other"


def _bump(bucket: dict, key, field: str):
    slot = bucket.setdefault(str(key), {"hit": 0, "miss": 0, "bypass": 0})
    slot[field] = slot.get(field, 0) + 1


def _stats_record_render(status: str, scope: str, width: int, height: int,
                          fps: int, duration: float):
    r = _stats["render"]
    r["total"] += 1
    r[status] += 1
    r["durations"].append(float(duration))
    stype = _scope_type(scope)
    _bump(r["by_scope"], stype, status)
    _bump(r["by_resolution"], f"{width}x{height}", status)
    _bump(r["by_fps"], fps, status)


def _stats_record_play(device_id, kind: str):
    p = _stats["play_item"]
    p["total"] += 1
    p["by_kind"][kind] = p["by_kind"].get(kind, 0) + 1
    p["by_device"][str(device_id)] = p["by_device"].get(str(device_id), 0) + 1


def _stats_record_error(msg: str):
    _stats["errors"].append({
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "msg": msg,
    })


def _percentile(sorted_values, p: float):
    if not sorted_values:
        return None
    k = int(round((len(sorted_values) - 1) * p))
    return sorted_values[k]


def _pct(part, total):
    return f"{(part / total * 100):5.1f}%" if total else "  n/a "


def _build_stats() -> dict:
    r, p = _stats["render"], _stats["play_item"]
    durations = sorted(r["durations"])
    return {
        "uptime_sec": round(time.time() - _stats["started_at"], 1),
        "render": {
            "total": r["total"],
            "hit": r["hit"], "miss": r["miss"], "bypass": r["bypass"],
            "hit_ratio": round(r["hit"] / r["total"], 3) if r["total"] else None,
            "duration_sec": {
                "count": len(durations),
                "min": round(durations[0], 3) if durations else None,
                "max": round(durations[-1], 3) if durations else None,
                "avg": round(sum(durations) / len(durations), 3) if durations else None,
                "p50": round(_percentile(durations, 0.50), 3) if durations else None,
                "p95": round(_percentile(durations, 0.95), 3) if durations else None,
            },
            "by_scope": r["by_scope"],
            "by_resolution": r["by_resolution"],
            "by_fps": r["by_fps"],
        },
        "play_item": {
            "total": p["total"],
            "by_kind": p["by_kind"],
            "by_device": p["by_device"],
        },
        # Trasmissione verso le board con un collegamento aperto (frame inviati, confermati, saltati…)
        "streams": {str(did): link.stream_stats() for did, link in list(links.items())
                    if link is not None and not link.closed},
        "cache": {
            "disabled": RENDER_CACHE_DISABLED,
            "entries": len(_render_result_cache),
            "frames": sum(len(e["result"]["frames"]) for e in _render_result_cache.values()),
            "max_entries": RENDER_RESULT_MAX,
            "max_frames": RENDER_RESULT_MAX_FRAMES,
            "disk": render_disk_usage(),
            "stats": dict(_render_cache_stats),
            # Richieste servite dalla cache (RAM o disco) sul totale delle richieste cachabili.
            # Ogni lettura da disco è prima un miss della RAM, quindi il denominatore resta hits + misses.
            # I pre-render in background non contano: non sono richieste di qualcuno.
            "hit_rate": (
                round((_render_cache_stats["hits"] + _render_disk_stats["hits"]) / (
                    _render_cache_stats["hits"] + _render_cache_stats["misses"]), 4)
                if (_render_cache_stats["hits"] + _render_cache_stats["misses"]) else None
            ),
        },
        "palette_cache": {
            "ttl_sec": PALETTE_CACHE_TTL,
            "loaded": _palette_cache["value"] is not None,
            "age_sec": round(time.time() - _palette_cache["ts"], 2)
                if _palette_cache["value"] is not None else None,
            "stats": dict(_palette_cache_stats),
            "hit_rate": (
                round(_palette_cache_stats["hits"] / (
                    _palette_cache_stats["hits"] + _palette_cache_stats["misses"]), 4)
                if (_palette_cache_stats["hits"] + _palette_cache_stats["misses"]) else None
            ),
        },
        "anim_cache": {
            "entries": len(ANIM_CACHE),
            "ids": sorted(ANIM_CACHE.keys()),
        },
        "recent_errors": list(_stats["errors"])[-20:],
    }


def _format_stats_text(s: dict) -> str:
    lines = ["=" * 62, " PixelAnim Broadcast — report", "=" * 62]
    if "uptime_sec" in s:
        lines.append(f" uptime: {s['uptime_sec']:.0f}s")
    if s.get("log_file"):
        lines.append(f" log:    {s['log_file']}")
        lines.append(f" righe:  {s.get('lines_analyzed', '?')} analizzate")

    r = s.get("render") or {}
    if r:
        lines += ["", " RENDER",
                  f"  totali: {r.get('total', 0)}",
                  f"  hit:    {r.get('hit', 0)}  ({_pct(r.get('hit', 0), r.get('total', 0))})",
                  f"  miss:   {r.get('miss', 0)} ({_pct(r.get('miss', 0), r.get('total', 0))})",
                  f"  bypass: {r.get('bypass', 0)}"]
        d = r.get("duration_sec") or {}
        if d.get("count"):
            lines.append(f"  durata: min={d['min']}s  p50={d['p50']}s  "
                         f"p95={d['p95']}s  avg={d['avg']}s  max={d['max']}s  "
                         f"(n={d['count']})")
        lines.append("")
        lines.append("  Per scope:")
        for k in ("static", "hour", "minute", "second", "other"):
            v = (r.get("by_scope") or {}).get(k)
            if v:
                t = v["hit"] + v["miss"] + v["bypass"]
                lines.append(f"   {k:8s}: {t:5d}  hit={v['hit']:5d} "
                             f"miss={v['miss']:5d} bypass={v['bypass']:5d} "
                             f"({_pct(v['hit'], t)})")
        lines.append("")
        lines.append("  Per risoluzione:")
        for k, v in sorted((r.get("by_resolution") or {}).items()):
            t = v["hit"] + v["miss"] + v["bypass"]
            lines.append(f"   {k:8s}: {t:5d} (hit {_pct(v['hit'], t)})")
        lines.append("")
        lines.append("  Per fps:")
        for k, v in sorted((r.get("by_fps") or {}).items(),
                            key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
            t = v["hit"] + v["miss"] + v["bypass"]
            lines.append(f"   {str(k):8s}: {t:5d} (hit {_pct(v['hit'], t)})")

    p = s.get("play_item") or {}
    if p:
        lines += ["", " PLAY ITEM", f"  totali: {p.get('total', 0)}"]
        for k, n in sorted((p.get("by_kind") or {}).items()):
            lines.append(f"   kind={k:10s} {n:5d}")
        if p.get("by_device"):
            lines.append("  Per device:")
            for k, n in sorted((p.get("by_device") or {}).items()):
                lines.append(f"   device={k:10s} {n:5d}")

    if s.get("streams"):
        lines += ["", " TRASMISSIONE"]
        for k, x in sorted(s["streams"].items(), key=lambda kv: int(kv[0])):
            lines.append(f"   device={k:4s} conferma={'sì' if x['ack_active'] else 'no'}  fps={x['fps_real']}/{x['fps']}  "
                         f"inviati={x['sent']}  saltati={x['dropped']}  rifiutati={x.get('rejected', 0)}  "
                         f"senza risposta={x.get('timeouts', 0)}")

    c = s.get("cache")
    if c:
        lines += ["", " CACHE",
                  f"  render: {'DISATTIVATA' if c['disabled'] else 'attiva'}",
                  f"   voci: {c['entries']}/{c['max_entries']}  "
                  f"frame: {c['frames']}/{c['max_frames']}"]
        ac = s.get("anim_cache") or {}
        dk = c.get("disk") or {}
        if dk:
            ds = dk.get("stats") or {}
            lines.append(f"   disco: {dk.get('files', 0)} render, {dk.get('bytes', 0) / 1048576:.1f}/"
                         f"{dk.get('max_bytes', 0) // 1048576} MB  letture: {ds.get('hits', 0)}  "
                         f"pre-render: {ds.get('prewarm', 0)} ({ds.get('prewarm_sec', 0):.1f}s)")
        lines.append(f"  animazioni: {ac.get('entries', 0)} "
                     f"({', '.join(str(i) for i in ac.get('ids', [])) or '—'})")

    errs = s.get("recent_errors")
    if errs:
        lines += ["", " ERRORI RECENTI"]
        for e in errs[-10:]:
            lines.append(f"  [{e['ts']}] {e['msg']}")

    return "\n".join(lines) + "\n"


def _tail_lines(path: str, max_lines: int):
    p = Path(path)
    if not p.exists():
        return []
    with p.open("r", encoding="utf-8", errors="replace") as f:
        return list(deque(f, maxlen=max_lines))

# ─── Host / PlayError ────────────────────────────────────────────────────────

HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                     r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


def checked_host(value):
    value = value.strip().rstrip(".")
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    if HOST_RE.match(value):
        return value.lower()
    raise HTTPException(400, "Indirizzo IP o nome host non valido")


class PlayError(Exception):
    def __init__(self, msg, status=502):
        super().__init__(msg)
        self.msg, self.status = msg, status


class BoardOffline(PlayError):
    """La board non risponde in rete: il palinsesto si sospende e si riprova ogni OFFLINE_RETRY secondi."""


# Errori del processo di invio (esp_stream.esp_error) che vogliono dire «board irraggiungibile»
OFFLINE_ERRORS = ("Dispositivo non raggiungibile", "La board non risponde")
OFFLINE_RETRY = 60.0


async def resolve_host(host):
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, None, family=socket.AF_INET, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # spesso è una board spenta che non annuncia più il suo nome in rete
        raise BoardOffline(f"Impossibile risolvere il nome host: {host}", 400)
    return infos[0][4][0]


# ─── Encoding ────────────────────────────────────────────────────────────────

def check_dims(device):
    w, h = int(device["width"]), int(device["height"])
    if (w, h) not in FIRMWARE_DIMS:
        raise PlayError(
            f"Board {w}×{h} non supportata dal firmware (FIRMWARE_DIMS={sorted(FIRMWARE_DIMS)}). "
            f"Flasha un firmware aggiornato o cambia le dimensioni della board.", 400)


def tile_frames(frames, src_w, src_h, dst_w, dst_h, repeat_x=1):
    if src_w <= 0 or src_h <= 0:
        return frames
    if repeat_x <= 0:
        repeat_x = 1
    if repeat_x * src_w > dst_w:
        repeat_x = max(1, dst_w // src_w)
    y_off = max(0, (dst_h - src_h) // 2)
    out = []
    for f in frames:
        pixels = f.get("pixels", [])
        new_pix = [[0] * dst_w for _ in range(dst_h)]
        for r in range(min(src_h, dst_h)):
            row = pixels[r] if r < len(pixels) else []
            for copy in range(repeat_x):
                x0 = copy * src_w
                if x0 >= dst_w:
                    break
                for c in range(min(src_w, dst_w - x0)):
                    new_pix[y_off + r][x0 + c] = row[c] if c < len(row) else 0
        out.append({"pixels": new_pix})
    return out


def upscale_frames(frames, k):
    """Ingrandimento nearest-neighbor di k× (es. 8×8 → 16×16): ogni pixel diventa un blocco k×k."""
    if k <= 1:
        return frames
    out = []
    for f in frames:
        rows = []
        for row in f.get("pixels", []):
            wide = [v for v in row for _ in range(k)]
            rows.extend(list(wide) for _ in range(k))
        out.append({"pixels": rows})
    return out


def effective_scale(device, item):
    """Fattore di zoom dell'elemento (animazione/grafo/testo/orologio): 1 = nessuno."""
    try:
        k = int((item or {}).get("scale") or 1)
    except (TypeError, ValueError):
        k = 1
    k = max(1, min(4, k))
    w, h = int(device["width"]), int(device["height"])
    return k if (w // k >= 1 and h // k >= 1) else 1


def encode_animation(frames, width, height, rotate=False):
    bpr = max(1, width // 8)
    out = []
    for frame in frames:
        pixels = frame.get("pixels", [])
        rows = []
        for r in range(height):
            row = []
            for block in range(bpr):
                byte = 0
                for bit in range(8):
                    col = block * 8 + bit
                    if col < width and r < len(pixels) and col < len(pixels[r]) and pixels[r][col]:
                        byte |= 1 << (7 - bit)
                row.append(byte)
            rows.append(row)
        if rotate:
            rows.reverse()
            rows = [list(reversed(row)) for row in rows]
            rows = [[int(f"{v:08b}"[::-1], 2) for v in row] for row in rows]
        out.append("".join(f"{v:02x}" for row in rows for v in row))
    return out


def encode_color(frames, width, height, rotate=False, binary=False):
    out = []
    for frame in frames:
        pixels = frame.get("pixels", [])
        cells = []
        for r in range(height):
            for c in range(width):
                try:
                    v = int(pixels[r][c]) if r < len(pixels) and c < len(pixels[r]) else 0
                except (TypeError, ValueError):
                    v = 0
                v = max(0, min(15, v))
                cells.append((1 if v else 0) if binary else v)
        if rotate:
            cells.reverse()
        out.append("".join(f"{v:x}" for v in cells))
    return out


def build_palette(use_palette, color, brightness, palette):
    entries = ["#000000"] * 16
    if use_palette:
        entries = ["#000000"] + palette[1:]
    else:
        entries[1] = color
    out = []
    for c in entries:
        out += [f"{round(int(c[i:i+2], 16) * brightness / 100):02x}" for i in (1, 3, 5)]
    return "".join(out)


# ─── Font 5×7 ────────────────────────────────────────────────────────────────

FONT_5X7 = {
    ' ': (0, 0), '!': (95,), '"': (3, 0, 3), '#': (20, 127, 20, 127, 20),
    '$': (36, 42, 127, 42, 18), '%': (35, 19, 8, 100, 98), '&': (54, 73, 85, 34, 80), "'": (5, 3),
    '(': (28, 34, 65), ')': (65, 34, 28), '*': (20, 8, 62, 8, 20), '+': (8, 8, 62, 8, 8),
    ',': (80, 48), '-': (8, 8, 8, 8, 8), '.': (96, 96), '/': (32, 16, 8, 4, 2),
    '0': (62, 81, 73, 69, 62), '1': (66, 127, 64), '2': (66, 97, 81, 73, 70),
    '3': (33, 65, 69, 75, 49), '4': (24, 20, 18, 127, 16), '5': (39, 69, 69, 69, 57),
    '6': (60, 74, 73, 73, 48), '7': (1, 113, 9, 5, 3), '8': (54, 73, 73, 73, 54),
    '9': (6, 73, 73, 41, 30), ':': (54, 54), ';': (86, 54), '<': (8, 20, 34, 65),
    '=': (20, 20, 20, 20, 20), '>': (65, 34, 20, 8), '?': (2, 1, 81, 9, 6),
    '@': (50, 73, 121, 65, 62), 'A': (126, 17, 17, 17, 126), 'B': (127, 73, 73, 73, 54),
    'C': (62, 65, 65, 65, 34), 'D': (127, 65, 65, 34, 28), 'E': (127, 73, 73, 73, 65),
    'F': (127, 9, 9, 9, 1), 'G': (62, 65, 73, 73, 122), 'H': (127, 8, 8, 8, 127),
    'I': (65, 127, 65), 'J': (32, 64, 65, 63, 1), 'K': (127, 8, 20, 34, 65),
    'L': (127, 64, 64, 64, 64), 'M': (127, 2, 12, 2, 127), 'N': (127, 4, 8, 16, 127),
    'O': (62, 65, 65, 65, 62), 'P': (127, 9, 9, 9, 6), 'Q': (62, 65, 81, 33, 94),
    'R': (127, 9, 25, 41, 70), 'S': (70, 73, 73, 73, 49), 'T': (1, 1, 127, 1, 1),
    'U': (63, 64, 64, 64, 63), 'V': (31, 32, 64, 32, 31), 'W': (63, 64, 56, 64, 63),
    'X': (99, 20, 8, 20, 99), 'Y': (7, 8, 112, 8, 7), 'Z': (97, 81, 73, 69, 67), '[': (127, 65, 65),
    '\\': (2, 4, 8, 16, 32), ']': (65, 65, 127), '^': (4, 2, 1, 2, 4), '_': (64, 64, 64, 64, 64),
    '`': (1, 2, 4), 'a': (32, 84, 84, 84, 120), 'b': (127, 72, 68, 68, 56),
    'c': (56, 68, 68, 68, 32), 'd': (56, 68, 68, 72, 127), 'e': (56, 84, 84, 84, 24),
    'f': (8, 126, 9, 1, 2), 'g': (12, 82, 82, 82, 62), 'h': (127, 8, 4, 4, 120), 'i': (68, 125, 64),
    'j': (32, 64, 68, 61), 'k': (127, 16, 40, 68), 'l': (65, 127, 64), 'm': (124, 4, 24, 4, 120),
    'n': (124, 8, 4, 4, 120), 'o': (56, 68, 68, 68, 56), 'p': (124, 20, 20, 20, 8),
    'q': (8, 20, 20, 24, 124), 'r': (124, 8, 4, 4, 8), 's': (72, 84, 84, 84, 32),
    't': (4, 63, 68, 64, 32), 'u': (60, 64, 64, 32, 124), 'v': (28, 32, 64, 32, 28),
    'w': (60, 64, 48, 64, 60), 'x': (68, 40, 16, 40, 68), 'y': (12, 80, 80, 80, 60),
    'z': (68, 100, 84, 76, 68), '{': (8, 54, 65), '|': (127,), '}': (65, 54, 8),
    '~': (16, 8, 8, 16, 8)}

DIGITS_3X5 = {
    "0": ("111", "101", "101", "101", "111"), "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"), "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"), "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"), "7": ("111", "001", "001", "001", "001"),
    "8": ("111", "101", "111", "101", "111"), "9": ("111", "101", "111", "001", "111")}


def _build_accented():
    for ch, (base, kind) in {"à": ("a", "g"), "è": ("e", "g"), "é": ("e", "a"),
                             "ì": ("i", "g"), "ò": ("o", "g"), "ù": ("u", "g")}.items():
        cols = [c & ~0b11 for c in FONT_5X7[base]]
        mid = len(cols) // 2
        if kind == "g":
            cols[max(mid - 1, 0)] |= 1
        else:
            cols[min(mid + 1, len(cols) - 1)] |= 1
        cols[mid] |= 2
        FONT_5X7[ch] = tuple(cols)
    FONT_5X7["°"] = (2, 5, 2)


_build_accented()
_PUNCT = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...",
          "\u00a0": " ", "\n": " ", "\t": " ", "\r": " "}


def normalize_text(text):
    out = []
    for ch in unicodedata.normalize("NFC", text):
        if ch in FONT_5X7:
            out.append(ch)
        elif ch in _PUNCT:
            out.append(_PUNCT[ch])
        else:
            base = unicodedata.normalize("NFD", ch)[0]
            if ch in "ÀÈÉÌÒÙ" and base in FONT_5X7:
                out.append(base + "'")
            else:
                out.append(base if base in FONT_5X7 else "?")
    return "".join(out)


def text_columns(text):
    cols = []
    for ch in normalize_text(text):
        if cols:
            cols.append(0)
        cols.extend(FONT_5X7[ch])
    return cols


# ─── Font dei nodi Testo e Ora ───────────────────────────────────────────────
# Parametro "font" dei nodi: "5x7" (o assente) = font storico, disegnato con text_columns come sempre;
# "3x5" = cifre piccole; un numero = font creato nella scheda Font (con "font_name" per ritrovarlo per nome).

def _builtin_fonts():
    f57 = {"id": "5x7", "name": "5×7", "height": 7, "spacing": 1, "builtin": True,
           "glyphs": {ch: list(cols) for ch, cols in FONT_5X7.items()}}
    g35 = {d: [sum(1 << r for r in range(5) if DIGITS_3X5[d][r][c] == "1") for c in range(3)] for d in DIGITS_3X5}
    g35.update({":": [10], " ": [0], "-": [4, 4, 4], ".": [16]})
    f35 = {"id": "3x5", "name": "3×5", "height": 5, "spacing": 1, "builtin": True, "glyphs": g35}
    return {"5x7": f57, "3x5": f35}


BUILTIN_FONTS = _builtin_fonts()
_FONT_CACHE = {}          # font letti dal database durante un render (svuotata a ogni render_graph)


def _node_font(p):
    """Font scelto in un nodo Testo/Ora: None = 5×7 storico; altrimenti {height, spacing, glyphs}."""
    f = str(p.get("font") or "")
    if f in ("", "5x7"):
        return None
    if f in BUILTIN_FONTS:
        return BUILTIN_FONTS[f]
    key = (f, str(p.get("font_name") or ""))
    if key not in _FONT_CACHE:
        try:
            _FONT_CACHE[key] = font_store.load_font(f, key[1])
        except Exception:
            _FONT_CACHE[key] = None
    return _FONT_CACHE[key]          # None (font cancellato o mancante) = si torna al 5×7


def font_text_columns(text, font):
    """Colonne del testo con il font del nodo (None = 5×7 storico, identico a text_columns)."""
    if font is None:
        return text_columns(text)
    glyphs, gap = font["glyphs"], [0] * font["spacing"]
    cols = []
    for ch in unicodedata.normalize("NFC", text):
        for c in _PUNCT.get(ch, ch) if ch not in glyphs else ch:
            g = glyphs.get(c)
            if g is None:
                base = unicodedata.normalize("NFD", c)[0]
                for alt in (c.swapcase(), base, base.swapcase(), "?"):
                    if alt in glyphs:
                        g = glyphs[alt]
                        break
            if g is None:
                g = [0] * max(1, font["height"] // 3) if c == " " else None
            if g is None:
                continue                      # carattere che il font non ha
            if cols:
                cols.extend(gap)
            cols.extend(g)
    return cols


def _font_rows(font):
    return 7 if font is None else font["height"]


def _default_y0(height):
    return 1 if height <= 8 else max(1, (height - 8) // 2 + 1)


def cols_to_frame(cols, width, height, x0, y0=None):
    if y0 is None:
        y0 = _default_y0(height)
    frame = [[0] * width for _ in range(height)]
    for i, bits in enumerate(cols):
        x = x0 + i
        if 0 <= x < width:
            for r in range(7):
                if (bits >> r) & 1 and 0 <= y0 + r < height:
                    frame[y0 + r][x] = 1
    return frame


def render_text(text, width, height):
    cols = text_columns(text)
    if not any(cols):
        raise PlayError("Testo vuoto", 400)
    if len(cols) <= width:
        return [cols_to_frame(cols, width, height, (width - len(cols)) // 2)]
    return [cols_to_frame(cols, width, height, width - k) for k in range(1, len(cols) + width)]


def _digit_cols(d):
    g = list(FONT_5X7[d])
    left = (5 - len(g)) // 2
    return [0] * left + g + [0] * (5 - len(g) - left)


def _pair_3x5(s, height):
    y0 = max(0, (height - 5) // 2)
    frame = [[0] * 8 for _ in range(height)]
    for n, d in enumerate(s):
        for r, line in enumerate(DIGITS_3X5[d]):
            for c, v in enumerate(line):
                if v == "1" and 0 <= y0 + r < height:
                    frame[y0 + r][n * 4 + c] = 1
    return frame


def render_clock(width, height, now):
    hh, mm = f"{now.hour:02d}", f"{now.minute:02d}"
    if width >= 32:
        left = _digit_cols(hh[0]) + [0] + _digit_cols(hh[1])
        right = _digit_cols(mm[0]) + [0] + _digit_cols(mm[1])
        colon = list(FONT_5X7[":"])
        x0 = (width - (len(left) + len(right) + len(colon) + 2)) // 2
        on = left + [0] + colon + [0] + right
        off = left + [0] + [0] * len(colon) + [0] + right
        return [cols_to_frame(on, width, height, x0), cols_to_frame(off, width, height, x0)]
    h, m = _pair_3x5(hh, height), _pair_3x5(mm, height)
    return [h, h, m, m]


def local_now():
    try:
        return datetime.now(ZoneInfo(os.getenv("TZ") or "Europe/Rome"))
    except Exception:
        return datetime.now()


def clock_key():
    n = local_now()
    return (n.hour, n.minute)


def clock_key_seconds():
    n = local_now()
    return (n.hour, n.minute, n.second)


# ─── Grafi a nodi ────────────────────────────────────────────────────────────

GRAPH_SOURCE_TYPES = {"time", "random", "progress", "value"}
GRAPH_EXTERNAL_TYPES = {"external", "ha"}   # ha = sensore di Home Assistant (valore scritto da ha_poller)
GRAPH_MEASURE_TYPES = {"width"}
GRAPH_DERIVED_TYPES = {"math", "if", "for", "fmt"}   # fmt = Formato: testo da un modello printf
# "algo" è insieme un nodo di disegno e una sorgente di valori (uscite 1 e 2: link con from_port "1"/"2")
GRAPH_VALUE_TYPES = GRAPH_SOURCE_TYPES | GRAPH_EXTERNAL_TYPES | GRAPH_MEASURE_TYPES | GRAPH_DERIVED_TYPES | {"algo"}
GRAPH_CALC_TYPES = GRAPH_MEASURE_TYPES | GRAPH_DERIVED_TYPES | {"algo"}
GRAPH_ALGO_BIND_PORTS = {"in1", "in2"}
GRAPH_MATH_OPS = {"add", "sub", "mul", "div"}
GRAPH_DRAW_TYPES = {"pixel", "line", "rect", "text", "clock", "gradient", "bitmap", "circle", "polygon", "arc", "gauge", "subgraph", "animation", "algo", "viewport",
                    "tr_from", "tr_to"}
# "if" (Se) è insieme un modificatore (sceglie tra gli ingressi grafici "si" e "no") e un nodo numerico
# (uscita "v": il valore se vera o se falsa, link con from_port "v").
# "for" (Per) ridisegna l'ingresso "in" per ogni valore di i da "inizio" a "fine" con "passo" e sovrappone i risultati;
# i esce dalla porta numerica "i" (link con from_port "i") e può pilotare i nodi dentro il suo ingresso.
GRAPH_MOD_TYPES = {"repeat", "combine", "color", "move", "rotate", "scale", "mirror", "blink", "trail", "viewport", "mix", "if", "for"}
# Nodi disponibili solo nei grafi di tipo "transition" (effetti tra un elemento del palinsesto e il successivo):
#   tr_from = frame uscente · tr_to = frame entrante · progress = avanzamento 0→1 · mix = miscela da/a
GRAPH_TRANSITION_TYPES = {"tr_from", "tr_to", "progress", "mix"}
GRAPH_TR_CURVES = {"linear", "in", "out", "inout"}
GRAPH_TR_UNITS = {"w", "h", "pct", "px"}
GRAPH_MIX_MODES = {"fade", "dissolve", "mask"}
TRANSITION_MAX_FRAMES = 300
GRAPH_OUT_TYPES = GRAPH_DRAW_TYPES.union(GRAPH_MOD_TYPES)
GRAPH_NODE_TYPES = GRAPH_OUT_TYPES.union(GRAPH_VALUE_TYPES)
GRAPH_TIME_MODES = {"linear", "pingpong", "sine", "once"}
GRAPH_BIND_PORTS = {"x", "y", "w", "h", "scale", "r", "ry", "x2", "y2", "lati", "rot", "ri", "ang", "th"}
GRAPH_REPEAT_BIND_PORTS = {"x", "y", "dx", "dy", "nx", "ny"}
GRAPH_MATH_BIND_PORTS = {"va", "vb"}
GRAPH_IF_BIND_PORTS = {"va", "vb", "vy", "vn"}      # A, B della condizione; valore se vera / se falsa
GRAPH_IF_MAX_COND = 200
GRAPH_FOR_BIND_PORTS = {"inizio", "fine", "passo"}
GRAPH_FOR_MAX = 64                                     # giri al massimo per nodo Per
GRAPH_TEXT_BIND_PORTS = {"text"}
GRAPH_FMT_BIND_PORTS = {"va", "vb", "vc"}             # A, B, C del nodo Formato
# Nodo Gauge, oltre a x, y, w, h e th: angoli, minimo, massimo, valore, lunghezza e spessore dell'indicatore
GRAPH_GAUGE_BIND_PORTS = {"a0", "a1", "vmin", "vmax", "val", "len", "nth"}
GRAPH_GAUGE_INDICATORS = {"line", "arrow", "dot", "tick", "bar"}
GRAPH_FMT_MAX = 120                                    # caratteri del modello e del testo prodotto
GRAPH_COLOR_BIND_PORTS = {"col"}                      # Colore del nodo Colora (indice della palette)
MAX_GRAPH_NODES = 100
GRAPH_CANVAS_W, GRAPH_CANVAS_H = 6000, 4000
# Spazio della tela dell'editor anche a sinistra e sopra l'origine: i nodi possono avere X fino a -3000 e Y fino a -2000.
GRAPH_CANVAS_OX, GRAPH_CANVAS_OY = 3000, 2000
GRAPH_FILE_FORMAT, GRAPH_BUNDLE_FORMAT, GRAPH_FILE_VERSION = "pixelanim-graph", "pixelanim-graphs", 1
MAX_GRAPH_IMPORT = 200
MAX_GRAPH_JSON = 200_000     # dimensione massima del JSON di un grafo (caratteri)
MAX_SUBGRAPH_DEPTH = 3
GRAPH_SUB_SIZES = {"8x8", "16x8", "32x8", "8x16", "16x16", "32x16", "32x32"}
ANIM_TTL = 60
MAX_ANIM_FRAMES, MAX_ANIM_DIM = 1000, 64
# Nodo algoritmico (script Python)
ALGO_MAX_SCRIPT = 20000                                   # caratteri
ALGO_MAX_FRAMES = 600                                     # frame per ciclo
ALGO_TIME_BUDGET = float(os.getenv("ALGO_TIME_BUDGET", "4"))   # secondi di CPU per nodo
ALGO_MEM_MB = int(os.getenv("ALGO_MEM_MB", "256"))             # memoria extra consentita allo script


def _pi(p, key, lo, hi, default):
    try:
        v = int(p.get(key, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _pf(p, key, default):
    try:
        return float(p.get(key, default))
    except (TypeError, ValueError):
        return default


def _time_once_frames(p, fps):
    """Frame di un nodo Tempo "Una volta": ritardo + periodo + attesa finale ("Poi fermo per", sul massimo)."""
    delay = max(0.0, min(3600.0, _pf(p, "delay", 0)))
    hold = max(0.0, min(3600.0, _pf(p, "hold", 0)))
    return max(1, math.ceil((delay + max(1, _pi(p, "period", 1, 3600, 4)) + hold) * max(1, fps)))


def _eval_time(p, t_sec):
    period = max(1, _pi(p, "period", 1, 3600, 4))
    mode = p.get("mode", "linear")
    if mode == "once":
        # Una volta: dopo il ritardo va da min a max in un periodo, poi resta fermo su max fino alla fine del ciclo
        # (che dura almeno ritardo + periodo + "Poi fermo per", vedi _time_once_frames).
        delay = max(0.0, min(3600.0, _pf(p, "delay", 0)))
        v01 = max(0.0, min(1.0, (t_sec - delay) / period))
    else:
        phase = float(p.get("phase", 0) or 0) % 1.0
        v01 = ((t_sec / period) + phase) % 1.0
    if mode == "pingpong":
        v01 = v01 * 2 if v01 < 0.5 else 2 - v01 * 2
    elif mode == "sine":
        v01 = 0.5 - 0.5 * math.cos(2 * math.pi * v01)
    lo, hi = _pi(p, "min", -256, 256, 0), _pi(p, "max", -256, 256, 31)
    q = _pi(p, "quantize", 0, 256, 1)
    v = lo + (hi - lo) * v01
    if q > 0:
        v = round(v / q) * q
    return int(round(v))


def _eval_random(p, k):
    seed, step = _pi(p, "seed", 0, 99999, 1), max(1, _pi(p, "step", 1, 256, 1))
    step_idx = k // step
    lo, hi = _pi(p, "min", -256, 256, 0), _pi(p, "max", -256, 256, 31)
    q = _pi(p, "quantize", 0, 256, 1)
    if hi < lo:
        lo, hi = hi, lo
    h = 2166136261
    for b in f"{int(seed)}:{int(step_idx)}".encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    v = lo + (h % (hi - lo + 1))
    if q > 0:
        v = round(v / q) * q
    return max(lo, min(hi, v))


MAX_KEYFRAMES = 200          # keyframe per ingresso
MAX_GRAPH_LENGTH = 3600.0    # durata massima (s) della timeline di un grafo


def _norm_keyframes(raw, text=False):
    """Keyframe puliti: [{"t": secondi, "v": valore}] in ordine di tempo, uno solo per istante.
    "e" (facoltativo) è la curva del tratto verso il keyframe successivo: in, out, inout; assente = lineare.
    Con text=True i valori sono testi (porta Testo), senza curve."""
    by_t = {}
    for kf in raw if isinstance(raw, list) else []:
        if not isinstance(kf, dict):
            continue
        t = _pf(kf, "t", -1.0)
        if not 0 <= t <= MAX_GRAPH_LENGTH:       # esclude anche NaN
            continue
        key = {"t": round(t, 6), "v": str(kf.get("v", ""))[:120] if text else _algo_num(_pf(kf, "v", 0.0))}
        if not text and kf.get("e") in ("in", "out", "inout"):
            key["e"] = kf["e"]
        by_t[key["t"]] = key
    if len(by_t) > MAX_KEYFRAMES:
        raise HTTPException(400, f"Troppi keyframe in un ingresso (massimo {MAX_KEYFRAMES})")
    return [by_t[t] for t in sorted(by_t)]


def _kf_ports(node_type):
    """Ingressi (porte blu) di un tipo di nodo che possono avere keyframe propri."""
    if node_type == "repeat":
        return GRAPH_REPEAT_BIND_PORTS
    if node_type == "if":
        return GRAPH_IF_BIND_PORTS
    if node_type == "for":
        return GRAPH_FOR_BIND_PORTS
    if node_type == "color":
        return GRAPH_COLOR_BIND_PORTS
    if node_type == "fmt":
        return GRAPH_FMT_BIND_PORTS
    if node_type in GRAPH_DERIVED_TYPES:
        return GRAPH_MATH_BIND_PORTS
    if node_type in GRAPH_DRAW_TYPES:
        return (GRAPH_BIND_PORTS | (GRAPH_ALGO_BIND_PORTS if node_type == "algo" else set())
                | (GRAPH_TEXT_BIND_PORTS if node_type == "text" else set())
                | (GRAPH_GAUGE_BIND_PORTS if node_type == "gauge" else set()))
    return set()


def _expand_keyframes(graph):
    """Grafo in cui ogni ingresso con keyframe (params.kf = {porta: [...]}) è collegato a un nodo Valore
    aggiunto al volo: da lì in poi vale tutto ciò che vale per un collegamento normale (durata del ciclo,
    movimento fluido, ordine di calcolo). Se la porta è già collegata vince il collegamento.
    Il grafo originale non viene modificato."""
    links = [l for l in graph.get("links", []) if isinstance(l, dict)]
    taken = {(l.get("to"), l.get("to_port", "x")) for l in links}
    new_nodes, new_links = [], []
    for n in graph.get("nodes", []):
        if not isinstance(n, dict) or not isinstance(n.get("id"), str):
            continue
        kf = (n.get("params") or {}).get("kf")
        if not isinstance(kf, dict):
            continue
        for port, keys in kf.items():
            if not keys or (n["id"], port) in taken or port not in _kf_ports(n.get("type")):
                continue
            vid = f"~kf:{port}:{n['id']}"
            new_nodes.append({"id": vid, "type": "value", "params": {"kf": keys}})
            new_links.append({"from": vid, "to": n["id"], "to_port": port})
    if not new_nodes:
        return graph
    return {**graph, "nodes": list(graph["nodes"]) + new_nodes, "links": links + new_links}


def _eval_keyframes(kfs, t_sec):
    """Valore all'istante t: fermo prima del primo e dopo l'ultimo keyframe; in mezzo segue la curva
    del tratto, scritta nel keyframe da cui parte (i testi non si interpolano: ognuno resta fino al keyframe successivo)."""
    if t_sec <= kfs[0]["t"]:
        return kfs[0]["v"]
    for a, b in zip(kfs, kfs[1:]):
        if abs(t_sec - b["t"]) < 1e-4:
            return b["v"]                        # sul keyframe il valore è esatto
        if t_sec < b["t"]:
            if isinstance(a["v"], str):
                return a["v"]
            return a["v"] + (b["v"] - a["v"]) * _tr_curve((t_sec - a["t"]) / (b["t"] - a["t"]), a.get("e"))
    return kfs[-1]["v"]


def _sec_frames(sec, fps):
    """Secondi → numero di frame, arrotondato come nell'editor (0,5 per eccesso)."""
    return int(math.floor(sec * max(1, fps) + 0.5))


def _eval_value(node, k, fps):
    p = node.get("params") or {}
    if node.get("type") == "value":
        # Valore: costante, oppure interpolato tra i suoi keyframe.
        return _eval_keyframes(p["kf"], k / max(1, fps)) if p.get("kf") else _algo_num(_pf(p, "v", 0.0))
    return _eval_random(p, k) if node.get("type") == "random" else _eval_time(p, k / max(1, fps))


def _tr_curve(u, name):
    if name == "in":
        return u * u
    if name == "out":
        return 1 - (1 - u) * (1 - u)
    if name == "inout":
        return u * u * (3 - 2 * u)
    return u


def _eval_progress(p, k, n, width, height):
    """Avanzamento della transizione: da `da` ad `a` (multipli dell'unità scelta) lungo i frame della clip."""
    u = 1.0 if n <= 1 else min(1.0, max(0.0, k / (n - 1)))
    u = _tr_curve(u, p.get("curve", "linear"))
    base = {"w": width, "h": height, "pct": 100, "px": 1}.get(p.get("unit", "w"), width)
    da, a = _pf(p, "da", 0.0), _pf(p, "a", 1.0)
    return int(round(base * (da + (a - da) * u)))


_HASH01 = {}


def _hash01(x, y, seed):
    key = (x, y, seed)
    v = _HASH01.get(key)
    if v is None:
        h = 2166136261
        for b in f"{seed}:{x}:{y}".encode("utf-8"):
            h = ((h ^ b) * 16777619) & 0xFFFFFFFF
        v = _HASH01[key] = h / 4294967296.0
    return v


def _node_active_at(node, t_sec):
    p = node.get("params") or {}
    rf, rt = _pf(p, "range_from", 0), _pf(p, "range_to", 0)
    if rf > 0 and t_sec < rf:
        return False
    if rt > 0 and t_sec > rt:
        return False
    return True


def _resolve(p, key, time_values, binds_for_node, lo, hi, default):
    src = binds_for_node.get(key)
    if src:
        v = time_values.get(src, default)
        return max(lo, min(hi, int(math.floor(v + 0.5))))
    return _pi(p, key, lo, hi, default)


def _resolve_num(p, key, time_values, binds_for_node, default):
    """Come _resolve, ma senza arrotondare (valori misurati, non coordinate)."""
    src = binds_for_node.get(key)
    return _algo_num(time_values.get(src, default) if src else p.get(key, default))


def graph_layers(graph):
    nodes = {n["id"]: n for n in graph.get("nodes", [])
             if isinstance(n, dict) and isinstance(n.get("id"), str)}
    order, seen = [], set()
    for link in graph.get("links", []):
        if not isinstance(link, dict) or link.get("to") != "out":
            continue
        frm = link.get("from")
        if frm in seen:
            continue
        n = nodes.get(frm)
        if not n or n.get("type") not in GRAPH_OUT_TYPES:
            continue
        order.append({"kind": "node", "node": n})
        seen.add(frm)
    return order


def graph_time_binds(graph):
    types = {n["id"]: n.get("type") for n in graph.get("nodes", [])
             if isinstance(n, dict) and isinstance(n.get("id"), str)}
    value_ids = {i for i, t in types.items() if t in GRAPH_VALUE_TYPES}
    binds = {}
    for link in graph.get("links", []):
        if not isinstance(link, dict):
            continue
        to, frm = link.get("to"), link.get("from")
        if not to or to == "out" or frm not in value_ids:
            continue
        port = link.get("to_port", "x")
        ok = (port in GRAPH_BIND_PORTS or port in GRAPH_REPEAT_BIND_PORTS or port in GRAPH_MATH_BIND_PORTS
              or (port in GRAPH_IF_BIND_PORTS and types.get(to) == "if")
              or (port in GRAPH_FOR_BIND_PORTS and types.get(to) == "for")
              or (port in GRAPH_COLOR_BIND_PORTS and types.get(to) == "color")
              or (port in GRAPH_FMT_BIND_PORTS and types.get(to) == "fmt")
              or (port in GRAPH_ALGO_BIND_PORTS and types.get(to) == "algo")
              or (port in GRAPH_TEXT_BIND_PORTS and types.get(to) == "text")
              or (port in GRAPH_GAUGE_BIND_PORTS and types.get(to) == "gauge"))
        if not ok:
            continue
        if types[frm] in ("algo", "if", "for"):   # uscite numeriche con nome: "<id>.<1|2>", "<id>.v" o "<id>.i"
            fp = str(link.get("from_port", ""))
            if fp not in {"algo": ("1", "2"), "if": ("v",), "for": ("i",)}[types[frm]]:
                continue
            frm = f"{frm}.{fp}"
        binds.setdefault(to, {})[port] = frm
    return binds


def _src_node(src):
    """Id del nodo da cui arriva un valore ("n5.2" -> "n5")."""
    return str(src).split(".", 1)[0]


def _sub_size(p):
    w, h = str(p.get("size", "8x8")).split("x")
    return int(w), int(h)


def _load_subgraph(p, stack=()):
    gid = _pi(p, "graph_id", 0, 10**9, 0)
    with device_db() as db:
        row = db.execute("SELECT id,data FROM graphs WHERE id=?", (gid,)).fetchone() if gid else None
        if row is None and p.get("graph_name"):
            row = db.execute("SELECT id,data FROM graphs WHERE name=? COLLATE NOCASE",
                             (str(p["graph_name"]),)).fetchone()
    if row is None or row["id"] in stack:
        return None
    try:
        g = json.loads(row["data"])
    except ValueError:
        return None
    if isinstance(g, dict) and g.get("kind") == "transition":
        return None                      # una transizione non si incorpora come grafo
    return (row["id"], g) if isinstance(g, dict) else None


def graph_time_nodes(graph):
    return {n["id"]: n for n in graph.get("nodes", [])
            if isinstance(n, dict) and n.get("type") in GRAPH_SOURCE_TYPES
            and isinstance(n.get("id"), str)}


def graph_calc_nodes(graph):
    return {n["id"]: n for n in graph.get("nodes", [])
            if isinstance(n, dict) and n.get("type") in GRAPH_CALC_TYPES
            and isinstance(n.get("id"), str)}


GRAPH_INPUT_KEYS = ("repeat", "combine_a", "combine_b", "color", "move", "rotate",
                    "scale", "mirror", "blink", "trail", "width", "viewport", "mix_a", "mix_b", "mix_m", "if_si", "if_no", "for")


def graph_inputs(nodes, links):
    inputs = {k: {} for k in GRAPH_INPUT_KEYS}
    for link in links:
        if not isinstance(link, dict):
            continue
        to, frm, port = link.get("to"), link.get("from"), link.get("to_port")
        if not to or to == "out":
            continue
        dst = nodes.get(to)
        if not dst:
            continue
        t = dst.get("type")
        if t == "combine":
            if port == "a":
                inputs["combine_a"][to] = frm
            elif port == "b":
                inputs["combine_b"][to] = frm
        elif t == "mix":
            if port in ("a", "b", "m"):
                inputs["mix_" + port][to] = frm
        elif t == "if":
            if port in ("si", "no"):
                inputs["if_" + port][to] = frm
        elif port == "in" and t in inputs:
            inputs[t][to] = frm
    return inputs


def _children(node, inputs):
    t, nid = node.get("type"), node.get("id")
    if t == "combine":
        return [inputs["combine_a"].get(nid), inputs["combine_b"].get(nid)]
    if t == "mix":
        return [inputs["mix_a"].get(nid), inputs["mix_b"].get(nid), inputs["mix_m"].get(nid)]
    if t == "if":
        return [inputs["if_si"].get(nid), inputs["if_no"].get(nid)]
    if t in inputs:
        return [inputs[t].get(nid)]
    return []


def _value_order(nodes, inputs, binds, calc):
    def deps(cid):
        out, seen = {_src_node(s) for s in binds.get(cid, {}).values() if _src_node(s) in calc}, set()
        stack = [inputs["width"].get(cid)] if nodes[cid].get("type") == "width" else []
        while stack:
            nid = stack.pop()
            if not nid or nid in seen or nid not in nodes:
                continue
            seen.add(nid)
            if nid in calc and nid != cid and nodes[nid].get("type") == "algo":
                out.add(nid)                 # un algo misurato da un nodo Larghezza va eseguito prima
            out.update(_src_node(s) for s in binds.get(nid, {}).values() if _src_node(s) in calc)
            stack.extend(_children(nodes[nid], inputs))
        return out

    order, state = [], {}

    def visit(cid):
        if state.get(cid):
            return
        state[cid] = 1
        for d in deps(cid):
            visit(d)
        state[cid] = 2
        order.append(cid)

    for cid in calc:
        visit(cid)
    return order


def _clamp_pos(d, key, hi, default, lo=0):
    try:
        v = int(round(float(d.get(key, default))))
    except (TypeError, ValueError, OverflowError):
        v = default
    d[key] = max(lo, min(hi, v))


def _check_acyclic(links, types=None):
    """Un nodo non può dipendere da se stesso. Fa eccezione l'uscita i del nodo Per: per costruzione pilota
    i nodi dentro il suo stesso ingresso (il valore è dato dal giro in corso, non da un calcolo circolare)."""
    edges = {}
    types = types or {}
    for l in links:
        frm, to = l.get("from"), l.get("to")
        if types.get(frm) == "for" and str(l.get("from_port")) == "i":
            continue
        if to and to != "out":
            edges.setdefault(frm, []).append(to)
    state = {}

    def cyclic(n):
        s = state.get(n)
        if s is not None:
            return s == 1
        state[n] = 1
        if any(cyclic(m) for m in edges.get(n, ())):
            return True
        state[n] = 2
        return False

    if any(cyclic(n) for n in list(edges)):
        raise HTTPException(400, "Il grafo contiene un anello: un nodo non può dipendere da se stesso")


def check_graph(graph):
    nodes, links = graph.get("nodes"), graph.get("links", [])
    if not isinstance(nodes, list) or not isinstance(links, list) \
            or len(nodes) > MAX_GRAPH_NODES or len(links) > 10 * MAX_GRAPH_NODES:
        raise HTTPException(400, "Grafo non valido o troppo grande")
    ids = {}
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") not in GRAPH_NODE_TYPES \
                or not isinstance(n.get("id"), str) or not isinstance(n.get("params", {}), dict):
            raise HTTPException(400, "Nodo non valido")
        if n["id"] in ids:
            raise HTTPException(400, f"Id nodo duplicato: {n['id'][:40]}")
        ids[n["id"]] = n
        if n["type"] in GRAPH_TRANSITION_TYPES and graph.get("kind") != "transition":
            raise HTTPException(400, f"Il nodo {n['type']} è disponibile solo nelle transizioni")
        prm = n.get("params")
        if isinstance(prm, dict):
            for ck in _COLOR_KEYS:
                if ck in prm:
                    nv = _norm_color_param(prm[ck])
                    if nv is None:
                        del prm[ck]
                    else:
                        prm[ck] = nv
        _clamp_pos(n, "x", GRAPH_CANVAS_W - 230, 30, -GRAPH_CANVAS_OX)
        _clamp_pos(n, "y", GRAPH_CANVAS_H - 200, 30, -GRAPH_CANVAS_OY)
        name = n.get("name")
        if isinstance(name, str) and name.strip():
            n["name"] = name.strip()[:40]
        else:
            n.pop("name", None)
        if n.get("collapsed") is not True:
            n.pop("collapsed", None)
        if n["type"] == "time":
            n.setdefault("params", {})["mode"] = (n["params"].get("mode", "linear")
                                                  if n["params"].get("mode") in GRAPH_TIME_MODES else "linear")
        if n["type"] == "width":
            n.setdefault("params", {})["misura"] = "box" if n["params"].get("misura") == "box" else "ink"
        if n["type"] in ("text", "clock") and "font" in (n.get("params") or {}):
            fp = n["params"]
            f = str(fp.get("font") or "5x7")
            fp["font"] = f if f in BUILTIN_FONTS or (f.isdigit() and len(f) < 10) else "5x7"
            if fp["font"] in BUILTIN_FONTS:
                fp.pop("font_name", None)
            else:
                fp["font_name"] = str(fp.get("font_name") or "")[:font_store.MAX_NAME]
        if n["type"] == "subgraph":
            sp = n.setdefault("params", {})
            sp["graph_id"] = max(0, _pi(sp, "graph_id", 0, 10**9, 0))
            sp["graph_name"] = str(sp.get("graph_name") or "")[:60]
            sp["size"] = sp.get("size") if sp.get("size") in GRAPH_SUB_SIZES else "8x8"
            sp["modo"] = "mono" if sp.get("modo") == "mono" else "color"
        if n["type"] == "animation":
            ap = n.setdefault("params", {})
            ap["anim_id"] = max(0, _pi(ap, "anim_id", 0, 10**9, 0))
            ap["anim_name"] = str(ap.get("anim_name") or "")[:60]
            ap["modo"] = "mono" if ap.get("modo") == "mono" else "color"
            ap["hold"] = _pi(ap, "hold", 1, 60, 1)
        if n["type"] == "algo":
            gp = n.setdefault("params", {})
            gp["w"] = _pi(gp, "w", 1, MAX_ANIM_DIM, 8)
            gp["h"] = _pi(gp, "h", 1, MAX_ANIM_DIM, 8)
            gp["frames"] = _pi(gp, "frames", 1, ALGO_MAX_FRAMES, 32)
            gp["seed"] = _pi(gp, "seed", 0, 99999, 1)
            gp["modo"] = "mono" if gp.get("modo") == "mono" else "color"
            gp["keep"] = bool(gp.get("keep"))
            for kk in ("in1", "in2"):
                gp[kk] = _algo_num(_pf(gp, kk, 0.0))
            if not isinstance(gp.get("script", ""), str):
                gp["script"] = ""
            if len(gp.get("script", "")) > ALGO_MAX_SCRIPT:
                raise HTTPException(400, f"Script del nodo troppo lungo (max {ALGO_MAX_SCRIPT} caratteri)")
        if n["type"] == "bitmap":
            bp = n.setdefault("params", {})
            bw = _pi(bp, "w", 1, 128, 8)
            bh = _pi(bp, "h", 1, 128, 8)
            raw_frames = bp.get("frames")
            if not isinstance(raw_frames, list) or not raw_frames:
                # Migrazione delle vecchie bitmap 8x8 (un bit per pixel).
                old = str(bp.get("bits", ""))
                if len(old) >= 16:
                    old = (old + "0" * 16)[:16]
                    f = []
                    for yy in range(8):
                        try:
                            byte = int(old[yy * 2:yy * 2 + 2], 16)
                        except ValueError:
                            byte = 0
                        f.extend(format(_pi(bp, "color", 0, 15, 1), "X") if byte & (1 << (7 - xx)) else "0" for xx in range(8))
                    raw_frames = ["".join(f)]
                    bw, bh = 8, 8
                else:
                    raw_frames = ["0" * (bw * bh)]
            clean = []
            for frame in raw_frames[:1000]:
                src = str(frame or "").upper()
                src = "".join(ch for ch in src if ch in "0123456789ABCDEF")
                clean.append((src + "0" * (bw * bh))[:bw * bh])
            bp["w"], bp["h"], bp["frames"] = bw, bh, clean or ["0" * (bw * bh)]
            bpal = bp.get("palette")      # palette propria della bitmap (facoltativa): 16 colori #rrggbb
            if isinstance(bpal, list) and len(bpal) == 16 and all(isinstance(c, str) and _HEX_RE.match(c.strip()) for c in bpal):
                bp["palette"] = ["#000000"] + [c.strip().lower() for c in bpal[1:]]
            else:
                bp.pop("palette", None)
            bp["modo"] = "mono" if bp.get("modo") == "mono" else "color"
            raw_durations = bp.get("frame_durations") if isinstance(bp.get("frame_durations"), list) else []
            bp["frame_durations"] = [max(20, min(10000, _pi({"v": raw_durations[i] if i < len(raw_durations) else 100}, "v", 20, 10000, 100))) for i in range(len(bp["frames"]))]
            bp.pop("bits", None)
            _bc = _norm_color_param(bp.get("color"))      # indice 0..15 oppure "#rrggbb" (usato in modalità monocromatica)
            bp["color"] = 1 if _bc is None else _bc
        if n["type"] == "external":
            ep = n.setdefault("params", {})
            key = str(ep.get("key") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", key):
                raise HTTPException(400, "Chiave Input esterno non valida (usa lettere, numeri, _, ., : o -)")
            ep["key"] = key
            ep["default"] = _algo_num(_pf(ep, "default", 0.0))
            ep["timeout"] = _pi(ep, "timeout", 0, 86400, 30)
        if n["type"] == "ha":
            hp = n.setdefault("params", {})
            try:
                cred = int(hp.get("cred") or 0)
            except (TypeError, ValueError):
                cred = 0
            # Entità o attributo incompleti (si stanno ancora scrivendo) non sono errori: il nodo resta non
            # configurato (chiave vuota, vale il predefinito) e lo stato nell'editor spiega cosa manca.
            entity = str(hp.get("entity") or "").strip().lower()[:100]
            attr = str(hp.get("attr") or "").strip()[:60]
            ha_ok = bool(HA_ENTITY_RE.fullmatch(entity)) and (not attr or bool(HA_ATTR_RE.fullmatch(attr)))
            hp["cred"], hp["entity"], hp["attr"] = max(0, cred), entity, attr
            hp["map"] = str(hp.get("map") or "")[:300]
            hp["default"] = _algo_num(_pf(hp, "default", 0.0))
            hp["interval"] = _pi(hp, "interval", 10, 3600, 60)
            # Chiave nel registro degli input esterni; il valore resta valido 3 letture (almeno 5 minuti),
            # poi, se Home Assistant non risponde, torna il valore predefinito.
            hp["key"] = ha_key(hp["cred"], entity, attr, hp["map"]) if (hp["cred"] and ha_ok) else ""
            hp["timeout"] = max(300, 3 * hp["interval"])
        if n["type"] == "value":
            vp = n.setdefault("params", {})
            vp["v"] = _algo_num(_pf(vp, "v", 0.0))
            kfs = _norm_keyframes(vp.pop("kf", None))
            if kfs:
                vp["kf"] = kfs
        elif isinstance(n.get("params"), dict) and "kf" in n["params"]:
            raw = n["params"].pop("kf")
            kf = {port: _norm_keyframes(raw[port], text=port == "text")
                  for port in sorted(_kf_ports(n["type"])) if port in raw} if isinstance(raw, dict) else {}
            kf = {port: keys for port, keys in kf.items() if keys}
            if kf:
                n["params"]["kf"] = kf
        if n["type"] == "math":
            n.setdefault("params", {})["op"] = n["params"].get("op") if n["params"].get("op") in GRAPH_MATH_OPS else "add"
        if n["type"] == "progress":
            pp = n.setdefault("params", {})
            pp["unit"] = pp.get("unit") if pp.get("unit") in GRAPH_TR_UNITS else "w"
            pp["curve"] = pp.get("curve") if pp.get("curve") in GRAPH_TR_CURVES else "linear"
            pp["da"] = max(-8.0, min(8.0, _pf(pp, "da", 0.0)))
            pp["a"] = max(-8.0, min(8.0, _pf(pp, "a", 1.0)))
        if n["type"] == "if":
            ip = n.setdefault("params", {})
            ip["cond"] = str(ip.get("cond") or "")[:GRAPH_IF_MAX_COND]
            try:
                _if_compile(ip["cond"])
            except ValueError as e:
                raise HTTPException(400, f"Condizione non valida nel nodo «{n.get('name') or 'Se'}»: {e}")
            for kk, dv in (("va", 0.0), ("vb", 0.0), ("vy", 1.0), ("vn", 0.0)):
                ip[kk] = _algo_num(_pf(ip, kk, dv))
        if n["type"] == "for":
            fp_ = n.setdefault("params", {})
            for kk, dv in (("inizio", 0.0), ("fine", 7.0), ("passo", 1.0)):
                fp_[kk] = _algo_num(_pf(fp_, kk, dv))
        if n["type"] == "gauge":
            gg = n.setdefault("params", {})
            gg["ind"] = gg.get("ind") if gg.get("ind") in GRAPH_GAUGE_INDICATORS else "line"
            for kk, dv in (("vmin", 0.0), ("vmax", 100.0), ("val", 50.0)):
                gg[kk] = _algo_num(_pf(gg, kk, dv))
        if n["type"] == "fmt":
            mp_ = n.setdefault("params", {})
            mp_["fmt"] = str(mp_.get("fmt") if mp_.get("fmt") is not None else "")[:GRAPH_FMT_MAX]
            for kk in ("va", "vb", "vc"):
                mp_[kk] = _algo_num(_pf(mp_, kk, 0.0))
        if n["type"] == "mix":
            mp = n.setdefault("params", {})
            mp["modo"] = mp.get("modo") if mp.get("modo") in GRAPH_MIX_MODES else "fade"
            mp["curve"] = mp.get("curve") if mp.get("curve") in GRAPH_TR_CURVES else "linear"
            mp["seed"] = _pi(mp, "seed", 0, 99999, 1)
    for l in links:
        if not isinstance(l, dict):
            raise HTTPException(400, "Link non valido")
        frm, to = l.get("from"), l.get("to")
        if frm not in ids:
            raise HTTPException(400, "Link da un nodo inesistente")
        if to is None or to == "out":
            if ids[frm]["type"] not in GRAPH_OUT_TYPES:
                raise HTTPException(400, f"Il nodo {ids[frm]['type']} non si può collegare all'uscita")
            continue
        if to not in ids:
            raise HTTPException(400, "Link verso un nodo inesistente")
        frm_node, to_node = ids[frm], ids[to]
        port = l.get("to_port", "x")
        if port in ("in", "a", "b", "m", "si", "no"):
            if to_node["type"] not in GRAPH_MOD_TYPES | GRAPH_MEASURE_TYPES:
                raise HTTPException(400, f"Il nodo {to_node['type']} non accetta input da disegno")
            if frm_node["type"] not in GRAPH_OUT_TYPES:
                raise HTTPException(400, "L'ingresso accetta solo nodi di disegno o modificatori")
            if to_node["type"] == "combine" and port not in ("a", "b"):
                raise HTTPException(400, "Il nodo Combina accetta solo le porte 'a' e 'b'")
            if to_node["type"] == "mix" and port not in ("a", "b", "m"):
                raise HTTPException(400, "Il nodo Mix accetta solo le porte 'a', 'b' e 'm'")
            if to_node["type"] == "if" and port not in ("si", "no"):
                raise HTTPException(400, "Il nodo Se accetta solo le porte 'si' e 'no'")
            if to_node["type"] not in ("combine", "mix", "if") and port != "in":
                raise HTTPException(400, f"Il nodo {to_node['type']} accetta solo la porta 'in'")
            continue
        if frm_node["type"] not in GRAPH_VALUE_TYPES:
            raise HTTPException(400, "Solo un nodo Valore, Tempo, Casuale, Input esterno, Larghezza, Matematica o Algoritmico può essere sorgente di un binding")
        if frm_node["type"] == "algo" and str(l.get("from_port")) not in ("1", "2"):
            raise HTTPException(400, "Un nodo Algoritmico si collega a una porta blu solo tramite le sue uscite 1 e 2")
        if frm_node["type"] == "if" and str(l.get("from_port")) != "v":
            raise HTTPException(400, "Un nodo Se si collega a una porta blu solo tramite la sua uscita numerica")
        if frm_node["type"] == "for" and str(l.get("from_port")) != "i":
            raise HTTPException(400, "Un nodo Per si collega a una porta blu solo tramite la sua uscita i")
        if frm_node["type"] == "for" and frm == to:
            raise HTTPException(400, "Il nodo Per non può usare la sua i per i propri Da, A e Passo")
        if frm_node["type"] == "fmt" and not ((to_node["type"] == "text" and port == "text")
                                              or (to_node["type"] == "fmt" and port in GRAPH_FMT_BIND_PORTS)):
            raise HTTPException(400, "L'uscita di un nodo Formato è un testo: si collega solo al Testo di un nodo Testo o ad A, B, C di un altro Formato")
        if to_node["type"] == "repeat":
            if port not in GRAPH_REPEAT_BIND_PORTS:
                raise HTTPException(400, f"Porta '{port}' non valida per Ripetizioni")
        elif to_node["type"] in GRAPH_DRAW_TYPES:
            if port not in _kf_ports(to_node["type"]):
                raise HTTPException(400, f"Porta '{port}' non valida")
        elif to_node["type"] in GRAPH_DERIVED_TYPES or to_node["type"] == "color":
            if port not in _kf_ports(to_node["type"]):
                raise HTTPException(400, f"Porta '{port}' non valida per {to_node['type']}")
        else:
            raise HTTPException(400, f"Il nodo {to_node['type']} non accetta binding")
    if graph.get("kind") == "transition":
        graph["kind"] = "transition"
        try:
            graph["duration"] = max(0.2, min(10.0, float(graph.get("duration", 1.5))))
        except (TypeError, ValueError, OverflowError):
            graph["duration"] = 1.5
    else:
        graph.pop("kind", None)
        graph.pop("duration", None)
    if graph.get("palette_mode") == "manual":
        gp = graph.get("palette")
        if not (isinstance(gp, list) and len(gp) == 16
                and all(isinstance(c, str) and _HEX_RE.match(c) for c in gp)):
            raise HTTPException(400, "La palette bloccata del grafo deve avere 16 colori #rrggbb")
        graph["palette"] = ["#000000"] + [c.lower() for c in gp[1:]]
    else:
        graph.pop("palette_mode", None)
        graph.pop("palette", None)
    # Durata della timeline in secondi ("Frame totali" nell'editor); assente = automatica.
    length = _pf(graph, "length", 0.0)
    if 0 < length <= MAX_GRAPH_LENGTH:
        graph["length"] = round(length, 6)
    else:
        graph.pop("length", None)
    # Misure dell'anteprima al momento del salvataggio ("32x8"): le riprende l'editor, il render non le usa.
    if not (isinstance(graph.get("size"), str) and re.fullmatch(r"[0-9]{1,3}x[0-9]{1,3}", graph["size"])):
        graph.pop("size", None)
    out = graph.get("out")
    if isinstance(out, dict):
        _clamp_pos(out, "x", GRAPH_CANVAS_W - 200, 620, -GRAPH_CANVAS_OX)
        _clamp_pos(out, "y", GRAPH_CANVAS_H - 200, 30, -GRAPH_CANVAS_OY)
    elif out is not None:
        graph["out"] = {"x": 620, "y": 30}
    _check_acyclic(links, {nid: nn.get("type") for nid, nn in ids.items()})
    if len(json.dumps(graph)) > MAX_GRAPH_JSON:
        raise HTTPException(413, "Grafo troppo grande")


def _digit3_cols(d):
    return [sum(1 << r for r in range(5) if DIGITS_3X5[d][r][c] == "1") for c in range(3)]


def _clock_cols(p, k, fps, now, width=32):
    part = p.get("part", "HH:MM")
    hh, mm, ss = f"{now.hour:02d}", f"{now.minute:02d}", f"{now.second:02d}"
    custom = _node_font(p) if str(p.get("font") or "") not in ("", "5x7", "3x5") else None
    if custom is not None:                   # font della scheda Font: cifre e due punti presi da lì
        gl = custom["glyphs"]
        dig = lambda d: list(gl.get(d, []))
        colon = list(gl.get(":", [0]))
        sep = [0] * custom["spacing"]
    else:
        small = p.get("font") == "3x5" or part == "alterna" or part == "HH:MM:SS"
        dig = _digit3_cols if small else _digit_cols
        colon = [10] if small else list(FONT_5X7[":"])
        sep = [0]
    blink = p.get("blink", True)

    def pair(s):
        return dig(s[0]) + sep + dig(s[1])

    def colon_k():
        if not blink:
            return colon
        return colon if (k % fps) * 2 < fps else [0] * len(colon)

    def colon_sec():
        if not blink:
            return colon
        return colon if now.second % 2 == 0 else [0] * len(colon)

    if part == "HH":
        return pair(hh)
    if part == "MM":
        return pair(mm)
    if part == "SS":
        return pair(ss)
    if part == "alterna":
        return pair(hh if (k // (2 * fps)) % 2 == 0 else mm)
    if part == "HH:MM:SS":
        if width >= 32:
            c = colon_sec()
            return pair(hh) + sep + c + sep + pair(mm) + sep + c + sep + pair(ss)
        phase = (now.second // 2) % 3
        if phase == 0:
            return pair(hh)
        if phase == 1:
            return pair(mm)
        return pair(ss)
    return pair(hh) + sep + colon_k() + sep + pair(mm)


def _anchor_x(ncols, width, x, align):
    if align == "center":
        return (width - ncols) // 2 + x
    if align == "right":
        return width - ncols - x
    return x


# ─── Colori liberi e palette per grafo ───────────────────────────────────────
# Durante il render i pixel non sono più indici 0..15 della palette globale ma id di un
# registro di colori RGB (0 = spento). Un colore di un elemento può essere:
#   · un intero 0..15  → voce della palette globale (come nei vecchi grafi)
#   · una stringa "#rrggbb" → colore libero
# A fine render finalize_frames() riduce i colori davvero usati a 15 (+ nero): in automatico
# sceglie i migliori, in modalità "manual" usa la palette bloccata del grafo.
# I frame escono come indici 0..15 insieme alla palette da mandare alla board.

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_COLOR_KEYS = ("color", "color_a", "color_b", "col")
_CS = {"rgb": [(0, 0, 0)], "idx": {(0, 0, 0): 0}, "gpal": None, "gcache": {}, "mixed": set()}


def _cs_reset(gpalette=None):
    _CS["rgb"] = [(0, 0, 0)]
    _CS["idx"] = {(0, 0, 0): 0}
    ok = isinstance(gpalette, (list, tuple)) and len(gpalette) == 16 \
        and all(isinstance(c, str) and _HEX_RE.match(c) for c in gpalette)
    _CS["gpal"] = list(gpalette) if ok else None
    _CS["gcache"] = {}
    _CS["mixed"] = set()       # id creati dal movimento fluido (sfumature), non disegnati dai nodi


def _hex_rgb(s):
    return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))


def _rgb_hex(c):
    return "#%02x%02x%02x" % (c[0], c[1], c[2])


def _reg(rgb):
    i = _CS["idx"].get(rgb)
    if i is None:
        i = len(_CS["rgb"])
        _CS["rgb"].append(rgb)
        _CS["idx"][rgb] = i
    return i


def _gid(i, default=1):
    """Indice 0..15 della palette globale → id nel registro (0 = spento)."""
    try:
        i = max(0, min(15, int(i)))
    except (TypeError, ValueError, OverflowError):
        i = default
    if i == 0:
        return 0
    c = _CS["gcache"].get(i)
    if c is None:
        c = _CS["gcache"][i] = _reg(_hex_rgb((_CS["gpal"] or DEFAULT_PALETTE)[i]))
    return c


def _cid(v, default=1):
    """Valore di un parametro colore (intero o "#rrggbb") → id nel registro."""
    if isinstance(v, str) and _HEX_RE.match(v.strip()):
        return _reg(_hex_rgb(v.strip()))
    if v is None or isinstance(v, bool):
        return _gid(default)
    return _gid(v, default)


def _bitmap_gid(p):
    """Per le bitmap: indice 0..15 del pixel → id nel registro. Usa la palette propria del nodo se c'è, altrimenti quella globale."""
    pal = p.get("palette") if isinstance(p, dict) else None
    if isinstance(pal, list) and len(pal) == 16 and all(isinstance(c, str) and _HEX_RE.match(c) for c in pal):
        cache = {}

        def f(i):
            i = max(0, min(15, int(i)))
            if i == 0:
                return 0
            r = cache.get(i)
            if r is None:
                r = cache[i] = _reg(_hex_rgb(pal[i]))
            return r
        return f
    return _gid


def _norm_color_param(v):
    """Normalizza un colore salvato nel grafo: "#rrggbb" minuscolo oppure intero 0..15; None se non valido."""
    if isinstance(v, str):
        s = v.strip()
        if _HEX_RE.match(s):
            return s.lower()
    if isinstance(v, bool):
        return None
    try:
        return max(0, min(15, int(v)))
    except (TypeError, ValueError, OverflowError):
        return None


_CH_W = (2.0, 4.0, 3.0)   # peso percettivo approssimato di R, G, B


def _color_dist(a, b):
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return 2 * dr * dr + 4 * dg * dg + 3 * db * db


def _quantize(items, k):
    """items: [(rgb, peso)] → al massimo k colori rappresentativi (median cut pesato + affinamento k-means)."""
    boxes = [list(items)]
    while len(boxes) < k:
        best = None
        for bi, box in enumerate(boxes):
            if len(box) < 2:
                continue
            wsum = sum(c[1] for c in box)
            for ch in range(3):
                vals = [c[0][ch] for c in box]
                rng = max(vals) - min(vals)
                if rng <= 0:
                    continue
                score = rng * _CH_W[ch] * math.sqrt(wsum)
                if best is None or score > best[0]:
                    best = (score, bi, ch)
        if best is None:
            break
        _, bi, ch = best
        box = sorted(boxes[bi], key=lambda c: (c[0][ch], c[0]))
        half, acc, cut = sum(c[1] for c in box) / 2.0, 0.0, 1
        for i, c in enumerate(box[:-1]):
            acc += c[1]
            cut = i + 1
            if acc >= half:
                break
        boxes[bi:bi + 1] = [box[:cut], box[cut:]]

    def centroid(group, fallback):
        w = sum(c[1] for c in group)
        if not w:
            return fallback
        return tuple(int(round(sum(c[0][ch] * c[1] for c in group) / w)) for ch in range(3))

    cents = [centroid(b, b[0][0]) for b in boxes]
    for _ in range(6):
        groups = [[] for _ in cents]
        for it in items:
            gi = min(range(len(cents)), key=lambda j: _color_dist(it[0], cents[j]))
            groups[gi].append(it)
        new = [centroid(g, cents[j]) for j, g in enumerate(groups)]
        if new == cents:
            break
        cents = new
    return cents


def finalize_frames(frames, graph):
    """Frame con id del registro → (frame con indici 0..15, palette di 16 colori #rrggbb)."""
    reg = _CS["rgb"]
    counts = Counter()
    for fr in frames:
        for row in fr:
            counts.update(row)
    counts.pop(0, None)

    gp = graph.get("palette") if isinstance(graph, dict) else None
    manual = isinstance(graph, dict) and graph.get("palette_mode") == "manual" \
        and isinstance(gp, list) and len(gp) == 16 \
        and all(isinstance(c, str) and _HEX_RE.match(c) for c in gp)

    lut = [0] * len(reg)
    if manual:
        palette = ["#000000"] + [c.lower() for c in gp[1:]]
        slots = [(i, _hex_rgb(palette[i])) for i in range(1, 16) if palette[i] != "#000000"] \
            or [(1, (0, 0, 0))]
        for cid in counts:
            lut[cid] = min(slots, key=lambda s: (_color_dist(reg[cid], s[1]), s[0]))[0]
    else:
        items = [(reg[cid], n) for cid, n in counts.items()]
        mixed = _CS.get("mixed") or set()
        base_ids = [cid for cid in counts if cid not in mixed]
        if len(items) > 15 and mixed and len(base_ids) < 15:
            # Movimento fluido: i colori disegnati dai nodi restano esatti, le sfumature si riducono
            # negli slot rimasti e prendono il colore più vicino tra originali e sfumature ridotte.
            base_ids.sort(key=lambda cid: -counts[cid])
            mix_items = [(reg[cid], counts[cid]) for cid in counts if cid in mixed]
            cents = [reg[cid] for cid in base_ids] + _quantize(mix_items, 15 - len(base_ids))
            for cid in counts:
                lut[cid] = (base_ids.index(cid) + 1) if cid not in mixed else \
                    min(range(len(cents)), key=lambda j: _color_dist(reg[cid], cents[j])) + 1
        elif len(items) <= 15:
            cents = [c for c, _ in sorted(items, key=lambda it: -it[1])]
            for cid in counts:
                lut[cid] = cents.index(reg[cid]) + 1
        else:
            cents = _quantize(items, 15)
            assign = {cid: min(range(len(cents)), key=lambda j: _color_dist(reg[cid], cents[j]))
                      for cid in counts}
            used = Counter()
            for cid, j in assign.items():
                used[j] += counts[cid]
            order = [j for j, _ in used.most_common()]
            rank = {j: r + 1 for r, j in enumerate(order)}
            cents = [cents[j] for j in order]
            for cid, j in assign.items():
                lut[cid] = rank[j]
        palette = ["#000000"] + [_rgb_hex(c) for c in cents] + ["#000000"] * (15 - len(cents))

    out = [[[lut[v] for v in row] for row in fr] for fr in frames]
    return out, palette


def _draw_cols(canvas, cols, x0, y0, color, width, height, rows=7):
    for i in range(max(0, -x0), min(len(cols), width - x0)):
        bits = cols[i]
        if not bits:
            continue
        for r in range(rows):
            if (bits >> r) & 1 and 0 <= y0 + r < height:
                canvas[y0 + r][x0 + i] = color


def _draw_gradient(canvas, x, y, w, h, direction, ca, cb, width, height):
    """ca, cb: id nel registro. Il gradiente è un vero passaggio RGB tra i due colori."""
    if w <= 0 or h <= 0:
        return
    ra, rb = _CS["rgb"][ca], _CS["rgb"][cb]
    vert = direction == "v"
    span = max(1, (h if vert else w) - 1)
    cache = {}
    for yy in range(max(0, y), min(height, y + h)):
        for xx in range(max(0, x), min(width, x + w)):
            s = (yy - y) if vert else (xx - x)
            c = cache.get(s)
            if c is None:
                t = s / span
                c = cache[s] = _reg(tuple(int(round(a + (b - a) * t)) for a, b in zip(ra, rb)))
            canvas[yy][xx] = c


def node_period(node, width, fps, time_nodes, binds_for_node, loops=None):
    p = node.get("params") or {}
    t = node["type"]
    periods = [1]
    if loops and node.get("id") in loops:
        periods.append(max(1, loops[node["id"]]))
    if t == "text" and p.get("mode") == "scroll":
        src_kf = ((time_nodes.get(binds_for_node.get("text")) or {}).get("params") or {}).get("kf")
        if src_kf and isinstance(src_kf[0]["v"], str):      # testo con keyframe: conta il più lungo
            text_len = max(len(font_text_columns(kf["v"], _node_font(p))) for kf in src_kf)
        else:
            text_len = 120 if binds_for_node.get("text") else len(font_text_columns(str(p.get("text", "")), _node_font(p)))
        periods.append(text_len + width)
    elif t == "clock":
        part, blink = p.get("part", "HH:MM"), p.get("blink", True)
        if part == "alterna":
            periods.append(4 * fps)
        elif part == "HH:MM:SS":
            periods.append(1)
        elif blink and part == "HH:MM":
            periods.append(fps)
    elif t == "random":
        step = max(1, _pi(p, "step", 1, 256, 1))
        periods.append(max(16, step * fps * 4))
    elif t == "blink":
        on, off = _pi(p, "on", 0, 99, 1), _pi(p, "off", 0, 99, 1)
        if on + off > 0:
            periods.append(on + off)
    elif t == "move":
        modo = p.get("modo", "ciclo")
        px = _pi(p, "px", 0, 256, 0) or max(1, width - 1)
        py = _pi(p, "py", 0, 256, 0) or max(1, 8 - 1)
        if modo == "rimbalzo":
            periods.append(max(2, 2 * px, 2 * py))
        else:
            periods.append(max(1, px, py))
    elif t == "rotate":
        if p.get("modo", "continuo") == "pendolo":
            vel = abs(_pf(p, "vel", 15))
            if vel > 0:
                periods.append(max(2, round(360 / vel)))
    elif t == "scale":
        if p.get("modo", "rimbalzo") == "rimbalzo":
            vel, rng = abs(_pf(p, "vel", 0.1)), _pf(p, "range", 1)
            if vel > 0:
                periods.append(max(2, round(2 * rng / vel)))
    elif t == "trail":
        n_count, step = _pi(p, "n", 0, 30, 3), _pi(p, "passo", 1, 30, 1)
        periods.append(max(2, n_count * step + 1))
    for src in binds_for_node.values():
        tnode = time_nodes.get(src)
        if tnode:
            tn_p = tnode.get("params") or {}
            if tnode.get("type") == "value":
                pass        # costante: non allunga il ciclo
            elif tnode.get("type") == "random":
                step = max(1, _pi(tn_p, "step", 1, 256, 1))
                periods.append(max(16, step * fps * 4))
            elif tn_p.get("mode") == "once":
                pass        # non si ripete: la sua durata allunga il ciclo in render_graph
            else:
                periods.append(max(1, _pi(tn_p, "period", 1, 3600, 4) * fps))
    cycle = 1
    for per in periods:
        cycle = math.lcm(cycle, per)
    return cycle


def _viewport_canvas(p, width, height):
    """Dimensioni della tela su cui il Viewport disegna le sorgenti "generiche" (pixel, linee, testo, modificatori...).
    0 = automatico: 4 volte la larghezza e 4 volte l'altezza del display (così X e Y hanno sempre spazio per muoversi)."""
    cw = _pi(p, "cw", 0, 512, 0) or min(512, width * 4)
    ch = _pi(p, "ch", 0, 256, 0) or min(256, height * 4)
    return cw, ch


def _plot_line(canvas, x0, y0, x1, y1, color, width, height, thick=1):
    """Linea di Bresenham (con spessore: pennello quadrato centrato sul tratto)."""
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx - dy
    off = thick // 2
    for _ in range(min(dx + dy + 1, 4000)):
        for by in range(thick):
            py = y0 - off + by
            if 0 <= py < height:
                row = canvas[py]
                for bx in range(thick):
                    px = x0 - off + bx
                    if 0 <= px < width:
                        row[px] = color
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def _draw_arc(canvas, cx, cy, r, start_deg, sweep_deg, thick, color, fill, width, height):
    """Arco di cerchio di raggio r: parte da start_deg e prosegue per sweep_deg gradi (0° = in alto, senso orario).
    Contorno spesso `thick` pixel verso l'interno (con thick=1 è lo stesso bordo del nodo Cerchio);
    con fill è un settore (fetta di torta). Un pixel è disegnato se il suo centro cade nell'arco."""
    if sweep_deg <= 0:
        return
    if r <= 0:
        if 0 <= cx < width and 0 <= cy < height:
            canvas[cy][cx] = color
        return
    full = sweep_deg >= 360
    outer = r + 0.5
    inner = -1.0 if fill else r - max(1, thick) + 0.5
    outer2, inner2 = outer * outer, (inner * inner if inner > 0 else -1.0)
    for yy in range(max(0, int(cy - outer) - 1), min(height, int(cy + outer) + 2)):
        for xx in range(max(0, int(cx - outer) - 1), min(width, int(cx + outer) + 2)):
            dx, dy = xx - cx, yy - cy
            d2 = dx * dx + dy * dy
            if d2 > outer2 or d2 < inner2:
                continue
            if not full and d2 > 0:
                a = math.degrees(math.atan2(dx, -dy))          # 0° in alto, cresce in senso orario (y verso il basso)
                if (a - start_deg) % 360 > sweep_deg + 1e-9:
                    continue
            canvas[yy][xx] = color


def _gauge_snap(c, d):
    """Pixel più vicino a c + d, simmetrico rispetto al centro c (che può cadere a metà tra due pixel)."""
    if abs(d) < 1e-9:
        return int(math.floor(c + 0.5))
    v = int(math.floor(c + abs(d) + 0.5 + 1e-9))
    return v if d > 0 else int(2 * c) - v


def _draw_gauge_arc(canvas, cx, cy, rx, ry, a0, a1, thick, color, width, height):
    """Arco (anche ellittico) tra gli angoli a0 e a1, in qualsiasi ordine; spessore verso l'interno.
    Con rx = ry è lo stesso bordo del nodo Arco."""
    start, sweep = min(a0, a1), abs(a1 - a0)
    ux, uy = max(rx, 0.5), max(ry, 0.5)

    def inside(dx, dy):
        return (dx / (rx + 0.5)) ** 2 + (dy / (ry + 0.5)) ** 2 <= 1.0 + 1e-9

    inner = rx - thick + 0.5
    for yy in range(max(0, math.floor(cy - ry)), min(height, math.ceil(cy + ry) + 1)):
        for xx in range(max(0, math.floor(cx - rx)), min(width, math.ceil(cx + rx) + 1)):
            dx, dy = xx - cx, yy - cy
            if not inside(dx, dy):
                continue
            if rx == ry:
                if inner > 0 and dx * dx + dy * dy < inner * inner:
                    continue
            elif (inside(dx - thick, dy) and inside(dx + thick, dy)
                  and inside(dx, dy - thick) and inside(dx, dy + thick)):
                continue
            if sweep < 360 and (dx or dy):
                a = (math.degrees(math.atan2(dx / ux, -dy / uy)) - start) % 360
                if sweep + 1e-6 < a < 360 - 1e-6:
                    continue
            canvas[yy][xx] = color


def _draw_gauge(canvas, x, y, w, h, a0, a1, frac, ind, length, nthick, track, thick, ca, cb, width, height):
    """Indicatore a quadrante inscritto nel riquadro x, y, w, h (che contiene il giro completo: il perno è al centro).
    Angoli in gradi, 0° in alto, senso orario; frac (0..1) è la posizione dell'indicatore tra a0 e a1.
    length è la lunghezza dell'indicatore in % del raggio. ca = colore dell'arco, cb = colore dell'indicatore."""
    rx, ry = (w - 1) / 2, (h - 1) / 2
    cx, cy = x + rx, y + ry
    if track:
        _draw_gauge_arc(canvas, cx, cy, rx, ry, a0, a1, thick, ca, width, height)
    ang = a0 + (a1 - a0) * frac
    if ind == "bar":
        if frac > 0:
            _draw_gauge_arc(canvas, cx, cy, rx, ry, a0, ang, thick, cb, width, height)
        return
    rad = math.radians(ang)
    vx, vy = rx * math.sin(rad), -ry * math.cos(rad)

    def at(f):
        return _gauge_snap(cx, vx * f), _gauge_snap(cy, vy * f)

    tx, ty = at(length / 100)
    if ind == "dot":
        _plot_line(canvas, tx, ty, tx, ty, cb, width, height, nthick)
        return
    sx, sy = at(1.0 if ind == "tick" else 0.0)            # la tacca parte dal bordo, la lancetta dal perno
    _plot_line(canvas, sx, sy, tx, ty, cb, width, height, nthick)
    size = math.hypot(vx, vy) * length / 100
    if ind == "arrow" and size >= 1:
        # Punta: due tratti a 45° all'indietro a partire dall'estremità.
        head = max(2.0, size * 0.35)
        back = math.atan2(-vy, -vx)
        for side in (-1, 1):
            b = back + side * math.pi / 4
            _plot_line(canvas, tx, ty, _gauge_snap(tx, head * math.cos(b)), _gauge_snap(ty, head * math.sin(b)),
                       cb, width, height, nthick)


def _draw_polygon(canvas, cx, cy, r, sides, rot_deg, color, fill, width, height, inner_pct=0):
    """Poligono regolare: `sides` vertici a distanza r dal centro; con rotazione 0 il primo vertice è in alto.
    Con inner_pct > 0 è una stella a `sides` punte: tra una punta e l'altra c'è un vertice a r * inner_pct / 100.
    Bordo con le linee di Bresenham (continuo); pieno = pixel con il centro dentro la figura, più il bordo."""
    if r <= 0:
        if 0 <= cx < width and 0 <= cy < height:
            canvas[cy][cx] = color
        return
    base = math.radians(rot_deg) - math.pi / 2
    if inner_pct > 0:
        radii = [r if i % 2 == 0 else r * inner_pct / 100 for i in range(2 * sides)]
    else:
        radii = [r] * sides
    n = len(radii)
    pts = [(cx + radii[i] * math.cos(base + 2 * math.pi * i / n), cy + radii[i] * math.sin(base + 2 * math.pi * i / n))
           for i in range(n)]
    sides = n
    if fill:
        y0, y1 = max(0, int(math.floor(min(p[1] for p in pts)))), min(height - 1, int(math.ceil(max(p[1] for p in pts))))
        for yy in range(y0, y1 + 1):
            # intersezioni della riga con i lati (regola pari/dispari sui centri dei pixel)
            xs = []
            for i in range(sides):
                (ax, ay), (bx, by) = pts[i], pts[(i + 1) % sides]
                if (ay <= yy < by) or (by <= yy < ay):
                    xs.append(ax + (yy - ay) * (bx - ax) / (by - ay))
            xs.sort()
            for a, b in zip(xs[0::2], xs[1::2]):
                for xx in range(max(0, math.ceil(a)), min(width - 1, math.floor(b)) + 1):
                    canvas[yy][xx] = color
    for i in range(sides):
        _plot_segment(canvas, pts[i], pts[(i + 1) % sides], color, width, height)


def _plot_segment(canvas, a, b, color, width, height):
    """Segmento tra due punti con coordinate non intere, un pixel per colonna (o riga) lungo l'asse principale.
    Il risultato non dipende dal verso del segmento: le figure simmetriche restano simmetriche."""
    (ax, ay), (bx, by) = a, b
    if abs(bx - ax) >= abs(by - ay):
        if ax > bx:
            (ax, ay), (bx, by) = (bx, by), (ax, ay)
        slope = (by - ay) / (bx - ax) if bx != ax else 0.0
        for xx in range(int(round(ax)), int(round(bx)) + 1):
            yy = int(round(ay + (xx - ax) * slope + 1e-9))
            if 0 <= xx < width and 0 <= yy < height:
                canvas[yy][xx] = color
    else:
        if ay > by:
            (ax, ay), (bx, by) = (bx, by), (ax, ay)
        slope = (bx - ax) / (by - ay)
        for yy in range(int(round(ay)), int(round(by)) + 1):
            xx = int(round(ax + (yy - ay) * slope + 1e-9))
            if 0 <= xx < width and 0 <= yy < height:
                canvas[yy][xx] = color


def _draw_ellipse(canvas, cx, cy, rx, ry, color, fill, width, height):
    """Ellisse con raggi rx (orizzontale) e ry (verticale). Vuota: i pixel interni che hanno almeno un vicino
    esterno, così il bordo resta continuo anche con ellissi molto schiacciate."""
    a2, b2 = (rx + 0.5) ** 2, (ry + 0.5) ** 2

    def inside(xx, yy):
        dx, dy = xx - cx, yy - cy
        return dx * dx / a2 + dy * dy / b2 <= 1.0

    y0, y1 = max(0, int(cy - ry) - 1), min(height, int(cy + ry) + 2)
    x0, x1 = max(0, int(cx - rx) - 1), min(width, int(cx + rx) + 2)
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            if not inside(xx, yy):
                continue
            if fill or not (inside(xx - 1, yy) and inside(xx + 1, yy) and inside(xx, yy - 1) and inside(xx, yy + 1)):
                canvas[yy][xx] = color


def _draw_node(canvas, node, k, width, height, fps, now, time_values, binds_for_node, ox=0, oy=0):
    """Disegna il nodo su `canvas`. Con ox/oy il canvas è più grande del display: il punto (0,0) del display
    sta in (ox, oy) e i limiti sono le dimensioni del canvas. L'impaginazione (allineamento, scorrimento del testo,
    Y predefinita) resta calcolata sul display width × height."""
    p = node.get("params") or {}
    t = node["type"]
    color = _cid(p.get("color"), 1)
    lw, lh = width, height                                   # display: per l'impaginazione
    width, height = len(canvas[0]) if canvas else 0, len(canvas)   # canvas: per i limiti
    x = _resolve(p, "x", time_values, binds_for_node, -256, 256, 0) + ox
    y = _resolve(p, "y", time_values, binds_for_node, -256, 256, _default_y0(lh)) + oy

    if t == "pixel":
        nx, ny = _pi(p, "nx", 1, 32, 1), _pi(p, "ny", 1, 32, 1)
        dx, dy = _pi(p, "dx", -256, 256, 1), _pi(p, "dy", -256, 256, 1)
        for j in range(ny):
            for i in range(nx):
                px, py = x + i * dx, y + j * dy
                if 0 <= px < width and 0 <= py < height:
                    canvas[py][px] = color
    elif t == "line":
        x2 = _resolve(p, "x2", time_values, binds_for_node, -256, 256, 7) + ox
        y2 = _resolve(p, "y2", time_values, binds_for_node, -256, 256, 7) + oy
        thick = _resolve(p, "th", time_values, binds_for_node, 1, 16, 1)
        nx, ny = _pi(p, "nx", 1, 32, 1), _pi(p, "ny", 1, 32, 1)
        ddx, ddy = _pi(p, "dx", -256, 256, 4), _pi(p, "dy", -256, 256, 4)
        for j in range(ny):
            for i in range(nx):
                ox, oy = i * ddx, j * ddy
                _plot_line(canvas, x + ox, y + oy, x2 + ox, y2 + oy, color, width, height, thick)
    elif t == "rect":
        w = _resolve(p, "w", time_values, binds_for_node, 0, 256, 1)
        h = _resolve(p, "h", time_values, binds_for_node, 0, 256, 1)
        nx, ny = _pi(p, "nx", 1, 32, 1), _pi(p, "ny", 1, 32, 1)
        ddx, ddy = _pi(p, "dx", -256, 256, 4), _pi(p, "dy", -256, 256, 4)
        for j in range(ny):
            for i in range(nx):
                x0, y0 = x + i * ddx, y + j * ddy
                for yy in range(max(0, y0), min(height, y0 + h)):
                    for xx in range(max(0, x0), min(width, x0 + w)):
                        if p.get("fill") or yy in (y0, y0 + h - 1) or xx in (x0, x0 + w - 1):
                            canvas[yy][xx] = color
    elif t == "gradient":
        w = _resolve(p, "w", time_values, binds_for_node, 1, 256, 8)
        h = _resolve(p, "h", time_values, binds_for_node, 1, 256, 8)
        ca, cb = _cid(p.get("color_a"), 1), _cid(p.get("color_b"), 7)
        direction = p.get("direction", "h")
        nx, ny = _pi(p, "nx", 1, 32, 1), _pi(p, "ny", 1, 32, 1)
        ddx, ddy = _pi(p, "dx", -256, 256, 8), _pi(p, "dy", -256, 256, 8)
        for j in range(ny):
            for i in range(nx):
                _draw_gradient(canvas, x + i * ddx, y + j * ddy, w, h, direction, ca, cb, width, height)
    elif t == "bitmap":
        bw = _pi(p, "w", 1, 128, 8)
        bh = _pi(p, "h", 1, 128, 8)
        frames = p.get("frames") if isinstance(p.get("frames"), list) else []
        bgid = _bitmap_gid(p)
        bmono = p.get("modo") == "mono"          # monocromatica: tutti i pixel non trasparenti usano il colore del nodo
        bmono_id = _cid(p.get("color"), 1) if bmono else 0
        if not frames:
            # Compatibilità in lettura con grafi non ancora normalizzati.
            old = (str(p.get("bits", "")) + "0" * 16)[:16]
            frame = []
            for yy in range(8):
                try: byte = int(old[yy * 2:yy * 2 + 2], 16)
                except ValueError: byte = 0
                frame.extend(format(_pi(p, "color", 0, 15, 1), "X") if byte & (1 << (7 - xx)) else "0" for xx in range(8))
            frames = ["".join(frame)]
            bw = bh = 8
        frame = str(frames[_bitmap_frame_index(p, k, fps)] or "")
        sc = _resolve(p, "scale", time_values, binds_for_node, 1, 16, 1)
        for yy in range(bh):
            for xx in range(bw):
                pos = yy * bw + xx
                try: pixel_color = int(frame[pos], 16)
                except (ValueError, IndexError): pixel_color = 0
                if not pixel_color:
                    continue
                pixel_color = bmono_id if bmono else bgid(pixel_color)
                if not pixel_color:
                    continue
                for dy in range(sc):
                    for dx in range(sc):
                        px, py = x + xx * sc + dx, y + yy * sc + dy
                        if 0 <= px < width and 0 <= py < height:
                            canvas[py][px] = pixel_color
    elif t == "polygon":
        r = _resolve(p, "r", time_values, binds_for_node, 0, 256, 4)
        sides = _resolve(p, "lati", time_values, binds_for_node, 3, 10, 5)
        rot = _resolve(p, "rot", time_values, binds_for_node, -3600, 3600, 0)
        inner = _resolve(p, "ri", time_values, binds_for_node, 5, 95, 50) if p.get("forma") == "star" else 0
        _draw_polygon(canvas, x, y, r, sides, rot, color, p.get("fill", False), width, height, inner)
    elif t == "arc":
        r = _resolve(p, "r", time_values, binds_for_node, 0, 256, 3)
        start = _resolve(p, "rot", time_values, binds_for_node, -3600, 3600, 0)
        sweep = _resolve(p, "ang", time_values, binds_for_node, 0, 360, 270)
        thick = _resolve(p, "th", time_values, binds_for_node, 1, 64, 1)
        _draw_arc(canvas, x, y, r, start, sweep, thick, color, p.get("fill", False), width, height)
    elif t == "gauge":
        def num(key, lo, hi, default):
            return _resolve(p, key, time_values, binds_for_node, lo, hi, default)
        vmin = _resolve_num(p, "vmin", time_values, binds_for_node, 0)
        vmax = _resolve_num(p, "vmax", time_values, binds_for_node, 100)
        val = _resolve_num(p, "val", time_values, binds_for_node, 50)
        # Fuori scala l'indicatore si ferma all'estremo; con minimo > massimo la scala è rovesciata.
        frac = max(0.0, min(1.0, (val - vmin) / (vmax - vmin))) if vmax != vmin else 0.0
        _draw_gauge(canvas, x, y, num("w", 1, 256, 15), num("h", 1, 256, 15),
                    num("a0", -3600, 3600, -90), num("a1", -3600, 3600, 90), frac, p.get("ind", "line"),
                    num("len", 0, 100, 60), num("nth", 1, 16, 1), p.get("track", True), num("th", 1, 64, 1),
                    _cid(p.get("color_a"), 1), _cid(p.get("color_b"), 2), width, height)
    elif t == "circle":
        r = _resolve(p, "r", time_values, binds_for_node, 0, 256, 4)
        ry = _resolve(p, "ry", time_values, binds_for_node, 0, 256, 0) if (p.get("ry") or binds_for_node.get("ry")) else 0
        fill = p.get("fill", True)
        if ry and ry != r:
            _draw_ellipse(canvas, x, y, r, ry, color, fill, width, height)
        elif r <= 0:
            if 0 <= x < width and 0 <= y < height:
                canvas[y][x] = color
        else:
            inner2, outer2 = (r - 0.5) ** 2, (r + 0.5) ** 2
            y0, y1 = max(0, int(y - r) - 1), min(height, int(y + r) + 2)
            x0, x1 = max(0, int(x - r) - 1), min(width, int(x + r) + 2)
            for yy in range(y0, y1):
                for xx in range(x0, x1):
                    dx, dy = xx - x, yy - y
                    d2 = dx * dx + dy * dy
                    if fill:
                        if d2 <= outer2:
                            canvas[yy][xx] = color
                    else:
                        if inner2 <= d2 <= outer2:
                            canvas[yy][xx] = color
    elif t == "text":
        text_src = binds_for_node.get("text")
        text_value = time_values.get(text_src, p.get("text", "")) if text_src else p.get("text", "")
        if isinstance(text_value, float):
            text_value = str(int(text_value)) if text_value.is_integer() else str(round(text_value, 2))
        font = _node_font(p)
        cols = font_text_columns(str(text_value)[:120], font)
        if p.get("mode") == "scroll":
            x0 = lw - (k % (len(cols) + lw)) + ox
        else:
            x0 = _anchor_x(len(cols), lw, x - ox, p.get("align", "left")) + ox
        _draw_cols(canvas, cols, x0, y, color, width, height, _font_rows(font))
    elif t == "clock":
        cols = _clock_cols(p, k, fps, now, lw)
        _draw_cols(canvas, cols, _anchor_x(len(cols), lw, x - ox, p.get("align", "center")) + ox, y, color, width, height,
                   _font_rows(_node_font(p)) if str(p.get("font") or "") not in ("", "5x7", "3x5") else 7)


def _tri(x, period):
    if period <= 0:
        return 0
    x = x % (2 * period)
    return x if x <= period else 2 * period - x


def _drive(v0, vel, t, modo, rng):
    if modo == "continuo":
        return v0 + vel * t
    if modo == "rimbalzo":
        return v0 + _tri(vel * t, rng)
    if modo == "pendolo":
        return v0 + rng * math.sin(vel * t * math.pi / 180)
    return v0 + vel * t


def _cols_width(cols, mode):
    if mode == "box":
        return len(cols)
    lit = [i for i, c in enumerate(cols) if c]
    return lit[-1] - lit[0] + 1 if lit else 0


def _ink_width(matrix):
    xs = [x for row in matrix for x, v in enumerate(row) if v]
    return max(xs) - min(xs) + 1 if xs else 0


def measure_width(node_id, k, ctx, mode="ink"):
    n = ctx["nodes"].get(node_id) if node_id else None
    if n is None or node_id in ctx["mbusy"]:
        return 0
    t, p = n.get("type"), n.get("params") or {}
    if t in GRAPH_OUT_TYPES and not _node_active_at(n, k / max(1, ctx["fps"])):
        return 0
    if t in ("color", "blink"):
        ctx["mbusy"].add(node_id)
        try:
            return measure_width(ctx["inputs"][t].get(node_id), k, ctx, mode)
        finally:
            ctx["mbusy"].discard(node_id)
    if t == "text":
        return _cols_width(font_text_columns(str(p.get("text", ""))[:120], _node_font(p)), mode)
    if t == "clock":
        return _cols_width(_clock_cols(p, k, ctx["fps"], ctx["now"], ctx["width"]), mode)
    if t == "animation":
        entry, frame = ctx["anims"].get(node_id), _anim_frame(n, k, ctx)
        return 0 if frame is None else (entry["w"] if mode == "box" else _ink_width(frame))
    if t == "algo":
        frame = ctx["algo_mat"].get(node_id)
        if not frame:
            return 0
        return _pi(p, "w", 1, MAX_ANIM_DIM, 8) if mode == "box" else _ink_width(frame)
    if t == "subgraph":
        frames = ctx["sub_frames"].get(node_id)
        if not frames:
            return 0
        return _sub_size(p)[0] if mode == "box" else _ink_width(frames[k % len(frames)])
    if t == "bitmap":
        bw = _pi(p, "w", 1, 128, 8)
        bh = _pi(p, "h", 1, 128, 8)
        frames = p.get("frames") if isinstance(p.get("frames"), list) else []
        frame = str(frames[_bitmap_frame_index(p, k, ctx["fps"])] ) if frames else ""
        sc = _resolve(p, "scale", ctx["time_values"], ctx["binds"].get(node_id, {}), 1, 16, 1)
        if mode == "box":
            return bw * sc
        lit = [x for y in range(bh) for x in range(bw)
               if y * bw + x < len(frame) and frame[y * bw + x] != "0"]
        return (max(lit) - min(lit) + 1) * sc if lit else 0
    return _ink_width(eval_node_matrix(node_id, k, ctx))


def _eval_width(node, k, ctx):
    p = node.get("params") or {}
    src = ctx["inputs"]["width"].get(node["id"])
    if not src:
        return 0
    mode = "box" if p.get("misura") == "box" else "ink"
    return max(-4096, min(4096, measure_width(src, k, ctx, mode) + _pi(p, "offset", -256, 256, 0)))


def _math_arg(p, key, ctx, node_id):
    src = ctx["binds"].get(node_id, {}).get(key)
    v = float(ctx["time_values"].get(src, 0)) if src else _pf(p, key, 0.0)
    return max(-1e6, min(1e6, v)) if math.isfinite(v) else 0.0


_IF_NODES = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.UAdd,
             ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Compare, ast.Eq, ast.NotEq,
             ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Name, ast.Load, ast.Constant, ast.Call, ast.IfExp)
_IF_NAMES = {"A", "B", "t", "k"}
_IF_FUNCS = {"abs": abs, "min": min, "max": max, "round": round}
_if_cache = {}


def _if_compile(expr):
    """Condizione del nodo Se → codice valutabile. Solo numeri, A, B, t, k, confronti, + − × ÷ %, and/or/not
    e abs/min/max/round: nient'altro passa (niente attributi, niente potenze, niente altri nomi).
    Sono accettati anche =, ≠, ≥, ≤ ed «e», «o», «non» al posto di ==, !=, >=, <=, and, or, not."""
    if expr in _if_cache:
        return _if_cache[expr]
    src = expr.strip() or "False"
    src = src.replace("≠", "!=").replace("≥", ">=").replace("≤", "<=").replace("<>", "!=")
    src = re.sub(r"(?<![<>!=])=(?!=)", "==", src)
    src = re.sub(r"\b(e)\b", "and", re.sub(r"\b(o)\b", "or", re.sub(r"\bnon\b", "not", src)))
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError:
        raise ValueError(f"«{expr}» non è una condizione valida (es. A > B, t >= 3, A > 5 and B != 0)")
    for node in ast.walk(tree):
        if not isinstance(node, _IF_NODES):
            raise ValueError(f"in «{expr}» non si può usare «{type(node).__name__}»")
        if isinstance(node, ast.Name) and node.id not in _IF_NAMES and node.id not in _IF_FUNCS:
            raise ValueError(f"«{node.id}» non è conosciuto: si possono usare A, B, t, k")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError("si possono usare solo numeri")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _IF_FUNCS
                                              and not node.keywords):
            raise ValueError("funzioni consentite: abs, min, max, round")
    if len(_if_cache) > 500:
        _if_cache.clear()
    code = _if_cache[expr] = compile(tree, "<se>", "eval")
    return code


def _eval_if(node, k, ctx):
    """Nodo Se: valuta la condizione al frame k; pubblica "<id>.c" (1 = vera) e "<id>.v" (valore scelto)."""
    p, nid, tv = node.get("params") or {}, node["id"], ctx["time_values"]
    names = {"A": _math_arg(p, "va", ctx, nid), "B": _math_arg(p, "vb", ctx, nid),
             "t": (k + ctx.get("sub", 0)) / max(1, ctx["fps"]), "k": k, **_IF_FUNCS}
    try:
        ok = bool(eval(_if_compile(str(p.get("cond") or "")), {"__builtins__": {}}, names))
    except Exception:                      # condizione non valida o divisione per zero: falsa
        ok = False
    tv[f"{nid}.c"] = 1 if ok else 0
    tv[f"{nid}.v"] = _math_arg(p, "vy" if ok else "vn", ctx, nid)


def _for_values(node, ctx):
    """Valori di i del nodo Per: da «inizio» a «fine» compresa, a passi di |passo| nel verso che va da inizio a
    fine. Passo 0 = un solo giro (i = inizio). Al massimo GRAPH_FOR_MAX giri."""
    p, nid = node.get("params") or {}, node["id"]
    a, b, step = _math_arg(p, "inizio", ctx, nid), _math_arg(p, "fine", ctx, nid), abs(_math_arg(p, "passo", ctx, nid))
    if step < 1e-9:
        return [int(round(a)) if abs(a - round(a)) < 1e-9 else round(a, 6)]
    n = min(GRAPH_FOR_MAX, int(math.floor(abs(b - a) / step + 1e-9)) + 1)
    sign = 1 if b >= a else -1
    out = []
    for j in range(n):
        v = a + sign * j * step
        out.append(int(round(v)) if abs(v - round(v)) < 1e-9 else round(v, 6))
    return out


def _eval_for(node, ctx):
    """Valore di i fuori dal ciclo del nodo Per (per esempio in un nodo che non sta nel suo ingresso): il primo."""
    ctx["time_values"][f"{node['id']}.i"] = _for_values(node, ctx)[0]


def _eval_calc_in(cn, k, ctx):
    """Ricalcola un nodo valore derivato (Matematica, Se, Larghezza, Per) nel contesto ctx: serve a ogni giro
    del nodo Per per i nodi che dipendono dalla sua i. Gli Algoritmici collegati a i non vengono rifatti."""
    t_sec, cid, tv = k / max(1, ctx["fps"]), cn["id"], ctx["time_values"]
    typ = cn["type"]
    if typ == "algo":
        return
    if typ == "if":
        if _node_active_at(cn, t_sec):
            _eval_if(cn, k, ctx)
        else:
            tv[f"{cid}.v"] = tv[f"{cid}.c"] = 0
    elif typ == "for":
        _eval_for(cn, ctx)
    elif not _node_active_at(cn, t_sec):
        tv[cid] = "" if typ == "fmt" else 0
    else:
        tv[cid] = _eval_derived(cn, k, ctx)


_FMT_RE = re.compile(r"%(?:([1-3])\$)?([-+ 0#]*)(\d+)?(?:\.(\d+))?([diufFeEgGxXos%])")


def _fmt_text(v):
    """Valore → testo come lo mostra il nodo Testo (interi senza decimali, altrimenti al massimo 2)."""
    if isinstance(v, str):
        return v
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(round(v, 2))
    return str(v)


def _fmt_apply(fmt, args):
    """Modello printf → testo. %d %i %u interi, %f %e %g decimali, %x %X %o esadecimale/ottale, %s testo, %%;
    con segni (- + spazio 0 #), larghezza e precisione (%5.1f, %03d). Gli argomenti sono A, B, C nell'ordine,
    oppure per posizione con %1$d, %2$s, %3$f. Ciò che non è un segnaposto valido resta com'è."""
    out, pos, nxt = [], 0, 0
    for m in _FMT_RE.finditer(fmt):
        out.append(fmt[pos:m.start()])
        pos = m.end()
        idx, flags, wid, prec, conv = m.groups()
        if conv == "%":
            out.append("%")
            continue
        if idx:
            i = int(idx) - 1
        else:
            i, nxt = nxt, nxt + 1
        if i >= len(args):
            out.append(m.group(0))
            continue
        v = args[i]
        spec = "%" + flags + (str(min(40, int(wid))) if wid else "") + ("." + str(min(10, int(prec))) if prec is not None else "")
        try:
            if conv == "s":
                piece = (spec + "s") % _fmt_text(v)
            else:
                num = float(v)
                if not math.isfinite(num):
                    raise ValueError
                num = max(-1e12, min(1e12, num))
                if conv in "diuxXo":
                    piece = (spec + ("d" if conv in "iu" else conv)) % int(round(num))
                else:
                    piece = (spec + conv) % num
        except (TypeError, ValueError, OverflowError):
            piece = _fmt_text(v)                 # testo dove serviva un numero: lo mette così com'è
        out.append(piece)
        if sum(len(x) for x in out) > GRAPH_FMT_MAX:
            break
    out.append(fmt[pos:])
    return "".join(out)[:GRAPH_FMT_MAX]


def _eval_fmt(node, ctx):
    """Nodo Formato: compone un testo dal modello con A, B, C (numeri o testi di altri Formato)."""
    p, nid = node.get("params") or {}, node["id"]
    b, tv = ctx["binds"].get(nid, {}), ctx["time_values"]
    args = []
    for key in ("va", "vb", "vc"):
        src = b.get(key)
        v = tv.get(src, 0) if src else _pf(p, key, 0.0)
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        args.append(v)
    return _fmt_apply(str(p.get("fmt") or ""), args)


def _eval_derived(cn, k, ctx):
    """Valore di un nodo Matematica, Formato o Larghezza."""
    if cn["type"] == "math":
        return _eval_math(cn, ctx)
    if cn["type"] == "fmt":
        return _eval_fmt(cn, ctx)
    return _eval_width(cn, k, ctx)


def _eval_math(node, ctx):
    p, nid = node.get("params") or {}, node["id"]
    a, b = _math_arg(p, "va", ctx, nid), _math_arg(p, "vb", ctx, nid)
    op = p.get("op")
    if op == "sub":
        r = a - b
    elif op == "mul":
        r = a * b
    elif op == "div":
        r = a / b if b else 0.0
    else:
        r = a + b
    r = round(max(-1e6, min(1e6, r)), 4)
    return int(r) if r == int(r) else r


def _bitmap_frame_index(params, k, fps):
    frames = params.get("frames") if isinstance(params.get("frames"), list) else []
    if not frames: return 0
    durations = params.get("frame_durations") if isinstance(params.get("frame_durations"), list) else []
    ds = [max(20, min(10000, int(durations[i]))) if i < len(durations) else 100 for i in range(len(frames))]
    total = sum(ds)
    elapsed = (max(0, int(k)) * 1000 / max(1, int(fps))) % total
    acc = 0
    for i, duration in enumerate(ds):
        acc += duration
        if elapsed < acc: return i
    return len(frames) - 1


def eval_node_matrix(node_id, k, ctx):
    if not node_id or node_id not in ctx["nodes"]:
        return [[0] * ctx["width"] for _ in range(ctx["height"])]
    cache_key = (node_id, k)
    if cache_key in ctx["cache"]:
        return ctx["cache"][cache_key]
    if node_id in ctx["busy"]:
        return [[0] * ctx["width"] for _ in range(ctx["height"])]
    ctx["busy"].add(node_id)
    try:
        return _eval_node_matrix(node_id, k, ctx)
    finally:
        ctx["busy"].discard(node_id)


def _blit(matrix, frame, n, ctx, src="sub", ox=0, oy=0):
    p, rb = n.get("params") or {}, ctx["binds"].get(n["id"], {})
    x = _resolve(p, "x", ctx["time_values"], rb, -256, 256, 0) + ox
    y = _resolve(p, "y", ctx["time_values"], rb, -256, 256, 0) + oy
    mono, col = p.get("modo") == "mono", _cid(p.get("color"), 1)
    width, height = (len(matrix[0]) if matrix else 0), len(matrix)
    for sy, row in enumerate(frame):
        py = y + sy
        if not 0 <= py < height:
            continue
        for sx, v in enumerate(row):
            px = x + sx
            if v and 0 <= px < width:
                matrix[py][px] = col if mono else (v if src == "sub" else _cid(v, 1))


def _draw_subgraph(matrix, n, k, ctx):
    frames = ctx["sub_frames"].get(n["id"])
    if frames:
        _blit(matrix, frames[k % len(frames)], n, ctx)


def _draw_algo(matrix, n, k, ctx):
    frame = ctx["algo_mat"].get(n["id"])
    if frame:
        _blit(matrix, frame, n, ctx, "algo")


def _eval_algo_frame(cn, k, t_sec, ctx):
    """Esegue (o legge dal precalcolo) il frame k del nodo algo e pubblica le uscite 1 e 2."""
    nid, tv = cn["id"], ctx["time_values"]
    st = ctx["algo"].get(nid)
    tv[f"{nid}.1"] = tv[f"{nid}.2"] = 0
    ctx["algo_mat"][nid] = None
    if not st or st.get("dead") or not _node_active_at(cn, t_sec):
        return
    j = k % st["n"]
    if st.get("pre") is not None:
        frames, outs = st["pre"]
        ctx["algo_mat"][nid] = frames[j]
        tv[f"{nid}.1"], tv[f"{nid}.2"] = outs[j]
        return
    p, b = cn.get("params") or {}, ctx["binds"].get(nid, {})
    ins = [float(tv.get(b[key], 0)) if key in b else _pf(p, key, 0.0) for key in ("in1", "in2")]
    try:
        mat, o1, o2 = st["runner"].step(j, *ins)
    except AlgoError as e:
        st["dead"] = True
        label = cn.get("name") or f"Algoritmico {nid}"
        ctx["warn"].append({"node": nid, "err": str(e), "msg": f"Nodo «{label}»: {e}"})
        return
    ctx["algo_mat"][nid] = mat
    tv[f"{nid}.1"], tv[f"{nid}.2"] = o1, o2


def _anim_frame(n, k, ctx):
    entry = ctx["anims"].get(n["id"])
    if not entry:
        return None
    hold = _pi(n.get("params") or {}, "hold", 1, 60, 1)
    return entry["frames"][(k // hold) % len(entry["frames"])]


def _draw_animation(matrix, n, k, ctx):
    frame = _anim_frame(n, k, ctx)
    if frame:
        _blit(matrix, frame, n, ctx, "anim")


_PADDABLE_DRAW_TYPES = {"pixel", "line", "rect", "text", "clock", "gradient", "bitmap", "circle", "polygon", "arc", "gauge"}


def _eval_padded(node_id, k, ctx, ox, oy, cw, ch):
    """Disegna il nodo su una tela cw × ch con l'origine del display in (ox, oy), così restano anche i pixel
    fuori dal bordo (serve al nodo Ripetizioni). Vale per i nodi di disegno e per Grafo/Animazione/Algoritmo;
    per gli altri (modificatori, Viewport...) restituisce None e si usa la matrice normale, ritagliata al display."""
    n = ctx["nodes"].get(node_id) if node_id else None
    if not n or (cw, ch) == (ctx["width"], ctx["height"]) or node_id in ctx["busy"]:
        return None
    t = n.get("type")
    if t not in _PADDABLE_DRAW_TYPES and t not in ("subgraph", "animation", "algo"):
        return None
    cache_key = (node_id, k, "pad", ox, oy, cw, ch)
    if cache_key in ctx["cache"]:
        return ctx["cache"][cache_key]
    matrix = [[0] * cw for _ in range(ch)]
    if _node_active_at(n, k / max(1, ctx["fps"])):
        if t == "subgraph":
            frames = ctx["sub_frames"].get(node_id)
            if frames:
                _blit(matrix, frames[k % len(frames)], n, ctx, "sub", ox, oy)
        elif t == "animation":
            frame = _anim_frame(n, k, ctx)
            if frame:
                _blit(matrix, frame, n, ctx, "anim", ox, oy)
        elif t == "algo":
            frame = ctx["algo_mat"].get(node_id)
            if frame:
                _blit(matrix, frame, n, ctx, "algo", ox, oy)
        else:
            _draw_node(matrix, n, k, ctx["width"], ctx["height"], ctx["fps"], ctx["now"],
                       ctx["time_values"], ctx["binds"].get(node_id, {}), ox, oy)
    ctx["cache"][cache_key] = matrix
    return matrix


# ─── Nodo algoritmico: script Python eseguito in sandbox ─────────────────────
# Lo script gira una volta per frame e disegna con pixel(), rect(), line()…
# NON è un confine di sicurezza a prova di attaccante (pensato per uso personale/LAN).
# Difese: AST filtrato (niente import, try, class, attributi "_x"), builtins ridotti,
# timeout di CPU (SIGALRM) e tetto di memoria (RLIMIT_AS) per ogni nodo.

class AlgoError(Exception):
    pass


class _AlgoTimeout(BaseException):
    pass


_ALGO_BAD_NODES = {
    ast.Import: "import non consentito (math e le funzioni di disegno sono già disponibili)",
    ast.ImportFrom: "import non consentito (math e le funzioni di disegno sono già disponibili)",
    ast.ClassDef: "class non consentito",
    ast.AsyncFunctionDef: "async non consentito", ast.AsyncFor: "async non consentito",
    ast.AsyncWith: "async non consentito", ast.Await: "await non consentito",
    ast.Try: "try/except non consentito", ast.With: "with non consentito",
    ast.Yield: "yield non consentito", ast.YieldFrom: "yield non consentito",
}
if hasattr(ast, "TryStar"):
    _ALGO_BAD_NODES[ast.TryStar] = "try/except non consentito"
_ALGO_BAD_NAMES = {"eval", "exec", "compile", "open", "input", "getattr", "setattr", "delattr",
                   "hasattr", "globals", "locals", "vars", "dir", "type", "object", "super",
                   "breakpoint", "help", "memoryview", "exit", "quit"}
_ALGO_BAD_ATTRS = {"format", "format_map", "mro"}
_ALGO_BAD_ATTR_PREFIX = ("_", "gi_", "cr_", "ag_", "f_", "tb_", "co_")

import builtins as _builtins
_ALGO_BUILTINS = {n: getattr(_builtins, n) for n in (
    "abs", "all", "any", "bool", "chr", "divmod", "enumerate", "filter", "float", "int",
    "isinstance", "len", "list", "dict", "map", "max", "min", "ord", "pow", "range",
    "reversed", "round", "set", "sorted", "str", "sum", "tuple", "zip")}


def _algo_compile(script):
    try:
        tree = ast.parse(script, "<algo>", "exec")
    except SyntaxError as e:
        raise AlgoError(f"riga {e.lineno}: errore di sintassi ({e.msg})")
    for node in ast.walk(tree):
        ln = getattr(node, "lineno", "?")
        why = _ALGO_BAD_NODES.get(type(node))
        if why:
            raise AlgoError(f"riga {ln}: {why}")
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in _ALGO_BAD_NAMES):
            raise AlgoError(f"riga {ln}: il nome «{node.id}» non è consentito")
        if isinstance(node, ast.Attribute) and (node.attr in _ALGO_BAD_ATTRS
                                                or node.attr.startswith(_ALGO_BAD_ATTR_PREFIX)):
            raise AlgoError(f"riga {ln}: l'attributo «.{node.attr}» non è consentito")
    return compile(tree, "<algo>", "exec")


def _algo_alarm(signum, frame):
    raise _AlgoTimeout()


def _vm_bytes():
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return None


def _algo_num(v):
    """Numero finito e limitato (ingressi/uscite dello script); intero se possibile."""
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(v):
        return 0
    v = max(-1e6, min(1e6, v))
    return int(v) if v == int(v) else v


class _AlgoLimits:
    """Context manager: timeout di CPU + tetto di memoria mentre gira lo script."""

    def __init__(self, budget):
        self.budget = budget

    def __enter__(self):
        self._mem = None
        self._alarm = False
        try:
            import resource
            vm = _vm_bytes()
            if vm and ALGO_MEM_MB > 0:
                soft, hard = resource.getrlimit(resource.RLIMIT_AS)
                limit = vm + ALGO_MEM_MB * 1024 * 1024
                if hard == resource.RLIM_INFINITY or limit <= hard:
                    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
                    self._mem = (resource, soft, hard)
        except Exception:
            self._mem = None
        if (self.budget > 0 and hasattr(signal, "setitimer")
                and threading.current_thread() is threading.main_thread()):
            self._old = signal.signal(signal.SIGALRM, _algo_alarm)
            signal.setitimer(signal.ITIMER_REAL, self.budget)
            self._alarm = True
        return self

    def __exit__(self, *exc):
        if self._alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self._old)
        if self._mem:
            resource, soft, hard = self._mem
            try:
                resource.setrlimit(resource.RLIMIT_AS, (soft, hard))
            except Exception:
                pass
        return False


def _algo_line(exc):
    ln, tb = None, exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<algo>":
            ln = tb.tb_lineno
        tb = tb.tb_next
    return ln


def _algo_exc_text(exc):
    ln = _algo_line(exc)
    if isinstance(exc, _AlgoTimeout):
        msg = f"tempo massimo superato ({ALGO_TIME_BUDGET:g} s): script troppo lento o ciclo infinito"
    elif isinstance(exc, MemoryError):
        msg = "memoria insufficiente"
    elif isinstance(exc, RecursionError):
        msg = "ricorsione troppo profonda"
    elif isinstance(exc, NameError):
        msg = f"nome non definito: {getattr(exc, 'name', None) or exc}"
    elif isinstance(exc, ZeroDivisionError):
        msg = "divisione per zero"
    else:
        msg = f"{type(exc).__name__}: {exc}"
    return f"riga {ln}: {msg}" if ln else msg


def _algo_color(c, default):
    """Colore di pixel()/rect()/…: intero 0..15 (palette globale) oppure "#rrggbb"."""
    if isinstance(c, str) and _HEX_RE.match(c.strip()):
        return c.strip().lower()
    try:
        return max(0, min(15, int(c)))
    except (TypeError, ValueError, OverflowError):
        return default


class AlgoRunner:
    """Esegue lo script di un nodo Algoritmico un frame alla volta.
    Ingressi dello script: in1, in2. Uscite: out1, out2 (variabili lette dopo ogni frame).
    Il tempo di CPU è un budget cumulativo per nodo (ALGO_TIME_BUDGET)."""

    def __init__(self, params, fps):
        script = str(params.get("script") or "")
        self.W = W = _pi(params, "w", 1, MAX_ANIM_DIM, 8)
        self.H = H = _pi(params, "h", 1, MAX_ANIM_DIM, 8)
        self.N = N = _pi(params, "frames", 1, ALGO_MAX_FRAMES, 32)
        self.seed = seed = _pi(params, "seed", 0, 99999, 1)
        self.keep = bool(params.get("keep"))
        default_c = _algo_color(params.get("color"), 1)
        self.empty = not script.strip()
        self.code = None if self.empty else _algo_compile(script)   # AlgoError se non valido
        self.spent = 0.0
        self.cv = cv = [[0] * W for _ in range(H)]
        self.rng = rng = random.Random(seed)

        def _col(c):
            return default_c if c is None else _algo_color(c, default_c)

        def _ri(v):
            return int(math.floor(v + 0.5))

        def clear():
            for row in cv:
                row[:] = [0] * W
        self._clear = clear

        def pixel(x, y, c=None):
            try:
                xi, yi = _ri(x), _ri(y)
            except (TypeError, ValueError, OverflowError):
                return
            if 0 <= xi < W and 0 <= yi < H:
                cv[yi][xi] = _col(c)

        def get(x, y):
            xi, yi = _ri(x), _ri(y)
            return cv[yi][xi] if 0 <= xi < W and 0 <= yi < H else 0

        def rect(x, y, w, h, c=None, fill=True):
            x, y, w, h = _ri(x), _ri(y), _ri(w), _ri(h)
            if w <= 0 or h <= 0:
                return
            col = _col(c)
            for yy in range(max(0, y), min(H, y + h)):
                for xx in range(max(0, x), min(W, x + w)):
                    if fill or yy in (y, y + h - 1) or xx in (x, x + w - 1):
                        cv[yy][xx] = col

        def line(x0, y0, x1, y1, c=None):
            x0, y0, x1, y1 = _ri(x0), _ri(y0), _ri(x1), _ri(y1)
            col = _col(c)
            dx, dy = abs(x1 - x0), abs(y1 - y0)
            sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
            err = dx - dy
            for _ in range(min(dx + dy + 1, 20000)):
                if 0 <= x0 < W and 0 <= y0 < H:
                    cv[y0][x0] = col
                if x0 == x1 and y0 == y1:
                    break
                e2 = 2 * err
                if e2 > -dy:
                    err -= dy
                    x0 += sx
                if e2 < dx:
                    err += dx
                    y0 += sy

        def circle(cx, cy, r, c=None, fill=True):
            r = float(r)
            if r < 0:
                return
            col = _col(c)
            inner2, outer2 = (r - 0.5) ** 2, (r + 0.5) ** 2
            for yy in range(max(0, int(cy - r) - 1), min(H, int(cy + r) + 2)):
                for xx in range(max(0, int(cx - r) - 1), min(W, int(cx + r) + 2)):
                    d2 = (xx - cx) ** 2 + (yy - cy) ** 2
                    if d2 <= outer2 and (fill or d2 >= inner2):
                        cv[yy][xx] = col

        self.ns = {"__builtins__": _ALGO_BUILTINS,
                   "W": W, "H": H, "N": N, "fps": fps, "seed": seed,
                   "in1": 0, "in2": 0, "out1": 0, "out2": 0,
                   "pixel": pixel, "clear": clear, "get": get, "rect": rect, "line": line, "circle": circle,
                   "rand": rng.random, "randint": rng.randint, "choice": rng.choice,
                   "math": math, "pi": math.pi, "sin": math.sin, "cos": math.cos, "tan": math.tan,
                   "atan2": math.atan2, "sqrt": math.sqrt, "floor": math.floor, "ceil": math.ceil,
                   "hypot": math.hypot, "radians": math.radians, "degrees": math.degrees,
                   "exp": math.exp, "log": math.log}
        self.fps = fps

    def step(self, k, in1=0, in2=0):
        """Un frame. k = indice nel ciclo (0..N-1). Ritorna (matrice, out1, out2); solleva AlgoError."""
        ns = self.ns
        if self.empty:
            return [row[:] for row in self.cv], 0, 0
        if k == 0:                       # inizio ciclo: stessi casuali e tela pulita, come al primo giro
            self.rng.seed(self.seed)
            if self.keep:
                self._clear()
        ns["k"], ns["t"] = k, k / max(1, self.fps)
        ns["in1"], ns["in2"] = _algo_num(in1), _algo_num(in2)
        if not self.keep:
            self._clear()
        left = ALGO_TIME_BUDGET - self.spent
        t0 = time.perf_counter()
        try:
            if left <= 0:
                raise _AlgoTimeout()
            with _AlgoLimits(left):
                exec(self.code, ns)
        except (_AlgoTimeout, Exception) as exc:
            raise AlgoError(_algo_exc_text(exc))
        finally:
            self.spent += time.perf_counter() - t0
        return [row[:] for row in self.cv], _algo_num(ns.get("out1", 0)), _algo_num(ns.get("out2", 0))


def run_algo(params, fps, in1=0, in2=0):
    """Esegue tutto il ciclo (N frame) con ingressi costanti.
    Ritorna (frames, outs, errore); outs = [(out1, out2), ...]. In caso di errore o script vuoto: ([], [], err)."""
    try:
        runner = AlgoRunner(params, fps)
    except AlgoError as e:
        return [], [], str(e)
    if runner.empty:
        return [], [], None
    frames, outs = [], []
    try:
        for k in range(runner.N):
            m, o1, o2 = runner.step(k, in1, in2)
            frames.append(m)
            outs.append((o1, o2))
    except AlgoError as e:
        return [], [], str(e)
    return frames, outs, None


def _eval_node_matrix(node_id, k, ctx):
    if not node_id or node_id not in ctx["nodes"]:
        return [[0] * ctx["width"] for _ in range(ctx["height"])]
    cache_key = (node_id, k)
    if cache_key in ctx["cache"]:
        return ctx["cache"][cache_key]

    n = ctx["nodes"][node_id]
    t = n.get("type")
    p = n.get("params") or {}
    width, height = ctx["width"], ctx["height"]
    matrix = [[0] * width for _ in range(height)]

    if t in GRAPH_OUT_TYPES:
        if not _node_active_at(n, k / max(1, ctx["fps"])):
            ctx["cache"][cache_key] = matrix
            return matrix

    if t == "viewport":
        source_id = ctx["inputs"].get("viewport", {}).get(node_id)
        source_node = ctx["nodes"].get(source_id) if source_id else None
        source_frame = None
        if source_node and _node_active_at(source_node, k / max(1, ctx["fps"])):
            if source_node.get("type") == "subgraph":
                source_frames = ctx["sub_frames"].get(source_id)
                if source_frames:
                    source_frame = source_frames[k % len(source_frames)]
            elif source_node.get("type") == "animation":
                source_frame = _anim_frame(source_node, k, ctx)
            elif source_node.get("type") == "bitmap":
                bp = source_node.get("params") or {}
                bw, bh = _pi(bp, "w", 1, 128, 8), _pi(bp, "h", 1, 128, 8)
                bframes = bp.get("frames") if isinstance(bp.get("frames"), list) else []
                if bframes:
                    raw = str(bframes[_bitmap_frame_index(bp, k, ctx["fps"])] or "")
                    source_frame = []
                    for by in range(bh):
                        row = []
                        for bx in range(bw):
                            try: row.append(int(raw[by * bw + bx], 16))
                            except (ValueError, IndexError): row.append(0)
                        source_frame.append(row)
            else:
                # Generatore o modificatore: viene disegnato su una tela più grande del display (cw x ch),
                # con una cache propria, e il Viewport ne ritaglia la finestra.
                cw, ch = _viewport_canvas(p, width, height)
                sub_ctx = dict(ctx, width=cw, height=ch,
                               cache=ctx.setdefault("vp_caches", {}).setdefault((cw, ch), {}))
                source_frame = eval_node_matrix(source_id, k, sub_ctx)
        if source_frame:
            source_h = len(source_frame)
            source_w = len(source_frame[0]) if source_h else 0
            rb = ctx["binds"].get(node_id, {})
            if p.get("free"):
                x0 = _resolve(p, "x", ctx["time_values"], rb, -width, source_w, 0)
                y0 = _resolve(p, "y", ctx["time_values"], rb, -height, source_h, 0)
            else:
                x0 = _resolve(p, "x", ctx["time_values"], rb, 0, max(0, source_w - width), 0)
                y0 = _resolve(p, "y", ctx["time_values"], rb, 0, max(0, source_h - height), 0)
            source_params = source_node.get("params") or {}
            generic = source_node.get("type") not in ("subgraph", "animation", "bitmap")
            mono = source_params.get("modo") == "mono" and not generic
            mono_color = _cid(source_params.get("color"), 1)
            from_sub = generic or source_node.get("type") == "subgraph"   # già id del registro colori
            src_gid = _bitmap_gid(source_params) if source_node.get("type") == "bitmap" else _gid
            for yy in range(height):
                sy = y0 + yy
                if sy < 0:
                    continue
                if sy >= source_h:
                    break
                row = source_frame[sy]
                for xx in range(width):
                    sx = x0 + xx
                    if sx < 0:
                        continue
                    if sx >= source_w:
                        break
                    value = row[sx]
                    if value:
                        matrix[yy][xx] = mono_color if mono else (value if from_sub else src_gid(value))
        ctx["cache"][cache_key] = matrix
        return matrix

    if t in ("tr_from", "tr_to"):
        tr = ctx.get("tr")
        if tr:
            rb = ctx["binds"].get(node_id, {})
            ox = _resolve(p, "x", ctx["time_values"], rb, -256, 256, 0)
            oy = _resolve(p, "y", ctx["time_values"], rb, -256, 256, 0)
            seq = tr["from"] if t == "tr_from" else tr["to"]
            src = seq[k % len(seq)]
            for sy, row in enumerate(src):
                py = sy + oy
                if not 0 <= py < height:
                    continue
                for sx, v in enumerate(row):
                    px = sx + ox
                    if v and 0 <= px < width:
                        matrix[py][px] = v
        ctx["cache"][cache_key] = matrix
        return matrix

    if t in ("subgraph", "animation", "algo"):
        {"subgraph": _draw_subgraph, "animation": _draw_animation, "algo": _draw_algo}[t](matrix, n, k, ctx)
        ctx["cache"][cache_key] = matrix
        return matrix

    if t in GRAPH_DRAW_TYPES:
        _draw_node(matrix, n, k, width, height, ctx["fps"], ctx["now"],
                   ctx["time_values"], ctx["binds"].get(node_id, {}))
        ctx["cache"][cache_key] = matrix
        return matrix

    def get_in(key):
        return ctx["inputs"].get(key, {}).get(node_id)

    if t == "repeat":
        rb = ctx["binds"].get(n["id"], {})
        x = _resolve(p, "x", ctx["time_values"], rb, -256, 256, 0)
        y = _resolve(p, "y", ctx["time_values"], rb, -256, 256, 0)
        nx = _resolve(p, "nx", ctx["time_values"], rb, 1, 32, 3)
        ny = _resolve(p, "ny", ctx["time_values"], rb, 1, 32, 3)
        dx = _resolve(p, "dx", ctx["time_values"], rb, -256, 256, 8)
        dy = _resolve(p, "dy", ctx["time_values"], rb, -256, 256, 8)
        mode = p.get("color_mode", "override")
        cstart, cstep = _pi(p, "color_start", 0, 15, 1), _pi(p, "color_step", -15, 15, 1)
        # Le copie spostate portano sul display anche parti della sorgente fuori dal bordo:
        # la sorgente si disegna su una tela allargata (ml/mt a sinistra/in alto, mr/mb a destra/in basso).
        txs = [x + i * dx for i in range(nx)]
        tys = [y + j * dy for j in range(ny)]
        ml, mr = min(256, max(0, max(txs))), min(256, max(0, -min(txs)))
        mt, mb = min(256, max(0, max(tys))), min(256, max(0, -min(tys)))
        inner_mat = _eval_padded(get_in("repeat"), k, ctx, ml, mt, width + ml + mr, height + mt + mb)
        if inner_mat is None:                                    # sorgente non allargabile: ritagliata al display
            inner_mat, ml, mt = eval_node_matrix(get_in("repeat"), k, ctx), 0, 0
        ih, iw = len(inner_mat), (len(inner_mat[0]) if inner_mat else 0)
        for j in range(ny):
            for i in range(nx):
                idx = j * nx + i
                target = _gid((cstart + cstep * idx) % 16) if mode == "override" else None
                tx, ty = x + i * dx - ml, y + j * dy - mt
                for yy in range(max(0, -ty), min(ih, height - ty)):
                    for xx in range(max(0, -tx), min(iw, width - tx)):
                        v = inner_mat[yy][xx]
                        if not v:
                            continue
                        px, py = xx + tx, yy + ty
                        if 0 <= px < width and 0 <= py < height:
                            matrix[py][px] = target if target is not None else v
    elif t == "for":
        src = get_in("for")
        if src:
            deps = ctx.get("for_deps", {}).get(node_id, ())
            for i in _for_values(n, ctx):
                # ogni giro ha i suoi valori e una cache vuota: i nodi a valle di i cambiano da un giro all'altro
                tv = dict(ctx["time_values"])
                tv[f"{node_id}.i"] = i
                sub = dict(ctx, time_values=tv, cache={}, vp_caches={})
                for cid in deps:
                    _eval_calc_in(ctx["nodes"][cid], k, sub)
                src_mat = eval_node_matrix(src, k, sub)
                for y in range(height):
                    row, srow = matrix[y], src_mat[y]
                    for x in range(width):
                        if srow[x]:
                            row[x] = srow[x]
    elif t == "if":
        chosen = get_in("if_si") if ctx["time_values"].get(f"{node_id}.c") else get_in("if_no")
        if chosen:
            src_mat = eval_node_matrix(chosen, k, ctx)
            for y in range(height):
                matrix[y][:] = src_mat[y]
    elif t == "combine":
        mat_a = eval_node_matrix(get_in("combine_a"), k, ctx)
        mat_b = eval_node_matrix(get_in("combine_b"), k, ctx)
        modo = p.get("modo", "sottrai")
        for y in range(height):
            for x in range(width):
                va, vb = mat_a[y][x], mat_b[y][x]
                if modo == "unione":
                    matrix[y][x] = vb or va
                elif modo == "intersezione":
                    matrix[y][x] = va if vb else 0
                elif modo == "xor":
                    matrix[y][x] = 0 if (va and vb) else (va or vb)
                else:
                    matrix[y][x] = 0 if vb else va
    elif t == "mix":
        mat_a = eval_node_matrix(get_in("mix_a"), k, ctx)
        mat_b = eval_node_matrix(get_in("mix_b"), k, ctx)
        modo = p.get("modo", "fade")
        w = _tr_curve(ctx.get("prog", 1.0), p.get("curve", "linear"))
        if modo == "mask":
            mat_m = eval_node_matrix(get_in("mix_m"), k, ctx)
            for y in range(height):
                for x in range(width):
                    matrix[y][x] = mat_b[y][x] if mat_m[y][x] else mat_a[y][x]
        elif modo == "dissolve":
            seed = _pi(p, "seed", 0, 99999, 1)
            for y in range(height):
                for x in range(width):
                    matrix[y][x] = mat_b[y][x] if _hash01(x, y, seed) < w else mat_a[y][x]
        else:                                     # fade: miscela RGB vera tra i due colori
            reg, cache = _CS["rgb"], {}
            for y in range(height):
                for x in range(width):
                    va, vb = mat_a[y][x], mat_b[y][x]
                    if va == vb:
                        matrix[y][x] = va
                        continue
                    c = cache.get((va, vb))
                    if c is None:
                        ra, rb2 = reg[va], reg[vb]
                        c = cache[(va, vb)] = _reg(tuple(int(round(a + (b - a) * w)) for a, b in zip(ra, rb2)))
                    matrix[y][x] = c
    elif t == "color":
        inner_mat = eval_node_matrix(get_in("color"), k, ctx)
        src = ctx["binds"].get(node_id, {}).get("col")
        if src:
            # Colore collegato: indice arrotondato; oltre 15 riparte da 1 (0 resta spento),
            # così la i di un Per dà un colore diverso a ogni giro senza finire nel nero.
            try:
                ci = int(math.floor(float(ctx["time_values"].get(src, 2)) + 0.5))
            except (TypeError, ValueError, OverflowError):
                ci = 2
            col = _gid(0 if ci == 0 else (ci - 1) % 15 + 1)
        else:
            col = _cid(p.get("col"), 2)
        for y in range(height):
            for x in range(width):
                if inner_mat[y][x]:
                    matrix[y][x] = col
    elif t == "move":
        inner_mat = eval_node_matrix(get_in(t), k, ctx)
        vx, vy = _pf(p, "vx", 1), _pf(p, "vy", 0)
        x0, y0 = _pf(p, "x0", 0), _pf(p, "y0", 0)
        modo = p.get("modo", "ciclo")
        px, py = _pi(p, "px", 0, 256, 0), _pi(p, "py", 0, 256, 0)
        kk = k + ctx.get("sub", 0)           # tempo frazionario del sotto-frame (movimento fluido)
        if modo == "rimbalzo":
            dx = x0 + _tri(vx * kk, px if px > 0 else width - 1)
            dy = y0 + _tri(vy * kk, py if py > 0 else height - 1)
        else:
            dx = x0 + vx * kk
            dy = y0 + vy * kk
        wx = px if px > 0 else width if modo == "ciclo" else 9999
        wy = py if py > 0 else height if modo == "ciclo" else 9999
        ciclo = modo == "ciclo"

        def _src(c, d, w):
            # Coordinata sorgente per la colonna/riga c (dipende solo da c, non dall'altra coordinata).
            c = c - d
            if ciclo and w > 0:
                c = c % w
            c = int(round(c))
            if ciclo and w > 0:
                # Con velocità decimali l'arrotondamento può dare esattamente w (es. 7.75 → 8):
                # va riportato a 0, altrimenti il pixel esce dal display per un frame
                c = c % w
            return c
        # Spostamento calcolato una volta per colonna e per riga invece che per ogni pixel.
        cols = [(x, u) for x in range(width) for u in (_src(x, dx, wx),) if 0 <= u < width]
        for y in range(height):
            v = _src(y, dy, wy)
            if 0 <= v < height:
                src, row = inner_mat[v], matrix[y]
                for x, u in cols:
                    row[x] = src[u]
    elif t == "rotate":
        inner_mat = eval_node_matrix(get_in(t), k, ctx)
        a0, vel = _pf(p, "a0", 0), _pf(p, "vel", 15)
        modo, rng = p.get("modo", "continuo"), _pf(p, "range", 360)
        cx, cy = _pf(p, "cx", (width - 1) / 2), _pf(p, "cy", (height - 1) / 2)
        a = math.radians(_drive(a0, vel, k + ctx.get("sub", 0), modo, rng))
        co, si = math.cos(a), math.sin(a)
        for y in range(height):
            for x in range(width):
                rx, ry = x - cx, y - cy
                u = int(round(cx + rx * co + ry * si))
                v = int(round(cy - rx * si + ry * co))
                if 0 <= u < width and 0 <= v < height:
                    matrix[y][x] = inner_mat[v][u]
    elif t == "scale":
        inner_mat = eval_node_matrix(get_in(t), k, ctx)
        s0, vel = _pf(p, "s0", 0.5), _pf(p, "vel", 0.1)
        modo, rng = p.get("modo", "rimbalzo"), _pf(p, "range", 1)
        cx, cy = _pf(p, "cx", (width - 1) / 2), _pf(p, "cy", (height - 1) / 2)
        s = max(0.05, _drive(s0, vel, k + ctx.get("sub", 0), modo, rng))
        for y in range(height):
            for x in range(width):
                u = int(round(cx + (x - cx) / s))
                v = int(round(cy + (y - cy) / s))
                if 0 <= u < width and 0 <= v < height:
                    matrix[y][x] = inner_mat[v][u]
    elif t == "mirror":
        inner_mat = eval_node_matrix(get_in(t), k, ctx)
        h, v = p.get("h", True), p.get("v", False)
        cx, cy = _pf(p, "cx", (width - 1) / 2), _pf(p, "cy", (height - 1) / 2)
        for y in range(height):
            for x in range(width):
                u = int(round(2 * cx - x)) if h else x
                v_val = int(round(2 * cy - y)) if v else y
                if 0 <= u < width and 0 <= v_val < height:
                    matrix[y][x] = inner_mat[v_val][u]
    elif t == "blink":
        on, off = _pi(p, "on", 0, 99, 1), _pi(p, "off", 0, 99, 1)
        fase = _pi(p, "fase", 0, 99, 0)
        inner_id = get_in(t)
        if on + off > 0:
            if (k + fase) % (on + off) < on:
                matrix = eval_node_matrix(inner_id, k, ctx)
        else:
            matrix = eval_node_matrix(inner_id, k, ctx)
    elif t == "trail":
        inner_id = get_in(t)
        n_count, step, eco = _pi(p, "n", 0, 30, 3), _pi(p, "passo", 1, 30, 1), _pi(p, "eco", 0, 15, 0)
        eco_id = _gid(eco)
        for i in range(n_count, -1, -1):
            # Il ciclo si ripete, quindi prima del frame 0 c'è la sua fine; una transizione invece comincia lì.
            past_k = max(0, k - i * step) if ctx.get("tr") else (k - i * step) % ctx["cycle"]
            past_mat = eval_node_matrix(inner_id, past_k, ctx if past_k == k else ctx["past"](ctx, past_k))
            for yy in range(height):
                for xx in range(width):
                    val = past_mat[yy][xx]
                    if val:
                        matrix[yy][xx] = eco_id if (i > 0 and eco > 0) else val

    ctx["cache"][cache_key] = matrix
    return matrix


def frame_to_rgb(frame, palette):
    """Frame a indici (0..15) + palette → righe di "#rrggbb" (None = spento)."""
    return [[palette[v] if v else None for v in row] for row in frame]


def tr_pattern_rgb(name, w, h):
    """Immagini di prova per l'anteprima di una transizione."""
    def grid(fn):
        return [[fn(x, y) for x in range(w)] for y in range(h)]
    if name == "checker":
        return grid(lambda x, y: "#2f8bff" if ((x // 2) + (y // 2)) % 2 == 0 else None)
    if name == "stripes":
        cols = ["#ff2d2d", "#ffd21f", "#39ff14", "#2f8bff"]
        return grid(lambda x, y: cols[(x // 2) % 4])
    if name == "gradient":
        def g(x, y):
            t = x / max(1, w - 1)
            a, b = (255, 45, 45), (58, 58, 255)
            return "#%02x%02x%02x" % tuple(int(round(p + (q - p) * t)) for p, q in zip(a, b))
        return grid(g)
    if name == "circle":
        cx, cy, r = (w - 1) / 2, (h - 1) / 2, min(w, h) / 2 - 0.5
        return grid(lambda x, y: "#39ff14" if (x - cx) ** 2 + (y - cy) ** 2 <= r * r else None)
    if name == "fill":
        return grid(lambda x, y: "#ffd21f")
    return grid(lambda x, y: None)         # blank


def _tr_prepare(t):
    """Converte le sorgenti RGB della transizione (righe di "#rrggbb" o None) in id del registro colori."""
    def conv(img):
        return [[_reg(_hex_rgb(c)) if isinstance(c, str) and _HEX_RE.match(c) else 0 for c in row] for row in (img or [])]
    n = max(2, min(TRANSITION_MAX_FRAMES, int(t.get("frames") or 16)))
    to = [conv(f) for f in (t.get("to") or [])] or [[]]
    raw_from = t.get("from") or []
    # "from" è una sola immagine (righe di colori) oppure una lista di immagini: l'animazione uscente che continua.
    if raw_from and raw_from[0] and isinstance(raw_from[0][0], list):
        frm = [conv(f) for f in raw_from] or [[]]
    else:
        frm = [conv(raw_from)]
    return {"n": n, "from": frm, "to": to}


def render_graph(graph, width, height, fps, now, max_frames=4000, values_out=None, _depth=0, _stack=(),
                 warnings_out=None, external_values=None, gpalette=None, transition=None, subpixel=1):
    if _depth == 0:
        _cs_reset(gpalette)
        _FONT_CACHE.clear()
    tr = _tr_prepare(transition) if (transition and _depth == 0) else None
    graph = _expand_keyframes(graph)
    layers = graph_layers(graph)
    time_nodes = graph_time_nodes(graph)
    calc_nodes = graph_calc_nodes(graph)
    binds = graph_time_binds(graph)
    nodes = {n["id"]: n for n in graph.get("nodes", [])
             if isinstance(n, dict) and isinstance(n.get("id"), str)}
    inputs = graph_inputs(nodes, graph.get("links", []))
    calc_order = _value_order(nodes, inputs, binds, calc_nodes)
    # Nodo Per: nodi valore che dipendono (anche attraverso altri) dalla sua i, in ordine di calcolo.
    for_deps = {}
    for fid, fn in calc_nodes.items():
        if fn.get("type") != "for":
            continue
        dep, srcs = [], {f"{fid}.i"}
        for cid in calc_order:
            if cid != fid and any(src in srcs or _src_node(src) in dep for src in binds.get(cid, {}).values()):
                dep.append(cid)
        for_deps[fid] = dep

    def reach(roots):
        out, stack = [], list(roots)
        seen = set()
        while stack:
            nid = stack.pop()
            if not nid or nid not in nodes or nid in seen:
                continue
            seen.add(nid)
            out.append(nid)
            nn = nodes[nid]
            stack.extend(_children(nn, inputs))
            stack.extend(_src_node(src_id) for src_id in binds.get(nid, {}).values()
                         if (_src_node(src_id) in calc_nodes
                             or nodes.get(_src_node(src_id), {}).get("type") in GRAPH_EXTERNAL_TYPES))
        return out

    reached = reach(item["node"]["id"] for item in layers)

    sub_frames = {}
    used = list(dict.fromkeys(reached + reach(calc_nodes)))
    if _depth < MAX_SUBGRAPH_DEPTH:
        wanted = [nid for nid in used if nodes[nid].get("type") == "subgraph"]
        done = {}
        for nid in wanted:
            sp = nodes[nid].get("params") or {}
            loaded = _load_subgraph(sp, _stack)
            if loaded is None:
                continue
            gid, sg = loaded
            sw, sh = _sub_size(sp)
            if (gid, sw, sh) not in done:
                sub_w = []
                done[(gid, sw, sh)] = render_graph(sg, sw, sh, fps, now, max_frames,
                                                   _depth=_depth + 1, _stack=_stack + (gid,),
                                                   warnings_out=sub_w, external_values=external_values)
                if warnings_out is not None:
                    warnings_out.extend(
                        {"node": None, "msg": f"Grafo incorporato «{sp.get('graph_name') or gid}»: {w['msg']}"}
                        for w in sub_w)
            sub_frames[nid] = done[(gid, sw, sh)]

    anims = {}
    for nid in used:
        if nodes[nid].get("type") == "animation":
            entry = ANIM_CACHE.get(_pi(nodes[nid].get("params") or {}, "anim_id", 0, 10**9, 0))
            if entry:
                anims[nid] = entry
    loops = {nid: len(fr) for nid, fr in sub_frames.items()}
    for nid in used:
        if nodes[nid].get("type") == "bitmap":
            bp = nodes[nid].get("params") or {}
            frames = bp.get("frames")
            if isinstance(frames, list) and frames:
                durations = bp.get("frame_durations") if isinstance(bp.get("frame_durations"), list) else []
                total_ms = sum(max(20, min(10000, int(durations[i]))) if i < len(durations) else 100 for i in range(len(frames)))
                loops[nid] = max(1, math.ceil(total_ms * fps / 1000))
    for nid, entry in anims.items():
        loops[nid] = len(entry["frames"]) * _pi(nodes[nid].get("params") or {}, "hold", 1, 60, 1)

    algo_state, algo_done = {}, {}
    local_warn = warnings_out if warnings_out is not None else []

    def _algo_warn(nid, err):
        label = nodes[nid].get("name") or f"Algoritmico {nid}"
        local_warn.append({"node": nid, "err": err, "msg": f"Nodo «{label}»: {err}"})

    for nid in used:
        if nodes[nid].get("type") != "algo":
            continue
        ap = nodes[nid].get("params") or {}
        n_loop = _pi(ap, "frames", 1, ALGO_MAX_FRAMES, 32)
        loops[nid] = n_loop
        if binds.get(nid, {}).keys() & GRAPH_ALGO_BIND_PORTS:
            # ingressi collegati: lo script gira un frame alla volta, durante il rendering del grafo
            try:
                algo_state[nid] = {"n": n_loop, "runner": AlgoRunner(ap, fps), "pre": None}
            except AlgoError as e:
                algo_state[nid] = {"n": n_loop, "dead": True}
                _algo_warn(nid, str(e))
            continue
        # nessun ingresso collegato: il ciclo è fisso, lo si calcola una volta sola
        keys = ("script", "w", "h", "frames", "seed", "keep", "color", "in1", "in2")
        sig = json.dumps([ap.get(k) for k in keys] + [fps], sort_keys=True)
        if sig not in algo_done:
            algo_done[sig] = run_algo(ap, fps, _pf(ap, "in1", 0.0), _pf(ap, "in2", 0.0))
        fr, outs, err = algo_done[sig]
        if err:
            _algo_warn(nid, err)
        algo_state[nid] = {"n": len(fr) or n_loop, "pre": (fr, outs)} if fr else {"n": n_loop, "dead": True}
        if not fr:
            algo_state[nid]["dead"] = True

    # Nodi a monte di un Viewport su tela propria: il loro periodo (es. testo che scorre) dipende dalla larghezza della tela.
    canvas_w = {}
    for vid in reached:
        vn = nodes[vid]
        src = inputs["viewport"].get(vid) if vn.get("type") == "viewport" else None
        if not src or nodes.get(src, {}).get("type") in ("subgraph", "animation", "bitmap"):
            continue
        cw = _viewport_canvas(vn.get("params") or {}, width, height)[0]
        stack = [src]
        while stack:
            cid = stack.pop()
            if not cid or cid in canvas_w or cid not in nodes:
                continue
            canvas_w[cid] = cw
            stack.extend(_children(nodes[cid], inputs))
    periods = [max(1, node_period(nodes[nid], canvas_w.get(nid, width), fps, time_nodes, binds.get(nid, {}), loops))
               for nid in reached]

    if not periods:
        periods = [1]
    cycle = 1
    for per in periods:
        cycle = math.lcm(cycle, per)
    # Nodi Tempo "Una volta" (anche se collegati attraverso Matematica o altri nodi): il ciclo deve durare
    # almeno quanto il più lungo di loro (ritardo + periodo), restando un multiplo dei periodi che si ripetono.
    linked = {l.get("from") for l in graph.get("links", []) if isinstance(l, dict)}
    once = [_time_once_frames(tn.get("params") or {}, fps) for tid, tn in time_nodes.items()
            if tid in linked and tn.get("type") == "time" and (tn.get("params") or {}).get("mode") == "once"]
    # Anche i keyframe non si ripetono: il ciclo arriva almeno al frame dell'ultimo.
    once += [_sec_frames(tn["params"]["kf"][-1]["t"], fps) + 1 for tid, tn in time_nodes.items()
             if tid in linked and tn.get("type") == "value" and (tn.get("params") or {}).get("kf")]
    min_cycle = min(max_frames, max(16, fps * 2))
    length = _pf(graph, "length", 0.0)
    if length > 0:                     # durata scelta nella timeline: può anche essere sotto i 2 secondi
        n_len = max(1, _sec_frames(length, fps))
        once.append(n_len)
        min_cycle = min(min_cycle, n_len)
    if once and max(once) > cycle:
        cycle *= math.ceil(max(once) / cycle)
    if cycle < min_cycle:
        # Il ciclo va allungato per MULTIPLI del periodo: se non lo è, al giro successivo
        # l'animazione riparte dal frame 0 invece che dal frame giusto e si vede uno strappo.
        mult = math.ceil(min_cycle / cycle)
        cycle = cycle * mult if cycle * mult <= max_frames else max(cycle, (max_frames // cycle) * cycle)
    if cycle > max_frames:
        cycle = max_frames
    if tr:
        cycle = tr["n"]            # una transizione dura esattamente i suoi frame

    if values_out is not None:
        for cid in calc_order:
            if calc_nodes[cid]["type"] == "algo":
                values_out[f"{cid}.1"], values_out[f"{cid}.2"] = [], []
            elif calc_nodes[cid]["type"] == "if":
                values_out[f"{cid}.v"], values_out[f"{cid}.c"] = [], []
            elif calc_nodes[cid]["type"] == "for":
                values_out[f"{cid}.i"] = []
            else:
                values_out[cid] = []

    external_values = external_values or {}
    external_nodes = {nid: nodes[nid] for nid in used if nodes[nid].get("type") in GRAPH_EXTERNAL_TYPES}
    if values_out is not None:
        for nid in external_nodes:
            values_out[nid] = []

    frames = []
    external_now_ts = time.time()
    # Movimento fluido (subpixel): ogni frame è la media di `subs` sotto-frame a tempi frazionari
    # k + s/subs. Il tempo frazionario arriva solo a ciò che produce movimento (nodi Tempo e, tramite
    # ctx["sub"], Muovi/Ruota/Scala); lampeggi, frame delle bitmap, valori casuali e script restano sul
    # frame intero. Un oggetto a metà strada tra due pixel li accende entrambi a metà luminosità.
    subs = max(1, int(subpixel or 1)) if (_depth == 0 and tr is None and _graph_moves(nodes, time_nodes, graph)) else 1
    steps = [(k, si) for k in range(cycle) for si in range(subs)]
    sub_canvases, algo_saved = [], {}

    def source_values(k, frac):
        """Valori dei nodi sorgente (Tempo, Valore, Casuale, Progresso, Input esterno) al frame k."""
        t_sec = k / max(1, fps)
        time_values = {}
        for tid, tn in time_nodes.items():
            if not _node_active_at(tn, t_sec):
                time_values[tid] = 0
            elif tn.get("type") == "progress":
                time_values[tid] = _eval_progress(tn.get("params") or {}, k, cycle, width, height)
            elif tn.get("type") in ("time", "value") and frac:
                time_values[tid] = _eval_value(tn, k + frac, fps)
            else:
                time_values[tid] = _eval_value(tn, k, fps)
        for eid, en in external_nodes.items():
            ep = en.get("params") or {}
            key = ep.get("key", "")
            record = external_values.get(key) or {}
            timeout = _pi(ep, "timeout", 0, 86400, 30)
            fresh = bool(record) and (timeout == 0 or external_now_ts - float(record.get("updated_at", 0)) <= timeout)
            value = record.get("value", ep.get("default", 0)) if fresh else ep.get("default", 0)
            time_values[eid] = _algo_num(value) if _node_active_at(en, t_sec) else 0
        return time_values

    # Nodo Scia: gli echi ridisegnano i nodi a un frame passato e devono vedere i valori di QUEL frame,
    # altrimenti un movimento dato da keyframe o da un nodo Tempo non lascia traccia. I frame già fatti si
    # conservano per quanto serve; quelli "prima dello 0" (fine del ciclo) si calcolano al momento.
    reach_back = sum(_pi(nodes[nid].get("params") or {}, "n", 0, 30, 3) * _pi(nodes[nid].get("params") or {}, "passo", 1, 30, 1)
                     for nid in used if nodes[nid].get("type") == "trail")
    history = {}                                     # (frame, sotto-frame) -> (valori, matrici algoritmiche)

    def past_ctx(ctx, pk):
        pt = pk / max(1, fps)
        key = (pk, ctx["si"])
        got = history.get(key) or ctx["past_memo"].get(key)
        if got is None:
            tv, mats = source_values(pk, ctx["sub"]), {}
            got = ctx["past_memo"][key] = (tv, mats)
            pctx = dict(ctx, time_values=tv, algo_mat=mats)
            for cid in calc_order:
                cn = calc_nodes[cid]
                if cn["type"] == "algo":
                    st = algo_state.get(cid) or {}
                    if st.get("pre") is not None:
                        _eval_algo_frame(cn, pk, pt, pctx)
                    else:                            # script con stato: il frame passato non è ricalcolabile
                        for port in ("1", "2"):
                            tv[f"{cid}.{port}"] = ctx["time_values"].get(f"{cid}.{port}", 0)
                        mats[cid] = ctx["algo_mat"].get(cid)
                elif cn["type"] == "if":
                    if _node_active_at(cn, pt):
                        _eval_if(cn, pk, pctx)
                    else:
                        tv[f"{cid}.v"] = tv[f"{cid}.c"] = 0
                elif cn["type"] == "for":
                    _eval_for(cn, pctx)
                elif not _node_active_at(cn, pt):
                    tv[cid] = "" if cn["type"] == "fmt" else 0
                else:
                    tv[cid] = _eval_derived(cn, pk, pctx)
        return dict(ctx, time_values=got[0], algo_mat=got[1],
                    prog=(pk / (cycle - 1)) if (tr and cycle > 1) else 1.0)

    for k, si in steps:
        frac = si / subs
        t_sec = k / max(1, fps)
        time_values = source_values(k, frac)
        if values_out is not None and si == 0:
            for eid in external_nodes:
                values_out[eid].append(time_values[eid])
        ctx = {"nodes": nodes, "inputs": inputs, "binds": binds, "time_values": time_values,
               "width": width, "height": height, "fps": fps, "now": now, "cycle": cycle,
               "cache": {}, "busy": set(), "mbusy": set(), "sub_frames": sub_frames, "anims": anims,
               "algo": algo_state, "algo_mat": {}, "warn": local_warn,
               "tr": tr, "prog": (k / (cycle - 1)) if (tr and cycle > 1) else 1.0, "sub": frac,
               "si": si, "past": past_ctx, "past_memo": {}, "for_deps": for_deps}
        if reach_back:
            history[(k, si)] = (time_values, ctx["algo_mat"])
            history.pop((k - reach_back - 1, si), None)
        for cid in calc_order:
            cn = calc_nodes[cid]
            if cn["type"] == "algo":
                if si == 0:
                    # Lo script ha uno stato: gira una volta per frame, i sotto-frame riusano il risultato.
                    _eval_algo_frame(cn, k, t_sec, ctx)
                    algo_saved[cid] = (time_values[f"{cid}.1"], time_values[f"{cid}.2"], ctx["algo_mat"].get(cid))
                    if values_out is not None:
                        values_out[f"{cid}.1"].append(time_values[f"{cid}.1"])
                        values_out[f"{cid}.2"].append(time_values[f"{cid}.2"])
                else:
                    time_values[f"{cid}.1"], time_values[f"{cid}.2"], ctx["algo_mat"][cid] = algo_saved[cid]
                continue
            if cn["type"] == "if":
                if _node_active_at(cn, t_sec):
                    _eval_if(cn, k, ctx)
                else:
                    time_values[f"{cid}.v"] = time_values[f"{cid}.c"] = 0
                if values_out is not None and si == 0:
                    values_out[f"{cid}.v"].append(time_values[f"{cid}.v"])
                    values_out[f"{cid}.c"].append(time_values[f"{cid}.c"])
                continue
            if cn["type"] == "for":
                _eval_for(cn, ctx)
                if values_out is not None and si == 0:
                    values_out[f"{cid}.i"].append(time_values[f"{cid}.i"])
                continue
            if not _node_active_at(cn, t_sec):
                time_values[cid] = "" if cn["type"] == "fmt" else 0
            else:
                time_values[cid] = _eval_derived(cn, k, ctx)
            if values_out is not None and si == 0:
                values_out[cid].append(time_values[cid])
        canvas = [[0] * width for _ in range(height)]
        for item in layers:
            mat = eval_node_matrix(item["node"]["id"], k, ctx)
            for y in range(height):
                for x in range(width):
                    if mat[y][x] != 0:
                        canvas[y][x] = mat[y][x]
        if subs == 1:
            frames.append(canvas)
        else:
            sub_canvases.append(canvas)
            if si == subs - 1:
                frames.append(_average_canvases(sub_canvases, width, height))
                sub_canvases = []
    return frames


def _graph_moves(nodes, time_nodes, graph):
    """True se nel grafo c'è qualcosa che si muove nel tempo (Tempo o keyframe collegati, Muovi, Ruota, Scala):
    solo allora il movimento fluido serve."""
    linked = {l.get("from") for l in graph.get("links", []) if isinstance(l, dict)}
    if any(tid in linked and (tn.get("type") == "time" or (tn.get("params") or {}).get("kf"))
           for tid, tn in time_nodes.items()):
        return True
    return any(n.get("type") in ("move", "rotate", "scale") for n in nodes.values())


def _average_canvases(canvases, width, height):
    """Media RGB di più tele (id del registro colori; 0 = spento = nero) → tela con i colori mescolati."""
    reg, n = _CS["rgb"], len(canvases)
    out = [[0] * width for _ in range(height)]
    for y in range(height):
        rows = [c[y] for c in canvases]
        orow = out[y]
        for x in range(width):
            first = rows[0][x]
            if all(r[x] == first for r in rows):
                orow[x] = first             # pixel fermo: nessuna media
                continue
            r = g = b = 0
            for row in rows:
                i = row[x]
                if i:
                    c = reg[i]
                    r += c[0]; g += c[1]; b += c[2]
            if r or g or b:
                rgb = (int(round(r / n)), int(round(g / n)), int(round(b / n)))
                if rgb not in _CS["idx"]:
                    _CS["mixed"].add(len(_CS["rgb"]))
                orow[x] = _reg(rgb)
    return out


def graph_data(graph_id):
    with device_db() as db:
        row = db.execute("SELECT data FROM graphs WHERE id=?", (graph_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def _graph_inputs(g):
    nodes = {n["id"]: n for n in g.get("nodes", [])
             if isinstance(n, dict) and isinstance(n.get("id"), str)}
    return nodes, graph_inputs(nodes, g.get("links", []))


def find_nodes_in_tree(root_id, nodes, inputs, binds=None, seen=None):
    seen = set() if seen is None else seen
    if not root_id or root_id not in nodes or root_id in seen:
        return []
    seen.add(root_id)
    n = nodes[root_id]
    res = [n]
    for child in _children(n, inputs):
        res += find_nodes_in_tree(child, nodes, inputs, binds, seen)
    for src in (binds or {}).get(root_id, {}).values():
        src = _src_node(src)
        if nodes.get(src, {}).get("type") in GRAPH_CALC_TYPES:
            res += find_nodes_in_tree(src, nodes, inputs, binds, seen)
    return res


def _graph_tree_nodes(g, stack=(), depth=0):
    nodes, inputs = _graph_inputs(g)
    binds = graph_time_binds(g)
    res = []
    for layer in graph_layers(g):
        res += find_nodes_in_tree(layer["node"]["id"], nodes, inputs, binds)
    if depth < MAX_SUBGRAPH_DEPTH:
        for n in [n for n in res if n["type"] == "subgraph"]:
            loaded = _load_subgraph(n.get("params") or {}, stack)
            if loaded:
                res += _graph_tree_nodes(loaded[1], stack + (loaded[0],), depth + 1)
    return res


def _external_nodes_in_graph(graph, _stack=(), _depth=0):
    if not isinstance(graph, dict) or _depth > MAX_SUBGRAPH_DEPTH:
        return []
    found = [n for n in graph.get("nodes", [])
             if isinstance(n, dict) and n.get("type") in GRAPH_EXTERNAL_TYPES]
    if _depth < MAX_SUBGRAPH_DEPTH:
        for n in _subgraph_nodes(graph):
            loaded = _load_subgraph(n.get("params") or {}, _stack)
            if loaded:
                gid, sub = loaded
                if gid not in _stack:
                    found.extend(_external_nodes_in_graph(sub, _stack + (gid,), _depth + 1))
    return found


def item_has_external_input(item):
    if item.get("type") != "graph":
        return False
    graph = item.get("graph") or graph_data(item.get("graph_id", 0))
    return graph_has_external_inputs(graph or {})


def item_external_next_expiry(item):
    if item.get("type") != "graph":
        return None
    graph = item.get("graph") or graph_data(item.get("graph_id", 0))
    nodes = _external_nodes_in_graph(graph or {})
    values, _ = get_external_inputs()
    now = time.time()
    expiries = []
    for node in nodes:
        params = node.get("params") or {}
        timeout = _pi(params, "timeout", 0, 86400, 30)
        record = values.get(params.get("key", "")) or {}
        if timeout > 0 and record:
            expiry = float(record.get("updated_at", 0)) + timeout
            if expiry > now:
                expiries.append(expiry)
    return min(expiries) if expiries else None


SUBPIXEL_STEPS = 4   # sotto-frame per frame con il movimento fluido attivo


def item_subpixel(device, item):
    """Sotto-frame del movimento fluido per un elemento: solo grafi, solo board a colori (sulle
    monocromatiche un LED è acceso o spento, la luminosità parziale non esiste)."""
    if item.get("type") != "graph" or not item.get("subpixel") or not int(device["color"] or 0):
        return 1
    return SUBPIXEL_STEPS


def item_has_clock(item):
    t = item.get("type")
    if t == "clock":
        return True
    if t == "graph":
        g = item.get("graph") or graph_data(item.get("graph_id", 0)) or {}
        return any(n["type"] == "clock" for n in _graph_tree_nodes(g))
    return False


def item_has_seconds_clock(item):
    if item.get("type") != "graph":
        return False
    g = item.get("graph") or graph_data(item.get("graph_id", 0)) or {}
    return any(n["type"] == "clock" and (n.get("params") or {}).get("part", "HH:MM") in ("SS", "HH:MM:SS")
               for n in _graph_tree_nodes(g))


def rgb_from(color, brightness):
    c = color.lstrip("#")
    if len(c) != 6:
        raise PlayError("Colore non valido", 400)
    try:
        return [round(int(c[i:i+2], 16) * brightness / 100) for i in (0, 2, 4)]
    except ValueError:
        raise PlayError("Colore esadecimale non valido", 400)


async def fetch_animation(animation_id):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f"{PIXELANIM_URL}/api/animations")
            r.raise_for_status()
            animation = next((a for a in r.json() if int(a["id"]) == animation_id), None)
            if animation is None:
                raise PlayError("Animazione non trovata", 404)
            r = await client.get(f"{PIXELANIM_URL}/api/animations/{animation_id}/frames")
            r.raise_for_status()
            frames = r.json()
    except PlayError:
        raise
    except Exception as exc:
        raise PlayError(f"Errore PixelAnim: {exc}")
    if not frames:
        raise PlayError("L'animazione non contiene frame", 400)
    return animation, frames


ANIM_CACHE = {}


def _clean_anim_frames(raw):
    mats = []
    for f in (raw if isinstance(raw, list) else [])[:MAX_ANIM_FRAMES]:
        pix = f.get("pixels") if isinstance(f, dict) else None
        if not isinstance(pix, list):
            continue
        rows = []
        for row in pix[:MAX_ANIM_DIM]:
            cells = []
            for v in (row if isinstance(row, list) else [])[:MAX_ANIM_DIM]:
                try:
                    cells.append(max(0, min(15, int(v))))
                except (TypeError, ValueError):
                    cells.append(0)
            rows.append(cells)
        mats.append(rows)
    if not mats:
        return [], 0, 0
    h = max(len(m) for m in mats)
    w = max((len(r) for m in mats for r in m), default=0)
    mats = [[(r + [0] * (w - len(r))) for r in m] + [[0] * w for _ in range(h - len(m))] for m in mats]
    return mats, w, h


def _subgraph_nodes(graph):
    """Restituisce i nodi che incorporano un altro grafo."""
    return [
        n for n in graph.get("nodes", [])
        if isinstance(n, dict) and n.get("type") == "subgraph"
    ]


def _graph_animation_ids(graph, depth=0, stack=()):
    ids = set()
    for n in graph.get("nodes", []):
        if isinstance(n, dict) and n.get("type") == "animation":
            aid = _pi(n.get("params") or {}, "anim_id", 0, 10**9, 0)
            if aid:
                ids.add(aid)
    if depth < MAX_SUBGRAPH_DEPTH:
        for n in _subgraph_nodes(graph):
            loaded = _load_subgraph(n.get("params") or {}, stack)
            if loaded:
                ids |= _graph_animation_ids(loaded[1], depth + 1, stack + (loaded[0],))
    return ids


async def prefetch_animations(graph):
    ids = _graph_animation_ids(graph)
    t0 = time.monotonic()
    todo = sorted(i for i in ids if i not in ANIM_CACHE or t0 - ANIM_CACHE[i]["t"] > ANIM_TTL)
    warnings = []
    if todo:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                r = await client.get(f"{PIXELANIM_URL}/api/animations")
                r.raise_for_status()
                metas = {int(a["id"]): a for a in r.json()}
                for aid in todo:
                    meta = metas.get(aid)
                    if meta is None:
                        ANIM_CACHE.pop(aid, None)
                        warnings.append(f"Animazione #{aid} non trovata in PixelAnim")
                        continue
                    r = await client.get(f"{PIXELANIM_URL}/api/animations/{aid}/frames")
                    r.raise_for_status()
                    frames, w, h = _clean_anim_frames(r.json())
                    if not frames:
                        ANIM_CACHE.pop(aid, None)
                        warnings.append(f"L'animazione «{meta.get('name', aid)}» non contiene frame")
                        continue
                    ANIM_CACHE[aid] = {"t": t0, "w": w, "h": h, "name": meta.get("name"), "frames": frames}
        except Exception as exc:
            warnings.append(f"PixelAnim non raggiungibile: {exc}")
    return warnings


# ─── Render pool (processi separati per i grafi) ─────────────────────────────
# render_graph è CPU-bound e condivide il GIL col processo principale:
# eseguirlo sull'event loop blocca playlist, monitor, messaggi e stream verso
# le board. Lo spostiamo in un pool di processi, ognuno con il proprio GIL.

_render_pool: ProcessPoolExecutor | None = None


def _make_render_pool() -> ProcessPoolExecutor:
    method = os.getenv("RENDER_MP_METHOD", "fork")
    try:
        ctx = mp.get_context(method)
    except ValueError:
        ctx = mp.get_context("fork")
    n = max(1, int(os.getenv("RENDER_WORKERS", "2")))
    return ProcessPoolExecutor(max_workers=n, mp_context=ctx)


def _render_worker(payload: dict) -> dict:
    """Gira in un processo worker. Riceve solo dati picklabili: grafo, dimensioni,
    fps, timestamp ISO e uno snapshot delle animazioni già scaricate dal padre."""
    global ANIM_CACHE
    ANIM_CACHE.clear()
    ANIM_CACHE.update(payload.get("anims") or {})

    try:
        now = datetime.fromisoformat(payload["now"]) if payload.get("now") else local_now()
    except (TypeError, ValueError):
        now = local_now()

    values: dict = {}
    warnings: list = []
    frames = render_graph(
        payload["graph"], payload["width"], payload["height"], payload["fps"],
        now,
        max_frames=payload.get("max_frames", 4000),
        values_out=values,
        warnings_out=warnings,
        external_values=payload.get("external_values") or {},
        gpalette=payload.get("gpal"),
        transition=payload.get("transition"),
        subpixel=payload.get("subpixel", 1),
    )
    frames, palette = finalize_frames(frames, payload["graph"])
    total = len(frames)
    max_out = payload.get("max_out")
    if max_out:
        frames = frames[:max_out]
        values = {nid: v[:max_out] for nid, v in values.items()}
    return {"total": total, "frames": frames, "values": values, "warnings": warnings, "palette": palette}


# ─── Cache render risultato completo ─────────────────────────────────────────
# render_graph è deterministico dato (graph, width, height, fps): se il grafo
# non cambia, il risultato è identico. Cachiamo l'intero output.
# La chiave include uno `scope` legato all'orologio, così un grafo con orologio
# fa cache-miss automatico quando cambia il minuto/seconda/ora.
# RENDER_CACHE_DISABLED=1 disattiva tutto (bypass, sempre render completo).

_render_result_cache: dict = {}      # key -> {"ts", "ttl", "result"}
_render_result_order: list = []      # LRU (oldest in testa)
_render_cache_stats = {
    "hits": 0, "misses": 0, "bypass": 0,
    "expired": 0, "evictions": 0, "puts": 0, "invalidations": 0,
}


def _cache_scope(graph, now):
    """Granularità minima dell'orologio. Ritorna (scope, ttl_secondi)."""
    has_sec = has_min = has_hour = False
    for n in _graph_tree_nodes(graph):
        if n["type"] != "clock":
            continue
        part = (n.get("params") or {}).get("part", "HH:MM")
        if part in ("SS", "HH:MM:SS"):
            has_sec = True
        elif part in ("MM", "HH:MM", "alterna"):
            has_min = True
        elif part == "HH":
            has_hour = True
    if has_sec:
        return f"t{now.hour:02d}{now.minute:02d}{now.second:02d}", 10
    if has_min:
        return f"t{now.hour:02d}{now.minute:02d}", 60
    if has_hour:
        return f"t{now.hour:02d}", 3600
    return "static", 3600


def _graph_deps(graph, stack=(), depth=0, out=None):
    """Grafi incorporati (anche indirettamente): {id: dati}. Entrano nella chiave della cache,
    così modificare un grafo incorporato cambia la chiave di chi lo usa senza svuotare tutto."""
    out = {} if out is None else out
    if not isinstance(graph, dict) or depth >= MAX_SUBGRAPH_DEPTH:
        return out
    for n in _subgraph_nodes(graph):
        loaded = _load_subgraph(n.get("params") or {}, stack)
        if loaded and loaded[0] not in out:
            out[loaded[0]] = loaded[1]
            _graph_deps(loaded[1], stack + (loaded[0],), depth + 1, out)
    return out


def _graph_fonts(graph, deps):
    """Font della scheda Font usati dal grafo e da quelli incorporati: {riferimento: contenuto}.
    Entrano nella chiave della cache, così modificare un font rigenera i grafi che lo usano."""
    out = {}
    for g in [graph, *deps.values()]:
        for n in (g.get("nodes") or []) if isinstance(g, dict) else []:
            if not isinstance(n, dict) or n.get("type") not in ("text", "clock"):
                continue
            p = n.get("params") or {}
            f = str(p.get("font") or "")
            if f in ("", "5x7") or f in BUILTIN_FONTS:
                continue
            ref = f"{f}|{p.get('font_name') or ''}"
            if ref not in out:
                try:
                    font = font_store.load_font(f, str(p.get("font_name") or ""))
                except Exception:
                    font = None
                out[ref] = [font["height"], font["spacing"], font["glyphs"]] if font else None
    return out


def _render_cache_key(graph, width, height, fps, max_frames, max_out, scope, gpal=None, transition=None,
                      deps=None, subpixel=1):
    deps = _graph_deps(graph) if deps is None else deps
    parts = [graph, width, height, fps, max_frames, max_out, gpal, transition, sorted(deps.items())]
    used_fonts = _graph_fonts(graph, deps)
    if used_fonts:
        parts.append({"fonts": used_fonts})   # solo se servono: le chiavi già in cache restano valide
    if subpixel and subpixel > 1:
        parts.append({"subpixel": subpixel})   # solo se attivo: le chiavi già in cache restano valide
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    h = hashlib.blake2b(blob.encode(), digest_size=16).hexdigest()
    return f"{h}:{scope}"


# ─── Cache su disco ──────────────────────────────────────────────────────────
# Solo per i grafi "statici" (niente orologio, input esterni, animazioni di PixelAnim né transizioni):
# il risultato dipende solo dal contenuto, che è tutto nella chiave, quindi non scade mai.
# Sopravvive ai riavvii e alle ricostruzioni del container (sta nel volume /data).
RENDER_DISK_DIR = Path(DEVICES_DB).parent / "render-cache"
RENDER_DISK_MAX_BYTES = 64 * 1024 * 1024
_render_disk_stats = {"hits": 0, "writes": 0, "removed": 0, "errors": 0,
                      "prewarm": 0, "prewarm_sec": 0.0}   # render preparati in background e tempo speso


def _render_plan(graph, width, height, fps, max_frames, max_out, transition=None, now=None, subpixel=1):
    """Decide se e come cachare un render: chiave, scope, ttl e se va anche su disco."""
    now = now or local_now()
    dynamic = graph_has_external_inputs(graph)
    scope, ttl = _cache_scope(graph, now)
    gpal = get_palette()
    # Le transizioni non si cachano: i frame uscenti dipendono dall'istante, la chiave sarebbe ogni volta
    # diversa (mai un HIT) e ogni inserimento espellerebbe una voce utile.
    # Idem per i grafi con orologio a secondi/minuti: la chiave cambia ogni 1-60 s, quasi mai si rilegge
    # (nel log: 0 HIT su 4193 inserimenti a secondi, 3% a minuti) e intasa la cache. Si cachano solo
    # scope "static" e "ora" (ttl >= 3600).
    fast_clock = ttl < 3600
    use_cache = not RENDER_CACHE_DISABLED and not dynamic and transition is None and not fast_clock
    key = _render_cache_key(graph, width, height, fps, max_frames, max_out, scope, gpal, transition,
                            subpixel=subpixel) \
        if use_cache else None
    # Le animazioni di PixelAnim possono cambiare senza che Broadcast lo sappia: restano solo in RAM (TTL).
    use_disk = use_cache and scope == "static" and not _graph_animation_ids(graph)
    return {"now": now, "dynamic": dynamic, "scope": scope, "ttl": ttl, "gpal": gpal,
            "fast_clock": fast_clock, "use_cache": use_cache, "use_disk": use_disk, "key": key}


def _disk_path(key):
    return RENDER_DISK_DIR / (key.split(":")[0] + ".json.gz")


def _disk_has(key):
    return _disk_path(key).is_file()


def _disk_get(key):
    path = _disk_path(key)
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            result = json.load(f)
        os.utime(path)                       # più recente = ultimo a essere eliminato
        return result
    except FileNotFoundError:
        return None
    except Exception as exc:
        _render_disk_stats["errors"] += 1
        log.warning(f"[render] cache su disco illeggibile ({path.name}): {exc}")
        try:
            path.unlink()
        except OSError:
            pass
        return None


def _disk_put(key, result):
    try:
        RENDER_DISK_DIR.mkdir(parents=True, exist_ok=True)
        path = _disk_path(key)
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=5) as f:
            json.dump(result, f, separators=(",", ":"))
        os.replace(tmp, path)
        _render_disk_stats["writes"] += 1
        _disk_prune()
    except Exception as exc:
        _render_disk_stats["errors"] += 1
        log.warning(f"[render] scrittura della cache su disco non riuscita: {exc}")


def _disk_files():
    try:
        return [(f, f.stat()) for f in RENDER_DISK_DIR.glob("*.json.gz")]
    except OSError:
        return []


def _disk_prune():
    """Oltre il limite elimina i render usati meno di recente."""
    files = sorted(_disk_files(), key=lambda fs: fs[1].st_mtime)
    total = sum(st.st_size for _, st in files)
    while files and total > RENDER_DISK_MAX_BYTES:
        f, st = files.pop(0)
        try:
            f.unlink()
            _render_disk_stats["removed"] += 1
        except OSError:
            pass
        total -= st.st_size


def render_disk_usage():
    files = _disk_files()
    return {"files": len(files), "bytes": sum(st.st_size for _, st in files),
            "max_bytes": RENDER_DISK_MAX_BYTES, "stats": dict(_render_disk_stats)}


def _render_cache_get(key, count=True):
    ent = _render_result_cache.get(key)
    if ent is None:
        if count:
            _render_cache_stats["misses"] += 1
        return None
    if time.time() - ent["ts"] > ent["ttl"]:
        _render_cache_stats["expired"] += 1
        _render_cache_stats["misses"] += 1
        _render_result_cache.pop(key, None)
        try:
            _render_result_order.remove(key)
        except ValueError:
            pass
        return None
    _render_cache_stats["hits"] += 1
    try:
        _render_result_order.remove(key)
        _render_result_order.append(key)
    except ValueError:
        pass
    return ent["result"]


def _render_weight(result):
    """Peso di un render nel cap RENDER_RESULT_MAX_FRAMES: i frame fino a 16×16 valgono 1, un 32×32 vale 4."""
    frames = result["frames"]
    cells = sum(len(row) for row in frames[0]) if frames else 0
    return len(frames) * max(1, cells // 256)


def _render_cache_put(key, result, ttl):
    _render_cache_stats["puts"] += 1
    _render_result_cache[key] = {"ts": time.time(), "ttl": ttl, "result": result}
    try:
        _render_result_order.remove(key)
    except ValueError:
        pass
    _render_result_order.append(key)
    total = sum(_render_weight(_render_result_cache[k]["result"]) for k in _render_result_order)
    while _render_result_order and (
            len(_render_result_order) > RENDER_RESULT_MAX
            or total > RENDER_RESULT_MAX_FRAMES):
        old = _render_result_order.pop(0)
        ent = _render_result_cache.pop(old, None)
        if ent:
            _render_cache_stats["evictions"] += 1
            total -= _render_weight(ent["result"])


def _invalidate_render_cache():
    """Da chiamare quando un grafo salvato cambia (le cache di grafi che lo
    incorporano come sottografo sarebbero altrimenti stantie)."""
    if _render_result_cache:
        _render_cache_stats["invalidations"] += 1
    _render_result_cache.clear()
    _render_result_order.clear()


def graph_has_external_inputs(graph, _stack=(), _depth=0):
    if not isinstance(graph, dict) or _depth > MAX_SUBGRAPH_DEPTH:
        return False
    nodes = graph.get("nodes", [])
    if any(isinstance(n, dict) and n.get("type") in GRAPH_EXTERNAL_TYPES for n in nodes):
        return True
    if _depth >= MAX_SUBGRAPH_DEPTH:
        return False
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") != "subgraph":
            continue
        loaded = _load_subgraph(n.get("params") or {}, _stack)
        if loaded:
            gid, sub = loaded
            if gid not in _stack and graph_has_external_inputs(sub, _stack + (gid,), _depth + 1):
                return True
    return False


async def _render_in_pool(graph, width, height, fps, *, max_frames, max_out, timeout, transition=None,
                          background=False, subpixel=1):
    """`background`: pre-render senza nessuno in attesa; non entra nelle statistiche delle richieste
    (MISS, render totali, durate), ma in quelle del pre-render."""
    if _render_pool is None:
        raise PlayError("Render pool non disponibile", 503)

    plan = _render_plan(graph, width, height, fps, max_frames, max_out, transition, subpixel=subpixel)
    now, scope, ttl, gpal = plan["now"], plan["scope"], plan["ttl"], plan["gpal"]
    dynamic_inputs, fast_clock = plan["dynamic"], plan["fast_clock"]
    use_cache, cache_key = plan["use_cache"], plan["key"]
    if dynamic_inputs:
        ha_want_graph(graph)
    external_values, external_revision = get_external_inputs()
    t_start = time.monotonic()

    if use_cache:
        cached = _render_cache_get(cache_key, count=not background)
        if cached is not None:
            dt = time.monotonic() - t_start
            log.info(f"[render] cache HIT  ({dt:.4f}s) scope={scope} "
                     f"{width}x{height}@{fps}fps frames={len(cached['frames'])}")
            _stats_record_render("hit", scope, width, height, fps, dt)
            return cached
    if plan["use_disk"]:
        cached = await asyncio.to_thread(_disk_get, cache_key)
        if cached is not None:
            _render_disk_stats["hits"] += 1
            _render_cache_put(cache_key, cached, ttl)
            dt = time.monotonic() - t_start
            log.info(f"[render] DISK HIT  ({dt:.3f}s) {width}x{height}@{fps}fps frames={len(cached['frames'])}")
            _stats_record_render("hit", scope, width, height, fps, dt)
            return cached

    await prefetch_animations(graph)
    needed = _graph_animation_ids(graph)
    anims_snapshot = {aid: ANIM_CACHE[aid] for aid in needed if aid in ANIM_CACHE}
    loop = asyncio.get_running_loop()
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(_render_pool, _render_worker, {
                "graph": graph,
                "width": width, "height": height, "fps": fps,
                "now": now.isoformat(),
                "anims": anims_snapshot,
                "external_values": external_values,
                "gpal": gpal,
                "transition": transition,
                "max_frames": max_frames,
                "max_out": max_out,
                "subpixel": subpixel,
            }),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        _stats_record_error(
            f"render timeout {width}x{height}@{fps}fps scope={scope}")
        raise PlayError("Render troppo lento: riduci la complessità del grafo o gli FPS", 504)

    if dynamic_inputs:
        result["_external_revision"] = external_revision
        result["_external_state"] = {key: {"updated_at": rec.get("updated_at", 0)}
                                     for key, rec in external_values.items()}
    dt = time.monotonic() - t_start
    if not use_cache:
        _render_cache_stats["bypass"] += 1
        reason = ("external-input" if dynamic_inputs else "transition" if transition is not None
                  else "clock-fast" if fast_clock else "disabled")
        log.info(f"[render] BYPASS    ({dt:.2f}s) reason={reason} scope={scope} "
                 f"{width}x{height}@{fps}fps frames={len(result['frames'])}")
        _stats_record_render("bypass", scope, width, height, fps, dt)
    elif background:
        _render_cache_put(cache_key, result, ttl)
        if plan["use_disk"]:
            await asyncio.to_thread(_disk_put, cache_key, result)
        _render_disk_stats["prewarm"] += 1
        _render_disk_stats["prewarm_sec"] += dt
        log.info(f"[render] PREWARM ({dt:.2f}s) {width}x{height}@{fps}fps frames={len(result['frames'])}")
    else:
        _render_cache_put(cache_key, result, ttl)
        if plan["use_disk"]:
            await asyncio.to_thread(_disk_put, cache_key, result)
        log.info(f"[render] cache MISS ({dt:.2f}s) scope={scope} "
                 f"{width}x{height}@{fps}fps frames={len(result['frames'])}")
        _stats_record_render("miss", scope, width, height, fps, dt)
    return result

# ─── Pre-render in background ────────────────────────────────────────────────
# Dopo il salvataggio di un grafo (e all'avvio) si renderizzano in anticipo, uno alla volta,
# i grafi statici usati nei palinsesti, con le stesse dimensioni/fps della riproduzione:
# quando tocca a loro il risultato è già nella cache su disco.
_prewarm_pending: set = set()      # id dei grafi modificati; None = tutti
_prewarm_task: asyncio.Task | None = None
PREWARM_DELAY = 2.0                # attesa prima di partire: raggruppa salvataggi ravvicinati


def _prewarm_targets(graph_ids):
    """(graph_id, larghezza, altezza, fps) usati nei palinsesti dai grafi indicati o da chi li incorpora.
    graph_ids=None: tutti i grafi dei palinsesti."""
    with device_db() as db:
        rows = db.execute("SELECT id,data FROM graphs").fetchall()
        devices = {r["id"]: dict(r) for r in db.execute("SELECT * FROM devices").fetchall()}
        items = [dict(r) for r in db.execute(
            "SELECT device_id, type, graph_id, fps, scale, subpixel FROM playlist_items "
            "WHERE type='graph' AND enabled=1").fetchall()]
    affected = None
    if graph_ids is not None:
        affected = set(graph_ids)
        for r in rows:
            try:
                deps = _graph_deps(json.loads(r["data"]), (r["id"],))
            except ValueError:
                continue
            if affected & set(deps):
                affected.add(r["id"])
    uses = [(it, [it["device_id"]]) for it in items]
    for pl in api_playlist_rows():
        for it in pl["items"]:
            if it.get("type") == "graph" and it.get("enabled", True):
                uses.append((it, pl["boards"]))
    targets = set()
    for it, board_ids in uses:
        gid = int(it.get("graph_id") or 0)
        if not gid or (affected is not None and gid not in affected):
            continue
        for did in board_ids:
            dev = devices.get(did)
            if not dev:
                continue
            k = effective_scale(dev, it)
            targets.add((gid, int(dev["width"]) // k, int(dev["height"]) // k, int(it.get("fps") or 8),
                         item_subpixel(dev, it)))
    return sorted(targets)


def schedule_prewarm(graph_id=None):
    """Mette in coda il pre-render dei palinsesti che usano il grafo (None = tutti)."""
    global _prewarm_task
    if RENDER_CACHE_DISABLED:
        return
    _prewarm_pending.add(graph_id)
    if _prewarm_task is None or _prewarm_task.done():
        _prewarm_task = asyncio.get_running_loop().create_task(_prewarm_loop())


async def _prewarm_loop():
    await asyncio.sleep(PREWARM_DELAY)
    while _prewarm_pending:
        ids = set(_prewarm_pending)
        _prewarm_pending.clear()
        try:
            targets = await asyncio.to_thread(_prewarm_targets, None if None in ids else ids)
        except Exception as exc:
            log.warning(f"[prewarm] elenco dei grafi non disponibile: {exc}")
            continue
        done = 0
        for gid, w, h, fps, sp in targets:
            graph = graph_data(gid)
            if not graph or graph.get("kind") == "transition":
                continue
            try:
                plan = _render_plan(graph, w, h, fps, 4000, None, subpixel=sp)
                if not plan["use_disk"] or _disk_has(plan["key"]):
                    continue
                # Stessi parametri di load_content: la chiave coincide con quella della riproduzione
                await _render_in_pool(graph, w, h, fps, max_frames=4000, max_out=None, timeout=120.0,
                                      background=True, subpixel=sp)
                done += 1
            except Exception as exc:
                log.warning(f"[prewarm] grafo {gid} {w}x{h}@{fps}fps: {exc}")
        if done:
            log.info(f"[prewarm] {done} render pronti in cache")


# ─── Streaming verso ESPHome ─────────────────────────────────────────────────

class BoardLink:
    """Collegamento con una board passando dal WebSocket di PixelAnim (vedi DirectBoardLink)."""

    def __init__(self, host, port, key, color=False, width=8, height=8, ack=False):
        self.host, self.port, self.key, self.color = host, port, key, color
        self.width, self.height = int(width), int(height)
        self.ack = bool(ack)           # conferma di ricezione richiesta (vedi stream_stats)
        self.ack_active = False        # la board la sta davvero dando
        self.ip = None
        self._lock = asyncio.Lock()    # invii e cambio di modalità non si mescolano
        self._switching = False
        self._playing = None           # (messaggio play/cplay, istante di partenza), per riprendere dopo il cambio
        self._reset_stats()
        self.ws = None
        self.reader = None
        self.closed = True
        self.last_error = None

    async def open(self):
        self.ip = await resolve_host(self.host)
        try:
            self.ws = await websockets.connect(PIXELANIM_WS, ping_interval=20, max_size=2**22)
            await self.ws.send(json.dumps(self._open_message()))
            resp = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=15))
        except Exception as exc:
            await self.close()
            raise PlayError(f"Connessione a PixelAnim fallita: {exc}")
        if resp.get("type") != "ready":
            await self.close()
            raise PlayError(resp.get("detail", "Connessione ESPHome fallita"))
        self.closed = False
        self.last_error = None
        self._on_ready(resp)
        self.reader = asyncio.create_task(self._read())

    def _open_message(self):
        return {"type": "open", "ip": self.ip, "port": self.port,
                "key": self.key, "color": self.color, "ack": self.ack,
                "width": self.width, "height": self.height}

    def _on_ready(self, msg):
        self.ack_active = bool(msg.get("ack"))
        self._switching = False
        self._reset_stats()

    def _on_event(self, msg):
        if msg.get("type") == "error":
            self.last_error = msg.get("detail", "Errore dalla board")
        elif msg.get("type") == "sent":
            self.last_error = None
            self._stats = msg
            self._samples.append((time.monotonic(), int(msg.get("n") or 0)))

    def _reset_stats(self):
        self._stats = {}
        self._since = time.monotonic()
        self._samples = deque(maxlen=20)      # (istante, frame inviati): per gli FPS effettivi

    async def set_ack(self, ack):
        """Cambia modalità senza fermare il palinsesto: PixelAnim riapre il collegamento con la board
        (senza ripristinarne l'effetto precedente) e l'animazione in onda riprende dal punto in cui era."""
        async with self._lock:
            self.ack = bool(ack)
            if self.closed:
                return                        # vale dalla prossima apertura
            await self._send({"type": "stop"})
            await asyncio.sleep(0.15)         # lascia partire il frame già in consegna
            self._switching = True
            await self._send(self._open_message())
            if self._playing:
                msg, start = self._playing
                frames, n = msg["frames"], len(msg["frames"])
                if msg.get("loop"):
                    k = int((time.monotonic() - start) * msg["fps"]) % n
                    frames = frames[k:] + frames[:k]
                await self._send({**msg, "frames": frames})

    def stream_stats(self):
        """Statistiche di trasmissione da quando il collegamento è aperto (o dall'ultimo cambio di modalità).
        Senza conferma «sent» dice solo che il frame è stato affidato alla rete."""
        st, now = self._stats, time.monotonic()
        fps = self._playing[0]["fps"] if self._playing else None
        ov = self._playing[0].get("ov") if self._playing else None
        if ov and len(ov["frames"]) > 1 and (ov["end"] is None or now < ov["end"]):
            fps = ov["fps"] if len(self._playing[0]["frames"]) == 1 else max(fps, ov["fps"])
        out = {"ack": self.ack, "ack_active": self.ack_active, "seconds": int(now - self._since),
               "fps": fps, "fps_real": None,
               "sent": st.get("n", 0), "dropped": st.get("dropped", 0)}
        if self._samples and now - self._samples[-1][0] < 5:
            recent = [x for x in self._samples if now - x[0] <= 12]
            if len(recent) > 1 and recent[-1][0] - recent[0][0] >= 0.9:
                out["fps_real"] = round((recent[-1][1] - recent[0][1]) / (recent[-1][0] - recent[0][0]), 1)
        for key in ("acked", "rejected", "timeouts", "rtt_avg", "rtt_p95", "rtt_max"):
            if key in st:
                out[key] = st[key]
        return out

    async def _read(self):
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get("type") == "ready":
                    self._on_ready(msg)
                else:
                    self._on_event(msg)
                    if msg.get("type") == "error" and self._switching:
                        break                 # riapertura non riuscita: il runner si ricollega da capo
        except Exception:
            pass
        finally:
            self.closed = True

    async def _send(self, payload):
        if self.closed or self.ws is None:
            raise PlayError("Connessione con PixelAnim chiusa")
        try:
            await self.ws.send(json.dumps(payload))
        except Exception as exc:
            raise PlayError(f"Errore streaming: {exc}")

    async def stop(self):
        async with self._lock:
            self._playing = None
            await self._send({"type": "stop"})

    async def _play(self, msg):
        async with self._lock:
            await self._send(msg)
            if self._playing is None or self._playing[0]["fps"] != msg["fps"]:
                self._samples.clear()         # FPS diversi: la media riparte
            self._playing = (msg, time.monotonic())

    async def play(self, frames, fps, rgb, loop=True, ov=None):
        await self._play({"type": "play", "frames": frames, "fps": fps,
                          "r": rgb[0], "g": rgb[1], "b": rgb[2], "loop": loop,
                          "width": self.width, "height": self.height, **({"ov": ov} if ov else {})})

    async def cplay(self, frames, palette96, fps, loop=True, ov=None):
        await self._play({"type": "cplay", "frames": frames, "pal": palette96,
                          "fps": fps, "loop": loop,
                          "width": self.width, "height": self.height, **({"ov": ov} if ov else {})})

    async def close(self):
        self.closed = True
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                await ws.send(json.dumps({"type": "stop"}))
            except Exception:
                pass
            try:
                await ws.close()
            except Exception:
                pass
        reader, self.reader = self.reader, None
        if reader is not None and reader is not asyncio.current_task():
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)


class DirectBoardLink(BoardLink):
    """Collegamento diretto con la board: stessa interfaccia, ma i frame partono dal nostro processo di invio
    (esp_client.py / esp_stream.py)."""

    session = None

    async def open(self):
        self.ip = await resolve_host(self.host)
        if not ipaddress.ip_address(self.ip).is_private:
            raise PlayError("Serve un indirizzo IP della rete locale", 400)
        await self._open_session()

    async def _open_session(self):
        session = esp_client.StreamSession(self.ip, self.port, self.key, self.color, ack=self.ack,
                                           on_event=self._on_event, on_lost=self._on_lost)
        try:
            await session.open()
        except Exception as exc:
            self.closed = True
            self.last_error = str(exc) or exc.__class__.__name__
            raise (BoardOffline if self.last_error in OFFLINE_ERRORS else PlayError)(self.last_error)
        self.session = session
        self.closed = False
        self.last_error = None
        self._on_ready({"ack": session.ack_active})
        log.info(f"[stream] aperto verso {self.ip} ({'colore' if self.color else 'singolo'}"
                 f"{', con conferma' if session.ack_active else ''})")

    offline = False

    def _on_lost(self, detail):
        self.last_error = detail
        self.closed = True                    # il runner si ricollega da capo

    def _on_event(self, msg):
        if msg.get("type") == "offline":      # la board è caduta e non si è lasciata ricollegare
            self.last_error = msg.get("detail") or "La board non risponde"
            self.offline = self.closed = True
            return
        super()._on_event(msg)

    async def _send(self, payload):
        if self.closed or self.session is None:
            if self.offline:
                raise BoardOffline(self.last_error)
            raise PlayError("Connessione con la board chiusa")
        kind = payload["type"]
        if kind in ("stop", "play", "cplay"):
            try:
                self.session.stop() if kind == "stop" else self.session.play(payload)
            except esp_client.StreamError as exc:
                raise PlayError(str(exc))
        elif kind == "open":                  # cambio di modalità (set_ack): la board resta sull'ultimo frame
            session, self.session = self.session, None
            await session.close(restore=False)
            await self._open_session()

    async def close(self):
        self.closed = True
        session, self.session = self.session, None
        if session is not None:
            await session.close()


async def ensure_link(device, link, color):
    w, h = int(device["width"]), int(device["height"])
    if (link is not None and not link.closed
            and link.color == color and link.width == w and link.height == h):
        return link
    if link is not None:
        await link.close()
    # Un collegamento rimasto da una riproduzione interrotta trasmetterebbe insieme a quello nuovo.
    left = links.pop(device["id"], None)
    if left is not None and left is not link:
        await left.close()
    # La conferma si legge dal database: chi trasmette può avere una copia della board precedente al cambio.
    row = get_device(device["id"])
    new = (BoardLink if STREAM_VIA_PIXELANIM else DirectBoardLink)(
        device["host"], device["port"], device["api_key"], color, w, h,
        ack=bool(row is not None and row["ack"]))
    await new.open()
    # Registrato subito: se chi trasmette viene fermato prima di riceverlo (per esempio durante una
    # transizione), chi lo ferma lo trova qui e lo chiude.
    links[device["id"]] = new
    return new


# ─── Play di un item ─────────────────────────────────────────────────────────

async def load_content(device, item):
    kind = item.get("type", "animation")
    width, height = int(device["width"]), int(device["height"])
    # Con ingrandimento k× si renderizza a dimensione ridotta (più veloce) e poi si ingrandisce in play_item.
    k = effective_scale(device, item)
    width, height = width // k, height // k

    if kind == "animation":
        return await fetch_animation(item["animation_id"])

    if kind == "graph":
        graph = item.get("graph") or graph_data(item.get("graph_id", 0))
        if graph is None:
            raise PlayError("Grafo non trovato", 404)
        # Render nel pool: la riproduzione non blocca l'event loop.
        result = await _render_in_pool(
            graph, width, height, item["fps"],
            max_frames=4000, max_out=None, timeout=120.0,
            transition=item.get("_transition"),       # solo per la prova di una transizione sulla board
            subpixel=item_subpixel(device, item),
        )
        frames = result["frames"]
        graph_palette = result.get("palette")
        for w in result.get("warnings") or []:
            log.info(f"[graph] {w['msg']}")
            _stats_record_error(f"graph: {w['msg']}")
    elif kind == "text":
        frames = render_text(item["text"], width, height)
    else:
        frames = render_clock(width, height, local_now())
    info = {"width": width, "height": height,
            "_external_revision": result.get("_external_revision") if kind == "graph" else None,
            "_external_state": result.get("_external_state", {}) if kind == "graph" else {}}
    if kind == "graph" and graph_palette:
        info["_palette"] = graph_palette      # palette scelta/bloccata per questo grafo
    return info, [{"pixels": f} for f in frames]


# ─── Overlay del palinsesto ──────────────────────────────────────────────────
# Un elemento del palinsesto può stare sopra a tutti gli altri (pixel spenti = trasparenti). Non fa parte del
# giro: lo compone il processo di invio (esp_stream.py) frame per frame, così prosegue senza interruzioni tra
# un elemento e l'altro e durante le transizioni. `active_frames` contiene sempre e solo l'elemento sotto.
overlays = {}   # device_id -> stato (vedi overlay_new)
OVERLAY_RETRY = 15.0


def overlay_new(item, elapsed=None):
    """`elapsed`: secondi già trascorsi quando il palinsesto è stato sospeso (None = parte da zero)."""
    return {"item": item, "payload": None, "key": None, "retry": 0.0, "touch": 0.0,
            "live": False, "clock": None, "expiry": None,
            "pending": False,             # parte con il prossimo invio alla board
            "elapsed": elapsed, "t0": None, "end": None}


def overlay_elapsed(device_id):
    ov = overlays.get(device_id)
    if ov is None:
        return None
    return ov["elapsed"] if ov["t0"] is None else time.monotonic() - ov["t0"]


def overlay_visible(ov):
    return (ov is not None and ov["payload"] is not None and ov["t0"] is not None
            and (ov["end"] is None or time.monotonic() < ov["end"]))


async def overlay_prepare(device, ov, force=False):
    """Carica l'overlay, o lo rifà quando non è più attuale (board modificata, orologio, input esterni).
    True se c'è un contenuto nuovo. Un errore non ferma il palinsesto: resta il contenuto precedente."""
    item, now = ov["item"], time.monotonic()
    if ov["payload"] is None or force:
        ov["live"] = item_has_external_input(item)
        ov["clock"] = (clock_key_seconds if item_has_seconds_clock(item)
                       else clock_key if item_has_clock(item) else None)
    live = ov["live"]
    key = (int(device["width"]), int(device["height"]), bool(device["color"]), bool(device.get("rotate")),
           ov["clock"]() if ov["clock"] else None, external_input_revision() if live else None)
    if live and now - ov["touch"] >= 60:
        ov["touch"] = now                 # i suoi sensori restano richiesti
        ha_want_graph(item.get("graph") or graph_data(item.get("graph_id", 0)))
    expired = live and ov["expiry"] is not None and time.time() >= ov["expiry"]
    if (ov["payload"] is not None and ov["key"] == key and not expired and not force) or now < ov["retry"]:
        return False
    try:
        ov["payload"] = await _prepare_item_payload(dict(device), item)
        ov["key"], ov["retry"] = key, 0.0
        ov["expiry"] = item_external_next_expiry(item) if live else None
        return True
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        ov["retry"] = time.monotonic() + OVERLAY_RETRY
        detail = exc.msg if isinstance(exc, PlayError) else str(exc)
        log.warning(f"[overlay] board={device['id']} non disponibile: {detail}")
        _stats_record_error(f"overlay device={device['id']}: {detail}")
        return False


def _overlay_begin(ov):
    p, item = ov["payload"], ov["item"]
    ov["t0"] = time.monotonic() - (ov["elapsed"] or 0.0)
    ov["pending"], ov["elapsed"], ov["end"] = False, None, None
    length = item.get("overlay_len", "always")
    if length != "always":
        # Un contenuto di un solo frame (testo corto, orologio) non ha un ciclo: vale la durata.
        cycle = length == "cycle" and len(p["enc"]) > 1
        ov["end"] = ov["t0"] + (len(p["enc"]) / p["fps"] if cycle else float(item.get("duration", 10)))


def merge_palettes(base, base_pal, top, top_pal):
    """Le due animazioni devono dividersi i 15 colori della board: (frame sotto, frame sopra, palette96).
    Se i colori sono troppi si uniscono i più simili, partendo da quelli meno usati."""
    def usage(frames, pal, boost):
        return {d: (pal[i * 6:i * 6 + 6].lower(), boost * sum(f.count(d) for f in frames) / max(1, len(frames)))
                for i, d in enumerate("0123456789abcdef") if i and any(d in f for f in frames)}
    used = (usage(base, base_pal, 1.0), usage(top, top_pal, 4.0))     # l'overlay ha pochi pixel ma sta davanti
    weight = {}
    for side in used:
        for color, w in side.values():
            weight[color] = weight.get(color, 0.0) + w
    rgb = {c: tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) for c in weight}
    merged = {}
    while len(weight) > 15:
        colors = sorted(weight)
        _, a, b = min((sum((x - y) ** 2 for x, y in zip(rgb[a], rgb[b])) * min(weight[a], weight[b]), a, b)
                      for i, a in enumerate(colors) for b in colors[i + 1:])
        keep, drop = (a, b) if weight[a] >= weight[b] else (b, a)
        weight[keep] += weight.pop(drop)
        merged[drop] = keep
    slots = {c: f"{i:x}" for i, c in enumerate(sorted(weight), 1)}

    def remap(frames, side):
        table = {}
        for digit, (color, _) in side.items():
            while color in merged:
                color = merged[color]
            table[ord(digit)] = slots[color]
        return [f.translate(table) for f in frames]
    palette = "000000" + "".join(slots) + "000000" * (15 - len(slots))
    return remap(base, used[0]), remap(top, used[1]), palette


async def send_frames(device, link, enc, palette96, fps, rgb, loop, active_palette, overlay=True):
    """Manda in onda dei frame già codificati (palette96 None = board monocromatica), con l'overlay sopra."""
    did, w, h, color = device["id"], int(device["width"]), int(device["height"]), palette96 is not None
    link = await ensure_link(device, link, color)
    # Il vecchio percorso via PixelAnim non sa comporre i frame.
    ov = overlays.get(did) if overlay and not STREAM_VIA_PIXELANIM else None
    p = ov["payload"] if ov is not None else None
    if p is not None and (p["color"], p["dev_w"], p["dev_h"]) != (color, w, h):
        p = None
    if p is not None and ov["pending"]:
        _overlay_begin(ov)
    layer, out_enc, out_pal, out_rgb = None, enc, palette96, rgb
    if p is not None and overlay_visible(ov):
        top = p["enc"]
        if color:
            out_enc, top, out_pal = await asyncio.to_thread(merge_palettes, enc, palette96, top, p["palette96"])
        elif not any(rgb):
            out_rgb = p["rgb"]            # sotto c'è lo schermo spento: vale il colore dell'overlay
        layer = {"frames": top, "fps": p["fps"], "t0": ov["t0"], "end": ov["end"]}
    if color:
        await link.cplay(out_enc, out_pal, fps, loop, ov=layer)
    else:
        await link.play(out_enc, fps, out_rgb, loop, ov=layer)
    _set_active_frame(did, enc, fps, w, h, color, active_palette, rgb, running=True)
    active_frames[did]["has_overlay"] = layer is not None
    return link


async def resend_with_overlay(device, link):
    """Rimanda l'elemento in onda, dal punto in cui è, con l'overlay aggiornato."""
    active = active_frames.get(device["id"])
    if not active or not active.get("frames"):
        return link
    enc, fps = active["frames"], active["fps"]
    if active["running"]:
        k = int(max(0.0, time.time() - active["updated_at"]) * fps) % len(enc)
        enc = enc[k:] + enc[:k]
    else:
        enc = [enc[active["frame_index"] % len(enc)]]
    pal96 = "".join(c.lstrip("#") for c in active["palette"]) if active["color"] else None
    return await send_frames(device, link, enc, pal96, fps, active["rgb"], True, active["palette"])


def overlay_monitor(device_id):
    """Overlay per la pagina Monitor (tempi relativi ad adesso), None se non è visibile."""
    ov = overlays.get(device_id)
    if not overlay_visible(ov) or not (active_frames.get(device_id) or {}).get("has_overlay"):
        return None
    p, now = ov["payload"], time.monotonic()
    return {"frames": p["enc"], "fps": p["fps"], "color": p["color"], "palette": p.get("active_palette"),
            "rgb": p["rgb"], "age": now - ov["t0"], "left": None if ov["end"] is None else ov["end"] - now}


async def play_pause(device, item, link):
    mode = item.get("pause_mode", "hold")
    w, h = int(device["width"]), int(device["height"])
    info = {"frames": 0, "width": w, "height": h, "rgb": [0, 0, 0]}
    did = device["id"]
    if mode == "release":
        if link is not None:
            await link.close()
        active_frames.pop(did, None)
        return None, info
    if mode == "hold":
        _mark_running(did, False)
        if link is not None and not link.closed:
            ov = overlays.get(did)
            if ov is not None and (ov["pending"] or overlay_visible(ov)) and active_frames.get(did):
                link = await resend_with_overlay(device, link)     # fermo l'elemento, l'overlay continua
            else:
                await link.stop()
        return link, info
    if device["color"]:
        link = await send_frames(device, link, ["0" * (w * h)], "0" * 96, 1, [0, 0, 0], True, get_palette())
    else:
        link = await send_frames(device, link, ["0" * (w * h // 4)], None, 1, [0, 0, 0], True, get_palette())
    return link, info


async def _prepare_item_payload(device, item, content=None):
    """Carica, adatta e codifica un elemento SENZA inviarlo alla board (parte pesante di play_item).

    Si può preparare in anticipo (es. mentre gira una transizione) e inviare subito dopo con
    play_item(prepared=...). `content` = (animation, frames) già caricati, per non rifare il render."""
    kind = item.get("type", "animation")
    check_dims(device)
    rgb = rgb_from(item["color"], item["brightness"])
    animation, frames = content if content is not None else await load_content(device, item)
    fps = 1 if kind == "clock" else item["fps"]
    use_pal = item["use_palette"] and kind in ("animation", "graph")
    did = device["id"]

    dev_w, dev_h = int(device["width"]), int(device["height"])
    src_w = int(animation.get("width", dev_w))
    src_h = int(animation.get("height", dev_h))
    scale = effective_scale(device, item)
    if scale > 1:
        frames = upscale_frames(frames, scale)
        src_w, src_h = src_w * scale, src_h * scale

    log.info(f"[play_item] device={did} kind={kind} fps={fps} frames={len(frames)} "
             f"src={src_w}x{src_h} dst={dev_w}x{dev_h} scale={scale}")

    if src_w > dev_w:
        raise PlayError(
            f"Animazione troppo larga per la board: {src_w} > {dev_w}"
            + (f" (con ingrandimento {scale}×)" if scale > 1 else ""), 400)
    if src_h > dev_h:
        raise PlayError(
            f"Animazione troppo alta per la board: {src_h} > {dev_h}"
            + (f" (con ingrandimento {scale}×)" if scale > 1 else ""), 400)

    if src_w < dev_w or src_h < dev_h:
        repeat_x = int(item.get("repeat_x", 0) or 0)
        if scale > 1:
            repeat_x = 0  # con zoom il numero di copie è sempre automatico (in base alla larghezza ingrandita)
        if repeat_x <= 0:
            repeat_x = max(1, dev_w // max(1, src_w))
        frames = tile_frames(frames, src_w, src_h, dev_w, dev_h, repeat_x)

    rotate = bool(device.get("rotate", False)) or bool(item.get("rotate", False))
    meta = {"width": dev_w, "height": dev_h, "rgb": rgb,
            "external_revision": animation.get("_external_revision"),
            "external_state": animation.get("_external_state", {})}
    payload = {"kind": kind, "fps": fps, "did": did, "dev_w": dev_w, "dev_h": dev_h, "rgb": rgb, "meta": meta}

    if device["color"]:
        # La codifica è CPU-bound (migliaia di frame): in un thread, per non bloccare il loop.
        pix = await asyncio.to_thread(encode_color, frames, dev_w, dev_h, rotate, binary=not use_pal)
        if all(set(p) <= {"0"} for p in pix):
            raise PlayError("Animazione vuota", 400)
        pal_src = animation.get("_palette") or get_palette()
        palette96 = build_palette(use_pal, item["color"], item["brightness"], pal_src)
        payload.update(color=True, enc=pix, palette96=palette96,
                       active_palette=["#" + palette96[i:i + 6] for i in range(0, 96, 6)])
    else:
        hex_frames = await asyncio.to_thread(encode_animation, frames, dev_w, dev_h, rotate)
        if all(not any(int(f[i:i+2], 16) for i in range(0, len(f), 2)) for f in hex_frames):
            raise PlayError("Animazione vuota", 400)
        payload.update(color=False, enc=hex_frames)
    return payload


async def play_item(device, item, link, loop=True, frame_offset=0, phase_started=None, prepared=None,
                    overlay=True):
    kind = item.get("type", "animation")
    if kind == "pause":
        return await play_pause(device, item, link)

    p = prepared if prepared is not None else await _prepare_item_payload(device, item)
    fps, did, rgb = p["fps"], p["did"], p["rgb"]
    _stats_record_play(did, kind)
    if phase_started is not None:
        # calcolato al momento dell'invio: include anche il tempo speso a preparare/codificare
        frame_offset = int((time.monotonic() - phase_started) * max(1, fps))
    enc = p["enc"]
    if enc and frame_offset:
        offset = int(frame_offset) % len(enc)
        if offset:
            enc = enc[offset:] + enc[:offset]

    link = await send_frames(device, link, enc, p.get("palette96"), fps, rgb, loop,
                             p.get("active_palette") or get_palette(), overlay=overlay)
    return link, {"frames": len(enc), **p["meta"]}


async def _transition_incoming_frames_rgb(device, item, total, fps_tr, content=None):
    """Frame dell'elemento in ingresso per i `total` frame della transizione (RGB, già adattati alla board).

    L'animazione entrante parte dal frame 0 e prosegue a velocità reale mentre la transizione gira
    (a `fps_tr`), invece di restare ferma sul primo frame."""
    width, height = int(device["width"]), int(device["height"])
    scale = effective_scale(device, item)
    kind = item.get("type", "animation")
    animation, frames = content if content is not None else await load_content(device, item)
    if not frames:
        return None
    src_w = int(animation.get("width", width // scale))
    src_h = int(animation.get("height", height // scale))
    if scale > 1:
        frames = upscale_frames(frames, scale)
        src_w, src_h = src_w * scale, src_h * scale
    if src_w > width or src_h > height:
        return None
    if src_w < width or src_h < height:
        repeat_x = int(item.get("repeat_x", 0) or 0)
        if scale > 1:
            repeat_x = 0
        if repeat_x <= 0:
            repeat_x = max(1, width // max(1, src_w))
        frames = tile_frames(frames, src_w, src_h, width, height, repeat_x)
    source_palette = animation.get("_palette") or get_palette()
    use_palette = bool(item.get("use_palette", True)) and kind in ("animation", "graph")
    brightness = int(item.get("brightness", 100))
    rgb = rgb_from(item.get("color", "#00ff66"), brightness)
    solid = "#%02x%02x%02x" % tuple(rgb)
    if use_palette:
        pal96 = build_palette(True, item.get("color", "#00ff66"), brightness, source_palette)
        source_palette = ["#" + pal96[i:i + 6] for i in range(0, 96, 6)]
    rotate = bool(device.get("rotate", False)) or bool(item.get("rotate", False))

    def to_image(frame):
        pixels = frame.get("pixels", [])
        image = []
        for y in range(height):
            row = []
            for x in range(width):
                try:
                    value = int(pixels[y][x])
                except (IndexError, TypeError, ValueError):
                    value = 0
                if value <= 0:
                    row.append(None)
                elif use_palette:
                    row.append(source_palette[value] if value < len(source_palette) else source_palette[1])
                else:
                    row.append(solid)
            image.append(row)
        if rotate:
            image = [list(reversed(row)) for row in reversed(image)]
        return image

    # Velocità con cui l'elemento entrante verrà riprodotto dopo la transizione (clock: 1 fps).
    play_fps = 1 if kind == "clock" else max(1, int(item.get("fps", 8) or 8))
    cache, out = {}, []
    for k in range(total):
        idx = int(k * play_fps / max(1, fps_tr)) % len(frames)
        if idx not in cache:
            cache[idx] = to_image(frames[idx])
        out.append(cache[idx])
    return out


def _active_frame_to_rgb(active, raw):
    """Un frame già codificato per la board (hex) -> immagine RGB (righe di '#rrggbb' o None)."""
    width, height = int(active["width"]), int(active["height"])
    image = []
    if active.get("color"):
        palette = active.get("palette") or get_palette()
        for y in range(height):
            row = []
            for x in range(width):
                pos = y * width + x
                try:
                    value = int(raw[pos], 16)
                except (IndexError, TypeError, ValueError):
                    value = 0
                row.append(palette[value] if value and value < len(palette) else None)
            image.append(row)
    else:
        rgb = active.get("rgb") or (0, 255, 0)
        color = "#%02x%02x%02x" % tuple(rgb)
        bpr = max(1, width // 8)
        for y in range(height):
            row = []
            for x in range(width):
                pos = y * bpr + x // 8
                try:
                    byte = int(raw[pos * 2:pos * 2 + 2], 16)
                    on = bool(byte & (1 << (7 - (x % 8))))
                except (IndexError, TypeError, ValueError):
                    on = False
                row.append(color if on else None)
            image.append(row)
    return image


def _active_frames_rgb(device_id, total, fps_tr, lead=0.0):
    """Frame uscenti per i `total` frame della transizione.

    L'animazione in onda continua a scorrere alla sua velocità reale per tutta la durata della
    transizione (non resta congelata sull'ultimo frame). `lead` è il ritardo previsto tra questo
    istante e quello in cui la transizione parte davvero sulla board (render + invio)."""
    active = active_frames.get(device_id)
    if not active or not active.get("frames"):
        return None
    frames = active["frames"]
    n = len(frames)
    play_fps = max(1, int(active.get("fps", 1)))
    running = bool(active.get("running"))
    if running:
        elapsed = max(0.0, time.time() - float(active.get("updated_at", time.time()))) + max(0.0, lead)
        idx0 = int(elapsed * play_fps) % n
    else:
        idx0 = int(active.get("frame_index", 0)) % n
    cache, out = {}, []
    for k in range(total):
        idx = (idx0 + int(k * play_fps / max(1, fps_tr))) % n if running else idx0
        if idx not in cache:
            cache[idx] = _active_frame_to_rgb(active, frames[idx])
        out.append(cache[idx])
    return out


# Ritardo medio (s) tra "calcolo i frame uscenti" e "la transizione parte sulla board", per board.
_tr_lead = {}


def _playlist_transition_ids(prev_item, item):
    """Transizioni tra `prev_item` (che finisce) e `item` (che entra): (uscita, ingresso), 0 = nessuna.

    - Comanda l'ingresso di `item`: con «nessuna» in ingresso l'elemento parte senza transizione, anche se
      `prev_item` ne ha una in uscita (con la riproduzione casuale non si sa chi lo precede, e non tutte
      le transizioni stanno bene con tutti gli elementi).
    - Solo l'ingresso: passaggio diretto da `prev_item` a `item` con quella transizione.
    - Ingresso e uscita: prima l'uscita porta `prev_item` allo schermo spento, poi l'ingresso fa apparire
      `item` dallo schermo spento.
    - Verso una pausa (che non ha transizione in ingresso) vale solo l'uscita, e solo se la pausa spegne o
      libera la board (con «ultimo fotogramma fermo» non c'è niente verso cui sfumare). Una pausa non ha
      transizione in uscita."""
    if prev_item is None:
        return 0, 0

    def _id(value):
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    out_id = _id(prev_item.get("transition_out_id")) if prev_item.get("type") != "pause" else 0
    if item.get("type") == "pause":
        return (out_id if item.get("pause_mode", "hold") in ("blank", "release") else 0), 0
    in_id = _id(item.get("transition_id"))
    return (out_id if in_id else 0), in_id


async def play_playlist_transition(device, item, link, transition_id, prev_item=None,
                                   to_blank=False, from_blank=False):
    """Esegue una transizione tra l'elemento precedente e `item` (vedi `_playlist_transition_ids`).

    `to_blank`: sfuma verso lo schermo spento invece che verso `item` (uscita seguita da un ingresso,
    o verso una pausa). `from_blank`: parte dallo schermo spento invece che dai frame in onda.

    Ritorna (link, partenza, preparazione). `partenza` è l'istante (time.monotonic) in cui la transizione
    è partita sulla board (None se non c'è stata). `preparazione` è il task che prepara (carica+codifica)
    l'elemento entrante MENTRE la transizione gira: a fine transizione basta inviarlo, senza il blocco
    di render/codifica che prima lasciava la board ferma sull'ultimo frame. Il frame di partenza
    dell'animazione entrante viene calcolato al momento dell'invio (nessun salto)."""
    if not transition_id:
        return link, None, None
    to_blank = to_blank or item.get("type") == "pause"
    did = device["id"]
    if not from_blank and not (active_frames.get(did) or {}).get("frames"):
        return link, None, None  # primo elemento del giro o nessun frame precedente
    graph = graph_data(transition_id)
    if not graph or graph.get("kind") != "transition":
        log.warning(f"[transition] transizione #{transition_id} non trovata o non valida; salto")
        return link, None, None

    width, height = int(device["width"]), int(device["height"])
    # Verso lo schermo spento la transizione usa la velocità e i colori dell'elemento che esce.
    look = (prev_item or item) if to_blank else item
    fps = max(1, min(30, int(look.get("fps", 8) or 8)))
    duration = max(0.2, min(10.0, float(graph.get("duration", 1.5) or 1.5)))
    total = max(2, min(TRANSITION_MAX_FRAMES, int(round(duration * fps))))
    prep = None
    try:
        t0 = time.monotonic()
        blank = [[None] * width for _ in range(height)]
        if to_blank:
            incoming = [blank] * total          # sfuma verso la board spenta
        else:
            content = await load_content(device, item)   # un solo caricamento, condiviso
            incoming = await _transition_incoming_frames_rgb(device, item, total, fps, content=content)
            if incoming is None:
                return link, None, None
            # Preparazione dell'elemento entrante in parallelo alla transizione.
            prep = asyncio.create_task(_prepare_item_payload(device, item, content=content))
        lead = _tr_lead.get(did, 0.3)
        outgoing = [blank] * total if from_blank else _active_frames_rgb(did, total, fps, lead=lead)
        if outgoing is None:
            if prep is not None:
                prep.cancel()
            return link, None, None
        result = await _render_in_pool(
            graph, width, height, fps, max_frames=total, max_out=None,
            timeout=30.0,
            transition={"frames": total, "from": outgoing, "to": incoming},
        )
        frames = result.get("frames") or []
        if not frames:
            if prep is not None:
                prep.cancel()
            return link, None, None
        palette = result.get("palette") or get_palette()
        wrapped = [{"pixels": frame} for frame in frames]
        if device["color"]:
            encoded = encode_color(wrapped, width, height, rotate=False)
            palette96 = build_palette(
                True, look.get("color", "#00ff66"),
                int(look.get("brightness", 100)), palette)
            active_palette = ["#" + palette96[i:i + 6] for i in range(0, 96, 6)]
            link = await send_frames(device, link, encoded, palette96, fps, [0, 0, 0], False, active_palette)
        else:
            encoded = encode_animation(wrapped, width, height, rotate=False)
            rgb = rgb_from(look.get("color", "#00ff66"), int(look.get("brightness", 100)))
            link = await send_frames(device, link, encoded, None, fps, rgb, False, palette)
        started = time.monotonic()
        # Aggiorna la stima del ritardo (media mobile) per allineare meglio la prossima transizione.
        measured = max(0.0, min(1.5, started - t0))
        _tr_lead[did] = 0.5 * _tr_lead.get(did, measured) + 0.5 * measured
        end = started + (len(encoded) / fps)
        while time.monotonic() < end:
            await wait_tick(did, min(0.1, max(0.0, end - time.monotonic())))
        log.info(f"[transition] board={did} id={transition_id} {duration:.2f}s "
                 f"frames={len(encoded)}@{fps}fps lead={lead:.2f}s")
        return link, started, prep
    except asyncio.CancelledError:
        if prep is not None:
            prep.cancel()
        raise
    except Exception as exc:
        if prep is not None:
            prep.cancel()
        log.warning(f"[transition] board={did} id={transition_id} errore: {exc}; proseguo senza transizione")
        return link, None, None


# ─── Runner / messaggi ──────────────────────────────────────────────────────

links = {}
runners = {}
_runner_locks = {}


def runner_lock(device_id):
    """Ferma-e-riparti di una board: uno alla volta. Senza, due richieste ravvicinate (es. doppio clic su
    «Prova») fermavano entrambe la vecchia riproduzione e ne creavano due: la prima restava in onda senza
    che nessuno stop potesse più raggiungerla, sovrapponendosi al palinsesto."""
    return _runner_locks.setdefault(device_id, asyncio.Lock())


async def start_runner(device_id, override=None, once=False):
    """Ferma tutto ciò che è in onda sulla board e avvia una nuova riproduzione."""
    async with runner_lock(device_id):
        await _stop_device(device_id)
        runners[device_id] = asyncio.create_task(playlist_runner(device_id, override=override, once=once))


runner_status = {}
runner_progress = {}  # checkpoint volatile per ripresa dopo preemption
runner_context = {}
api_board_queues = {}
api_board_events = {}
api_board_workers = {}
_api_activation_order = itertools.count(1)
api_board_status = {}


def _api_queue_top(device_id):
    queue = api_board_queues.get(device_id, [])
    return max(queue, key=lambda x: (x["priority"], -x["order"])) if queue else None


def _checkpoint_at_now(device_id, items):
    checkpoint = runner_progress.get(device_id)
    if checkpoint is None:
        return None
    checkpoint = {**checkpoint, "ov_elapsed": overlay_elapsed(device_id)}
    started = checkpoint.get("playback_started")
    idx = checkpoint.get("index")
    if started is not None and isinstance(idx, int) and 0 <= idx < len(items):
        checkpoint["elapsed"] = min(
            float(items[idx].get("duration", 0)), max(0.0, time.monotonic() - started))
        checkpoint["frame_offset"] = int(
            checkpoint["elapsed"] * checkpoint.get("fps", 1)) % max(1, checkpoint.get("frame_count", 1))
    return checkpoint


async def _api_board_worker(device_id):
    """Arbitra le attivazioni API di una board e sospende/riprende il runner ciclico."""
    was_running = runner_alive(device_id)
    context = runner_context.get(device_id, {})
    cyclic_override = context.get("override")
    cyclic_once = bool(context.get("once", False))
    cyclic_slot, source_items = 0, []
    if was_running:
        if cyclic_override is not None:
            source_items = cyclic_override
        else:
            cyclic_slot, _slot_name, source_items = active_playlist(device_id)
    cyclic_resume = _checkpoint_at_now(device_id, source_items)
    if cyclic_resume is not None:
        cyclic_resume = {**cyclic_resume, "slot_id": cyclic_slot}   # il runner la scarta se la fascia è cambiata
    if was_running:
        old = runners.pop(device_id, None)
        if old is not None:
            old.cancel()
            await asyncio.gather(old, return_exceptions=True)
    api_board_status[device_id] = {"mode": "api", "playlist_id": None, "priority": None}
    normal_exit = False
    try:
        event = api_board_events.setdefault(device_id, asyncio.Event())
        while api_board_queues.get(device_id):
            current = _api_queue_top(device_id)
            if current is None:
                break
            api_board_status[device_id] = {
                "mode": "api", "playlist_id": current["id"],
                "name": current["name"], "priority": current["priority"],
                "state": "running" if current.get("resume") is None else "resuming",
            }
            task = asyncio.create_task(playlist_runner(
                device_id, override=current["items"],
                resume_state=current.get("resume"), once=True))
            runners[device_id] = task
            preempted = False
            while not task.done():
                event.clear()
                event_task = asyncio.create_task(event.wait())
                done, _ = await asyncio.wait((task, event_task), return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    event_task.cancel()
                    await asyncio.gather(event_task, return_exceptions=True)
                    break
                event_task.cancel()
                await asyncio.gather(event_task, return_exceptions=True)
                top = _api_queue_top(device_id)
                if top is not None and top["order"] != current["order"] and top["priority"] > current["priority"]:
                    current["resume"] = _checkpoint_at_now(device_id, current["items"])
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    preempted = True
                    break
            if not preempted:
                try:
                    await task
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.error(f"[api-playlist] device={device_id} id={current['id']} error={exc}")
                queue = api_board_queues.get(device_id, [])
                if current in queue:
                    queue.remove(current)
            # In caso di preemption il palinsesto resta in coda con il checkpoint.
        normal_exit = True
    finally:
        api_board_status.pop(device_id, None)
        api_board_workers.pop(device_id, None)
        api_board_events.pop(device_id, None)
        if runners.get(device_id) is not None and runners[device_id].done():
            runners.pop(device_id, None)
        if normal_exit and was_running and get_device(device_id) is not None:
            log.info(f"[api-playlist] device={device_id} ripristino palinsesto ciclico")
            runners[device_id] = asyncio.create_task(
                playlist_runner(device_id, override=cyclic_override,
                                resume_state=cyclic_resume, once=cyclic_once))


async def activate_api_playlist(data):
    accepted, already = [], []
    board_rows = {did: get_device(did) for did in data["boards"]}
    for did, row in board_rows.items():
        if row is None:
            raise PlayError(f"La board {did} non esiste più", 404)
        if not row["api_key"]:
            raise PlayError(f"La board {did} non ha una chiave API configurata", 400)
    for did in data["boards"]:
        await end_test_run(did)              # un palinsesto API chiude il test Solo (e ripristina il ciclico)
        queue = api_board_queues.setdefault(did, [])
        if any(x["id"] == data["id"] for x in queue):
            already.append(did)
            continue
        activation = {
            "id": data["id"], "name": data["name"], "priority": int(data["priority"]),
            "items": data["items"], "resume": None, "order": next(_api_activation_order),
        }
        queue.append(activation)
        accepted.append(did)
        event = api_board_events.setdefault(did, asyncio.Event())
        event.set()
        worker = api_board_workers.get(did)
        if worker is None or worker.done():
            api_board_workers[did] = asyncio.create_task(_api_board_worker(did))
    return {"accepted": accepted, "already_active": already}


async def stop_device(key):
    async with runner_lock(key):
        await _stop_device(key)


async def _stop_device(key):
    tr = test_runs.pop(key, None)            # un avvio/arresto normale chiude anche il test Solo, senza ripristino
    if tr is not None and tr.get("watch") is not None and tr["watch"] is not asyncio.current_task():
        tr["watch"].cancel()
    api_worker = api_board_workers.pop(key, None)
    if api_worker is not None:
        api_worker.cancel()
        await asyncio.gather(api_worker, return_exceptions=True)
    api_board_queues.pop(key, None)
    api_board_status.pop(key, None)
    api_board_events.pop(key, None)
    runner_progress.pop(key, None)
    runner_context.pop(key, None)
    overlays.pop(key, None)
    task = runners.pop(key, None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    link = links.pop(key, None)
    if link is not None:
        await link.close()
    runner_status.pop(key, None)
    _mark_running(key, False)


# ─── Test "Solo" del palinsesto ──────────────────────────────────────────────
# Prova momentanea dall'editor: manda in onda in ciclo solo gli elementi scelti (anche non salvati),
# senza scrivere niente nel database. La pagina lo conferma di continuo (PUT .../playlist/test):
# se smette (pagina chiusa o ricaricata) il test scade dopo TEST_RUN_TTL secondi.
# Alla fine la board torna com'era: se il palinsesto era in onda riparte, altrimenti resta ferma.
TEST_RUN_TTL = 15.0
test_runs = {}   # device_id -> {"items_key", "expires", "restore": (era_in_onda, override, once), "watch"}


async def _cancel_runner(device_id):
    task = runners.pop(device_id, None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    link = links.pop(device_id, None)
    if link is not None:
        await link.close()
    runner_progress.pop(device_id, None)


async def start_or_ping_test_run(device_id, items):
    """Avvia il test Solo, oppure lo tiene vivo; se gli elementi sono cambiati riparte con quelli nuovi."""
    async with runner_lock(device_id):
        await _start_or_ping_test_run(device_id, items)


async def _start_or_ping_test_run(device_id, items):
    key = json.dumps(items, sort_keys=True)
    tr = test_runs.get(device_id)
    if tr is None:
        worker = api_board_workers.get(device_id)
        if worker is not None and not worker.done():
            raise PlayError("La board sta trasmettendo un palinsesto API: riprova quando è finito", 409)
        ctx = runner_context.get(device_id, {})
        tr = {"items_key": None,
              "restore": (runner_alive(device_id), ctx.get("override"), bool(ctx.get("once", False)))}
        await _cancel_runner(device_id)
        test_runs[device_id] = tr
        tr["watch"] = asyncio.create_task(_test_run_watchdog(device_id))
        log.info(f"[solo] device={device_id} test avviato ({len(items)} elementi)")
    tr["expires"] = time.monotonic() + TEST_RUN_TTL
    if tr["items_key"] != key or not runner_alive(device_id):
        await _cancel_runner(device_id)
        runners[device_id] = asyncio.create_task(playlist_runner(device_id, override=items))
        tr["items_key"] = key


async def end_test_run(device_id, restore=True):
    async with runner_lock(device_id):
        return await _end_test_run(device_id, restore)


async def _end_test_run(device_id, restore):
    tr = test_runs.pop(device_id, None)
    if tr is None:
        return False
    watch = tr.get("watch")
    if watch is not None and watch is not asyncio.current_task():
        watch.cancel()
    await _cancel_runner(device_id)
    runner_status.pop(device_id, None)
    runner_context.pop(device_id, None)
    was_running, override, once = tr["restore"]
    log.info(f"[solo] device={device_id} test finito" + (" (ripristino palinsesto)" if was_running and restore else ""))
    if restore and was_running and get_device(device_id) is not None:
        runners[device_id] = asyncio.create_task(playlist_runner(device_id, override=override, once=once))
    return True


async def _test_run_watchdog(device_id):
    while True:
        await asyncio.sleep(1.0)
        tr = test_runs.get(device_id)
        if tr is None:
            return
        if time.monotonic() > tr["expires"]:
            log.info(f"[solo] device={device_id} test scaduto (pagina chiusa?)")
            await end_test_run(device_id)
            return


async def stop_all():
    for task in list(message_tasks.values()):
        task.cancel()
    await asyncio.gather(*message_tasks.values(), return_exceptions=True)
    # Tutte insieme: una board che non risponde non deve consumare il tempo di chiusura delle altre.
    keys = set(runners) | set(links) | set(api_board_workers) | set(test_runs)
    await asyncio.gather(*(stop_device(key) for key in keys), return_exceptions=True)


message_queues = {}
message_events = {}
message_tasks = {}
message_status = {}
MAX_QUEUED_MESSAGES = 20


def runner_alive(device_id):
    t = runners.get(device_id)
    return t is not None and not t.done()


def message_item(device, msg):
    cols = text_columns(msg["text"])
    width = int(device["width"])
    if msg.get("duration"):
        duration = msg["duration"]
    elif len(cols) <= width:
        duration = 10
    else:
        duration = math.ceil((len(cols) + width - 1) * msg["repeat"] / msg["fps"]) + 1
    rotate = msg["rotate"] if msg["rotate"] is not None else bool(device.get("rotate"))
    return {"type": "text", "text": msg["text"], "animation_id": 0, "duration": duration,
            "fps": msg["fps"], "color": msg["color"], "brightness": msg["brightness"],
            "rotate": rotate, "use_palette": False, "pause_mode": "hold",
            "repeat_x": 0, "enabled": True, "graph_id": 0, "auto_duration": False}


async def wait_tick(device_id, timeout):
    ev = message_events.get(device_id)
    if ev is None:
        await asyncio.sleep(timeout)
        return
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass


async def deliver_messages(device_id, device, link):
    q = message_queues.get(device_id)
    ms = message_status.setdefault(device_id, {"showing": None, "error": None})
    while q:
        msg = q.pop(0)
        if not q:
            message_events[device_id].clear()
        item = message_item(device, msg)
        ms["showing"] = msg["text"]
        try:
            link, _ = await play_item(device, item, link, overlay=False)    # il messaggio resta leggibile
            links[device_id] = link
            end = time.monotonic() + item["duration"]
            while time.monotonic() < end:
                await asyncio.sleep(min(1.0, max(0.0, end - time.monotonic())))
                if link.closed:
                    raise PlayError(link.last_error or "Connessione persa")
            ms["error"] = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            ms["error"] = exc.msg if isinstance(exc, PlayError) else str(exc)
            raise
        finally:
            ms["showing"] = None
    return link


async def message_worker(device_id):
    try:
        while message_queues.get(device_id):
            row = get_device(device_id)
            if row is None:
                message_queues.pop(device_id, None)
                break
            old = links.pop(device_id, None)
            if old is not None:
                await old.close()
            try:
                await deliver_messages(device_id, dict(row), None)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            finally:
                lk = links.pop(device_id, None)
                if lk is not None:
                    await lk.close()
    finally:
        message_tasks.pop(device_id, None)


# ─── Pausa periodica del palinsesto ─────────────────────────────────────────
# Ogni board può avere una pausa globale: dopo `every` secondi di riproduzione si inserisce una pausa di `duration`
# secondi (stessi modi della pausa del palinsesto: hold / blank / release). La pausa scatta al primo cambio di
# elemento entro ±`tolerance` secondi dal momento previsto; se un elemento supererebbe la tolleranza viene accorciato.
PAUSE_MODES = ("hold", "blank", "release")
PAUSE_DEFAULT = {"enabled": False, "every": 600, "duration": 30, "tolerance": 30, "mode": "blank"}


def normalize_pause_cfg(d):
    d = d if isinstance(d, dict) else {}

    def _i(key, lo, hi):
        try:
            return max(lo, min(hi, int(d.get(key, PAUSE_DEFAULT[key]))))
        except (TypeError, ValueError, OverflowError):
            return PAUSE_DEFAULT[key]
    every = _i("every", 5, 86400)
    mode = d.get("mode") if d.get("mode") in PAUSE_MODES else PAUSE_DEFAULT["mode"]
    return {"enabled": bool(d.get("enabled", False)), "every": every, "duration": _i("duration", 1, 3600),
            "tolerance": min(_i("tolerance", 0, 86400), every), "mode": mode}


def get_playlist_pause(device_id):
    try:
        with device_db() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (f"playlist_pause:{int(device_id)}",)).fetchone()
        return normalize_pause_cfg(json.loads(row[0]) if row else None)
    except Exception:
        return dict(PAUSE_DEFAULT)


def set_playlist_pause(device_id, cfg):
    cfg = normalize_pause_cfg(cfg)
    with device_db() as db:
        db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (f"playlist_pause:{int(device_id)}", json.dumps(cfg)))
        db.commit()
    return cfg


async def run_periodic_pause(device_id, device, cfg, link):
    """Esegue la pausa periodica con gli stessi meccanismi di un elemento «pausa» del palinsesto."""
    pitem = {"type": "pause", "pause_mode": cfg["mode"], "duration": cfg["duration"], "enabled": True}
    link, _ = await play_item(dict(device), pitem, link)
    if link is not None:
        links[device_id] = link
    else:
        links.pop(device_id, None)
    end = time.monotonic() + cfg["duration"]
    while time.monotonic() < end:
        await wait_tick(device_id, min(1.0, max(0.0, end - time.monotonic())))
        if link is not None and link.closed:
            raise PlayError(link.last_error or "Connessione persa")
        if message_queues.get(device_id):          # un messaggio prioritario può comparire anche durante la pausa
            t0 = time.monotonic()
            link = await deliver_messages(device_id, dict(device), link)
            resume = pitem if cfg["mode"] != "hold" else {**pitem, "pause_mode": "blank"}
            link, _ = await play_item(dict(device), resume, link)
            if link is not None:
                links[device_id] = link
            else:
                links.pop(device_id, None)
            end += time.monotonic() - t0
    return link


# Riproduzione casuale: un "mazzo" per board e fascia oraria. Vive fuori dal runner, così un palinsesto API,
# un test o uno stop/avvio non fanno ricominciare il giro da capo.
_shuffle_decks = {}   # (device_id, slot_id) -> {"sig", "rest": indici ancora da mandare in onda, "last"}


def next_shuffled(device_id, slot_id, active, first=None):
    """Prossimo elemento (indice, item) in ordine casuale: prima di ripetersi passano tutti gli elementi attivi.
    Finito il mazzo si rimescola, senza ripartire dall'ultimo mostrato. Se cambia l'elenco degli elementi attivi
    (non le loro impostazioni, come durata o luminosità) si ricomincia con un mazzo nuovo.
    `first`: indice dell'elemento «inizio», da mandare in onda adesso (e tolto dal giro in corso)."""
    sig = [(i, it.get("type"), it.get("animation_id"), it.get("graph_id"), it.get("text")) for i, it in active]
    deck = _shuffle_decks.setdefault((device_id, slot_id), {"sig": None, "rest": [], "last": None})
    if deck["sig"] != sig:
        deck["sig"], deck["rest"] = sig, []
    if not deck["rest"]:
        rest = [i for i, _ in active]
        random.shuffle(rest)
        if len(rest) > 1 and rest[0] == deck["last"]:
            j = random.randrange(1, len(rest))
            rest[0], rest[j] = rest[j], rest[0]
        deck["rest"] = rest
    if first is not None:
        deck["rest"] = [first] + [i for i in deck["rest"] if i != first]
    idx = deck["last"] = deck["rest"].pop(0)
    return idx, dict(active)[idx]


async def wait_board_online(device_id, st, detail, replaced):
    """Palinsesto sospeso per una board irraggiungibile: un tentativo di collegamento ogni OFFLINE_RETRY secondi.
    Restituisce (True, collegamento aperto o None) quando la board risponde di nuovo (None se dà un errore che
    non è di rete: lo gestisce il runner), (False, None) se la riproduzione è stata sostituita o la board eliminata."""
    st.update(offline=True, error="Board non raggiungibile", index=None, offline_detail=detail)
    log.warning(f"[playlist] device={device_id} board non raggiungibile ({detail}): palinsesto sospeso, "
                f"nuovo tentativo ogni {OFFLINE_RETRY:g} s")
    try:
        while True:
            st["retry_at"] = time.time() + OFFLINE_RETRY
            await asyncio.sleep(OFFLINE_RETRY)
            if replaced():
                return False, None
            device = get_device(device_id)
            if device is None:
                st["error"] = "Board eliminata"
                return False, None
            st["retry_at"] = None             # tentativo in corso
            try:
                probe = await ensure_link(dict(device), None, bool(device["color"]))
            except BoardOffline as exc:
                st["offline_detail"] = exc.msg
                continue
            except asyncio.CancelledError:
                raise
            except Exception:
                return True, None             # risponde, ma c'è altro che non va: lo segnala il runner
            # Il collegamento resta aperto per il primo elemento (ensure_link lo riusa o lo sostituisce)
            log.info(f"[playlist] device={device_id} board di nuovo raggiungibile: il palinsesto riparte dall'inizio")
            return True, probe
    finally:
        for k in ("offline", "retry_at", "offline_detail"):
            st.pop(k, None)
        if st.get("error") == "Board non raggiungibile":
            st["error"] = None


async def playlist_runner(device_id, override=None, resume_state=None, once=False):
    runner_context[device_id] = {"override": override, "once": once}
    st = runner_status[device_id] = {"running": True, "index": None, "total": 0, "error": None}
    link = None
    last_item = None
    pp_t0 = time.monotonic()      # inizio della riproduzione dopo l'ultima pausa periodica
    session = None                # palinsesto (fascia) già avviato da questa riproduzione
    ov = None                     # stato dell'overlay, anche in overlays[device_id]

    def replaced():
        """True se la board è passata a un'altra riproduzione: questa deve farsi da parte."""
        return runners.get(device_id) is not asyncio.current_task()

    try:
        while True:
            if replaced():
                log.warning(f"[playlist] device={device_id} riproduzione sostituita: chiudo quella vecchia")
                return
            if override is not None:
                slot_id, slot_name, items = 0, "", override
            else:
                # palinsesto della fascia oraria attiva adesso (o palinsesto base)
                slot_id, slot_name, items = active_playlist(device_id)
            st["total"], st["slot_id"], st["slot"] = len(items), slot_id, (slot_name or None)
            if resume_state and resume_state.get("slot_id") not in (None, slot_id):
                resume_state = None   # la fascia è cambiata mentre era sospeso: gli indici non valgono più
            gap = False
            if not items:
                if override is None and has_any_playlist_items(device_id):
                    gap = True        # nessun palinsesto per quest'ora: attende la prossima fascia
                else:
                    st["error"] = "Palinsesto vuoto"
                    return
            active = [(i, it) for i, it in enumerate(items) if it.get("enabled", True)]
            fresh = resume_state is None and session != slot_id      # avvio del palinsesto o cambio di fascia
            first = next((i for i, it in active if it.get("first_item")), None)
            ov_idx = next((i for i, it in active if it.get("overlay") and it.get("type") != "pause"), None)
            if ov_idx is not None and len(active) == 1:
                ov_idx = None         # non c'è niente a cui sovrapporsi: va in onda come un elemento normale
            if ov_idx is None:
                ov = None
                overlays.pop(device_id, None)
            else:
                if ov is None or ov["item"] != items[ov_idx] or session != slot_id:
                    ov = overlays[device_id] = overlay_new(
                        items[ov_idx], (resume_state or {}).get("ov_elapsed"))
                active = [(i, it) for i, it in active if i != ov_idx]
            # Inizio «solo all'avvio»: apre il palinsesto (o la nuova fascia), poi non torna più nel giro.
            # Resta se è l'unico elemento attivo, e conta come overlay se la riga ha anche quel flag.
            start_once = (first is not None and first != ov_idx and items[first].get("first_mode") == "once"
                          and len(active) > 1)
            if start_once and not fresh:
                active = [(i, it) for i, it in active if i != first]
            session = slot_id
            if not active:
                st["index"] = None
                st["error"] = "In attesa della prossima fascia oraria" if gap else "Nessun elemento attivo"
                try:
                    if message_queues.get(device_id):
                        row = get_device(device_id)
                        if row is not None:
                            link = await deliver_messages(device_id, dict(row), link)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
                if link is not None:
                    await link.close()
                    link = None
                    links.pop(device_id, None)
                await wait_tick(device_id, 5.0 if gap else 2.0)
                continue

            # Costruisce la coda del giro corrente (sequenziale o casuale)
            dev_check = get_device(device_id)
            if dev_check is None:
                st["error"] = "Board eliminata"
                return

            shuffle = override is None and bool(dev_check["shuffle"])
            if resume_state and resume_state.get("indices"):
                by_index = {i: it for i, it in active}
                if ov is not None and first == ov_idx == resume_state.get("index"):
                    by_index[ov_idx] = items[ov_idx]        # sospeso mentre apriva il palinsesto
                if start_once and first == resume_state.get("index"):
                    by_index[first] = items[first]          # sospeso mentre andava in onda l'inizio «solo all'avvio»
                indices = list(resume_state["indices"])
                step_list = [(i, by_index[i]) for i in indices if i in by_index]
                if shuffle:
                    step_list = step_list[:1]   # finisce l'elemento interrotto, poi prosegue il mazzo
                if not step_list:               # gli elementi da riprendere non sono più attivi
                    resume_state = None
                    continue
                resume_state = dict(resume_state)
            elif fresh and first is not None and first == ov_idx:
                step_list = [(first, items[first])]         # apre da solo, poi resta sopra agli altri
            elif shuffle and len(active) > 1:
                step_list = [next_shuffled(device_id, slot_id, active, first if fresh and first != ov_idx else None)]
            else:
                # il giro comincia dall'elemento «inizio» (l'ordine non cambia)
                k = next((k for k, (i, _) in enumerate(active) if i == first), 0)
                step_list = active[k:] + active[:k]

            restart = False
            for step_pos, (idx, item) in enumerate(step_list):
                if not item.get("enabled", True):
                    continue
                if replaced():
                    break
                try:
                    device = get_device(device_id)
                    if device is None:
                        st["error"] = "Board eliminata"
                        return
                    # Se nel frattempo lo shuffle è stato attivato durante un giro sequenziale, interrompe il giro per ricalcolare
                    if override is None and len(step_list) > 1 and dict(device).get("shuffle"):
                        break
                    # Cambio di fascia oraria: interrompe il giro e riparte dal palinsesto della nuova fascia
                    if override is None and current_slot_id(device_id) != slot_id:
                        log.info(f"[playlist] device={device_id} cambio fascia oraria")
                        break
                    if message_queues.get(device_id):
                        link = await deliver_messages(device_id, dict(device), link)
                    if override is None:                          # pausa periodica (non per i palinsesti API)
                        pcfg = get_playlist_pause(device_id)
                        if pcfg["enabled"]:
                            played = time.monotonic() - pp_t0
                            if pcfg["every"] - played <= pcfg["tolerance"]:
                                st["index"] = None
                                runner_progress.pop(device_id, None)
                                log.info(f"[playlist] device={device_id} pausa periodica {pcfg['duration']}s ({pcfg['mode']})")
                                link = await run_periodic_pause(device_id, device, pcfg, link)
                                pp_t0 = time.monotonic()
                                played = 0.0
                            if played + float(item.get("duration", 0)) > pcfg["every"] + pcfg["tolerance"]:
                                item = {**item, "duration": max(1, int(round(pcfg["every"] - played)))}   # accorcia per rispettare la tolleranza
                    log.info(f"[playlist] device={device_id} idx={idx + 1}/{len(items)} shuffle={bool(dict(device).get('shuffle'))}")
                    trans_started = None
                    prep_task = None
                    alone = ov is None or idx == ov_idx         # l'overlay che apre il palinsesto è un elemento normale
                    if not alone:
                        # il grafo potrebbe essere stato modificato: si rilegge a ogni elemento
                        await overlay_prepare(dict(device), ov, force=ov["item"].get("type") == "graph")
                    out_id, in_id = _playlist_transition_ids(last_item, item)
                    if out_id and in_id:
                        # uscita verso lo schermo spento, poi ingresso dallo schermo spento
                        link, out_started, _ = await play_playlist_transition(
                            dict(device), item, link, out_id, prev_item=last_item, to_blank=True)
                        link, trans_started, prep_task = await play_playlist_transition(
                            dict(device), item, link, in_id, prev_item=last_item,
                            from_blank=out_started is not None)
                    elif out_id or in_id:
                        link, trans_started, prep_task = await play_playlist_transition(
                            dict(device), item, link, out_id or in_id, prev_item=last_item)
                    prepared = None
                    if prep_task is not None:
                        try:
                            prepared = await prep_task
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            log.warning(f"[transition] preparazione elemento fallita ({exc}); ricarico normalmente")
                    live_external = item_has_external_input(item)
                    resume_current = (resume_state if resume_state and resume_state.get("index") == idx else None)
                    elapsed_before = min(float(item.get("duration", 0)),
                                         max(0.0, float(resume_current.get("elapsed", 0)))) if resume_current else 0.0
                    frame_offset = int(resume_current.get("frame_offset", 0)) if resume_current else 0
                    if not alone and (ov["t0"] is None or (ov["item"].get("overlay_mode") == "each"
                                                           and ov["item"].get("overlay_len") != "always")):
                        ov["pending"] = True      # parte nel momento in cui l'elemento arriva sulla board
                    runner_progress[device_id] = {
                        "index": idx, "elapsed": elapsed_before, "frame_offset": frame_offset,
                        "frame_count": max(1, int(resume_current.get("frame_count", 1))) if resume_current else 1,
                        "fps": 1 if item.get("type") == "clock" else max(1, int(item.get("fps", 8))),
                        "indices": [pair[0] for pair in step_list[step_pos:]],
                        "item_type": item.get("type", "animation"),
                    }
                    if trans_started is not None and not resume_current:
                        # Dopo una transizione l'animazione entrante prosegue dal frame che avrebbe
                        # raggiunto, così non riparte da capo (niente salto/"scatto" a fine transizione).
                        link, play_info = await play_item(dict(device), item, link, phase_started=trans_started, prepared=prepared)
                    else:
                        link, play_info = await play_item(dict(device), item, link, frame_offset=frame_offset,
                                                          prepared=prepared if not resume_current else None)
                    last_item = dict(item)
                    playback_started = time.monotonic() - elapsed_before
                    external_rev = (play_info.get("external_revision")
                                    if live_external and play_info.get("external_revision") is not None
                                    else (external_input_revision() if live_external else None))
                    external_expiry = item_external_next_expiry(item) if live_external else None
                    ha_touch = time.monotonic()
                    if link is not None:
                        links[device_id] = link
                    else:
                        links.pop(device_id, None)
                    st["index"], st["error"] = idx, None
                    end = time.monotonic() + max(0.0, item["duration"] - elapsed_before)
                    frame_count = max(1, int(play_info.get("frames", 1)))
                    fps_now = 1 if item.get("type") == "clock" else max(1, int(item.get("fps", 8)))
                    runner_progress[device_id] = {
                        "index": idx, "elapsed": elapsed_before, "frame_offset": frame_offset,
                        "frame_count": frame_count, "fps": fps_now,
                        "indices": [pair[0] for pair in step_list[step_pos:]],
                        "playback_started": playback_started,
                        "item_type": item.get("type", "animation"),
                    }
                    resume_state = None
                    refresh_seconds = item_has_seconds_clock(item)
                    refresh_clock = item_has_clock(item) and not refresh_seconds
                    shown, shown_sec = clock_key(), clock_key_seconds()
                    tick = 0.25 if (refresh_seconds or live_external) else 1.0
                    if not alone and (ov["live"] or ov["clock"] is clock_key_seconds):
                        tick = 0.25
                    slot_chk, slot_switch = time.monotonic(), False
                    while time.monotonic() < end:
                        await wait_tick(device_id, min(tick, max(0.0, end - time.monotonic())))
                        if replaced():
                            break
                        if override is None and time.monotonic() - slot_chk >= 2.0:
                            slot_chk = time.monotonic()
                            if current_slot_id(device_id) != slot_id:
                                slot_switch = True   # l'elemento in onda non viene più lasciato finire
                                break
                        elapsed_now = min(float(item["duration"]), max(0.0, time.monotonic() - playback_started))
                        runner_progress[device_id] = {
                            "index": idx, "elapsed": elapsed_now,
                            "frame_offset": int(elapsed_now * fps_now) % frame_count,
                            "frame_count": frame_count, "fps": fps_now,
                            "indices": [pair[0] for pair in step_list[step_pos:]],
                            "playback_started": playback_started,
                            "item_type": item.get("type", "animation"),
                        }
                        if live_external and time.monotonic() - ha_touch >= 60:
                            ha_touch = time.monotonic()      # elemento ancora in onda: i suoi sensori restano richiesti
                            ha_want_graph(item.get("graph") or graph_data(item.get("graph_id", 0)))
                        input_changed = live_external and external_input_revision() != external_rev
                        input_expired = live_external and external_expiry is not None and time.time() >= external_expiry
                        if input_changed or input_expired:
                            t0 = time.monotonic()
                            external_rev = external_input_revision()
                            link, play_info = await play_item(dict(device), item, link, phase_started=playback_started)
                            external_rev = (play_info.get("external_revision")
                                            if play_info.get("external_revision") is not None
                                            else external_input_revision())
                            external_expiry = item_external_next_expiry(item)
                            if link is not None:
                                links[device_id] = link
                            end += time.monotonic() - t0
                            shown, shown_sec = clock_key(), clock_key_seconds()
                        if link is not None and link.closed:
                            if getattr(link, "offline", False):
                                raise BoardOffline(link.last_error or "La board non risponde")
                            raise PlayError(link.last_error or "Connessione persa")
                        if message_queues.get(device_id):
                            t0 = time.monotonic()
                            link = await deliver_messages(device_id, dict(device), link)
                            resume = item
                            if item.get("type") == "pause" and item.get("pause_mode") == "hold":
                                resume = {**item, "pause_mode": "blank"}
                            link, _ = await play_item(dict(device), resume, link)
                            if link is not None:
                                links[device_id] = link
                            else:
                                links.pop(device_id, None)
                            end += time.monotonic() - t0
                            shown, shown_sec = clock_key(), clock_key_seconds()
                        if (not alone and link is not None and (ov["pending"] or overlay_visible(ov))
                                and await overlay_prepare(dict(device), ov)):
                            link = await resend_with_overlay(dict(device), link)
                            links[device_id] = link
                        # Aggiornamento dell'orologio: il grafo si renderizza di nuovo ma prosegue dal frame
                        # in cui era (phase_started), invece di ripartire da capo a ogni secondo/minuto.
                        if refresh_seconds:
                            if clock_key_seconds() != shown_sec:
                                shown_sec = clock_key_seconds()
                                shown = clock_key()
                                link, _ = await play_item(dict(device), item, link, phase_started=playback_started)
                                links[device_id] = link
                        elif refresh_clock and clock_key() != shown:
                            shown = clock_key()
                            link, _ = await play_item(dict(device), item, link, phase_started=playback_started)
                            links[device_id] = link
                    if replaced():
                        break
                    runner_progress.pop(device_id, None)
                    if slot_switch:
                        log.info(f"[playlist] device={device_id} cambio fascia oraria durante l'elemento")
                        break
                except asyncio.CancelledError:
                    raise
                except BoardOffline as exc:
                    # Board irraggiungibile: niente più invii né render finché non torna, poi si riparte da capo
                    if link is not None:
                        await link.close()
                        link = None
                    links.pop(device_id, None)
                    runner_progress.pop(device_id, None)
                    _stats_record_error(f"device={device_id} board non raggiungibile: {exc.msg}")
                    back, link = await wait_board_online(device_id, st, exc.msg, replaced)
                    if not back:
                        return
                    session, resume_state, ov = None, None, None
                    overlays.pop(device_id, None)
                    _shuffle_decks.pop((device_id, slot_id), None)
                    restart = True
                    break
                except Exception as exc:
                    st["error"] = exc.msg if isinstance(exc, PlayError) else str(exc)
                    _stats_record_error(f"device={device_id} {st['error']}")
                    if link is not None:
                        await link.close()
                        link = None
                    links.pop(device_id, None)
                    await asyncio.sleep(5)
            if restart:
                continue                                # la board è tornata: il palinsesto riparte dall'inizio
            if once and step_list[-1][0] != ov_idx:     # se ha solo aperto con l'overlay, il giro è ancora da fare
                return
    finally:
        st["running"] = False
        if runners.get(device_id) in (None, asyncio.current_task()):   # non toccare lo stato di chi l'ha sostituita
            if not asyncio.current_task().cancelling():
                runner_progress.pop(device_id, None)
            runner_context.pop(device_id, None)
            overlays.pop(device_id, None)
            _mark_running(device_id, False)
        if link is not None:
            await link.close()
        if links.get(device_id) is link:
            links.pop(device_id, None)

@asynccontextmanager
async def lifespan(app):
    global _render_pool
    _setup_logging()                          # ← nuova riga
    init_devices_db()
    _render_pool = _make_render_pool()
    # I worker partono subito: con «fork», nati più tardi, erediterebbero i pipe del processo di invio, che non
    # si accorgerebbe più della chiusura di Broadcast.
    await asyncio.get_running_loop().run_in_executor(_render_pool, int)
    log.info(f"invio dei frame: {'tramite PixelAnim (' + PIXELANIM_WS + ')' if STREAM_VIA_PIXELANIM else 'diretto alle board'}")
    log.info(f"render pool: {_render_pool._max_workers} worker "
             f"(method={os.getenv('RENDER_MP_METHOD', 'fork')})")
    if RENDER_CACHE_DISABLED:
        log.info("render cache: DISABILITATA (RENDER_CACHE_DISABLED=1)")
    else:
        log.info(f"render cache: attiva (max={RENDER_RESULT_MAX} voci, "
                 f"{RENDER_RESULT_MAX_FRAMES} frame)")
    log.info(f"palette cache: TTL {PALETTE_CACHE_TTL:.1f}s")
    log.info(f"log file: {LOG_FILE}")
    ha_task = asyncio.create_task(ha_poller())
    backup_task = asyncio.create_task(backup.backup_loop())
    for row in autostart_devices():
        runners[row["id"]] = asyncio.create_task(playlist_runner(row["id"]))
        log.info(f"autostart: '{row['name']}' (id {row['id']})")
    if not RENDER_CACHE_DISABLED:
        usage = render_disk_usage()
        log.info(f"render cache su disco: {usage['files']} file, {usage['bytes'] / 1048576:.1f} MB "
                 f"(max {RENDER_DISK_MAX_BYTES // 1048576} MB) in {RENDER_DISK_DIR}")
        schedule_prewarm(None)            # grafi dei palinsesti non ancora in cache su disco
    try:
        yield
    finally:
        ha_task.cancel()
        backup_task.cancel()
        if _render_pool is not None:
            _render_pool.shutdown(wait=False, cancel_futures=True)
            _render_pool = None
        await stop_all()
        await esp_client.shutdown()
