"""Backup automatico del database verso un server FTP/FTPS o SFTP.

A ogni controllo si fa una copia consistente di devices.db (API di backup di SQLite) e se ne calcola
l'impronta sul contenuto (dump SQL), così i cambiamenti solo fisici del file non contano. Se l'impronta
è diversa da quella dell'ultimo invio riuscito, la copia viene caricata nella cartella remota con il
nome devices-AAAAMMGG-HHMMSS.db; poi si cancellano le copie più vecchie oltre il numero da tenere.

Le impostazioni stanno nella tabella settings (chiave «backup»); lo stato (ultima impronta inviata,
orari, ultimo errore) in un file a parte, backup-state.json, perché scriverlo nel database lo farebbe
risultare cambiato a ogni controllo. Le credenziali (credentials.json) non fanno parte del backup."""
import asyncio, ftplib, hashlib, io, json, logging, os, posixpath, re, socket, sqlite3, ssl, tempfile, threading, time
from base64 import b64encode
from pathlib import Path

import credentials as cred_store
from database import DEVICES_DB, device_db

log = logging.getLogger("pixelanim.backup")   # stessi file e console del log principale

STATE_FILE = Path(DEVICES_DB).parent / "backup-state.json"
DEFAULTS = {"cred": 0, "interval": 60, "folder": "", "keep": 14}
INTERVALS = (5, 15, 30, 60, 180, 360, 720, 1440)          # minuti proposti nell'interfaccia
NAME_RE = re.compile(r"^devices-\d{8}-\d{6}\.db$")
TIMEOUT = 30
_RUN_LOCK = threading.Lock()
_state = None


class BackupError(Exception):
    pass


# ─── Impostazioni e stato ──────────────────────────────────────────────────────

def get_settings():
    with device_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='backup'").fetchone()
    try:
        data = json.loads(row["value"]) if row else {}
    except ValueError:
        data = {}
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}


