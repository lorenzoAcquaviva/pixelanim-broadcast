"""Credenziali per le fonti esterne (Home Assistant, API HTTP, database…).

Stanno in un file JSON a parte, accanto al database ma fuori da devices.db (che può finire in git o nei
backup): `credentials.json`, con permessi 600. Il segreto (token o password) non esce mai verso il
browser: l'elenco pubblico dice solo se è impostato."""
import json, os, re, threading, time
from pathlib import Path

from database import DEVICES_DB

CREDENTIALS_FILE = Path(DEVICES_DB).parent / "credentials.json"
CREDENTIAL_TYPES = {
    "homeassistant": "Home Assistant",
    "http": "API HTTP",
    "database": "Database",
    "other": "Altro",
}
MAX_CREDENTIALS = 100
_LOCK = threading.RLock()


class CredentialError(ValueError):
    pass


def _load():
    try:
        data = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise CredentialError("File delle credenziali illeggibile")
    return [c for c in data.get("credentials", []) if isinstance(c, dict) and isinstance(c.get("id"), int)]


def _save(items):
    CREDENTIALS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CREDENTIALS_FILE.with_name(CREDENTIALS_FILE.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"credentials": items}, fh, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CREDENTIALS_FILE)


def public(c):
    """Vista per il browser: tutto tranne il segreto."""
    return {"id": c["id"], "name": c.get("name", ""), "type": c.get("type", "other"),
            "url": c.get("url", ""), "username": c.get("username", ""), "header": c.get("header", ""),
            "verify_tls": c.get("verify_tls", True), "has_secret": bool(c.get("secret")),
            "updated_at": c.get("updated_at", 0)}


def list_credentials():
    with _LOCK:
        return [public(c) for c in _load()]


def get_credential(cred_id):
    """Credenziale completa (con il segreto): solo per l'uso lato server."""
    with _LOCK:
        return next((dict(c) for c in _load() if c["id"] == cred_id), None)


def _clean(data, old=None):
    name = str(data.get("name") or "").strip()
    if not 1 <= len(name) <= 60:
        raise CredentialError("Il nome deve avere da 1 a 60 caratteri")
    ctype = str(data.get("type") or "other")
    if ctype not in CREDENTIAL_TYPES:
        raise CredentialError("Tipo di credenziale non valido")
    url = str(data.get("url") or "").strip().rstrip("/") if ctype in ("homeassistant", "http") else str(data.get("url") or "").strip()
    if len(url) > 300:
        raise CredentialError("Indirizzo troppo lungo (massimo 300 caratteri)")
    if ctype in ("homeassistant", "http") and not re.match(r"^https?://[^\s/]+", url):
        raise CredentialError("L'indirizzo deve iniziare con http:// o https://")
    username = str(data.get("username") or "").strip()
    header = str(data.get("header") or "").strip()
    if len(username) > 120 or len(header) > 60:
        raise CredentialError("Utente o intestazione troppo lunghi")
    if header and not re.fullmatch(r"[A-Za-z0-9-]{1,60}", header):
        raise CredentialError("Nome dell'intestazione HTTP non valido")
    secret = data.get("secret")
    if secret is None or secret == "":
        secret = (old or {}).get("secret", "")      # vuoto in modifica: il segreto resta quello di prima
    secret = str(secret)
    if len(secret) > 4096:
        raise CredentialError("Segreto troppo lungo")
    if ctype == "homeassistant" and not secret:
        raise CredentialError("Serve il token di accesso di Home Assistant")
    return {"name": name, "type": ctype, "url": url, "username": username, "header": header,
            "verify_tls": data.get("verify_tls", True) is not False, "secret": secret}


def save_credential(data, cred_id=None):
    with _LOCK:
        items = _load()
        old = next((c for c in items if c["id"] == cred_id), None) if cred_id is not None else None
        if cred_id is not None and old is None:
            raise KeyError(cred_id)
        clean = _clean(data, old)
        if any(c.get("name", "").lower() == clean["name"].lower() and c["id"] != cred_id for c in items):
            raise CredentialError("Esiste già una credenziale con questo nome")
        clean["updated_at"] = time.time()
        if old is not None:
            old.update(clean)
            result = old
        else:
            if len(items) >= MAX_CREDENTIALS:
                raise CredentialError(f"Massimo {MAX_CREDENTIALS} credenziali")
            result = {"id": max((c["id"] for c in items), default=0) + 1, **clean}
            items.append(result)
        _save(items)
        return public(result)


def delete_credential(cred_id):
    with _LOCK:
        items = _load()
        left = [c for c in items if c["id"] != cred_id]
        if len(left) == len(items):
            return False
        _save(left)
        return True
