"""Lato Broadcast dell'invio alle board: parla con il processo separato di esp_stream.py.

L'invio sta in un processo suo perché i frame partano a tempo: letture del database, render e transizioni
fermano il processo principale per decine di millisecondi, e sulla board si vedrebbero come scatti.

Il processo è uno solo per tutte le board, parte alla prima connessione e, se cade, riparte alla successiva.
I messaggi viaggiano sui pipe stdin/stdout: 4 byte di lunghezza, poi (id sessione, operazione, dati) in pickle."""

import asyncio, itertools, logging, pickle, struct, sys
from pathlib import Path

log = logging.getLogger("pixelanim")

OPEN_TIMEOUT = 20.0     # un po' più dei 15 s che si dà il processo di invio
CLOSE_TIMEOUT = 8.0


class StreamError(Exception):
    pass


class _StreamProcess:
    def __init__(self):
        self.proc = None
        self.sessions = {}
        self._reader = None
        self._lock = asyncio.Lock()

    async def ensure(self):
        async with self._lock:
            if self.proc is None or self.proc.returncode is not None or self._reader.done():
                if self.proc is not None:       # prima si chiudono le sessioni del processo caduto
                    if self.proc.returncode is None:
                        self.proc.kill()
                    await asyncio.gather(self._reader, return_exceptions=True)
                self.proc = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).with_name("esp_stream.py")),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
                self._reader = asyncio.create_task(self._read(self.proc))
                log.info(f"[stream] processo di invio avviato (pid {self.proc.pid})")

    def send(self, sid, op, data=None):
        raw = pickle.dumps((sid, op, data), protocol=pickle.HIGHEST_PROTOCOL)
        try:
            self.proc.stdin.write(struct.pack(">I", len(raw)) + raw)
        except Exception as exc:
            raise StreamError("Processo di invio non disponibile") from exc

    async def _read(self, proc):
        try:
            while True:
                size, = struct.unpack(">I", await proc.stdout.readexactly(4))
                sid, op, data = pickle.loads(await proc.stdout.readexactly(size))
                if op == "log":
                    log.log(*data)
                elif sid in self.sessions:
                    self.sessions[sid]._receive(op, data)
        except asyncio.IncompleteReadError:
            pass
        finally:
            lost, self.sessions = self.sessions, {}
            if lost:
                log.error(f"[stream] processo di invio terminato: {len(lost)} board da ricollegare")
            for session in lost.values():
                session._receive("lost", "Processo di invio terminato")

    async def shutdown(self):
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        proc.stdin.close()              # fine dei messaggi: chiude i collegamenti ed esce
        try:
            await asyncio.wait_for(proc.wait(), CLOSE_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()


_process = None
_ids = itertools.count(1)


async def shutdown():
    if _process is not None:
        await _process.shutdown()


class StreamSession:
    """Una board nel processo di invio. `on_event` riceve gli eventi sent / error, `on_lost` la caduta del processo."""

    def __init__(self, ip, port, key, color=False, ack=False, on_event=None, on_lost=None):
        self._params = {"ip": ip, "port": port, "key": key, "color": color, "ack": ack}
        self._on_event, self._on_lost = on_event, on_lost
        self._sid = next(_ids)
        self._opened = self._closed = None
        self.ack_active = False

    def _receive(self, op, data):
        if op == "event":
            self._on_event(data)
            return
        for fut in (self._opened, self._closed):
            if fut is not None and not fut.done():
                fut.set_result((op, data))
        if op == "lost":
            self._on_lost(data)

    async def open(self):
        global _process
        if _process is None:
            _process = _StreamProcess()
        await _process.ensure()
        self._opened = asyncio.get_running_loop().create_future()
        _process.sessions[self._sid] = self
        try:
            _process.send(self._sid, "open", self._params)
            op, data = await asyncio.wait_for(self._opened, OPEN_TIMEOUT)
            if op != "ready":
                raise StreamError(data)
        except BaseException as exc:        # anche se annullata: la board non deve restare collegata
            if _process.sessions.pop(self._sid, None) is not None:
                try:
                    _process.send(self._sid, "close", True)
                except StreamError:
                    pass
            if isinstance(exc, asyncio.TimeoutError):
                raise StreamError("La board non risponde") from exc
            raise
        self.ack_active = bool(data)

    def play(self, msg):
        _process.send(self._sid, "play", msg)

    def stop(self):
        _process.send(self._sid, "stop")

    async def close(self, restore=True):
        if self._sid not in _process.sessions:
            return
        self._closed = asyncio.get_running_loop().create_future()
        try:
            _process.send(self._sid, "close", restore)
            await asyncio.wait_for(self._closed, CLOSE_TIMEOUT)
        except (StreamError, asyncio.TimeoutError):
            pass
        finally:
            _process.sessions.pop(self._sid, None)
