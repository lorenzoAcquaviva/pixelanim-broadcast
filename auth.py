"""Utenti, ruoli e sessioni di PixelAnim Broadcast.

- Le password sono salvate con scrypt (libreria standard), mai in chiaro.
- La sessione è un token casuale in un cookie HttpOnly; nel database si salva solo il suo hash.
- Il middleware `auth_middleware` protegge tutte le pagine e le API, tranne login, file statici
  e gli endpoint per i sistemi esterni che hanno già un proprio token Bearer.
- Per ora esiste solo il ruolo "admin"; i ruoli futuri si aggiungono in ROLES e si controllano
  con `require_role(...)`.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pathlib import Path

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from database import device_db

log = logging.getLogger("pixelanim")

# Ruoli disponibili: chiave → etichetta mostrata nell'interfaccia.
ROLES = {"admin": "Amministratore"}

SESSION_COOKIE = "pab_session"
SESSION_TTL = int(os.getenv("SESSION_TTL_DAYS", "30")) * 86400   # scadenza dopo l'ultimo utilizzo
SESSION_TOUCH_EVERY = 300                                      # aggiorna last_seen al massimo ogni 5 minuti
PASSWORD_MIN = 8
USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,40}$")

# Endpoint per i sistemi esterni (n8n, Home Assistant, script), raggiungibili senza sessione:
# input e attivazione dei palinsesti API hanno già un token Bearer proprio (INPUT_API_TOKEN,
# PLAYLIST_API_TOKEN); i messaggi urgenti restano liberi, come prima dell'introduzione degli utenti.
_EXTERNAL_ROUTES = (
    ("POST", re.compile(r"^/api/inputs(/[^/]+)?$")),
    ("POST", re.compile(r"^/api/api-playlists/[^/]+/activate$")),
    ("POST", re.compile(r"^/api/message$")),
)
_PUBLIC_PATHS = {"/login", "/favicon.ico", "/api/version",
                 "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"}


# ─── Database ────────────────────────────────────────────────────────────────

def init_auth_db():
    with device_db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL DEFAULT 0,
            last_login INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            last_seen INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
        db.commit()
    _bootstrap_admin_from_env()


def _bootstrap_admin_from_env():
    """Se non esiste nessun utente e sono impostate ADMIN_USERNAME/ADMIN_PASSWORD, crea l'amministratore."""
    username = os.getenv("ADMIN_USERNAME", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    if not username or not password or count_users() > 0:
        return
    try:
        _validate_username(username); _validate_password(password)
    except HTTPException as e:
        log.warning(f"[auth] ADMIN_USERNAME/ADMIN_PASSWORD ignorati: {e.detail}")
        return
    create_user(username, password, "admin")
    log.info(f"[auth] creato l'amministratore iniziale '{username}' da ADMIN_USERNAME")


def count_users():
    with device_db() as db:
        return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def public_user(row):
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "role_label": ROLES.get(row["role"], row["role"]), "enabled": bool(row["enabled"]),
            "created_at": row["created_at"], "last_login": row["last_login"]}


# ─── Password ────────────────────────────────────────────────────────────────

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                              dklen=len(bytes.fromhex(dk)))
        return hmac.compare_digest(calc.hex(), dk)
    except Exception:
        return False


# Hash fittizio: con un utente inesistente si calcola comunque scrypt, così i tempi di risposta
# non rivelano quali nomi esistono.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def _validate_username(username: str):
    if not USERNAME_RE.match(username or ""):
        raise HTTPException(400, "Nome utente non valido: da 1 a 40 caratteri tra lettere, numeri e . _ @ -")


def _validate_password(password: str):
    if len(password or "") < PASSWORD_MIN:
        raise HTTPException(400, f"La password deve avere almeno {PASSWORD_MIN} caratteri")
    if len(password) > 256:
        raise HTTPException(400, "Password troppo lunga")


def _validate_role(role: str):
    if role not in ROLES:
        raise HTTPException(400, "Ruolo non valido")


# ─── Utenti ──────────────────────────────────────────────────────────────────

def create_user(username, password, role):
    _validate_username(username); _validate_password(password); _validate_role(role)
    try:
        with device_db() as db:
            cur = db.execute("INSERT INTO users (username, password_hash, role, enabled, created_at) VALUES (?,?,?,1,?)",
                             (username, hash_password(password), role, int(time.time())))
            db.commit()
            return cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Esiste già un utente con questo nome")


def _get_user(db, user_id):
    row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Utente non trovato")
    return row


def _other_active_admins(db, user_id):
    return db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1 AND id<>?",
                      (user_id,)).fetchone()[0]


# ─── Sessioni ────────────────────────────────────────────────────────────────

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with device_db() as db:
        db.execute("DELETE FROM sessions WHERE last_seen < ?", (now - SESSION_TTL,))
        db.execute("INSERT INTO sessions (token_hash, user_id, created_at, last_seen) VALUES (?,?,?,?)",
                   (_token_hash(token), user_id, now, now))
        db.execute("UPDATE users SET last_login=? WHERE id=?", (now, user_id))
        db.commit()
    return token


