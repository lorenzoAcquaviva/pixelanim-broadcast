"""Endpoint HTTP di PixelAnim Broadcast. La logica applicativa risiede in core.py."""
from fastapi import APIRouter, Depends, Header, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import Response
import math, re, secrets, os
import core as core_runtime
import backup
import fonts as font_store
import credentials as cred_store
from auth import require_role
from core import *  # condivide funzioni, configurazione e stato runtime
from core import _build_stats, _bump, _format_stats_text, _invalidate_palette_cache, _percentile, _pi, _render_in_pool, _scope_type, _stats, _tail_lines

router = APIRouter()

BITMAP_GIF_MAX_FRAMES = 1000


def _bitmap_gif_frame_limit(w, h):
    """Frame importabili da una GIF: al massimo BITMAP_GIF_MAX_FRAMES e comunque quanti ne stanno nel
    grafo, lasciando un quinto di MAX_GRAPH_JSON al resto (ogni frame costa w*h caratteri, più virgolette e durata)."""
    budget = MAX_GRAPH_JSON * 4 // 5
    return max(1, min(BITMAP_GIF_MAX_FRAMES, budget // (w * h + 10)))

@router.post("/api/bitmap/import-gif")
@router.post("/api/bitmap/import-image")
async def import_bitmap_gif(file: UploadFile = File(...), palette_json: str = Form("[]"), target_width: int = Form(0), target_height: int = Form(0), fit_mode: str = Form("contain"), resample: str = Form("lanczos"), crop_x: int = Form(50), crop_y: int = Form(50), preview_only: bool = Form(False)):
    """Converte una GIF o un PNG (anche animato, APNG) in frame indicizzati a 16 colori."""
    from PIL import Image, ImageSequence
    import io, json
    try:
        colors = json.loads(palette_json)
        colors = [tuple(int(c.lstrip("#")[i:i+2], 16) for i in (0, 2, 4)) for c in colors[:16]]
    except Exception: colors = []
    if not colors: colors = [(0,0,0),(255,255,255)]
    name = (file.filename or "").lower()
    if not name.endswith((".gif", ".png")):
        raise HTTPException(400, "Seleziona un file GIF o PNG")
    raw = await file.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "Immagine troppo grande (massimo 20 MB)")
    try:
        im = Image.open(io.BytesIO(raw))
        if im.format not in ("GIF", "PNG"): raise ValueError("Formato non supportato: servono GIF o PNG")
        src_w, src_h = im.size
        if src_w * src_h > 64_000_000: raise ValueError("Dimensioni dell'immagine eccessive")
        tw = int(target_width or min(src_w, 128)); th = int(target_height or min(src_h, 128))
        if not (1 <= tw <= 128 and 1 <= th <= 128): raise ValueError("La dimensione di destinazione deve essere tra 1 e 128")
        if fit_mode not in {"contain", "cover", "stretch"}: raise ValueError("Modalità di adattamento non valida")
        crop_x = max(0, min(100, int(crop_x)))
        crop_y = max(0, min(100, int(crop_y)))
        filters = {"nearest": Image.Resampling.NEAREST, "box": Image.Resampling.BOX, "lanczos": Image.Resampling.LANCZOS}
        if resample not in filters: raise ValueError("Filtro di ridimensionamento non valido")
        method = filters[resample]
        w, h = tw, th
        limit = _bitmap_gif_frame_limit(w, h)
        frames, durations = [], []
        for frame in ImageSequence.Iterator(im):
            rgba = frame.convert("RGBA")
            if fit_mode == "stretch":
                rgba = rgba.resize((w, h), method)
            else:
                sx, sy = w / src_w, h / src_h
                scale = min(sx, sy) if fit_mode == "contain" else max(sx, sy)
                rw, rh = max(1, round(src_w * scale)), max(1, round(src_h * scale))
                rgba = rgba.resize((rw, rh), method)
                if fit_mode == "cover":
                    left = round((rw - w) * crop_x / 100)
                    top = round((rh - h) * crop_y / 100)
                    rgba = rgba.crop((left, top, left + w, top + h))
                else:
                    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    canvas.alpha_composite(rgba, ((w-rw)//2, (h-rh)//2))
                    rgba = canvas
            # Palette adattiva: 15 colori + indice 0 riservato alla trasparenza.
            rgb = Image.new("RGB", rgba.size, (0, 0, 0)); rgb.paste(rgba, mask=rgba.getchannel("A"))
            data = list(rgb.getdata()); alpha = list(rgba.getchannel("A").getdata())
            out = []
            for px, a in zip(data, alpha):
                if a < 128: out.append("0"); continue
                idx = min(range(1, len(colors)), key=lambda j: sum((px[k]-colors[j][k])**2 for k in range(3)))
                out.append(format(idx, "X"))
            frames.append("".join(out))
            durations.append(max(20, min(10000, int(frame.info.get("duration", im.info.get("duration", 100)) or 100))))
            if len(frames) >= limit: break  # oltre il limite non si blocca: si importano i primi frame
            if preview_only: break  # l'anteprima elabora solo il primo frame
        return {"width": w, "height": h, "frames": frames, "durations": durations, "count": len(frames), "limit": limit, "source_frames": int(getattr(im, "n_frames", len(frames)) or len(frames))}
    except HTTPException: raise
    except Exception as exc: raise HTTPException(400, f"Immagine non leggibile: {exc}")


def _bitmap_gif_bytes(w, h, frames, durations, palette, scale):
    """Costruisce una GIF animata (loop infinito) da frame indicizzati a 16 colori. Indice 0 = spento = nero."""
    from PIL import Image
    import io
    rgb = [(0, 0, 0)]
    for i in range(1, 16):
        try:
            c = str(palette[i]).lstrip("#")
            rgb.append(tuple(int(c[k:k+2], 16) for k in (0, 2, 4)))
        except Exception:
            rgb.append((255, 255, 255))
    images = []
    for f in frames:
        f = str(f).ljust(w * h, "0")[: w * h]
        im = Image.new("RGB", (w, h))
        im.putdata([rgb[int(ch, 16)] if ch in "0123456789abcdefABCDEF" else rgb[0] for ch in f])
        if scale > 1: im = im.resize((w * scale, h * scale), Image.Resampling.NEAREST)
        images.append(im)
    durs = [max(20, min(10000, int(durations[i]) if i < len(durations) else 100)) for i in range(len(images))]
    buf = io.BytesIO()
    images[0].save(buf, format="GIF", save_all=True, append_images=images[1:], duration=durs, loop=0, disposal=2, optimize=False)
    return buf.getvalue()


@router.post("/api/bitmap/export-gif")
async def export_bitmap_gif(request: Request):
    """Esporta i frame di un nodo Bitmap come GIF animata."""
    try:
        data = await request.json()
        w, h = int(data.get("w")), int(data.get("h"))
        frames = data.get("frames") or []
        if not (1 <= w <= 128 and 1 <= h <= 128): raise ValueError("Dimensioni non valide (1–128)")
        if not frames: raise ValueError("Nessun frame da esportare")
        if len(frames) > BITMAP_GIF_MAX_FRAMES: raise ValueError(f"Troppi frame (massimo {BITMAP_GIF_MAX_FRAMES})")
        scale = max(1, min(32, int(data.get("scale") or 1)))
        if w * scale > 2048 or h * scale > 2048: raise ValueError("Ingrandimento troppo alto: la GIF supererebbe 2048 px")
        gif = _bitmap_gif_bytes(w, h, frames, data.get("durations") or [], data.get("palette") or [], scale)
    except Exception as exc:
        raise HTTPException(400, f"Esportazione GIF non riuscita: {exc}")
    return Response(gif, media_type="image/gif", headers={"Content-Disposition": 'attachment; filename="bitmap.gif"'})


def _graph_gif_bytes(frames, palette, width, height, fps, scale, grid):
    """GIF animata (loop infinito) dai frame indicizzati del render di un grafo.
    `grid`: lascia un bordo nero attorno a ogni pixel, come l'anteprima a LED (solo con ingrandimento ≥ 4)."""
    from PIL import Image
    import io
    pal = []
    for i in range(256):
        c = palette[i] if 0 < i < len(palette) else "#000000"
        try:
            c = str(c).lstrip("#"); pal += [int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)]
        except Exception:
            pal += [255, 255, 255]
    size = (width * scale, height * scale)
    gap = 1 if grid and scale >= 4 else 0
    mask = None
    if gap:
        # Maschera dei bordi neri: 255 sul bordo di ogni cella, 0 dentro.
        cell = Image.new("L", (scale, scale), 255)
        cell.paste(0, (gap, gap, scale - gap, scale - gap))
        mask = Image.new("L", size)
        for y in range(height):
            for x in range(width):
                mask.paste(cell, (x * scale, y * scale))
    images = []
    for fr in frames:
        im = Image.frombytes("P", (width, height), bytes(v & 0xFF for row in fr for v in row))
        if scale > 1:
            im = im.resize(size, Image.Resampling.NEAREST)
        if mask is not None:
            im.paste(0, mask=mask)
        im.putpalette(pal)
        images.append(im)
    # Le GIF misurano i ritardi in centesimi di secondo: si distribuisce l'arrotondamento
    # sui frame perché la durata totale del ciclo resti quella esatta.
    durs, prev = [], 0
    for i in range(len(images)):
        nxt = round((i + 1) * 100 / fps)
        durs.append(max(1, nxt - prev) * 10)
        prev = nxt
    buf = io.BytesIO()
    images[0].save(buf, format="GIF", save_all=True, append_images=images[1:], duration=durs if len(durs) > 1 else durs[0],
                   loop=0, disposal=1, optimize=False)
    return buf.getvalue()


def app_version():
    """Versione dell'installazione, dal file VERSION (aggiornato da publish-public.sh --version)."""
    try:
        return (BASE_DIR / "VERSION").read_text(encoding="utf-8").strip() or "dev"
    except OSError:
        return "dev"


def _static_busted(match):
    """Aggiunge ?v=<data di modifica> ai file JS/CSS di /static/: dopo un aggiornamento
    il browser scarica la versione nuova invece di usare quella in cache."""
    path = match.group(1)
    try:
        stamp = format((BASE_DIR / path.lstrip("/")).stat().st_mtime_ns // 1_000_000, "x")
    except OSError:
        return match.group(0)
    return f'{path}?v={stamp}"'


@router.get("/", response_class=HTMLResponse)
async def home():
    with open(BASE_DIR / "static" / "index.html", encoding="utf-8") as f:
        html = f.read().replace("__APP_VERSION__", app_version())
    return re.sub(r'(/static/[\w./-]+\.(?:js|css))"', _static_busted, html)


@router.get("/api/version")
async def version():
    return {"version": app_version()}


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    try:
        return FileResponse(BASE_DIR / "static" / "favicon.svg", media_type="image/svg+xml")
    except Exception:
        raise HTTPException(404)




# ─── Input esterni globali (solo RAM) ────────────────────────────────────────

def _check_input_token(authorization: str | None):
    expected = os.getenv("INPUT_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(503, "API input esterni disabilitata: configura INPUT_API_TOKEN")
    supplied = (authorization or "").strip()
    if not supplied.startswith("Bearer ") or not secrets.compare_digest(supplied[7:].strip(), expected):
        raise HTTPException(401, "Token API non valido")


@router.get("/api/inputs")
async def get_external_inputs():
    values, revision = core_runtime.get_external_inputs()
    metadata = {key: {"updated_at": record.get("updated_at", 0)} for key, record in values.items()}
    return {"inputs": metadata, "revision": revision, "ha": core_runtime.ha_status_all()}


@router.post("/api/inputs")
async def update_external_inputs(values: dict[str, object], authorization: str | None = Header(default=None)):
    _check_input_token(authorization)
    if not isinstance(values, dict) or not values or len(values) > 100:
        raise HTTPException(400, "Invia da 1 a 100 valori per richiesta")
    clean = {}
    for key, value in values.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", key):
            raise HTTPException(400, f"Chiave non valida: {str(key)[:80]}")
        if isinstance(value, bool):
            raise HTTPException(400, f"Il valore di {key} deve essere numerico")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Il valore di {key} deve essere numerico")
        if not math.isfinite(number):
            raise HTTPException(400, f"Il valore di {key} deve essere finito")
        if abs(number) > 1_000_000:
            raise HTTPException(400, f"Il valore di {key} deve essere compreso tra -1000000 e 1000000")
        clean[key] = number
    try:
        revision = core_runtime.set_external_inputs(clean)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "updated": len(clean), "revision": revision}


@router.post("/api/inputs/{key}")
async def update_external_input(key: str, payload: dict, authorization: str | None = Header(default=None)):
    _check_input_token(authorization)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", key):
        raise HTTPException(400, "Chiave non valida")
    if set(payload) != {"value"}:
        raise HTTPException(400, "Il body deve contenere soltanto value")
    value = payload.get("value")
    if isinstance(value, bool):
        raise HTTPException(400, "Il valore deve essere numerico")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(400, "Il valore deve essere numerico")
    if not math.isfinite(number):
        raise HTTPException(400, "Il valore deve essere finito")
    if abs(number) > 1_000_000:
        raise HTTPException(400, "Il valore deve essere compreso tra -1000000 e 1000000")
    try:
        revision = core_runtime.set_external_inputs({key: number})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "key": key, "value": number, "revision": revision}


# ─── Credenziali per le fonti esterne (segreti mai restituiti al browser) ──────

def _cred_or_404(cred_id):
    c = cred_store.get_credential(cred_id)
    if c is None:
        raise HTTPException(404, "Credenziale non trovata")
    return c


@router.get("/api/credentials")
async def list_credentials(_=Depends(require_role("admin"))):
    try:
        return {"credentials": cred_store.list_credentials(), "types": cred_store.CREDENTIAL_TYPES}
    except cred_store.CredentialError as exc:
        raise HTTPException(500, str(exc))


@router.post("/api/credentials")
async def create_credential(payload: dict, _=Depends(require_role("admin"))):
    try:
        return cred_store.save_credential(payload)
    except cred_store.CredentialError as exc:
        raise HTTPException(400, str(exc))


@router.put("/api/credentials/{cred_id}")
async def update_credential(cred_id: int, payload: dict, _=Depends(require_role("admin"))):
    try:
        return cred_store.save_credential(payload, cred_id)
    except KeyError:
        raise HTTPException(404, "Credenziale non trovata")
    except cred_store.CredentialError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/api/credentials/{cred_id}")
async def remove_credential(cred_id: int, _=Depends(require_role("admin"))):
    if not cred_store.delete_credential(cred_id):
        raise HTTPException(404, "Credenziale non trovata")
    return {"ok": True}


@router.post("/api/credentials/{cred_id}/test")
async def test_credential(cred_id: int, _=Depends(require_role("admin"))):
    """Prova la connessione: Home Assistant (/api/), API HTTP (GET sull'indirizzo), FTP o SFTP (accesso)."""
    c = _cred_or_404(cred_id)
    if c["type"] in cred_store.FILE_TYPES:
        return await asyncio.to_thread(backup.test_credential, c)
    if c["type"] not in ("homeassistant", "http"):
        return {"ok": False, "message": "Prova non disponibile per questo tipo di credenziale"}
    headers = {}
    if c["type"] == "homeassistant":
        url, headers["Authorization"] = c["url"] + "/api/", f"Bearer {c.get('secret', '')}"
    else:
        url = c["url"]
        if c.get("secret"):
            name = c.get("header") or "Authorization"
            headers[name] = (f"Bearer {c['secret']}" if name.lower() == "authorization" else c["secret"])
    try:
        async with httpx.AsyncClient(timeout=10, verify=c.get("verify_tls", True)) as client:
            r = await client.get(url, headers=headers)
    except Exception as exc:
        return {"ok": False, "message": f"Non raggiungibile: {type(exc).__name__}"}
    if r.status_code == 401:
        return {"ok": False, "message": "Credenziali rifiutate (401)"}
    if r.status_code >= 400:
        return {"ok": False, "message": f"Risposta {r.status_code}"}
    if c["type"] == "homeassistant":
        try:
            info = await _ha_config(c)
            version = info.get("version", "")
            name = info.get("location_name", "")
        except Exception:
            version = name = ""
        return {"ok": True, "message": "Connessione riuscita" + (f": {name}" if name else "") + (f" (Home Assistant {version})" if version else "")}
    return {"ok": True, "message": f"Connessione riuscita (risposta {r.status_code})"}


async def _ha_config(c):
    async with httpx.AsyncClient(timeout=10, verify=c.get("verify_tls", True)) as client:
        r = await client.get(c["url"] + "/api/config", headers={"Authorization": f"Bearer {c.get('secret', '')}"})
        r.raise_for_status()
        return r.json()


# ─── Font (scheda Font) ────────────────────────────────────────────────────────

@router.get("/api/fonts")
async def get_fonts():
    """Font di serie (sola lettura) e font creati dall'utente, con tutti i caratteri."""
    builtin = [{**f, "glyphs": dict(f["glyphs"])} for f in BUILTIN_FONTS.values()]
    return {"fonts": builtin + font_store.list_fonts(), "limits": {
        "height": font_store.MAX_HEIGHT, "spacing": font_store.MAX_SPACING,
        "width": font_store.MAX_GLYPH_WIDTH, "glyphs": font_store.MAX_GLYPHS, "name": font_store.MAX_NAME}}


@router.post("/api/fonts")
async def create_font(payload: dict):
    try:
        font = font_store.save_font(payload)
    except font_store.FontError as exc:
        raise HTTPException(400, str(exc))
    return font


@router.post("/api/fonts/import-ttf")
async def import_font_ttf(file: UploadFile = File(...), height: int = Form(8), size: int = Form(0), chars: str = Form("")):
    """Converte un TTF/OTF in un font a pixel da rivedere nell'editor: non viene salvato."""
    if not (file.filename or "").lower().endswith((".ttf", ".otf")):
        raise HTTPException(400, "Seleziona un file .ttf o .otf")
    data = await file.read(font_store.IMPORT_MAX_BYTES + 1)
    try:
        return await asyncio.to_thread(font_store.import_ttf, data, height, size, chars[:500])
    except font_store.FontError as exc:
        raise HTTPException(400, str(exc))


@router.put("/api/fonts/{font_id}")
async def update_font(font_id: int, payload: dict):
    try:
        font = font_store.save_font(payload, font_id)
    except KeyError:
        raise HTTPException(404, "Font non trovato")
    except font_store.FontError as exc:
        raise HTTPException(400, str(exc))
    # La chiave della cache contiene i font usati: i grafi che lo usano si rigenerano da soli.
    schedule_prewarm(None)
    return font


@router.delete("/api/fonts/{font_id}")
async def remove_font(font_id: int):
    users = font_store.font_users(font_id)
    if users:
        raise HTTPException(409, "Il font è usato da: " + ", ".join(users[:5]) + ("…" if len(users) > 5 else ""))
    if not font_store.delete_font(font_id):
        raise HTTPException(404, "Font non trovato")
    return {"ok": True}


# ─── Backup del database (FTP/SFTP) ────────────────────────────────────────────

@router.get("/api/backup")
async def get_backup(_=Depends(require_role("admin"))):
    return {"settings": backup.get_settings(), "status": backup.status(), "intervals": backup.INTERVALS}


@router.put("/api/backup")
async def put_backup(payload: dict, _=Depends(require_role("admin"))):
    try:
        settings = backup.save_settings(payload)
    except (backup.BackupError, ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc) if isinstance(exc, backup.BackupError) else "Valori non validi")
    return {"settings": settings, "status": backup.status()}


@router.post("/api/backup/run")
async def run_backup(_=Depends(require_role("admin"))):
    """Backup immediato, anche se il database non è cambiato dall'ultimo invio."""
    try:
        st = await asyncio.to_thread(backup.run_once, True)
    except backup.BackupError as exc:
        return {"ok": False, "message": str(exc), "status": backup.status()}
    return {"ok": True, "message": f"Backup inviato: {st['last_file']}", "status": st}


@router.get("/api/credentials/{cred_id}/ha/entities")
async def ha_entities(cred_id: int, _=Depends(require_role("admin"))):
    """Entità di Home Assistant per la scelta nel nodo: id, nome, stato, unità e attributi numerici."""
    c = _cred_or_404(cred_id)
    if c["type"] != "homeassistant":
        raise HTTPException(400, "Non è una connessione Home Assistant")
    try:
        async with httpx.AsyncClient(timeout=15, verify=c.get("verify_tls", True)) as client:
            r = await client.get(c["url"] + "/api/states", headers={"Authorization": f"Bearer {c.get('secret', '')}"})
    except Exception as exc:
        raise HTTPException(502, f"Home Assistant non raggiungibile: {type(exc).__name__}")
    if r.status_code == 401:
        raise HTTPException(502, "Token di Home Assistant non valido (401)")
    if r.status_code >= 400:
        raise HTTPException(502, f"Home Assistant ha risposto {r.status_code}")
    try:
        states = r.json()
    except ValueError:
        raise HTTPException(502, "Risposta di Home Assistant non valida")
    out = []
    for st in states if isinstance(states, list) else []:
        if not isinstance(st, dict) or "entity_id" not in st:
            continue
        attrs = st.get("attributes") or {}
        nums = [k for k, v in attrs.items() if isinstance(v, (int, float)) and not isinstance(v, bool)][:20]
        out.append({"entity_id": st["entity_id"], "name": str(attrs.get("friendly_name") or "")[:80],
                    "state": str(st.get("state", ""))[:40], "unit": str(attrs.get("unit_of_measurement") or "")[:12],
                    "attrs": nums})
    out.sort(key=lambda e: e["entity_id"])
    return {"entities": out[:3000]}


@router.get("/api/animations")
async def get_animations():
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{PIXELANIM_URL}/api/animations")
            r.raise_for_status()
            return r.json()
    except Exception as exc:
        raise HTTPException(502, f"PixelAnim non raggiungibile: {exc}")


@router.get("/api/animations/{anim_id}/frames")
async def get_frames(anim_id: int):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f"{PIXELANIM_URL}/api/animations/{anim_id}/frames")
            r.raise_for_status()
            return r.json()
    except Exception as exc:
        raise HTTPException(502, f"Errore frame: {exc}")


