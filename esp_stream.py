"""Processo di invio dei frame alle board ESPHome (API nativa, porta 6053).

Lo avvia e lo comanda esp_client.py (lì ci sono il motivo e il formato dei messaggi); non si importa da core.py.
`EspSession` tiene il collegamento con una board e il ritmo dell'animazione in onda."""

import asyncio, logging, os, pickle, signal, struct, sys, time
from collections import deque

import aioesphomeapi

log = logging.getLogger("pixelanim")

STREAM_SERVICE = os.getenv("STREAM_SERVICE") or "mostra_frame"
COLOR_SERVICE = os.getenv("COLOR_SERVICE") or "mostra_frame_colore"
STOP_SERVICE = os.getenv("STOP_SERVICE") or "ferma_stream"
# Attesa massima della conferma di un frame (solo con la conferma di ricezione attiva).
ACK_TIMEOUT = float(os.getenv("ACK_TIMEOUT") or 2.0)
OPEN_TIMEOUT = 15.0
CLOSE_TIMEOUT = 3.0


class BoardRejected(Exception):
    """La board ha ricevuto il frame ma l'ha rifiutato: il collegamento è a posto."""


def esp_error(exc):
    if isinstance(exc, (aioesphomeapi.InvalidAuthAPIError, aioesphomeapi.InvalidEncryptionKeyAPIError,
                        aioesphomeapi.RequiresEncryptionAPIError)):
        return "Chiave API errata"
    if isinstance(exc, (aioesphomeapi.ResolveAPIError, aioesphomeapi.SocketAPIError)):
        return "Dispositivo non raggiungibile"
    if isinstance(exc, asyncio.TimeoutError):
        return "La board non risponde"
    return str(exc) or exc.__class__.__name__


def overlay_frame(base, top, color):
    """Sovrappone un frame codificato a un altro: i pixel spenti di `top` sono trasparenti."""
    if color:                           # una cifra hex per pixel (indice della palette)
        return "".join(o if o != "0" else b for o, b in zip(top, base))
    return f"{int(base, 16) | int(top, 16):0{len(base)}x}"      # un bit per pixel