# Cache delle sessioni valide: il middleware gira su ogni richiesta (anche il polling del monitor).
_SESSION_CACHE_TTL = 10.0
_session_cache: dict[str, tuple[float, object]] = {}


def _forget_sessions():
    _session_cache.clear()


def session_user(token: str | None):
    """Utente della sessione (riga del database) oppure None se manca, è scaduta o l'utente è disattivato."""
    if not token:
        return None
    th = _token_hash(token)
    hit = _session_cache.get(th)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    row = _session_user_db(th)
    if row is not None:
        if len(_session_cache) > 500:
            _session_cache.clear()
        _session_cache[th] = (time.monotonic() + _SESSION_CACHE_TTL, row)
    else:
        _session_cache.pop(th, None)
    return row


def _session_user_db(th):
    now = int(time.time())
    with device_db() as db:
        row = db.execute("""SELECT u.*, s.last_seen AS s_last_seen FROM sessions s JOIN users u ON u.id = s.user_id
                            WHERE s.token_hash=?""", (th,)).fetchone()
        if row is None:
            return None
        if row["s_last_seen"] < now - SESSION_TTL or not row["enabled"]:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (th,)); db.commit()
            return None
        if now - row["s_last_seen"] > SESSION_TOUCH_EVERY:
            db.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, th)); db.commit()
    return row


def delete_sessions(user_id, keep_token: str | None = None):
    _forget_sessions()
    with device_db() as db:
        if keep_token:
            db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user_id, _token_hash(keep_token)))
        else:
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.commit()


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _set_session_cookie(response, request: Request, token: str):
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL, httponly=True,
                        samesite="lax", secure=_is_https(request), path="/")


# ─── Limite ai tentativi di login ────────────────────────────────────────────

_FAIL_WINDOW = 600      # 10 minuti
_FAIL_MAX = 5           # tentativi falliti per IP o per nome utente nella finestra
_failures: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _recent(key):
    now = time.monotonic()
    lst = [t for t in _failures.get(key, []) if now - t < _FAIL_WINDOW]
    if lst: _failures[key] = lst
    else: _failures.pop(key, None)
    return lst


def _check_rate(keys):
    for k in keys:
        lst = _recent(k)
        if len(lst) >= _FAIL_MAX:
            wait = int(_FAIL_WINDOW - (time.monotonic() - lst[0])) + 1
            raise HTTPException(429, f"Troppi tentativi: riprova tra {max(1, wait // 60)} min")


def _record_failure(keys):
    now = time.monotonic()
    for k in keys:
        _failures.setdefault(k, []).append(now)


# ─── Middleware ──────────────────────────────────────────────────────────────

def _is_public(method: str, path: str) -> bool:
    if path.startswith("/static/") or path in _PUBLIC_PATHS:
        return True
    return any(method == m and rx.match(path) for m, rx in _EXTERNAL_ROUTES)


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if _is_public(request.method, path):
        return await call_next(request)
    user = session_user(request.cookies.get(SESSION_COOKIE))
    if user is None:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Accesso richiesto"}, status_code=401)
        return RedirectResponse("/login", status_code=303)
    request.state.user = user
    return await call_next(request)


def current_user(request: Request):
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Accesso richiesto")
    return user


def require_role(*roles):
    """Dipendenza FastAPI: consente l'accesso solo agli utenti con uno dei ruoli indicati."""
    def dep(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "Permesso negato")
        return user
    return dep


# ─── Endpoint ────────────────────────────────────────────────────────────────

router = APIRouter()


class LoginRequest(BaseModel):
    username: str = Field(max_length=40)
    password: str = Field(max_length=256)


class SetupRequest(LoginRequest):
    pass


class UserCreate(BaseModel):
    username: str = Field(max_length=40)
    password: str = Field(max_length=256)
    role: str = "admin"


class UserUpdate(BaseModel):
    role: str | None = None
    enabled: bool | None = None
    password: str | None = Field(default=None, max_length=256)


class PasswordChange(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


_LOGIN_HTML = Path(__file__).resolve().parent / "static" / "login.html"


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(request: Request):
    if session_user(request.cookies.get(SESSION_COOKIE)) is not None:
        return RedirectResponse("/", status_code=303)
    return HTMLResponse(_LOGIN_HTML.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})


@router.get("/api/auth/status")
async def auth_status(request: Request):
    user = session_user(request.cookies.get(SESSION_COOKIE))
    return {"authenticated": user is not None, "needs_setup": count_users() == 0,
            "user": public_user(user) if user else None}