@router.get("/api/devices/{device_id}/monitor")
async def get_monitor_frame(device_id: int):
    if device_id not in active_frames:
        return {"ok": False}
    return {"ok": True, **active_frames[device_id], "overlay": core_runtime.overlay_monitor(device_id)}


class SettingsRequest(BaseModel):
    palette: list[str] = Field(min_length=16, max_length=16)


@router.get("/api/settings")
async def get_settings():
    return {"palette": get_palette()}


@router.put("/api/settings")
async def put_settings(req: SettingsRequest):
    palette = normalize_palette(req.palette)
    with device_db() as db:
        db.execute("INSERT INTO settings(key,value) VALUES('palette',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(palette),))
        db.commit()
    _invalidate_palette_cache()
    return {"palette": palette}


class DeviceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    host: str
    port: int = Field(default=6053, ge=1, le=65535)
    api_key: str = ""
    width: Literal[8, 16, 32] = 8
    height: Literal[8, 16, 32] = 8
    color: bool = False
    rotate: bool = False
    text_fps: int = Field(default=10, ge=1, le=30)
    # Icona mostrata nel palinsesto: nome di un'icona predefinita oppure PNG come data URL.
    icon: str = Field(default="", max_length=200_000)


DEVICE_ICON_RE = re.compile(r"^(|[a-z][a-z0-9_-]{0,30}|data:image/png;base64,[A-Za-z0-9+/=]+)$")


def checked_icon(icon: str) -> str:
    icon = (icon or "").strip()
    if not DEVICE_ICON_RE.match(icon):
        raise HTTPException(400, "Icona non valida: scegli un'icona predefinita o un file PNG")
    return icon


@router.get("/api/devices")
async def list_devices():
    with device_db() as db:
        rows = db.execute("SELECT * FROM devices ORDER BY name COLLATE NOCASE").fetchall()
    return [public_device(row) for row in rows]


@router.post("/api/devices")
async def create_device(req: DeviceRequest):
    name = req.name.strip()
    if not name:
        raise HTTPException(400, "Inserisci un nome")
    host = checked_host(req.host)
    icon = checked_icon(req.icon)
    if not req.api_key.strip():
        raise HTTPException(400, "Inserisci la chiave noise_psk")
    with device_db() as db:
        cur = db.execute("INSERT INTO devices(name,host,port,api_key,width,height,color,rotate,text_fps,icon) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (name, host, req.port, req.api_key.strip(), req.width, req.height,
                          int(req.color), int(req.rotate), req.text_fps, icon))
        db.commit()
        row = db.execute("SELECT * FROM devices WHERE id=?", (cur.lastrowid,)).fetchone()
    return public_device(row)