class EspSession:
    def __init__(self, ip, port, key, color=False, ack=False, on_event=None):
        self.ip, self.port, self.key, self.color = ip, int(port or 6053), key, bool(color)
        self.ack = bool(ack)            # conferma richiesta
        self.ack_supported = False      # l'azione sulla board sa rispondere?
        self.on_event = on_event or (lambda msg: None)
        self._cli = self._svc = self._stop_svc = None
        self._last_pal = None
        self._latest = None             # prossimo frame: se non parte in tempo viene sostituito
        self._wake = asyncio.Event()
        self._sender = self._player = None
        self._sent = self._dropped = self._acked = self._rejected = self._timeouts = 0
        self._rtts = deque(maxlen=100)  # ultimi tempi di risposta (ms)
        self._last_report = self._last_reject = 0.0
        self._logged = None             # ultimo errore scritto nel log, per non ripeterlo a ogni tentativo

    @property
    def ack_active(self):
        return self.ack and self.ack_supported

    # ── Collegamento ──

    async def _connect(self):
        await self._disconnect()
        cli = aioesphomeapi.APIClient(address=self.ip, port=self.port, password=None,
                                      noise_psk=self.key or None, client_info="pixelanim-broadcast")
        try:
            async with asyncio.timeout(OPEN_TIMEOUT):
                await cli.connect(login=True, log_errors=False)
                _, services = await cli.list_entities_services()
            want = COLOR_SERVICE if self.color else STREAM_SERVICE
            svc = next((s for s in services if s.name == want), None)
            if svc is None:
                raise RuntimeError(f"Servizio '{want}' non trovato sulla board")
        except BaseException:           # anche se annullato: la board ha pochi posti per i client
            await self._hang_up(cli)
            raise
        self._cli, self._svc = cli, svc
        self._stop_svc = next((s for s in services if s.name == STOP_SERVICE), None)
        self.ack_supported = int(getattr(svc, "supports_response", 0) or 0) != 0
        self._last_pal = None

    @staticmethod
    async def _hang_up(cli):
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await cli.disconnect()
        except Exception:
            try:
                await cli.disconnect(force=True)
            except Exception:
                pass

    async def _disconnect(self):
        cli, self._cli, self._svc, self._stop_svc = self._cli, None, None, None
        if cli is not None:
            await self._hang_up(cli)

    async def open(self):
        await self._connect()
        self._sender = asyncio.create_task(self._send_loop())

    async def close(self, restore=True):
        """`restore`: la board torna all'effetto che aveva prima della trasmissione."""
        self.stop()
        sender, self._sender = self._sender, None
        if sender is not None:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        if restore and self._cli is not None and self._stop_svc is not None:
            try:
                await self._cli.execute_service(self._stop_svc, {})
            except Exception:
                pass
        await self._disconnect()

    # ── Riproduzione ──

    def play(self, msg):
        """Mette in onda un messaggio play (un colore) o cplay (palette), al posto di quello corrente."""
        if msg["type"] == "cplay":
            pal = msg["pal"].lower()
            items = [{"hex_data": f, "palette": pal} for f in msg["frames"]]
        else:
            rgb = {"color_r": int(msg["r"]), "color_g": int(msg["g"]), "color_b": int(msg["b"])}
            items = [{"hex_data": f, **rgb} for f in msg["frames"]]
        self.stop()
        if items:
            fps = max(1, min(30, int(msg.get("fps") or 8)))
            loop = bool(msg.get("loop", True))
            self._player = asyncio.create_task(
                self._play_overlay(items, fps, loop, msg["ov"], msg["type"] == "cplay") if msg.get("ov")
                else self._play_loop(items, fps, loop))

    def stop(self):
        player, self._player = self._player, None
        if player is not None:
            player.cancel()

    async def _play_loop(self, items, fps, loop):
        period, due, i = 1.0 / fps, time.monotonic(), 0
        while True:
            if self._latest is not None:
                self._dropped += 1
            self._latest = items[i]
            self._wake.set()
            i += 1
            if i >= len(items):
                if not loop:
                    return
                i = 0
            due += period
            await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def _play_overlay(self, items, fps, loop, ov, color):
        """Come _play_loop, ma con l'overlay del palinsesto sopra. L'overlay ha un ritmo suo, legato agli istanti
        assoluti `t0` e `end` (time.monotonic, comune ai processi): prosegue senza salti tra un messaggio e
        l'altro e a `end` sparisce da solo."""
        frames, ov_fps, t0, end = ov["frames"], max(1, ov["fps"]), ov["t0"], ov["end"]
        start = due = time.monotonic()
        n, m = len(items), len(frames)
        while True:
            i = int((due - start) * fps + 1e-3)
            last = not loop and i >= n - 1
            data = items[min(i, n - 1) if not loop else i % n]
            visible = end is None or due < end
            if visible:
                top = frames[int(max(0.0, due - t0) * ov_fps + 1e-3) % m]
                data = {**data, "hex_data": overlay_frame(data["hex_data"], top, color)}
            if self._latest is not None:
                self._dropped += 1
            self._latest = data
            self._wake.set()
            if last and not visible:
                return
            rate = fps if not visible or m == 1 else ov_fps if n == 1 else max(fps, ov_fps)
            due += 1.0 / rate
            if visible and end is not None:
                due = min(due, end)
            await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def _send_frame(self, data):
        if self._cli is None:
            await self._connect()
        pal = data.get("palette")
        if pal is not None and pal == self._last_pal:
            data = {**data, "palette": ""}          # la palette viaggia solo quando cambia
        if self.ack_active:
            t0 = time.monotonic()
            resp = await self._cli.execute_service(self._svc, data, return_response=False, timeout=ACK_TIMEOUT)
            rtt = (time.monotonic() - t0) * 1000.0
            if resp is not None and not resp.success:
                raise BoardRejected(resp.error_message or "motivo non indicato")
            self._acked += 1
            self._rtts.append(rtt)
        else:
            await self._cli.execute_service(self._svc, data)
        self._sent += 1
        self._last_pal = pal                        # solo a frame accettato: altrimenti si rimanda

    async def _send_loop(self):
        while True:
            await self._wake.wait()
            self._wake.clear()
            data, self._latest = self._latest, None
            if data is None:
                continue
            try:
                await self._send_frame(data)
                if self._logged:
                    log.info(f"[stream] {self.ip}: trasmissione ripresa")
                    self._logged = None
                now = time.monotonic()
                if now - self._last_report >= (0.5 if self.ack_active else 1.0):
                    self._last_report = now
                    self.on_event(self._report())
            except BoardRejected as exc:
                self._rejected += 1
                now = time.monotonic()
                if now - self._last_reject >= 1.0:  # al massimo un avviso al secondo
                    self._last_reject = now
                    self.on_event({"type": "error", "detail": f"La board ha rifiutato il frame: {exc}"})
            except Exception as exc:
                detail = esp_error(exc)
                if self._cli is None and detail in ("Dispositivo non raggiungibile", "La board non risponde"):
                    # Non si è lasciata ricollegare: Broadcast sospende il palinsesto e riprova più tardi
                    log.warning(f"[stream] {self.ip}: {detail}; invio sospeso")
                    self.on_event({"type": "offline", "detail": detail})
                    self.stop()
                    return
                if self._cli is not None and isinstance(exc, asyncio.TimeoutError):
                    self._timeouts += 1
                    detail = f"La board non ha confermato entro {ACK_TIMEOUT:g} s"
                if detail != self._logged:
                    self._logged = detail
                    log.warning(f"[stream] {self.ip}: {detail}; mi ricollego")
                self.on_event({"type": "error", "detail": detail})
                await self._disconnect()            # si riapre al frame successivo
                await asyncio.sleep(1)

    def _report(self):
        msg = {"type": "sent", "n": self._sent, "dropped": self._dropped}
        if self.ack_active and self._rtts:
            r = sorted(self._rtts)
            msg.update(acked=self._acked, rejected=self._rejected, timeouts=self._timeouts,
                       rtt_avg=round(sum(r) / len(r), 1), rtt_p95=round(r[int(0.95 * (len(r) - 1))], 1),
                       rtt_max=round(r[-1], 1))
        return msg


