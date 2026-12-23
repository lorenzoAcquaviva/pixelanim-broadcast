"""Font a pixel creati dall'utente (scheda Font), usati dai nodi Testo e Ora.

Un font ha un'altezza (1..16 righe), uno spazio tra le lettere e un carattere per ogni simbolo:
`glyphs` = {carattere: [colonne]}, dove ogni colonna è un intero e il bit r è la riga r (dall'alto),
come FONT_5X7 in core.py. La larghezza di ogni carattere è il numero delle sue colonne.
I font di serie (5×7 e 3×5) stanno in core.py e non sono modificabili."""
import json, unicodedata

from database import device_db

MAX_HEIGHT = 16
MAX_SPACING = 4
MAX_GLYPH_WIDTH = 32
MAX_GLYPHS = 512
MAX_NAME = 40


class FontError(ValueError):
    pass


def _row_out(row, glyphs=True):
    out = {"id": row["id"], "name": row["name"], "height": row["height"], "spacing": row["spacing"],
           "updated_at": row["updated_at"], "builtin": False}
    if glyphs:
        try:
            out["glyphs"] = json.loads(row["glyphs"])
        except ValueError:
            out["glyphs"] = {}
    return out


def list_fonts():
    with device_db() as db:
        rows = db.execute("SELECT * FROM fonts ORDER BY name COLLATE NOCASE").fetchall()
    return [_row_out(r) for r in rows]


def load_font(font_id, name=""):
    """Font per il render: prima per id, poi per nome (grafi importati da un'altra installazione).
    None se non esiste."""
    with device_db() as db:
        row = None
        if str(font_id).isdigit():
            row = db.execute("SELECT * FROM fonts WHERE id=?", (int(font_id),)).fetchone()
        if row is None and name:
            row = db.execute("SELECT * FROM fonts WHERE name=? COLLATE NOCASE", (str(name),)).fetchone()
    return _row_out(row) if row is not None else None


def clean(data):
    name = unicodedata.normalize("NFC", str(data.get("name") or "")).strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise FontError(f"Il nome deve avere da 1 a {MAX_NAME} caratteri")
    if name.lower() in ("5x7", "3x5", "5×7", "3×5"):
        raise FontError("Questo nome è riservato a un font di serie")
    try:
        height = int(data.get("height", 7))
        spacing = int(data.get("spacing", 1))
    except (TypeError, ValueError):
        raise FontError("Altezza o spazio non validi")
    if not 1 <= height <= MAX_HEIGHT:
        raise FontError(f"L'altezza deve essere da 1 a {MAX_HEIGHT} pixel")
    if not 0 <= spacing <= MAX_SPACING:
        raise FontError(f"Lo spazio tra le lettere deve essere da 0 a {MAX_SPACING} pixel")
    raw = data.get("glyphs") or {}
    if not isinstance(raw, dict):
        raise FontError("Caratteri non validi")
    if len(raw) > MAX_GLYPHS:
        raise FontError(f"Massimo {MAX_GLYPHS} caratteri per font")
    mask = (1 << height) - 1
    glyphs = {}
    for ch, cols in raw.items():
        ch = unicodedata.normalize("NFC", str(ch))
        if len(ch) != 1 or unicodedata.category(ch)[0] == "C" and ch != " ":
            raise FontError("Ogni carattere deve essere un solo simbolo stampabile")
        if not isinstance(cols, list) or len(cols) > MAX_GLYPH_WIDTH \
                or not all(isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in cols):
            raise FontError(f"Il carattere «{ch}» non è valido (al massimo {MAX_GLYPH_WIDTH} colonne)")
        glyphs[ch] = [c & mask for c in cols]       # le righe sotto l'altezza del font si scartano
    return {"name": name, "height": height, "spacing": spacing, "glyphs": glyphs}