@router.put("/api/devices/{device_id}")
async def update_device(device_id: int, req: DeviceRequest):
    name = req.name.strip()
    if not name:
        raise HTTPException(400, "Inserisci un nome")
    host = checked_host(req.host)
    icon = checked_icon(req.icon)
    with device_db() as db:
        old = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Dispositivo non trovato")
        key = req.api_key.strip() or old["api_key"]
        if not key:
            raise HTTPException(400, "Inserisci la chiave noise_psk")
        db.execute("UPDATE devices SET name=?,host=?,port=?,api_key=?,width=?,height=?,color=?,rotate=?,text_fps=?,icon=? "
                   "WHERE id=?",
                   (name, host, req.port, key, req.width, req.height,
                    int(req.color), int(req.rotate), req.text_fps, icon, device_id))
        db.commit()
        row = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    # Se cambiano solo nome o icona la board continua a trasmettere.
    if any(old[k] != row[k] for k in ("host", "port", "api_key", "width", "height", "color", "rotate", "text_fps")):
        await stop_device(device_id)
    return public_device(row)


@router.delete("/api/devices/{device_id}")
async def delete_device(device_id: int):
    message_queues.pop(device_id, None)
    await stop_device(device_id)
    with device_db() as db:
        cur = db.execute("DELETE FROM devices WHERE id=?", (device_id,))
        db.execute("DELETE FROM playlist_items WHERE device_id=?", (device_id,))
        db.execute("DELETE FROM playlist_slots WHERE device_id=?", (device_id,))
        db.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Dispositivo non trovato")
    return {"ok": True}