# ─── Processo ────────────────────────────────────────────────────────────────

async def main(out):
    def emit(sid, op, data=None):
        raw = pickle.dumps((sid, op, data), protocol=pickle.HIGHEST_PROTOCOL)
        try:
            out.write(struct.pack(">I", len(raw)) + raw)
            out.flush()
        except OSError:
            pass                        # Broadcast non c'è più: sta per finire anche l'ingresso

    class Forward(logging.Handler):     # i messaggi finiscono nel log di Broadcast
        def emit(self, record):
            emit(0, "log", (record.levelno, record.getMessage()))

    log.addHandler(Forward())
    log.setLevel(logging.INFO)
    log.propagate = False
    sessions, tasks = {}, {}

    async def open_session(sid, params):
        session = EspSession(**params, on_event=lambda msg: emit(sid, "event", msg))
        try:
            await session.open()
        except Exception as exc:
            emit(sid, "failed", esp_error(exc))
            return
        sessions[sid] = session
        emit(sid, "ready", session.ack_active)

    async def close_session(sid, restore):
        opening = tasks.pop(sid, None)
        if opening is not None and not opening.done():
            opening.cancel()
            await asyncio.gather(opening, return_exceptions=True)
        session = sessions.pop(sid, None)
        if session is not None:
            await session.close(restore)
        emit(sid, "closed")

    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    closing = set()
    try:
        while True:
            size, = struct.unpack(">I", await reader.readexactly(4))
            sid, op, data = pickle.loads(await reader.readexactly(size))
            if op == "open":
                tasks[sid] = asyncio.create_task(open_session(sid, data))
            elif op == "close":
                task = asyncio.create_task(close_session(sid, data))
                closing.add(task)
                task.add_done_callback(closing.discard)
            elif sid in sessions:
                if op == "play":
                    sessions[sid].play(data)
                elif op == "stop":
                    sessions[sid].stop()
    except asyncio.IncompleteReadError:
        pass                            # Broadcast si è fermato: le board tornano al loro effetto
    await asyncio.gather(*closing, *(close_session(sid, True) for sid in set(tasks) | set(sessions)),
                         return_exceptions=True)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_IGN)        # Ctrl+C: decide Broadcast, chiudendo l'ingresso
    protocol = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                       # un print di una libreria non deve finire in mezzo ai messaggi
    asyncio.run(main(protocol))