def save_settings(data):
    cred = int(data.get("cred") or 0)
    if cred:
        c = cred_store.get_credential(cred)
        if c is None or c.get("type") not in cred_store.FILE_TYPES:
            raise BackupError("Scegli una credenziale di tipo FTP o SFTP")
    interval = int(data.get("interval") or DEFAULTS["interval"])
    if not 5 <= interval <= 10080:
        raise BackupError("Intervallo non valido (da 5 minuti a 7 giorni)")
    folder = str(data.get("folder") or "").strip().replace("\\", "/")
    if len(folder) > 200 or any(ch in folder for ch in "\r\n\0"):
        raise BackupError("Cartella remota non valida")
    keep = int(data.get("keep") if data.get("keep") is not None else DEFAULTS["keep"])
    if not 0 <= keep <= 1000:
        raise BackupError("Numero di copie non valido (da 0 a 1000)")
    clean = {"cred": cred, "interval": interval, "folder": folder, "keep": keep}
    with device_db() as db:
        db.execute("INSERT INTO settings(key,value) VALUES('backup',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(clean),))
        db.commit()
    return clean


def _load_state():
    global _state
    if _state is None:
        try:
            _state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _state = {}
    return _state


def _save_state(**changes):
    st = _load_state()
    st.update(changes)
    try:
        tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
        tmp.write_text(json.dumps(st), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except OSError as exc:
        log.warning(f"backup: stato non salvato: {exc}")


def status():
    st = _load_state()
    return {"last_check": st.get("last_check", 0), "last_upload": st.get("last_upload", 0),
            "last_file": st.get("last_file", ""), "last_error": st.get("last_error", ""),
            "last_error_at": st.get("last_error_at", 0), "running": _RUN_LOCK.locked()}


# ─── Copia del database ────────────────────────────────────────────────────────

def _snapshot(dest):
    """Copia consistente del database in dest; restituisce l'impronta del contenuto."""
    src = sqlite3.connect(DEVICES_DB, timeout=30)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
            h = hashlib.sha256()
            for line in out.iterdump():
                h.update(line.encode("utf-8", "surrogatepass"))
                h.update(b"\n")
            return h.hexdigest()
        finally:
            out.close()
    finally:
        src.close()


# ─── Trasferimento ─────────────────────────────────────────────────────────────

def _host_port(c, default):
    url = c.get("url", "")
    m = re.match(r"^(.*?)(?::(\d+))?$", url)
    host = m.group(1).strip("[]")
    return host, int(m.group(2) or default)


class _FTP:
    def __init__(self, c):
        host, port = _host_port(c, 21)
        try:
            if c.get("ftps"):
                ctx = ssl.create_default_context()
                if not c.get("verify_tls", True):
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                self.ftp = ftplib.FTP_TLS(context=ctx, timeout=TIMEOUT)
            else:
                self.ftp = ftplib.FTP(timeout=TIMEOUT)
            self.ftp.connect(host, port)
            self.ftp.login(c.get("username", ""), c.get("secret", ""))
            if c.get("ftps"):
                self.ftp.prot_p()                       # anche i dati passano cifrati
        except ftplib.error_perm as exc:
            raise BackupError(f"Accesso rifiutato dal server FTP: {exc}")
        except ssl.SSLCertVerificationError as exc:
            raise BackupError(f"Certificato del server non valido: {exc.verify_message}")

    def where(self):
        return self.ftp.pwd()

    def chdir(self, folder):
        if folder.startswith("/"):
            self.ftp.cwd("/")
        for part in [p for p in folder.split("/") if p]:
            try:
                self.ftp.cwd(part)
            except ftplib.error_perm:
                self.ftp.mkd(part)
                self.ftp.cwd(part)

    def put(self, local, name):
        with open(local, "rb") as fh:
            self.ftp.storbinary(f"STOR {name}.part", fh)
        try:
            self.ftp.delete(name)
        except ftplib.error_perm:
            pass
        self.ftp.rename(f"{name}.part", name)

    def names(self):
        try:
            return [posixpath.basename(n) for n in self.ftp.nlst()]
        except ftplib.error_perm:                     # cartella vuota su alcuni server
            return []

    def remove(self, name):
        self.ftp.delete(name)

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            self.ftp.close()


def _load_key(text, passphrase):
    import paramiko
    errors = []
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase or None)
        except paramiko.PasswordRequiredException:
            raise BackupError("La chiave privata è protetta: scrivi la passphrase nel campo della password")
        except Exception as exc:
            errors.append(exc)
    if any("checkints" in str(e) or "decrypt" in str(e).lower() for e in errors):
        raise BackupError("Passphrase della chiave privata errata")
    raise BackupError("Chiave privata non riconosciuta (supportate Ed25519, ECDSA e RSA)")


def fingerprint(key):
    """Impronta come la mostra OpenSSH: SHA256:… (base64 senza «=»)."""
    return "SHA256:" + b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class _SFTP:
    def __init__(self, c):
        try:
            import paramiko
        except ImportError:
            raise BackupError("Supporto SFTP non installato (manca paramiko)")
        host, port = _host_port(c, 22)
        pkey = _load_key(c["private_key"], c.get("secret")) if c.get("private_key") else None
        try:
            sock = socket.create_connection((host, port), timeout=TIMEOUT)
        except OSError as exc:
            raise BackupError(f"Server non raggiungibile: {exc}")
        self.transport = paramiko.Transport(sock)
        try:
            self.transport.banner_timeout = self.transport.auth_timeout = TIMEOUT
            self.transport.start_client(timeout=TIMEOUT)
            fp = fingerprint(self.transport.get_remote_server_key())
            self.new_host_key = None
            if not c.get("host_key"):
                self.new_host_key = fp                 # primo collegamento: l'impronta viene memorizzata
            elif c["host_key"] != fp:
                raise BackupError(f"L'impronta del server è cambiata ({fp}): se è giusto, aggiornala nella credenziale")
            if pkey is not None:
                self.transport.auth_publickey(c.get("username", ""), pkey)
            else:
                self.transport.auth_password(c.get("username", ""), c.get("secret", ""))
            self.sftp = paramiko.SFTPClient.from_transport(self.transport)
            self.sftp.get_channel().settimeout(TIMEOUT)
        except paramiko.AuthenticationException:
            self.transport.close()
            raise BackupError("Accesso rifiutato dal server SFTP (utente, password o chiave)")
        except BackupError:
            self.transport.close()
            raise
        except Exception:
            self.transport.close()
            raise
        if self.new_host_key and c.get("id"):
            cred_store.set_host_key(c["id"], self.new_host_key)

    def where(self):
        return self.sftp.normalize(".")

    def chdir(self, folder):
        if folder.startswith("/"):
            self.sftp.chdir("/")
        for part in [p for p in folder.split("/") if p]:
            try:
                self.sftp.chdir(part)
            except IOError:
                self.sftp.mkdir(part)
                self.sftp.chdir(part)

    def put(self, local, name):
        self.sftp.put(local, name + ".part")
        try:
            self.sftp.posix_rename(name + ".part", name)
        except IOError:
            try:
                self.sftp.remove(name)
            except IOError:
                pass
            self.sftp.rename(name + ".part", name)

    def names(self):
        return self.sftp.listdir()

    def remove(self, name):
        self.sftp.remove(name)

    def close(self):
        self.transport.close()


def _connect(c):
    if c is None:
        raise BackupError("La credenziale del backup non esiste più")
    if c.get("type") == "ftp":
        return _FTP(c)
    if c.get("type") == "sftp":
        return _SFTP(c)
    raise BackupError("La credenziale del backup non è di tipo FTP o SFTP")


def _friendly(exc):
    if isinstance(exc, BackupError):
        return str(exc)
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "Tempo scaduto nel collegamento al server"
    if isinstance(exc, socket.gaierror):
        return "Server sconosciuto (nome non risolto)"
    if isinstance(exc, ConnectionRefusedError):
        return "Collegamento rifiutato dal server (porta chiusa?)"
    if isinstance(exc, ftplib.Error):
        return f"Errore FTP: {exc}"
    if isinstance(exc, ssl.SSLError):
        return f"Errore TLS: {exc.reason or exc}"
    return f"{type(exc).__name__}: {exc}"


def test_credential(c):
    """Prova di collegamento per il pannello delle credenziali."""
    try:
        conn = _connect(c)
    except Exception as exc:
        return {"ok": False, "message": _friendly(exc)}
    try:
        where = conn.where()
        extra = ""
        if isinstance(conn, _SFTP) and conn.new_host_key:
            extra = f"; impronta del server memorizzata: {conn.new_host_key}"
        return {"ok": True, "message": f"Collegamento riuscito (cartella iniziale {where}){extra}"}
    except Exception as exc:
        return {"ok": False, "message": _friendly(exc)}
    finally:
        conn.close()


# ─── Esecuzione ────────────────────────────────────────────────────────────────

def run_once(force=False):
    """Controlla il database e, se è cambiato (o con force), lo invia. Restituisce lo stato."""
    if not _RUN_LOCK.acquire(blocking=False):
        raise BackupError("Un backup è già in corso")
    try:
        settings = get_settings()
        if not settings["cred"]:
            raise BackupError("Backup disattivato: scegli prima una destinazione")
        now = time.time()
        with tempfile.TemporaryDirectory(prefix="broadcast-backup-") as tmp:
            local = os.path.join(tmp, "devices.db")
            digest = _snapshot(local)
            dest = f"{settings['cred']}:{settings['folder']}"   # una destinazione nuova riceve subito la sua copia
            if not force and digest == _load_state().get("hash") and dest == _load_state().get("dest"):
                _save_state(last_check=now)
                return {**status(), "uploaded": False}
            name = time.strftime("devices-%Y%m%d-%H%M%S.db", time.localtime(now))
            try:
                conn = _connect(cred_store.get_credential(settings["cred"]))
                try:
                    if settings["folder"]:
                        conn.chdir(settings["folder"])
                    conn.put(local, name)
                    removed = 0
                    if settings["keep"]:
                        old = sorted(n for n in conn.names() if NAME_RE.match(n))
                        for n in old[:-settings["keep"]]:
                            try:
                                conn.remove(n)
                                removed += 1
                            except Exception as exc:
                                log.warning(f"backup: {n} non cancellato: {_friendly(exc)}")
                finally:
                    conn.close()
            except Exception as exc:
                msg = _friendly(exc)
                _save_state(last_check=now, last_error=msg, last_error_at=now)
                log.warning(f"backup non riuscito: {msg}")
                raise BackupError(msg)
            size = os.path.getsize(local)
        _save_state(last_check=now, last_upload=now, last_file=name, hash=digest, dest=dest, last_error="", last_error_at=0)
        log.info(f"backup inviato: {name} ({size / 1024:.0f} KB)" + (f", {removed} copie vecchie cancellate" if removed else ""))
        return {**status(), "uploaded": True}
    finally:
        _RUN_LOCK.release()


async def backup_loop():
    """Attività di fondo: ogni minuto guarda se è ora di controllare il database."""
    await asyncio.sleep(60)                     # niente backup durante l'avvio
    while True:
        try:
            settings = get_settings()
            st = _load_state()
            due = st.get("last_check", 0) + settings["interval"] * 60
            if settings["cred"] and time.time() >= due and not _RUN_LOCK.locked():
                try:
                    await asyncio.to_thread(run_once)
                except BackupError:
                    pass                          # già nel log e nello stato
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(f"backup: errore nel controllo: {exc}")
        await asyncio.sleep(60)