@router.post("/api/auth/setup")
async def auth_setup(req: SetupRequest, request: Request):
    """Primo avvio: crea l'amministratore. Possibile solo finché non esiste nessun utente."""
    if count_users() > 0:
        raise HTTPException(409, "La configurazione iniziale è già stata fatta")
    uid = await asyncio.to_thread(create_user, req.username.strip(), req.password, "admin")
    log.info(f"[auth] creato l'amministratore iniziale '{req.username.strip()}' da {_client_ip(request)}")
    resp = JSONResponse({"ok": True})
    _set_session_cookie(resp, request, create_session(uid))
    return resp


@router.post("/api/auth/login")
async def auth_login(req: LoginRequest, request: Request):
    username = req.username.strip()
    keys = ["ip:" + _client_ip(request), "user:" + username.lower()]
    _check_rate(keys)
    with device_db() as db:
        row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    ok = await asyncio.to_thread(verify_password, req.password, row["password_hash"] if row else _DUMMY_HASH)
    if not row or not ok or not row["enabled"]:
        _record_failure(keys)
        log.warning(f"[auth] accesso fallito per '{username}' da {_client_ip(request)}")
        raise HTTPException(401, "Nome utente o password errati")
    for k in keys:
        _failures.pop(k, None)
    log.info(f"[auth] accesso di '{row['username']}' da {_client_ip(request)}")
    resp = JSONResponse({"ok": True, "user": public_user(row)})
    _set_session_cookie(resp, request, create_session(row["id"]))
    return resp


@router.post("/api/auth/logout")
async def auth_logout(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with device_db() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),)); db.commit()
        _session_cache.pop(_token_hash(token), None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@router.get("/api/auth/me")
async def auth_me(user=Depends(current_user)):
    return {"user": public_user(user), "roles": ROLES}


@router.put("/api/auth/me/password")
async def change_my_password(req: PasswordChange, request: Request, user=Depends(current_user)):
    if not await asyncio.to_thread(verify_password, req.current, user["password_hash"]):
        raise HTTPException(400, "La password attuale non è corretta")
    _validate_password(req.new)
    new_hash = await asyncio.to_thread(hash_password, req.new)
    with device_db() as db:
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (new_hash, user["id"])); db.commit()
    # Le altre sessioni dello stesso utente vengono chiuse; quella corrente resta attiva.
    delete_sessions(user["id"], keep_token=request.cookies.get(SESSION_COOKIE))
    return {"ok": True}


@router.get("/api/users")
async def list_users(_=Depends(require_role("admin"))):
    with device_db() as db:
        rows = db.execute("SELECT * FROM users ORDER BY username COLLATE NOCASE").fetchall()
    return {"users": [public_user(r) for r in rows], "roles": ROLES}


@router.post("/api/users")
async def add_user(req: UserCreate, admin=Depends(require_role("admin"))):
    uid = await asyncio.to_thread(create_user, req.username.strip(), req.password, req.role)
    log.info(f"[auth] '{admin['username']}' ha creato l'utente '{req.username.strip()}' ({req.role})")
    with device_db() as db:
        return public_user(_get_user(db, uid))


@router.put("/api/users/{user_id}")
async def update_user(user_id: int, req: UserUpdate, request: Request, admin=Depends(require_role("admin"))):
    new_hash = None
    if req.password:
        _validate_password(req.password)
        new_hash = await asyncio.to_thread(hash_password, req.password)
    with device_db() as db:
        row = _get_user(db, user_id)
        role = row["role"] if req.role is None else req.role
        enabled = bool(row["enabled"]) if req.enabled is None else req.enabled
        _validate_role(role)
        if row["role"] == "admin" and row["enabled"] and (role != "admin" or not enabled) \
                and _other_active_admins(db, user_id) == 0:
            raise HTTPException(400, "Deve restare almeno un amministratore attivo")
        if user_id == admin["id"] and not enabled:
            raise HTTPException(400, "Non puoi disattivare il tuo utente")
        db.execute("UPDATE users SET role=?, enabled=? WHERE id=?", (role, int(enabled), user_id))
        if new_hash:
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (new_hash, user_id))
        db.commit()
        row = _get_user(db, user_id)
    _forget_sessions()
    if req.password or not enabled:
        # Nuova password o utente disattivato: si chiudono le sue sessioni (tranne la propria corrente).
        delete_sessions(user_id, keep_token=request.cookies.get(SESSION_COOKIE) if user_id == admin["id"] else None)
    log.info(f"[auth] '{admin['username']}' ha modificato l'utente '{row['username']}'")
    return public_user(row)


@router.delete("/api/users/{user_id}")
async def delete_user(user_id: int, admin=Depends(require_role("admin"))):
    if user_id == admin["id"]:
        raise HTTPException(400, "Non puoi eliminare il tuo utente")
    with device_db() as db:
        row = _get_user(db, user_id)
        if row["role"] == "admin" and row["enabled"] and _other_active_admins(db, user_id) == 0:
            raise HTTPException(400, "Deve restare almeno un amministratore attivo")
        db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM users WHERE id=?", (user_id,))
        db.commit()
    _forget_sessions()
    log.info(f"[auth] '{admin['username']}' ha eliminato l'utente '{row['username']}'")
    return {"ok": True}