class PlaylistItem(BaseModel):
    type: Literal["animation", "text", "clock", "pause", "graph"] = "animation"
    graph_id: int = 0
    enabled: bool = True
    pause_mode: Literal["hold", "blank", "release"] = "hold"
    animation_id: int = 0
    text: str = Field(default="", max_length=120)
    duration: int = Field(default=10, ge=1, le=86400)
    fps: int = Field(default=8, ge=1, le=30)
    color: str = Field(default="#00ff66", pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(default=100, ge=1, le=100)
    rotate: bool = False
    use_palette: bool = True
    auto_duration: bool = False
    repeat_x: int = Field(default=0, ge=0, le=64)
    scale: int = Field(default=1, ge=1, le=4)  # zoom pixel dell'elemento: 1 = nessuno, 2 = 8×8 → 16×16, 4 = 8×8 → 32×32
    transition_id: int = Field(default=0, ge=0)  # transizione in ingresso, 0 = nessuna
    transition_out_id: int = Field(default=0, ge=0)  # transizione in uscita, 0 = nessuna
    subpixel: bool = False  # movimento fluido (solo grafi, solo board a colori)
    first_item: bool = False  # inizio: il palinsesto parte da questo elemento
    first_mode: Literal["keep", "once"] = "keep"  # dopo l'avvio resta nel giro, oppure va in onda solo all'avvio
    overlay: bool = False     # sovrapposto a tutti gli altri elementi, fuori dal giro
    overlay_mode: Literal["start", "each"] = "start"            # compare all'avvio o a ogni elemento
    overlay_len: Literal["always", "time", "cycle"] = "always"  # resta sempre, per `duration` secondi o un ciclo

    @model_validator(mode="after")
    def check_type(self):
        if self.type == "animation" and self.animation_id <= 0:
            raise ValueError("Scegli un'animazione")
        if self.type == "graph" and self.graph_id <= 0:
            raise ValueError("Scegli un grafo")
        if self.type == "text" and not self.text.strip():
            raise ValueError("Il testo non può essere vuoto")
        if self.type == "pause":
            self.overlay = False
        return self


def check_flags(items):
    """Inizio e overlay: al massimo un elemento per palinsesto (anche lo stesso per entrambi)."""
    for key, label in (("first_item", "inizio"), ("overlay", "overlay")):
        if sum(getattr(it, key) for it in items) > 1:
            raise ValueError(f"Un solo elemento può essere «{label}»")
    return items


class PlaylistRequest(BaseModel):
    items: list[PlaylistItem] = Field(max_length=MAX_PLAYLIST_ITEMS)

    @model_validator(mode="after")
    def validate_flags(self):
        check_flags(self.items)
        return self


class ApiPlaylistRequest(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,63}$")
    name: str = Field(min_length=1, max_length=80)
    priority: int = Field(default=0, ge=0, le=1000000)
    boards: list[int] = Field(min_length=1, max_length=100)
    items: list[PlaylistItem] = Field(min_length=1, max_length=MAX_PLAYLIST_ITEMS)

    @model_validator(mode="after")
    def validate_boards(self):
        if len(set(self.boards)) != len(self.boards) or any(x <= 0 for x in self.boards):
            raise ValueError("Le board devono essere ID positivi e non duplicati")
        if not any(item.enabled for item in self.items):
            raise ValueError("Attiva almeno un oggetto nel palinsesto")
        check_flags(self.items)
        return self


class ImportRequest(BaseModel):
    source_id: int
    mode: Literal["replace", "append"] = "replace"
    slot_id: int = 0          # fascia di destinazione (0 = palinsesto base)
    source_slot_id: int = 0   # fascia di origine sulla board sorgente (0 = palinsesto base)


MAX_SLOTS_PER_DEVICE = 24


class SlotRequest(BaseModel):
    name: str = Field(default="", max_length=60)
    start: str = Field(default="00:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(default="00:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: int = Field(default=127, ge=1, le=127)   # bit0 = lunedì ... bit6 = domenica
    enabled: bool = True


class SlotOrderRequest(BaseModel):
    ids: list[int] = Field(max_length=MAX_SLOTS_PER_DEVICE)


def require_slot(device_id, slot_id):
    """slot_id 0 = palinsesto base; altrimenti la fascia deve appartenere alla board."""
    slot_id = int(slot_id or 0)
    if slot_id == 0:
        return None
    slot = get_slot(slot_id)
    if slot is None or slot["device_id"] != device_id:
        raise HTTPException(404, "Fascia oraria non trovata")
    return slot


def require_device(device_id):
    device = get_device(device_id)
    if device is None:
        raise HTTPException(404, "Dispositivo non trovato")
    return device


class AutostartRequest(BaseModel):
    enabled: bool


@router.put("/api/devices/{device_id}/autostart")
async def set_autostart(device_id: int, req: AutostartRequest):
    require_device(device_id)
    with device_db() as db:
        db.execute("UPDATE devices SET autostart=? WHERE id=?", (int(req.enabled), device_id))
        db.commit()
    return {"autostart": req.enabled}

@router.put("/api/devices/{device_id}/shuffle")
async def set_shuffle(device_id: int, req: AutostartRequest):
    require_device(device_id)
    with device_db() as db:
        db.execute("UPDATE devices SET shuffle=? WHERE id=?", (int(req.enabled), device_id))
        db.commit()
    return {"shuffle": req.enabled}


@router.put("/api/devices/{device_id}/ack")
async def set_ack(device_id: int, req: AutostartRequest):
    """Conferma di ricezione dei frame: vale subito, anche mentre la board trasmette."""
    require_device(device_id)
    with device_db() as db:
        db.execute("UPDATE devices SET ack=? WHERE id=?", (int(req.enabled), device_id))
        db.commit()
    link = links.get(device_id)
    if link is not None:
        try:
            await link.set_ack(req.enabled)
        except PlayError as e:                # collegamento appena caduto: si riapre già nella nuova modalità
            log.info(f"[stream] device={device_id} cambio conferma: {e.msg}")
    return {"ack": req.enabled}


class PlaylistPauseRequest(BaseModel):
    enabled: bool = False
    every: int = Field(default=600, ge=5, le=86400)
    duration: int = Field(default=30, ge=1, le=3600)
    tolerance: int = Field(default=30, ge=0, le=86400)
    mode: Literal["hold", "blank", "release"] = "blank"


@router.get("/api/devices/{device_id}/playlist/pause")
async def get_playlist_pause_cfg(device_id: int):
    require_device(device_id)
    return get_playlist_pause(device_id)


@router.put("/api/devices/{device_id}/playlist/pause")
async def put_playlist_pause_cfg(device_id: int, req: PlaylistPauseRequest):
    require_device(device_id)
    return set_playlist_pause(device_id, req.model_dump())


@router.get("/api/devices/{device_id}/playlist")
async def get_playlist(device_id: int, slot_id: int = 0):
    require_device(device_id)
    require_slot(device_id, slot_id)
    return playlist_items(device_id, slot_id)


@router.put("/api/devices/{device_id}/playlist")
async def put_playlist(device_id: int, req: PlaylistRequest, slot_id: int = 0):
    require_device(device_id)
    require_slot(device_id, slot_id)
    save_playlist(device_id, [i.model_dump() for i in req.items], slot_id)
    schedule_prewarm(None)          # eventuali grafi nuovi nel palinsesto (quelli già pronti si saltano)
    return playlist_items(device_id, slot_id)


@router.post("/api/devices/{device_id}/playlist/import")
async def import_playlist(device_id: int, req: ImportRequest):
    require_device(device_id)
    require_device(req.source_id)
    require_slot(device_id, req.slot_id)
    require_slot(req.source_id, req.source_slot_id)
    if req.source_id == device_id and req.source_slot_id == req.slot_id:
        raise HTTPException(400, "Origine e destinazione coincidono")
    items = playlist_items(req.source_id, req.source_slot_id)
    if req.mode == "append":
        mine = playlist_items(device_id, req.slot_id)
        for key in ("first_item", "overlay"):       # inizio e overlay sono unici: restano quelli già presenti
            if any(it[key] for it in mine):
                items = [{**it, key: False} for it in items]
        items = mine + items
    if len(items) > MAX_PLAYLIST_ITEMS:
        raise HTTPException(400, "Troppi elementi")
    save_playlist(device_id, items, req.slot_id)
    schedule_prewarm(None)
    return playlist_items(device_id, req.slot_id)


# ─── Fasce orarie: più palinsesti per board, scelti in base all'orario ───────
@router.get("/api/devices/{device_id}/slots")
async def list_slots(device_id: int):
    require_device(device_id)
    slots = slot_rows(device_id)
    active = active_playlist(device_id)[0]
    for slot in slots:
        slot["items"] = len(playlist_items(device_id, slot["id"]))
        slot["active"] = slot["id"] == active
    return {"slots": slots, "active_slot_id": active, "base_items": len(playlist_items(device_id, 0))}


@router.post("/api/devices/{device_id}/slots")
async def add_slot(device_id: int, req: SlotRequest):
    require_device(device_id)
    if len(slot_rows(device_id)) >= MAX_SLOTS_PER_DEVICE:
        raise HTTPException(400, f"Massimo {MAX_SLOTS_PER_DEVICE} fasce per board")
    data = req.model_dump()
    data["name"] = data["name"].strip() or f"{data['start']}–{data['end']}"
    return create_slot(device_id, data)


@router.put("/api/devices/{device_id}/slots/order")
async def order_slots(device_id: int, req: SlotOrderRequest):
    require_device(device_id)
    mine = {s["id"] for s in slot_rows(device_id)}
    if set(req.ids) != mine:
        raise HTTPException(400, "L'elenco deve contenere tutte le fasce della board")
    reorder_slots(device_id, req.ids)
    return {"slots": slot_rows(device_id)}


@router.put("/api/devices/{device_id}/slots/{slot_id}")
async def edit_slot(device_id: int, slot_id: int, req: SlotRequest):
    require_device(device_id)
    require_slot(device_id, slot_id)
    data = req.model_dump()
    data["name"] = data["name"].strip() or f"{data['start']}–{data['end']}"
    return update_slot(slot_id, data)


@router.delete("/api/devices/{device_id}/slots/{slot_id}")
async def remove_slot(device_id: int, slot_id: int):
    require_device(device_id)
    require_slot(device_id, slot_id)
    delete_slot(slot_id)
    return {"ok": True}


@router.post("/api/devices/{device_id}/playlist/start")
async def start_playlist(device_id: int):
    device = require_device(device_id)
    if not device["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    if not has_any_playlist_items(device_id):
        raise HTTPException(400, "Il palinsesto è vuoto")
    await start_runner(device_id)
    return {"ok": True}


@router.post("/api/devices/{device_id}/playlist/stop")
async def stop_playlist(device_id: int):
    await stop_device(device_id)
    return {"ok": True}


# Test "Solo": prova momentanea di alcuni elementi, non salvata. La pagina ripete il PUT ogni pochi
# secondi finché il test è attivo; senza conferme il test scade e la board torna com'era.
@router.put("/api/devices/{device_id}/playlist/test")
async def put_playlist_test(device_id: int, req: PlaylistRequest):
    device = require_device(device_id)
    if not device["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    items = [{**i.model_dump(), "enabled": True} for i in req.items]
    if not items:
        raise HTTPException(400, "Nessun elemento in Solo")
    try:
        await core_runtime.start_or_ping_test_run(device_id, items)
    except PlayError as exc:
        raise HTTPException(exc.status, exc.msg)
    return {"ok": True, "expires_in": TEST_RUN_TTL}


# POST (non DELETE) perché lo usa anche navigator.sendBeacon alla chiusura della pagina.
@router.post("/api/devices/{device_id}/playlist/test/stop")
async def stop_playlist_test(device_id: int):
    return {"ok": True, "stopped": await core_runtime.end_test_run(device_id)}


@router.get("/api/playlists/status")
async def playlists_status():
    out = {}
    for did, st in runner_status.items():
        link = links.get(did)
        out[str(did)] = {**st, "error": st["error"] or (link.last_error if link else None)}
    for did, ms in message_status.items():
        entry = out.setdefault(str(did), {"running": False, "index": None, "total": 0, "error": None})
        entry["message"] = {**ms, "pending": len(message_queues.get(did, []))}
    for did, api_status in api_board_status.items():
        entry = out.setdefault(str(did), {"running": False, "index": None, "total": 0, "error": None})
        entry["api_playlist"] = {
            **api_status,
            "queued": [{"id": x["id"], "name": x["name"], "priority": x["priority"],
                        "suspended": x.get("resume") is not None}
                       for x in api_board_queues.get(did, [])],
        }
    for did, link in list(links.items()):
        if link is not None and not link.closed:
            entry = out.setdefault(str(did), {"running": False, "index": None, "total": 0, "error": None})
            entry["stream"] = link.stream_stats()
    for did in test_runs:
        entry = out.setdefault(str(did), {"running": False, "index": None, "total": 0, "error": None})
        entry["test"] = True
    return out


@router.get("/api/api-playlists")
async def list_api_playlists():
    return api_playlist_rows()


@router.post("/api/api-playlists")
async def create_api_playlist(req: ApiPlaylistRequest):
    if get_api_playlist(req.id):
        raise HTTPException(409, "ID palinsesto già esistente")
    for did in req.boards:
        require_device(did)
    data = req.model_dump()
    data["name"] = data["name"].strip()
    if not data["name"]:
        raise HTTPException(400, "Il nome non può essere vuoto")
    saved = save_api_playlist(data)
    schedule_prewarm(None)
    return saved


@router.put("/api/api-playlists/{playlist_id}")
async def update_api_playlist(playlist_id: str, req: ApiPlaylistRequest):
    if playlist_id != req.id:
        raise HTTPException(400, "L'ID nel percorso deve coincidere con quello della configurazione")
    if not get_api_playlist(playlist_id):
        raise HTTPException(404, "Palinsesto API non trovato")
    for did in req.boards:
        require_device(did)
    data = req.model_dump()
    data["name"] = data["name"].strip()
    if not data["name"]:
        raise HTTPException(400, "Il nome non può essere vuoto")
    saved = save_api_playlist(data)
    schedule_prewarm(None)
    return saved


@router.delete("/api/api-playlists/{playlist_id}")
async def remove_api_playlist(playlist_id: str):
    if not delete_api_playlist(playlist_id):
        raise HTTPException(404, "Palinsesto API non trovato")
    return {"ok": True}


def _check_playlist_token(authorization: str | None):
    expected = os.getenv("PLAYLIST_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(503, "Attivazione palinsesti API disabilitata: configura PLAYLIST_API_TOKEN")
    supplied = (authorization or "").strip()
    if not supplied.startswith("Bearer ") or not secrets.compare_digest(supplied[7:].strip(), expected):
        raise HTTPException(401, "Token API non valido")


@router.post("/api/api-playlists/{playlist_id}/activate")
async def activate_api_playlist_endpoint(playlist_id: str, authorization: str | None = Header(default=None)):
    _check_playlist_token(authorization)
    data = get_api_playlist(playlist_id)
    if data is None:
        raise HTTPException(404, "Palinsesto API non trovato")
    if not any(item.get("enabled", True) for item in data["items"]):
        raise HTTPException(400, "Il palinsesto non contiene oggetti attivi")
    try:
        result = await core_runtime.activate_api_playlist(data)
    except PlayError as exc:
        raise HTTPException(exc.status, exc.msg)
    return {"ok": True, "playlist_id": playlist_id, **result}


@router.get("/api/api-playlists/status")
async def api_playlists_status():
    return {
        str(did): {
            **status,
            "queued": [{"id": x["id"], "name": x["name"], "priority": x["priority"],
                        "suspended": x.get("resume") is not None}
                       for x in api_board_queues.get(did, [])],
        }
        for did, status in api_board_status.items()
    }


class GraphIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    graph: dict


class GraphRenderRequest(BaseModel):
    graph: dict
    width: Literal[8, 16, 32] = 8
    height: Literal[8, 16, 32] = 8
    fps: int = Field(default=8, ge=1, le=30)


class GraphPlayRequest(BaseModel):
    device_id: int
    graph: dict
    fps: int = Field(default=8, ge=1, le=30)
    color: str = Field(default="#00ff66", pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(default=100, ge=1, le=100)
    rotate: bool | None = None
    use_palette: bool = True
    scale: int = Field(default=1, ge=1, le=4)


def graph_row_out(row):
    out = {"id": row["id"], "name": row["name"], "updated_at": row["updated_at"], "archived": bool(row["archived"])}
    if "kind" in row.keys() and row["kind"]:
        out["kind"] = row["kind"]            # "transition" per le transizioni, assente per i grafi normali
    return out


@router.get("/api/graphs")
async def list_graphs():
    with device_db() as db:
        try:
            rows = db.execute("SELECT id,name,updated_at,archived,json_extract(data,'$.kind') AS kind FROM graphs "
                              "ORDER BY name COLLATE NOCASE").fetchall()
        except Exception:                                   # SQLite senza JSON1: si legge il campo dai dati
            rows = []
            for r in db.execute("SELECT id,name,updated_at,archived,data FROM graphs ORDER BY name COLLATE NOCASE").fetchall():
                try:
                    kind = (json.loads(r["data"]) or {}).get("kind")
                except ValueError:
                    kind = None
                rows.append({"id": r["id"], "name": r["name"], "updated_at": r["updated_at"],
                             "archived": r["archived"], "kind": kind})
    return [graph_row_out(r) for r in rows]


class GraphCheckRequest(BaseModel):
    graph: dict


class GraphImportItem(BaseModel):
    id: int | None = None
    name: str = "Senza nome"
    graph: dict
    archived: bool = False


class GraphArchiveRequest(BaseModel):
    archived: bool


class GraphImportRequest(BaseModel):
    graphs: list[GraphImportItem]


def _unique_graph_name(db, name):
    base = (name or "").strip()[:60] or "Senza nome"
    taken = {r["name"].lower() for r in db.execute("SELECT name FROM graphs").fetchall()}
    if base.lower() not in taken:
        return base
    n = 2
    while True:
        suffix = f" ({n})"
        cand = base[:60 - len(suffix)] + suffix
        if cand.lower() not in taken:
            return cand
        n += 1


def _subgraph_nodes(graph):
    return [n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("type") == "subgraph"]


def _referenced_ids(db, graph):
    ids = set()
    for n in _subgraph_nodes(graph):
        p = n.get("params") or {}
        gid = _pi(p, "graph_id", 0, 10**9, 0)
        row = db.execute("SELECT id FROM graphs WHERE id=?", (gid,)).fetchone() if gid else None
        if row is None and p.get("graph_name"):
            row = db.execute("SELECT id FROM graphs WHERE name=? COLLATE NOCASE", (str(p["graph_name"]),)).fetchone()
        if row:
            ids.add(row["id"])
    return ids


def _check_no_self_inclusion(db, graph_id, graph):
    seen, stack = set(), list(_referenced_ids(db, graph))
    while stack:
        gid = stack.pop()
        if gid == graph_id:
            raise HTTPException(400, "Il grafo incorpora se stesso (direttamente o tramite altri grafi)")
        if gid in seen:
            continue
        seen.add(gid)
        row = db.execute("SELECT data FROM graphs WHERE id=?", (gid,)).fetchone()
        try:
            sub = json.loads(row["data"]) if row else {}
        except ValueError:
            sub = {}
        stack.extend(_referenced_ids(db, sub))


def _remap_subgraph_refs(db, graph, id_map=None):
    warnings = []
    for n in _subgraph_nodes(graph):
        p = n.get("params") or {}
        old, name = p.get("graph_id", 0), p.get("graph_name") or ""
        found = (id_map or {}).get(old) if old else None
        if found is None and name:
            row = db.execute("SELECT id,name FROM graphs WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            if row:
                found = (row["id"], row["name"])
        if found is None:
            if old or name:
                warnings.append(f"Il grafo incorporato «{name or '#' + str(old)}» non esiste: scegline un altro nel nodo Grafo")
            p["graph_id"], p["graph_name"] = 0, ""
        else:
            p["graph_id"], p["graph_name"] = found[0], found[1][:60]
    return warnings


@router.post("/api/graphs/validate")
async def validate_graph(req: GraphCheckRequest):
    check_graph(req.graph)
    with device_db() as db:
        warnings = _remap_subgraph_refs(db, req.graph)
    return {"graph": req.graph, "warnings": warnings}


@router.get("/api/graphs/export")
async def export_graphs():
    with device_db() as db:
        rows = db.execute("SELECT id,name,data,archived FROM graphs ORDER BY name COLLATE NOCASE").fetchall()
    return {"format": GRAPH_BUNDLE_FORMAT, "version": GRAPH_FILE_VERSION,
            "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "graphs": [{"id": r["id"], "name": r["name"], "graph": json.loads(r["data"]),
                        **({"archived": True} if r["archived"] else {})} for r in rows]}


@router.post("/api/graphs/import")
async def import_graphs(req: GraphImportRequest):
    if not req.graphs or len(req.graphs) > MAX_GRAPH_IMPORT:
        raise HTTPException(400, f"Servono da 1 a {MAX_GRAPH_IMPORT} grafi")
    results, saved, id_map = [], [], {}
    with device_db() as db:
        for item in req.graphs:
            try:
                check_graph(item.graph)
            except HTTPException as e:
                results.append({"name": item.name[:60], "ok": False, "error": e.detail})
                continue
            name = _unique_graph_name(db, item.name)
            cur = db.execute("INSERT INTO graphs(name,data,archived) VALUES(?,?,?)",
                             (name, json.dumps(item.graph), int(item.archived)))
            results.append({"name": name, "ok": True, "id": cur.lastrowid})
            if item.id is not None:
                id_map[item.id] = (cur.lastrowid, name)
            saved.append((cur.lastrowid, item.graph, results[-1]))
        for gid, graph, res in saved:
            if _subgraph_nodes(graph):
                warnings = _remap_subgraph_refs(db, graph, id_map)
                db.execute("UPDATE graphs SET data=? WHERE id=?", (json.dumps(graph), gid))
                if warnings:
                    res["warnings"] = warnings
        db.commit()
    return {"imported": sum(1 for r in results if r["ok"]), "results": results}


def _squash(values):
    return values[:1] if values and all(v == values[0] for v in values) else values


# ─── Anteprima grafo: render in processo separato + cache ─────────────────────

@router.post("/api/graphs/render")
async def render_graph_preview(req: GraphRenderRequest):
    check_graph(req.graph)
    if core_runtime._render_pool is None:
        raise HTTPException(503, "Render pool non disponibile")
    try:
        result = await _render_in_pool(
            req.graph, req.width, req.height, req.fps,
            max_frames=2000,    # ciclo massimo dimezzato rispetto a play
            max_out=2000,       # tutti: la timeline dell'editor deve poter raggiungere ogni frame
            timeout=30.0,
        )
    except PlayError as e:
        raise HTTPException(e.status, e.msg)
    except Exception as exc:
        raise HTTPException(500, f"Errore render: {exc}")

    warnings = await prefetch_animations(req.graph)
    algo_warn = result.get("warnings") or []
    warnings = [w["msg"] for w in algo_warn] + warnings

    external_revision = result.get("_external_revision", core_runtime.external_input_revision())
    external_state = result.get("_external_state", {})
    external_specs = [{"id": n.get("id"), "key": (n.get("params") or {}).get("key", ""),
                       "default": (n.get("params") or {}).get("default", 0),
                       "timeout": (n.get("params") or {}).get("timeout", 30)}
                      for n in core_runtime._external_nodes_in_graph(req.graph)]
    return {"total": result["total"], "width": req.width, "height": req.height,
            "external_revision": external_revision, "external_state": external_state,
            "external_specs": external_specs,
            "ha_status": core_runtime.ha_status(req.graph),
            "frames": ["".join(f"{v:x}" for row in fr for v in row) for fr in result["frames"]],
            "values": {nid: _squash(v) for nid, v in result["values"].items()},
            "warnings": warnings,
            "algo_errors": {w["node"]: w["err"] for w in algo_warn if w.get("node")},
            "palette": result.get("palette") or get_palette(),
            "cycle_sec": (result["total"] / req.fps) if result["total"] else 0}


# ─── Transizioni: anteprima con sorgenti di prova ─────────────────────────────

class TransitionSource(BaseModel):
    kind: Literal["pattern", "graph"] = "pattern"
    name: str = "checker"            # pattern: checker, stripes, gradient, circle, fill, blank
    id: int = 0                      # grafo salvato (kind = graph)


class TransitionRenderRequest(BaseModel):
    graph: dict
    width: Literal[8, 16, 32] = 8
    height: Literal[8, 16, 32] = 8
    fps: int = Field(default=15, ge=1, le=30)
    duration: float = Field(default=1.5, ge=0.2, le=10)
    from_src: TransitionSource = TransitionSource(kind="pattern", name="checker")
    to_src: TransitionSource = TransitionSource(kind="pattern", name="circle")


async def _tr_source(src, width, height, fps, role):
    """Sequenza di frame RGB (uscente o entrante) per una transizione di prova."""
    if src.kind == "pattern":
        img = tr_pattern_rgb(src.name, width, height)
        return [img]
    with device_db() as db:
        row = db.execute("SELECT data FROM graphs WHERE id=?", (src.id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Grafo sorgente non trovato")
    try:
        g = json.loads(row["data"])
    except ValueError:
        raise HTTPException(400, "Grafo sorgente non valido")
    if g.get("kind") == "transition":
        raise HTTPException(400, "Una transizione non può essere sorgente di un'altra")
    res = await _render_in_pool(g, width, height, fps, max_frames=400, max_out=None, timeout=20.0)
    pal, frames = res["palette"], res["frames"]
    if not frames:
        raise HTTPException(400, "Il grafo sorgente non produce frame")
    # Sia l'uscente sia l'entrante sono sequenze: durante la transizione le animazioni continuano a muoversi.
    return [frame_to_rgb(f, pal) for f in frames[:TRANSITION_MAX_FRAMES]]


@router.post("/api/transitions/render")
async def render_transition_preview(req: TransitionRenderRequest):
    check_graph(req.graph)
    if req.graph.get("kind") != "transition":
        raise HTTPException(400, "Il grafo non è una transizione")
    if core_runtime._render_pool is None:
        raise HTTPException(503, "Render pool non disponibile")
    n = max(2, min(TRANSITION_MAX_FRAMES, int(round(req.duration * req.fps))))
    try:
        from_img = await _tr_source(req.from_src, req.width, req.height, req.fps, "from")
        to_frames = await _tr_source(req.to_src, req.width, req.height, req.fps, "to")
        result = await _render_in_pool(
            req.graph, req.width, req.height, req.fps, max_frames=max(n, 400), max_out=None, timeout=30.0,
            transition={"frames": n, "from": from_img, "to": to_frames})
    except PlayError as e:
        raise HTTPException(e.status, e.msg)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"Errore render: {exc}")
    return {"total": result["total"], "width": req.width, "height": req.height,
            "frames": ["".join(f"{v:x}" for row in fr for v in row) for fr in result["frames"]],
            "values": {}, "warnings": [], "algo_errors": {}, "external_specs": [], "external_state": {},
            "palette": result.get("palette") or get_palette(),
            "cycle_sec": result["total"] / req.fps}


class GraphGifRequest(GraphRenderRequest):
    scale: int = Field(default=16, ge=1, le=64)
    grid: bool = True                  # bordo nero attorno ai pixel, come i LED
    # Solo per le transizioni: durata e sorgenti di prova, come nell'anteprima.
    duration: float = Field(default=1.5, ge=0.2, le=10)
    from_src: TransitionSource = TransitionSource(kind="pattern", name="checker")
    to_src: TransitionSource = TransitionSource(kind="pattern", name="circle")


@router.post("/api/graphs/export-gif")
async def export_graph_gif(req: GraphGifRequest):
    """Esporta un ciclo completo del grafo (o la transizione di prova) come GIF animata."""
    check_graph(req.graph)
    if core_runtime._render_pool is None:
        raise HTTPException(503, "Render pool non disponibile")
    if req.width * req.scale > 2048 or req.height * req.scale > 2048:
        raise HTTPException(400, "Ingrandimento troppo alto: la GIF supererebbe 2048 px")
    try:
        if req.graph.get("kind") == "transition":
            n = max(2, min(TRANSITION_MAX_FRAMES, int(round(req.duration * req.fps))))
            from_img = await _tr_source(req.from_src, req.width, req.height, req.fps, "from")
            to_frames = await _tr_source(req.to_src, req.width, req.height, req.fps, "to")
            result = await _render_in_pool(
                req.graph, req.width, req.height, req.fps, max_frames=max(n, 400), max_out=None, timeout=30.0,
                transition={"frames": n, "from": from_img, "to": to_frames})
        else:
            result = await _render_in_pool(req.graph, req.width, req.height, req.fps,
                                           max_frames=2000, max_out=None, timeout=60.0)
    except PlayError as e:
        raise HTTPException(e.status, e.msg)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"Errore render: {exc}")
    frames = result.get("frames") or []
    if not frames:
        raise HTTPException(400, "Il grafo non produce frame")
    try:
        gif = await asyncio.to_thread(_graph_gif_bytes, frames, result.get("palette") or get_palette(),
                                      req.width, req.height, req.fps, req.scale, req.grid)
    except Exception as exc:
        raise HTTPException(500, f"Esportazione GIF non riuscita: {exc}")
    return Response(gif, media_type="image/gif", headers={
        "Content-Disposition": 'attachment; filename="grafo.gif"', "X-Frame-Count": str(len(frames))})


class TransitionPlayRequest(GraphPlayRequest):
    duration: float = Field(default=1.5, ge=0.2, le=10)
    from_src: TransitionSource = TransitionSource(kind="pattern", name="checker")
    to_src: TransitionSource = TransitionSource(kind="pattern", name="circle")


@router.post("/api/transitions/play")
async def play_transition(req: TransitionPlayRequest):
    """Prova una transizione sulla board: la clip (con le sorgenti scelte nell'anteprima) gira in loop."""
    row = get_device(req.device_id)
    if row is None:
        raise HTTPException(404, "Dispositivo non trovato")
    if not row["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    check_graph(req.graph)
    if req.graph.get("kind") != "transition":
        raise HTTPException(400, "Il grafo non è una transizione")
    rotate = bool(row["rotate"]) if req.rotate is None else req.rotate
    item = {"type": "graph", "graph": req.graph, "graph_id": 0, "animation_id": 0, "text": "",
            "duration": 86400, "fps": req.fps, "color": req.color, "brightness": req.brightness,
            "rotate": rotate, "use_palette": req.use_palette, "pause_mode": "hold",
            "repeat_x": 0, "enabled": True, "auto_duration": False, "scale": req.scale}
    k = effective_scale(row, item)
    width, height = int(row["width"]) // k, int(row["height"]) // k
    try:
        from_img = await _tr_source(req.from_src, width, height, req.fps, "from")
        to_frames = await _tr_source(req.to_src, width, height, req.fps, "to")
    except PlayError as e:
        raise HTTPException(e.status, e.msg)
    n = max(2, min(TRANSITION_MAX_FRAMES, int(round(req.duration * req.fps))))
    item["_transition"] = {"frames": n, "from": from_img, "to": to_frames}
    await start_runner(req.device_id, [item])
    return {"ok": True}


@router.post("/api/graph/play")
async def play_graph(req: GraphPlayRequest):
    row = get_device(req.device_id)
    if row is None:
        raise HTTPException(404, "Dispositivo non trovato")
    if not row["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    check_graph(req.graph)
    if req.graph.get("kind") == "transition":
        raise HTTPException(400, "Una transizione si prova con le immagini di prova: usa «Prova» dal pannello della transizione")
    rotate = bool(row["rotate"]) if req.rotate is None else req.rotate
    item = {"type": "graph", "graph": req.graph, "graph_id": 0, "animation_id": 0, "text": "",
            "duration": 86400, "fps": req.fps, "color": req.color, "brightness": req.brightness,
            "rotate": rotate, "use_palette": req.use_palette, "pause_mode": "hold",
            "repeat_x": 0, "enabled": True, "auto_duration": False, "scale": req.scale}
    await start_runner(req.device_id, [item])
    return {"ok": True}


@router.get("/api/graphs/{graph_id}")
async def get_graph(graph_id: int):
    with device_db() as db:
        row = db.execute("SELECT * FROM graphs WHERE id=?", (graph_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Grafo non trovato")
    return {**graph_row_out(row), "graph": json.loads(row["data"])}


@router.post("/api/graphs")
async def create_graph(req: GraphIn):
    check_graph(req.graph)
    with device_db() as db:
        cur = db.execute("INSERT INTO graphs(name,data) VALUES(?,?)",
                         (req.name.strip(), json.dumps(req.graph)))
        db.commit()
        row = db.execute("SELECT * FROM graphs WHERE id=?", (cur.lastrowid,)).fetchone()
    return {**graph_row_out(row), "graph": req.graph}


@router.put("/api/graphs/{graph_id}")
async def update_graph(graph_id: int, req: GraphIn):
    check_graph(req.graph)
    with device_db() as db:
        _check_no_self_inclusion(db, graph_id, req.graph)
        cur = db.execute("UPDATE graphs SET name=?, data=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                         (req.name.strip(), json.dumps(req.graph), graph_id))
        db.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Grafo non trovato")
        row = db.execute("SELECT * FROM graphs WHERE id=?", (graph_id,)).fetchone()
    # La chiave della cache include il contenuto del grafo e di quelli incorporati: niente da invalidare.
    # Si prepara invece in background il render dei palinsesti che lo usano (anche tramite altri grafi).
    schedule_prewarm(graph_id)
    return {**graph_row_out(row), "graph": req.graph}


@router.put("/api/graphs/{graph_id}/archive")
async def archive_graph(graph_id: int, req: GraphArchiveRequest):
    """Archivia o ripristina un grafo (o una transizione). Il contenuto e la data di modifica non cambiano."""
    with device_db() as db:
        cur = db.execute("UPDATE graphs SET archived=? WHERE id=?", (int(req.archived), graph_id))
        db.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Grafo non trovato")
    return {"id": graph_id, "archived": req.archived}


@router.delete("/api/graphs/{graph_id}")
async def delete_graph(graph_id: int):
    with device_db() as db:
        users = []
        for r in db.execute("SELECT id,name,data FROM graphs WHERE id<>?", (graph_id,)).fetchall():
            try:
                g = json.loads(r["data"])
            except ValueError:
                continue
            if graph_id in _referenced_ids(db, g):
                users.append(r["name"])
        if users:
            raise HTTPException(409, "Il grafo è incorporato in: " + ", ".join(users[:5]) + ("…" if len(users) > 5 else ""))
        cur = db.execute("DELETE FROM graphs WHERE id=?", (graph_id,))
        db.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Grafo non trovato")
    return {"ok": True}


class MessageRequest(BaseModel):
    device: int | str
    text: str = Field(min_length=1, max_length=200)
    duration: int | None = Field(default=None, ge=1, le=3600)
    repeat: int = Field(default=1, ge=1, le=20)
    fps: int | None = Field(default=None, ge=1, le=30)
    color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(default=100, ge=1, le=100)
    rotate: bool | None = None


def find_device(ref):
    with device_db() as db:
        if isinstance(ref, int) or str(ref).strip().isdigit():
            row = db.execute("SELECT * FROM devices WHERE id=?", (int(ref),)).fetchone()
            if row:
                return row
        return db.execute("SELECT * FROM devices WHERE name=? COLLATE NOCASE",
                          (str(ref).strip(),)).fetchone()


@router.post("/api/message")
async def post_message(req: MessageRequest):
    row = find_device(req.device)
    if row is None:
        raise HTTPException(404, f"Board non trovata: {req.device}")
    device = dict(row)
    if not device["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    if (int(device["width"]), int(device["height"])) not in FIRMWARE_DIMS:
        raise HTTPException(400, f"Board {device['width']}×{device['height']} non supportata dal firmware")
    text = req.text.strip()
    if not any(text_columns(text)):
        raise HTTPException(400, "Il testo non contiene caratteri visibili")
    did = device["id"]
    queue = message_queues.setdefault(did, [])
    if len(queue) >= MAX_QUEUED_MESSAGES:
        raise HTTPException(429, "Coda piena")
    msg = {"text": text, "duration": req.duration, "repeat": req.repeat,
           "fps": req.fps or int(device.get("text_fps", 10) or 10),
           "color": req.color, "brightness": req.brightness, "rotate": req.rotate}
    queue.append(msg)
    message_events.setdefault(did, asyncio.Event()).set()
    if not runner_alive(did):
        task = message_tasks.get(did)
        if task is None or task.done():
            message_tasks[did] = asyncio.create_task(message_worker(did))
    return {"ok": True, "device": device["name"], "queued": len(queue),
            "duration": message_item(device, msg)["duration"], "fps": msg["fps"]}


class MessageQueueItemRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200)
    duration: int | None = Field(default=None, ge=1, le=3600)
    repeat: int = Field(default=1, ge=1, le=20)
    fps: int = Field(default=10, ge=1, le=30)
    color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(default=100, ge=1, le=100)
    rotate: bool | None = None


@router.get("/api/devices/{device_id}/messages")
async def get_message_queue(device_id: int):
    device = require_device(device_id)
    queue = message_queues.get(device_id, [])
    return {"device": device["name"],
            "showing": message_status.get(device_id, {}).get("showing"),
            "items": [{**msg, "index": i,
                       "duration_resolved": message_item(dict(device), msg)["duration"]}
                      for i, msg in enumerate(queue)],
            "max": MAX_QUEUED_MESSAGES}


@router.put("/api/devices/{device_id}/messages/{index}")
async def update_queued_message(device_id: int, index: int, req: MessageQueueItemRequest):
    device = require_device(device_id)
    queue = message_queues.get(device_id, [])
    if index < 0 or index >= len(queue):
        raise HTTPException(404, "Messaggio in coda non trovato")
    text = req.text.strip()
    if not any(text_columns(text)):
        raise HTTPException(400, "Il testo non contiene caratteri visibili")
    queue[index] = {**req.model_dump(), "text": text}
    return {"ok": True, "item": {**queue[index], "index": index,
             "duration_resolved": message_item(dict(device), queue[index])["duration"]}}


@router.delete("/api/devices/{device_id}/messages/{index}")
async def delete_queued_message(device_id: int, index: int):
    require_device(device_id)
    queue = message_queues.get(device_id, [])
    if index < 0 or index >= len(queue):
        raise HTTPException(404, "Messaggio in coda non trovato")
    removed = queue.pop(index)
    if not queue:
        message_events.setdefault(device_id, asyncio.Event()).clear()
    return {"ok": True, "removed": removed, "remaining": len(queue)}


@router.delete("/api/devices/{device_id}/messages")
async def clear_message_queue(device_id: int):
    require_device(device_id)
    queue = message_queues.get(device_id, [])
    count = len(queue)
    queue.clear()
    message_events.setdefault(device_id, asyncio.Event()).clear()
    return {"ok": True, "cleared": count}


class PlayRequest(BaseModel):
    animation_id: int
    device_id: int | None = None
    host: str = ""
    port: int = Field(default=6053, ge=1, le=65535)
    api_key: str = ""
    fps: int = Field(default=8, ge=1, le=30)
    color: str = "#00ff66"
    brightness: int = Field(default=100, ge=1, le=100)
    rotate: bool = False
    loop: bool = True
    use_palette: bool = True
    repeat_x: int = 0
    scale: int = Field(default=1, ge=1, le=4)


class StopRequest(BaseModel):
    device_id: int | None = None


@router.post("/api/stop")
async def stop(req: StopRequest | None = None):
    if req is not None and req.device_id is not None:
        await stop_device(req.device_id)
    else:
        await stop_all()
    return {"ok": True}

@router.get("/api/stats")
async def get_stats(format: Literal["json", "text"] = "json"):
    s = _build_stats()
    if format == "text":
        return PlainTextResponse(_format_stats_text(s))
    return s

@router.post("/api/stats/errors/clear")
async def clear_stats_errors():
    _stats["errors"].clear()
    return {"ok": True}


_LOG_RE_RENDER = re.compile(
    r"\[render\]\s+(cache HIT|cache MISS|BYPASS)\s+\(\s*(?P<sec>\d+\.\d+)s\)\s+"
    r"scope=(?P<scope>\S+)\s+(?P<w>\d+)x(?P<h>\d+)@(?P<fps>\d+)fps\s+frames=(?P<frames>\d+)")
_LOG_RE_PLAY = re.compile(
    r"\[play_item\]\s+device=(?P<dev>\S+)\s+kind=(?P<kind>\w+)\s+fps=(?P<fps>\d+)\s+"
    r"frames=(?P<frames>\d+)\s+src=(?P<sw>\d+)x(?P<sh>\d+)\s+dst=(?P<dw>\d+)x(?P<dh>\d+)")


@router.get("/api/logs/stats")
async def get_logs_stats(lines: int = 5000, format: Literal["json", "text"] = "json"):
    p = Path(LOG_FILE)
    if not p.exists():
        raise HTTPException(404, f"File di log non trovato: {LOG_FILE}")
    raw = _tail_lines(LOG_FILE, max(1, min(lines, 100_000)))

    render = {"total": 0, "hit": 0, "miss": 0, "bypass": 0,
              "durations": [], "by_scope": {}, "by_resolution": {}, "by_fps": {}}
    play = {"total": 0, "by_kind": {}, "by_device": {}}

    for line in raw:
        m = _LOG_RE_RENDER.search(line)
        if m:
            tag = m.group(1)
            field = {"cache HIT": "hit", "cache MISS": "miss", "BYPASS": "bypass"}[tag]
            scope = m.group("scope")
            w, h, fps = int(m.group("w")), int(m.group("h")), int(m.group("fps"))
            render["total"] += 1
            render[field] += 1
            render["durations"].append(float(m.group("sec")))
            _bump(render["by_scope"], _scope_type(scope), field)
            _bump(render["by_resolution"], f"{w}x{h}", field)
            _bump(render["by_fps"], fps, field)
            continue
        m = _LOG_RE_PLAY.search(line)
        if m:
            play["total"] += 1
            play["by_kind"][m.group("kind")] = play["by_kind"].get(m.group("kind"), 0) + 1
            play["by_device"][m.group("dev")] = play["by_device"].get(m.group("dev"), 0) + 1

    durations = sorted(render["durations"])
    report = {
        "log_file": LOG_FILE,
        "lines_analyzed": len(raw),
        "render": {
            "total": render["total"],
            "hit": render["hit"], "miss": render["miss"], "bypass": render["bypass"],
            "hit_ratio": round(render["hit"] / render["total"], 3) if render["total"] else None,
            "duration_sec": {
                "count": len(durations),
                "min": round(durations[0], 3) if durations else None,
                "max": round(durations[-1], 3) if durations else None,
                "avg": round(sum(durations) / len(durations), 3) if durations else None,
                "p50": round(_percentile(durations, 0.50), 3) if durations else None,
                "p95": round(_percentile(durations, 0.95), 3) if durations else None,
            },
            "by_scope": render["by_scope"],
            "by_resolution": render["by_resolution"],
            "by_fps": render["by_fps"],
        },
        "play_item": {
            "total": play["total"],
            "by_kind": play["by_kind"],
            "by_device": play["by_device"],
        },
    }
    if format == "text":
        return PlainTextResponse(_format_stats_text(report))
    return report

@router.post("/api/play")
async def play(req: PlayRequest):
    key = req.device_id if req.device_id is not None else "adhoc"
    if req.device_id is not None:
        row = get_device(req.device_id)
        if row is None:
            raise HTTPException(404, "Dispositivo salvato non trovato")
        device = dict(row)
    else:
        device = {"id": "adhoc", "host": req.host, "port": req.port,
                  "api_key": req.api_key.strip(), "color": 0, "width": 8, "height": 8}
    device["host"] = checked_host(device["host"])
    if not device["api_key"]:
        raise HTTPException(400, "Manca la chiave noise_psk")
    item = {"type": "animation", "animation_id": req.animation_id, "fps": req.fps,
            "color": req.color, "brightness": req.brightness, "rotate": req.rotate,
            "use_palette": req.use_palette, "repeat_x": req.repeat_x, "scale": req.scale, "enabled": True,
            "graph_id": 0, "text": "", "pause_mode": "hold", "auto_duration": False,
            "duration": 0}
    try:
        rgb_from(req.color, req.brightness)
        await stop_device(key)
        link, info = await play_item(device, item, None, req.loop)
    except PlayError as e:
        raise HTTPException(e.status, e.msg)
    if link is not None:
        links[key] = link
    return {"ok": True, "frames": info["frames"], "width": info["width"],
            "height": info["height"], "fps": req.fps, "rgb": info["rgb"],
            "rotated": bool(req.rotate or device.get("rotate", False))}