def save_font(data, font_id=None):
    f = clean(data)
    payload = json.dumps(f["glyphs"], ensure_ascii=False, separators=(",", ":"))
    with device_db() as db:
        dup = db.execute("SELECT id FROM fonts WHERE name=? COLLATE NOCASE AND id IS NOT ?",
                         (f["name"], font_id)).fetchone()
        if dup:
            raise FontError("Esiste già un font con questo nome")
        if font_id is None:
            cur = db.execute("INSERT INTO fonts(name,height,spacing,glyphs) VALUES(?,?,?,?)",
                             (f["name"], f["height"], f["spacing"], payload))
            font_id = cur.lastrowid
        else:
            cur = db.execute("UPDATE fonts SET name=?, height=?, spacing=?, glyphs=?, "
                             "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (f["name"], f["height"], f["spacing"], payload, font_id))
            if not cur.rowcount:
                raise KeyError(font_id)
        db.commit()
        row = db.execute("SELECT * FROM fonts WHERE id=?", (font_id,)).fetchone()
    return _row_out(row)


def font_users(font_id):
    """Nomi dei grafi che usano il font in un nodo Testo o Ora."""
    users = []
    with device_db() as db:
        for row in db.execute("SELECT name, data FROM graphs ORDER BY name COLLATE NOCASE"):
            try:
                g = json.loads(row["data"])
            except ValueError:
                continue
            if any(isinstance(n, dict) and n.get("type") in ("text", "clock")
                   and str((n.get("params") or {}).get("font") or "") == str(font_id)
                   for n in (g.get("nodes") or [] if isinstance(g, dict) else [])):
                users.append(row["name"])
    return users


def delete_font(font_id):
    with device_db() as db:
        cur = db.execute("DELETE FROM fonts WHERE id=?", (font_id,))
        db.commit()
    return cur.rowcount > 0


# ─── Importazione da TTF/OTF ───────────────────────────────────────────────────
# Ogni carattere viene disegnato con FreeType senza antialiasing (come fanno i font a pixel) su una
# linea di base comune, poi ridotto alle sole colonne accese. Con dimensione automatica si cerca la
# dimensione più grande per cui le lettere ASCII stanno nell'altezza scelta; le righe sopra e sotto
# (per esempio gli accenti delle maiuscole) vengono tagliate e segnalate.

IMPORT_MAX_BYTES = 10 * 1024 * 1024
IMPORT_CHARS = "".join(chr(c) for c in range(32, 127)) + "àèéìòùÀÈÉÌÒÙ°€"
_FIT_CHARS = "".join(chr(c) for c in range(33, 127))


def _ttf(data, size):
    import io
    from PIL import ImageFont
    return ImageFont.truetype(io.BytesIO(data), size)


def _ink(font, ch):
    """Pixel accesi del carattere rispetto all'origine sulla linea di base: (insieme di (x, y), avanzamento)."""
    from PIL import Image, ImageDraw
    ascent, descent = font.getmetrics()
    adv = font.getlength(ch)
    pad = max(4, ascent)
    im = Image.new("1", (int(adv) + 2 * pad + 4, ascent + descent + 2 * pad), 0)
    d = ImageDraw.Draw(im)
    d.fontmode = "1"
    d.text((pad, pad + ascent), ch, font=font, fill=1, anchor="ls")
    box = im.getbbox()
    pts = set()
    if box:
        px = im.load()
        for y in range(box[1], box[3]):
            for x in range(box[0], box[2]):
                if px[x, y]:
                    pts.add((x - pad, y - pad - ascent))
    return pts, adv


def _span(font, chars):
    ys = [y for ch in chars for _, y in _ink(font, ch)[0]]
    return (min(ys), max(ys)) if ys else (0, -1)


def import_ttf(data, height, size=0, extra=""):
    """Converte un file TTF/OTF in un font della scheda Font (non salvato)."""
    try:
        height = int(height)
        size = int(size or 0)
    except (TypeError, ValueError):
        raise FontError("Altezza o dimensione non valide")
    if not 1 <= height <= MAX_HEIGHT:
        raise FontError(f"L'altezza deve essere da 1 a {MAX_HEIGHT} pixel")
    if not 0 <= size <= 200:
        raise FontError("La dimensione deve essere da 1 a 200 (0 = automatica)")
    if len(data) > IMPORT_MAX_BYTES:
        raise FontError("File troppo grande (massimo 10 MB)")
    try:
        probe = _ttf(data, 12)
    except Exception:
        raise FontError("File non riconosciuto: serve un font TrueType o OpenType (.ttf, .otf)")
    chars = []
    for ch in unicodedata.normalize("NFC", IMPORT_CHARS + str(extra or "")):
        if ch not in chars and (ch == " " or unicodedata.category(ch)[0] != "C"):
            chars.append(ch)
    if len(chars) > MAX_GLYPHS:
        raise FontError(f"Troppi caratteri (massimo {MAX_GLYPHS})")

    if not size:                               # la dimensione più grande in cui l'ASCII sta nell'altezza
        lo, hi = 1, height * 4
        while lo < hi:
            mid = (lo + hi + 1) // 2
            top, bottom = _span(_ttf(data, mid), _FIT_CHARS)
            if bottom - top + 1 <= height:
                lo = mid
            else:
                hi = mid - 1
        size = lo
    font = _ttf(data, size)
    top, bottom = _span(font, _FIT_CHARS)
    if bottom < top:
        raise FontError("Il font non disegna nessuna lettera ASCII")
    shift = -top                               # la riga più alta delle lettere ASCII diventa la riga 0

    # I caratteri che il font non ha diventano il simbolo di «mancante»: si riconoscono confrontandoli
    notdef = {frozenset(_ink(font, c)[0]) for c in ("\U0010FFFD", "\uFFFF")}
    glyphs, missing, clipped, cut = {}, [], [], []
    for ch in chars:
        pts, adv = _ink(font, ch)
        if ch != " " and (not pts or frozenset(pts) in notdef):
            if not pts and unicodedata.category(ch).startswith("Z"):
                glyphs[ch] = [0] * max(1, round(adv))
            else:
                missing.append(ch)
            continue
        if not pts:
            glyphs[ch] = [0] * max(1, min(MAX_GLYPH_WIDTH, round(adv)))
            continue
        x0 = min(x for x, _ in pts)
        x1 = max(x for x, _ in pts)
        if x1 - x0 + 1 > MAX_GLYPH_WIDTH:
            x1 = x0 + MAX_GLYPH_WIDTH - 1
            cut.append(ch)
        cols = [0] * (x1 - x0 + 1)
        lost = False
        for x, y in pts:
            r = y + shift
            if x > x1:
                continue
            if 0 <= r < height:
                cols[x - x0] |= 1 << r
            else:
                lost = True
        if lost:
            clipped.append(ch)
        glyphs[ch] = cols
    family, style = probe.getname()
    name = f"{family} {style}".strip() if style and style.lower() not in ("regular", "normal", "book") else family
    name = (unicodedata.normalize("NFC", name or "Font importato").strip() or "Font importato")[:MAX_NAME]
    return {"name": name, "height": height, "spacing": 1, "glyphs": glyphs, "size": size,
            "missing": missing, "clipped": clipped, "cut": cut}
