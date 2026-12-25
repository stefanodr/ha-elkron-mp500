from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

# Factory defaults of the plant code ("codice impianto", 8 digits) and of the
# technical code ("codice tecnico"). Both are asked in the configuration, so
# other installations can use their own. The HTTP bootstrap (clogin) enables the
# TCP service; the TCP startup commands receive one-byte acknowledgements.
DEFAULT_PLANT_ID = "55555555"
DEFAULT_TECH_CODE = "000000"
CMD_MODE_2 = {"cmd": 2}
CMD_MODE_3 = {"cmd": 3}
# After a logout the module needs a moment before it accepts the next login; a reload of
# the integration (options change) used to hit that and wait a minute (HTTP 404).
RELEASE_SETTLE = 3.0

# The IT500WEB is a small embedded server: it was seen to stop answering the
# /user/*.cgi pages (404) after many logins and to need a power cycle. After a
# failed bootstrap the integration therefore waits, with a growing delay, before
# trying again instead of repeating the login on every poll.
BACKOFF_FIRST = 60.0
BACKOFF_MAX = 900.0
# Seconds between TCP keepalives, as in the Hi-Connect capture.
KEEPALIVE_INTERVAL = 0.12
# The pause that frees the panel for the web page / app ends by itself.
DEFAULT_PAUSE_MINUTES = 15

CMD_START = bytes.fromhex("81 55 55 00 00 00 00 60 fe f6 03")


def _checksum(body: bytes) -> int:
    """16-bit two's complement of the byte sum (frame bytes after 0x81)."""
    return (-sum(body)) & 0xFFFF


ESCAPE = 0x11
FRAME_END = 0x03


def _stuff(data: bytes) -> bytes:
    """Escape the two values the panel never sends raw inside a frame.

    Between the leading 0x81 and the final 0x03, 0x03 travels as 11 03 and 0x11
    as 11 11 (reported on a panel with a non-default plant code).
    """
    out = bytearray()
    for byte in data:
        if byte in (FRAME_END, ESCAPE):
            out.append(ESCAPE)
        out.append(byte)
    return bytes(out)


def _plant_address(plant_id: str) -> bytes:
    """Bytes 1-2 of every frame: the first two BCD bytes of the plant code."""
    return bytes.fromhex(plant_id)[:2]


def build_session_frame(plant_id: str) -> bytes:
    """0x49 session frame. The plant code travels as 4 BCD bytes (8 digits).

    With the factory plant code 55555555 this is exactly the frame captured
    from Hi-Connect. For other plant codes the address and plant bytes follow
    the plant code and 0x03/0x11 are escaped; see ``_stuff``.
    """
    plant = bytes.fromhex(plant_id)
    body = plant[:2] + bytes.fromhex("00 00 07 00 49") + plant + bytes(3)
    return (
        b"\x81"
        + _stuff(plant[:2])
        + bytes.fromhex("00 00 07 00 49")
        + _stuff(plant)
        + bytes(3)
        + _stuff(_checksum(body).to_bytes(2, "big"))
        + b"\x03"
    )


def readdress_frame(template: bytes, plant_id: str) -> bytes:
    """Take a frame captured with the factory plant code and address it to another.

    Only the two address bytes and the checksum change; the rest of the frame
    (for arm/disarm, including its own 0x11) is sent exactly as captured.
    """
    address = _plant_address(plant_id)
    factory = bytes.fromhex(DEFAULT_PLANT_ID)[:2]
    checksum = int.from_bytes(template[-3:-1], "big")
    checksum = (checksum - (sum(address) - sum(factory))) & 0xFFFF
    return (
        b"\x81"
        + _stuff(address)
        + template[3:-3]
        + _stuff(checksum.to_bytes(2, "big"))
        + b"\x03"
    )


def valid_plant_id(value: str) -> bool:
    return bool(re.fullmatch(r"\d{8}", value or ""))


def valid_tech_code(value: str) -> bool:
    return bool(re.fullmatch(r"\d{4,8}", value or ""))


CMD_SESSION = build_session_frame(DEFAULT_PLANT_ID)
CMD_KEEPALIVE = bytes.fromhex("81 55 55 00 00 00 00 65 fe f1 03")

# State/command frames from the Hi-Connect capture (traffico_hi_connect.pcapng).
CMD_INPUTS = bytes.fromhex("81 55 55 00 00 00 00 84 fe d2 03")
CMD_GLOBAL_STATE = bytes.fromhex("81 55 55 00 00 00 00 80 fe d6 03")
# Arm/disarm: TCP command 0x11, answered by an event record (command 0x12).
# 16 bytes each.
# The payload 81 ff 00 xx 00 looks like a sector mask, but that is unverified.
CMD_ARM = bytes.fromhex("81 55 55 00 00 04 00 11 81 ff 00 ff 00 fc d3 03")
CMD_DISARM = bytes.fromhex("81 55 55 00 00 04 00 11 81 ff 00 00 00 fd d2 03")
RESP_EVENT = 0x12

# Global state payload (command 0x80): ff 00 = armed, 00 00 = disarmed.
STATE_ARMED = b"\xff\x00"
STATE_DISARMED = b"\x00\x00"


class ElkronProtocolError(Exception):
    """Raised when the IT500WEB protocol returns an unexpected frame."""


class ElkronBusyError(ElkronProtocolError):
    """The web server answered 503: someone else is using it. Retry later."""


class ElkronBackoffError(ElkronBusyError):
    """A new login is postponed after a recent failure (not an error by itself)."""


class ElkronPausedError(ElkronProtocolError):
    """The connection is paused on purpose, to leave the panel to the web page or the app."""


class ElkronRejectedError(ElkronProtocolError):
    """The web server answered but refused the command (result != ACK)."""

    def __init__(self, message: str, cookie_sent: bool = True) -> None:
        super().__init__(message)
        self.cookie_sent = cookie_sent


class ElkronNotFoundError(ElkronProtocolError):
    """HTTP 404: on /user/* the module answers so when it does not know our TRACKID cookie."""

    def __init__(self, message: str, cookie_sent: bool = True) -> None:
        super().__init__(message)
        self.cookie_sent = cookie_sent


class ElkronAuthError(ElkronProtocolError):
    """A login was refused (web user/password, or plant code/technical code)."""


_SENSOR_PREFIX = re.compile(r"^\s*Ingresso\s+\d+\s*-\s*", re.IGNORECASE)
_SECTOR_PREFIX = re.compile(r"^\s*Settore\s+\d+\s*-\s*", re.IGNORECASE)


async def fetch_structure(host: str, user: str, password: str, timeout: float = 8.0) -> dict:
    """Read input and sector names from the web API with one short login.

    Sequence seen in the browser capture: GET /sys/info.cgi (cookie), POST
    /user/login.cgi, GET /spweco/plantstructure.cgi, POST /user/logout.cgi.
    The 6-digit user code is not needed for this. The session lasts well
    under a second, so apps and Hi-Connect are not kept out.
    """
    base = f"http://{host}"
    jar = aiohttp.CookieJar(unsafe=True)
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(
        timeout=client_timeout,
        cookie_jar=jar,
        headers={"User-Agent": "Home Assistant Elkron MP500"},
    ) as http:

        async def call(method: str, path: str, payload: dict | None = None) -> dict:
            kwargs: dict = {}
            if payload is not None:
                kwargs = {
                    "data": json.dumps(payload, separators=(",", ":")),
                    "headers": {"Content-Type": "application/json; charset=utf-8"},
                }
            async with http.request(method, base + path, **kwargs) as response:
                status = response.status
                body = await response.text()
            if status == 503:
                raise ElkronBusyError(f"Web server occupato ({path})")
            if status != 200:
                raise ElkronProtocolError(f"HTTP {path}: stato {status}")
            try:
                result = json.loads(body)
            except (TypeError, json.JSONDecodeError) as err:
                raise ElkronProtocolError(f"Risposta non JSON da {path}") from err
            if result.get("result") != "ACK":
                if path == "/user/login.cgi":
                    raise ElkronAuthError("Utente o password del Web Server rifiutati")
                raise ElkronProtocolError(f"Comando rifiutato da {path}")
            return result

        await call("GET", "/sys/info.cgi")
        # The panel's web page sends md5(md5(password)) as 32 lowercase hex;
        # clear text is refused (checked against a browser capture).
        pwd_hash = hashlib.md5(
            hashlib.md5(password.encode("utf-8")).hexdigest().encode("ascii")
        ).hexdigest()
        await call("POST", "/user/login.cgi", {"user": user, "pwd": pwd_hash})
        try:
            result = await call("GET", "/spweco/plantstructure.cgi")
        finally:
            try:
                await call("POST", "/user/logout.cgi", {})
            except Exception as err:  # noqa: BLE001 - logout is best effort
                _LOGGER.debug("Logout web IT500WEB non riuscito: %r", err)

    data = result.get("data") or {}
    sensors = {
        str(item["NID"]): {
            "name": _SENSOR_PREFIX.sub("", item.get("NAME", "")).strip(),
            "sectors": [int(s) for s in item.get("PID", [])],
        }
        for item in data.get("cfgsensor", [])
    }
    sectors = {
        str(item["NID"]): _SECTOR_PREFIX.sub("", item.get("NAME", "")).strip()
        for item in data.get("cfgzone", [])
    }
    if not sensors:
        raise ElkronProtocolError("Struttura impianto vuota")
    return {"sensors": sensors, "sectors": sectors}


def password_hash(password: str) -> str:
    """What the web page sends: md5(md5(password)) as 32 lowercase hex."""
    return hashlib.md5(hashlib.md5(password.encode("utf-8")).hexdigest().encode("ascii")).hexdigest()


class ElkronCodeError(ElkronAuthError):
    """The user code (access.cgi) was refused."""


async def _web_user_call(http, base: str, method: str, path: str, payload: dict | None = None) -> dict:
    kwargs: dict = {}
    if payload is not None:
        kwargs = {
            "data": json.dumps(payload, separators=(",", ":")),
            "headers": {"Content-Type": "application/json; charset=utf-8"},
        }
    async with http.request(method, base + path, **kwargs) as response:
        status = response.status
        body = await response.text()
    if status == 503:
        raise ElkronBusyError(f"Web server occupato ({path})")
    if status != 200:
        raise ElkronProtocolError(f"HTTP {path}: stato {status}")
    try:
        result = json.loads(body)
    except (TypeError, json.JSONDecodeError) as err:
        raise ElkronProtocolError(f"Risposta non JSON da {path}") from err
    if result.get("result") != "ACK":
        if path == "/user/login.cgi":
            raise ElkronAuthError("Utente o password del Web Server rifiutati")
        if path == "/spweco/access.cgi":
            raise ElkronCodeError("Codice utente rifiutato")
        raise ElkronProtocolError(
            f"Comando rifiutato da {path}: {json.dumps(result.get('data', ''), ensure_ascii=False)[:120]}"
        )
    return result


async def _wait_idle(call, mode_wait: float) -> None:
    """Wait, without sending anything, until the module is back in idle mode.

    After the integration's own session the module stays in TCP service mode
    (sysmode 2) for a while; in the browser capture it was 1 (idle) and the web
    commands worked, while with sysmode 2 detailedstates and deactivate were
    refused.
    """
    waited = 0.0
    sysmode = None
    while True:
        info = await call("GET", "/sys/info.cgi")  # plain: the page adds ?_= only after login
        sysmode = (info.get("data") or {}).get("sysmode")
        if sysmode in (1, None) or waited >= mode_wait:
            break
        await asyncio.sleep(3.0)
        waited += 3.0
    if waited:
        _LOGGER.warning(
            "IT500WEB: modalità del modulo (sysmode) %s dopo %.0f s di attesa (1 = a riposo)",
            sysmode,
            waited,
        )


def _panel_time(date) -> str | None:
    """Panel clock of a list entry as ISO text (the clock may be wrong)."""
    try:
        return "20%02d-%02d-%02dT%02d:%02d:%02d" % (
            int(date["YR"]), int(date["MT"]), int(date["DAY"]),
            int(date["HR"]), int(date["MIN"]), int(date["SEC"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def parse_panel_entries(items) -> list[dict]:
    """Entries of getbreakings.cgi / getfailures.cgi, tolerant of missing keys.

    Format taken from the fields the web page lists: CAT (category: 1 tamper,
    2 alarm), DT (device type: 0 the panel, 1 an input), ID, NAME, CODE
    (description in the module's language), DATE (panel clock).
    """
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "categoria": item.get("CAT"),
                "tipo_dispositivo": item.get("DT"),
                "numero": item.get("ID"),
                "nome": str(item.get("NAME", "")).strip(),
                "descrizione": str(item.get("CODE", "")).strip(),
                "ora_centrale": _panel_time(item.get("DATE")),
            }
        )
    return out


async def web_panel_lists(
    host: str, user: str, pwd_hash: str, timeout: float = 10.0, mode_wait: float = 150.0
) -> dict:
    """One short user session: tamper, alarm memory and fault lists of the panel.

    globalstates.cgi has the A flag (alarm memory *or* tamper) and F (fault);
    only when they are set the lists getbreakings.cgi (category 1 tamper,
    2 alarm) and getfailures.cgi are read. No user code is needed. The states
    are fresh only once detailedstates.cgi answers, so that is read first.
    """
    base = f"http://{host}"
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout),
        cookie_jar=jar,
        headers={
            "User-Agent": "Home Assistant Elkron MP500",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": f"{base}/spweco_3/",
        },
    ) as http:

        async def call(method, path, payload=None):
            return await _web_user_call(http, base, method, path, payload)

        await _wait_idle(call, mode_wait)
        await call("POST", "/user/login.cgi", {"user": user, "pwd": pwd_hash})
        try:
            await call("GET", "/spweco/plantstructure.cgi")
            for attempt in range(6):
                try:
                    await call("GET", f"/spweco/detailedstates.cgi?_={int(time.time() * 1000)}")
                    break
                except ElkronProtocolError:
                    if attempt == 5:
                        # Go on: the lists are still read, possibly from stale states.
                        _LOGGER.debug("detailedstates.cgi sempre rifiutato: lettura delle liste comunque")
                        break
                    await asyncio.sleep(2.0)
            flags = (await call("GET", "/spweco/globalstates.cgi")).get("data") or {}
            breakings, failures = [], []
            if flags.get("A"):
                breakings = parse_panel_entries((await call("GET", "/spweco/getbreakings.cgi")).get("data"))
            if flags.get("F"):
                failures = parse_panel_entries((await call("GET", "/spweco/getfailures.cgi")).get("data"))
            return {
                "allarmi": [e for e in breakings if e["categoria"] == 2],
                "manomissioni": [e for e in breakings if e["categoria"] == 1],
                "guasti": failures,
                "flag_allarme": bool(flags.get("A")),
                "flag_guasto": bool(flags.get("F")),
            }
        finally:
            try:
                await call("POST", "/user/logout.cgi", {})
            except Exception as err:  # noqa: BLE001 - logout is best effort
                _LOGGER.debug("Logout web IT500WEB non riuscito: %r", err)


async def web_sectors(
    host: str,
    user: str,
    pwd_hash: str,
    code: str,
    action: str | None = None,
    zones: list[int] | None = None,
    timeout: float = 10.0,
    mode_wait: float = 150.0,
) -> tuple[list[int] | None, bool]:
    """One short user session on the Web Server: read (and optionally change) the sectors.

    Sequence seen in the 2026-12-07 browser capture: GET /sys/info.cgi, POST
    /user/login.cgi, POST /spweco/access.cgi {"code"} (user/info goes from
    authlevel 1 to 2), GET plantstructure.cgi, GET /spweco/detailedstates.cgi
    (``activezone`` = armed sectors), POST /spweco/activate.cgi or
    deactivate.cgi {"zone":[n,...]}, POST /user/logout.cgi.
    ``action`` is "activate", "deactivate", "check" or None (read only).
    Returns (armed sectors or None when the panel does not give them, command
    sent). The panel refused detailedstates on one installation even after the
    code was accepted: the session is then described in the log (WARNING) and
    the command is sent without the before/after check.
    """
    base = f"http://{host}"
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout),
        cookie_jar=jar,
        headers={
            "User-Agent": "Home Assistant Elkron MP500",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": f"{base}/spweco_3/",
        },
    ) as http:

        async def call(method, path, payload=None):
            return await _web_user_call(http, base, method, path, payload)

        def stamp() -> str:
            return f"?_={int(time.time() * 1000)}"

        async def describe_session() -> str:
            out = []
            for path in ("/user/info.cgi", "/sys/info.cgi"):
                try:
                    data = (await call("GET", path + stamp())).get("data") or {}
                    keep = {k: v for k, v in data.items() if k in ("authlevel", "userid", "username", "sesstate", "sysmode")}
                    out.append(f"{path}={keep}")
                except Exception as err:  # noqa: BLE001
                    out.append(f"{path}: {err!r}")
            return "; ".join(out)

        async def active() -> list[int] | None:
            """Armed sectors, or None when detailedstates stays refused.

            The panel may still be busy with the TCP service the integration has
            just closed, so ask a few times, a couple of seconds apart.
            """
            for attempt in range(6):
                try:
                    res = await call("GET", "/spweco/detailedstates.cgi" + stamp())
                    return sorted(int(z) for z in (res.get("data") or {}).get("activezone", []))
                except ElkronProtocolError as err:
                    if attempt < 5:
                        await asyncio.sleep(2.0)
                        continue
                    _LOGGER.warning(
                        "Il Web Server non fornisce i settori inseriti (%s). Sessione: %s",
                        err,
                        await describe_session(),
                    )
            return None

        await _wait_idle(call, mode_wait)
        await call("POST", "/user/login.cgi", {"user": user, "pwd": pwd_hash})
        try:
            await call("POST", "/spweco/access.cgi", {"code": code})
            await call("GET", "/spweco/plantstructure.cgi" + stamp())
            current = await active()
            want = set(zones or [])
            if action in (None, "check"):
                return current, False
            if current is not None:
                armed = set(current)
                if (action == "activate" and want <= armed) or (action == "deactivate" and not (want & armed)):
                    return current, False
            await call("POST", f"/spweco/{action}.cgi", {"zone": sorted(want, reverse=True)})
            if current is None:
                return None, True  # ACK from the panel; the state cannot be read back
            for _ in range(8):
                await asyncio.sleep(1.0)
                current = await active()
                armed = set(current or [])
                if (action == "activate" and want <= armed) or (action == "deactivate" and not (want & armed)):
                    return current, True
            raise ElkronProtocolError(f"Stato dei settori non confermato dopo {action}: {current}")
        finally:
            try:
                await call("POST", "/user/logout.cgi", {})
            except Exception as err:  # noqa: BLE001 - logout is best effort
                _LOGGER.debug("Logout web IT500WEB non riuscito: %r", err)


class ElkronTcpClient:
    """IT500WEB session: captured HTTP bootstrap followed by persistent TCP."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float = 8.0,
        plant_id: str = DEFAULT_PLANT_ID,
        tech_code: str = DEFAULT_TECH_CODE,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.auto_pause = False  # paused by the integration itself (web session), not by the user
        self._login = {"plantid": plant_id, "code": tech_code}
        self._session_frame = build_session_frame(plant_id)
        self._start = readdress_frame(CMD_START, plant_id)
        self._keepalive = readdress_frame(CMD_KEEPALIVE, plant_id)
        self._cmd_inputs = readdress_frame(CMD_INPUTS, plant_id)
        self._cmd_global_state = readdress_frame(CMD_GLOBAL_STATE, plant_id)
        self._cmd_arm = readdress_frame(CMD_ARM, plant_id)
        self._cmd_disarm = readdress_frame(CMD_DISARM, plant_id)
        self.model: str | None = None  # "cmodel" from /sys/info.cgi, e.g. "ELKRON - MP500/8"
        self._http: aiohttp.ClientSession | None = None
        self._refresh_task: asyncio.Task | None = None
        self._bootstrap_lock = asyncio.Lock()
        self._op_lock = asyncio.Lock()  # one poll or command at a time
        self._tcp_lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._keepalive_task: asyncio.Task | None = None
        self._started = False
        self.bootstraps = 0  # HTTP+TCP sessions opened since start (diagnostic)
        self._failures = 0  # consecutive failed bootstraps
        self.paused = False
        self.resume_at = 0.0  # time.monotonic() when a pause ends
        self.on_login = None  # called after every successful web login (counter)
        self.on_web_session = None  # called when a planned web session ends (its login is not "extra")
        self.on_trackid = None  # called with the session cookie after login and with None after logout
        self._retry_at = 0.0  # time.monotonic() before which no new login is tried
        self._cleanup_tasks: set[asyncio.Task] = set()

    @property
    def _base_url(self) -> str:
        return f"http://{self.host}"

    async def _http_request(self, path: str, payload: dict | None = None) -> dict:
        assert self._http is not None
        url = self._base_url + path
        sent = sorted(c.key for c in self._http.cookie_jar.filter_cookies(URL(url)).values())
        async with asyncio.timeout(self.timeout):
            if payload is None:
                async with self._http.get(url) as response:
                    body = await response.text()
            else:
                async with self._http.post(
                    url,
                    data=("" if not payload else json.dumps(payload, separators=(",", ":"))),
                    headers={"Content-Type": "application/json; charset=utf-8"},
                ) as response:
                    body = await response.text()
        # Cookie names only (never values): tells whether the module handed out its
        # TRACKID cookie and whether we sent one.
        _LOGGER.debug(
            "HTTP %s -> %s (cookie inviati: %s, cookie ricevuti: %s)",
            path, response.status, sent, sorted(response.cookies.keys()),
        )
        if response.status == 503:
            raise ElkronBusyError(f"Web server occupato ({path})")
        if response.status == 404:
            raise ElkronNotFoundError(f"HTTP {path}: stato 404", cookie_sent=bool(sent))
        if response.status != 200:
            raise ElkronProtocolError(f"HTTP {path}: stato {response.status}")
        try:
            result = json.loads(body)
        except (TypeError, json.JSONDecodeError) as err:
            raise ElkronProtocolError(f"Risposta HTTP non JSON da {path}") from err
        if result.get("result") != "ACK":
            raise ElkronRejectedError(
                f"Comando HTTP rifiutato da {path} (risposta: {body[:200]})",
                cookie_sent=bool(sent),
            )
        return result

    async def _ensure_http_session(self) -> None:
        if self._http is not None and not self._http.closed:
            return
        async with self._bootstrap_lock:
            if self._http is not None and not self._http.closed:
                return
            wait = self._retry_at - time.monotonic()
            if wait > 0:
                raise ElkronBackoffError(
                    f"Nuovo accesso alla centrale rimandato di {int(wait) + 1} s "
                    "dopo un errore (per non sovraccaricare il modulo)"
                )
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            self._http = aiohttp.ClientSession(
                timeout=timeout,
                cookie_jar=aiohttp.CookieJar(unsafe=True),
                headers={"User-Agent": "Home Assistant Elkron MP500"},
            )
            logged_in = False
            try:
                # This sequence is directly visible in the Hi-Connect capture: the TCP
                # listener is opened only after CLOGIN and the two mode calls.
                info = await self._http_request("/sys/info.cgi")
                self.model = (info.get("data") or {}).get("cmodel") or self.model
                # info.cgi needs no login and says whether somebody else is logged
                # in (sesstate -1: nobody). Do not even try to log in then.
                sesstate = (info.get("data") or {}).get("sesstate")
                if isinstance(sesstate, int) and sesstate != -1:
                    raise ElkronBusyError(
                        "Un altro accesso (pagina web, app o Hi-Connect) è aperto "
                        f"sulla centrale (sesstate {sesstate})"
                    )
                try:
                    login = await self._clogin()
                except ElkronRejectedError as err:
                    raise ElkronAuthError(
                        "Accesso locale rifiutato dalla centrale: codici errati oppure un altro "
                        f"accesso (pagina web, app o Hi-Connect) è aperto in questo momento ({err})"
                    ) from err
                if login.get("data", {}).get("authlevel", 0) <= 0:
                    raise ElkronAuthError(f"Accesso locale senza permessi (risposta: {login.get('data')})")
                logged_in = True
                await self._http_request("/sys/mode.cgi", CMD_MODE_2)
                await self._http_request("/sys/info.cgi")
                await self._http_request("/sys/mode.cgi", CMD_MODE_3)
                await self._http_request("/sys/info.cgi")
            except asyncio.CancelledError:
                # Home Assistant stopped or reloaded while the login was in progress:
                # leave the panel anyway (a login left open blocks everybody for ~2 min).
                self._spawn_cleanup(logged_in)
                raise
            except Exception as err:
                if isinstance(err, ElkronBusyError) and not logged_in:
                    # Somebody else is using the panel: just wait, no penalty.
                    await self._http.close()
                    self._http = None
                    raise
                if logged_in:
                    # The panel keeps a web login for about two minutes after the
                    # last request: leaving it would make every next login fail.
                    await self._release_http_session(reset_mode=True)
                else:
                    await self._http.close()
                    self._http = None
                self._failures += 1
                delay = min(BACKOFF_FIRST * 2 ** (self._failures - 1), BACKOFF_MAX)
                self._retry_at = time.monotonic() + delay
                _LOGGER.warning(
                    "Accesso a IT500WEB non riuscito (%s); nuovo tentativo tra %d s",
                    err,
                    delay,
                )
                raise
            self._failures = 0
            self._retry_at = 0.0
            self.bootstraps += 1
            _LOGGER.info("Sessione IT500WEB aperta (n. %s)", self.bootstraps)
            if self.on_login is not None:
                try:
                    self.on_login()
                except Exception:  # noqa: BLE001 - the counter must never break the login
                    _LOGGER.debug("Contatore login non aggiornato", exc_info=True)
            self._notify_trackid()
            self._refresh_task = asyncio.create_task(self._refresh_http_session())

    def _notify_trackid(self, value=...) -> None:
        """Tell the owner which session cookie is open (None: it was closed cleanly)."""
        if self.on_trackid is None:
            return
        try:
            if value is ...:
                morsel = self._http.cookie_jar.filter_cookies(URL(self._base_url)).get("TRACKID")
                value = morsel.value if morsel else None
            self.on_trackid(value)
        except Exception:  # noqa: BLE001 - bookkeeping must never break the connection
            _LOGGER.debug("Cookie di sessione non registrato", exc_info=True)

    async def release_stale_session(self, trackid: str) -> None:
        """Log out a session of ours that a hard kill left open (the panel keeps it ~2 minutes).

        Best effort: the cookie may be long expired, in which case the module just refuses.
        """
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            cookie_jar=aiohttp.CookieJar(unsafe=True),
            headers={"User-Agent": "Home Assistant Elkron MP500"},
        ) as http:
            http.cookie_jar.update_cookies({"TRACKID": trackid}, URL(self._base_url))
            try:
                async with asyncio.timeout(self.timeout):
                    async with http.post(
                        self._base_url + "/user/logout.cgi",
                        data="",
                        headers={"Content-Type": "application/json; charset=utf-8"},
                    ) as response:
                        await response.read()
                _LOGGER.info("Sessione IT500WEB rimasta aperta (chiusura brusca) chiusa: stato %s", response.status)
            except Exception as err:  # noqa: BLE001 - best effort
                _LOGGER.debug("Chiusura della sessione rimasta aperta non riuscita: %r", err)
        await asyncio.sleep(RELEASE_SETTLE)

    async def _fresh_http_session(self) -> None:
        """Throw the cookie away and ask the module for a new TRACKID (cookie-less /sys/info.cgi)."""
        if self._http is not None and not self._http.closed:
            await self._http.close()
        self._http = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            cookie_jar=aiohttp.CookieJar(unsafe=True),
            headers={"User-Agent": "Home Assistant Elkron MP500"},
        )
        await self._http_request("/sys/info.cgi")

    async def _clogin(self) -> dict:
        """CLOGIN, with one retry on a brand-new cookie when the cookie is the likely culprit.

        On some modules a login without a known TRACKID cookie is answered 404, or NAK
        when no cookie was sent at all; a cookie-less GET /sys/info.cgi hands out a fresh
        one (issue #1). A NAK that did carry a cookie means wrong codes: no retry, so a
        wrong code is never tried twice.
        """
        try:
            return await self._http_request("/user/clogin.cgi", self._login)
        except (ElkronNotFoundError, ElkronRejectedError) as err:
            if isinstance(err, ElkronRejectedError) and err.cookie_sent:
                raise
            _LOGGER.info(
                "CLOGIN rifiutato senza un cookie valido (%s): richiedo un cookie nuovo e riprovo una volta", err
            )
            await self._fresh_http_session()
            return await self._http_request("/user/clogin.cgi", self._login)

    def _spawn_cleanup(self, logged_in: bool) -> None:
        """Log out in a task that survives the cancellation of the caller."""

        async def cleanup() -> None:
            if logged_in:
                await self._teardown()
            else:
                await self._close_tcp()
                if self._http is not None and not self._http.closed:
                    await self._http.close()
                self._http = None

        task = asyncio.ensure_future(cleanup())
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def _stop_http_refresh(self) -> None:
        task, self._refresh_task = self._refresh_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _release_http_session(self, reset_mode: bool = False) -> None:
        """Log out. With reset_mode, first leave the TCP service mode like Hi-Connect."""
        await self._stop_http_refresh()
        if self._http is not None and not self._http.closed:
            if reset_mode:
                try:
                    await self._http_request("/sys/mode.cgi", CMD_MODE_2)
                    await self._http_request("/sys/info.cgi")
                except Exception as err:  # noqa: BLE001 - best effort
                    _LOGGER.debug("Ritorno a modalità normale IT500WEB: %s", err)
            try:
                await self._http_request("/user/logout.cgi", {})
            except Exception as err:
                _LOGGER.warning("Logout HTTP IT500WEB non riuscito: %r", err)
            finally:
                await self._http.close()
            self._notify_trackid(None)
            await asyncio.sleep(RELEASE_SETTLE)
        self._http = None

    async def _refresh_http_session(self) -> None:
        """Keep the captured Hi-Connect HTTP session alive during TCP use."""
        try:
            while self._http is not None and not self._http.closed:
                await asyncio.sleep(10)
                await self._http_request("/user/refresh.cgi")
        except asyncio.CancelledError:
            raise
        except Exception as err:
            # The login expired or was taken over (only one web login at a time):
            # forget it so the next TCP (re)connection logs in again.
            _LOGGER.warning("Sessione web IT500WEB persa (%s); sarà riaperta alla prossima connessione", err)
            http, self._http = self._http, None
            self._refresh_task = None
            if http is not None and not http.closed:
                await http.close()

    async def _read_byte(self, reader: asyncio.StreamReader, timeout: float | None = None) -> int:
        data = await asyncio.wait_for(reader.readexactly(1), timeout or self.timeout)
        return data[0]

    async def _read_response(
        self,
        reader: asyncio.StreamReader,
        allow_single_16: bool = False,
        first_timeout: float | None = None,
    ) -> bytes:
        first = await self._read_byte(reader, first_timeout)
        # A lone 0x03 (a stray frame terminator) was seen while the alarm was
        # sounding: skip it instead of dropping the whole session.
        while first == 0x03:
            first = await self._read_byte(reader, first_timeout)
        if first in (0x06,):
            return bytes((first,))
        if first != 0x16:
            raise ElkronProtocolError(f"Inizio risposta IT500WEB inatteso: 0x{first:02X}")

        # Hi-Connect's keepalive response is a lone 0x16. A data response is
        # 0x16 0x81 ...; read its fixed header before trusting the length byte.
        while True:
            try:
                second = await asyncio.wait_for(
                    reader.readexactly(1), min(0.25, self.timeout)
                )
            except asyncio.TimeoutError:
                if allow_single_16:
                    return bytes((first,))
                raise
            if second[0] == 0x16:
                # The previous 0x16 was a lone filler and this one may start the
                # real frame (they can arrive ~0.2 s apart after a command).
                continue
            break
        if second[0] != 0x81:
            raise ElkronProtocolError(
                f"Header risposta IT500WEB inatteso dopo 0x16: 0x{second[0]:02X}"
            )
        # Read up to the first unescaped 0x03, removing the 0x11 escapes, and
        # rebuild the frame in its plain layout:
        #   16 81 addr(2) 00 00 len(2, little-endian) cmd data checksum(2) 03
        body = bytearray()
        while True:
            byte = await asyncio.wait_for(reader.readexactly(1), self.timeout)
            value = byte[0]
            if value == ESCAPE:
                follower = (await asyncio.wait_for(reader.readexactly(1), self.timeout))[0]
                if follower in (FRAME_END, ESCAPE):
                    body.append(follower)
                    continue
                # Not an escape pair: a literal 0x11 followed by an ordinary byte.
                body.append(ESCAPE)
                value = follower
            if value == FRAME_END:
                break
            body.append(value)
            if len(body) > 600:
                raise ElkronProtocolError("Risposta IT500WEB troppo lunga")
        # addr(2) 00 00 len(2) cmd data checksum(2)
        if len(body) < 9:
            raise ElkronProtocolError(f"Risposta IT500WEB troppo corta: {len(body)} byte")
        payload_length = body[4] | (body[5] << 8)
        if len(body) != 9 + payload_length:
            raise ElkronProtocolError(
                f"Lunghezza risposta IT500WEB non coerente: dichiarati {payload_length} byte, "
                f"ricevuti {len(body) - 9}"
            )
        return bytes((first, 0x81)) + bytes(body) + b"\x03"

    async def _exchange(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        command: bytes,
        expected_command: int | None,
        *,
        allow_ack_only: bool = False,
        first_timeout: float | None = None,
        tolerate_silence: bool = False,
    ) -> bytes:
        """Send a frame and read its reply.

        With ``tolerate_silence`` a missing reply (nothing within ``first_timeout``)
        returns b"" instead of raising: used for the arm/disarm event, which the
        panel does not always send.
        """
        writer.write(command)
        await writer.drain()
        # Waiting for a data reply: a lone 0x16 (keepalive-style filler) may come
        # first. After the arm/disarm command the panel sends 0x16 about 0.3 s
        # later and the 0x12 event about 0.5 s later (Hi-Connect capture), so a
        # lone 0x16 must not end the wait.
        wait_for_data = expected_command is not None and not allow_ack_only
        try:
            while True:
                response = await self._read_response(
                    reader,
                    allow_single_16=allow_ack_only or wait_for_data,
                    first_timeout=first_timeout,
                )
                if wait_for_data:
                    if response == b"\x16":
                        continue
                    if (
                        len(response) > 8
                        and response[8] == RESP_EVENT
                        and expected_command != RESP_EVENT
                    ):
                        # A late arm/disarm event record: not the reply we wait for.
                        _LOGGER.debug("Evento 0x12 in ritardo ignorato")
                        continue
                break
        except TimeoutError:
            if tolerate_silence:
                return b""
            raise
        except ElkronProtocolError as err:
            raise ElkronProtocolError(
                f"Errore in risposta al frame {command.hex(' ')}: {err}"
            ) from err
        if response == b"\x06" or (allow_ack_only and response == b"\x16"):
            return response
        if len(response) < 12 or response[0] != 0x16:
            raise ElkronProtocolError("Risposta dati IT500WEB incompleta")
        if expected_command is not None and response[8] != expected_command:
            raise ElkronProtocolError(
                f"Risposta inattesa al comando 0x{expected_command:02X}: comando 0x{response[8]:02X}"
            )
        return response

    async def _ensure_tcp(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._reader is not None and self._writer is not None and not self._writer.is_closing():
            return self._reader, self._writer
        await self._ensure_http_session()
        async with self._tcp_lock:
            if self._reader is not None and self._writer is not None and not self._writer.is_closing():
                return self._reader, self._writer
            self._reader, self._writer = await self._open_tcp()
            try:
                await self._exchange(self._reader, self._writer, self._start, None)
                await self._exchange(self._reader, self._writer, self._session_frame, None)
                # The capture shows Hi-Connect sends its first keepalive after
                # the startup ACKs and before the first state request.
                await asyncio.sleep(0.2)
                await self._exchange(
                    self._reader,
                    self._writer,
                    self._keepalive,
                    None,
                    allow_ack_only=True,
                )
                await asyncio.sleep(0.15)
            except Exception:
                await self._close_tcp()
                await self._release_http_session()
                raise
            self._started = True
            self._keepalive_task = asyncio.create_task(self._tcp_keepalive())
            return self._reader, self._writer

    async def _open_tcp(self, attempts: int = 4) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open the TCP service; it can refuse for a moment right after the mode change."""
        for attempt in range(1, attempts + 1):
            try:
                return await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), self.timeout
                )
            except ConnectionRefusedError:
                if attempt == attempts:
                    raise
                _LOGGER.debug("Porta TCP rifiutata (tentativo %s/%s): riprovo tra 1 s", attempt, attempts)
                await asyncio.sleep(1)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _tcp_keepalive(self) -> None:
        """Hi-Connect keeps the socket alive with frequent 0x65/0x16 pairs."""
        try:
            while self._writer is not None and not self._writer.is_closing():
                await asyncio.sleep(KEEPALIVE_INTERVAL)
                async with self._tcp_lock:
                    if self._reader is None or self._writer is None:
                        return
                    await self._exchange(
                        self._reader,
                        self._writer,
                        self._keepalive,
                        None,
                        allow_ack_only=True,
                    )
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("Keepalive TCP IT500WEB non riuscito: %s", err)

    async def _close_tcp(self) -> None:
        task, self._keepalive_task = getattr(self, "_keepalive_task", None), None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        writer, self._writer = self._writer, None
        self._reader = None
        self._started = False
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _teardown(self) -> None:
        """Close TCP and leave the web session like Hi-Connect, freeing the panel."""
        await self._close_tcp()
        await self._release_http_session(reset_mode=True)

    def _check_paused(self) -> None:
        if not self.paused:
            return
        if time.monotonic() >= self.resume_at:
            self.paused = False
            _LOGGER.info("Pausa terminata: la connessione alla centrale riprende")
            return
        raise ElkronPausedError("Connessione alla centrale in pausa")

    async def pause(self, minutes: float = DEFAULT_PAUSE_MINUTES) -> None:
        """Leave the panel to the web page / the app. Ends by itself after `minutes`."""
        async with self._op_lock:
            self.paused = True
            self.resume_at = time.monotonic() + minutes * 60
            await self._teardown()
        _LOGGER.info(
            "Connessione alla centrale in pausa per %s minuti (%s)",
            minutes,
            "automatica, per una sessione web" if self.auto_pause else "richiesta dall'utente o dalla configurazione",
        )

    def resume(self) -> None:
        self.paused = False
        self._retry_at = 0.0

    async def run_web_session(self, coro_factory, pause_minutes: float = 5):
        """Run a user web session while the integration's own login is released.

        The panel serves one web login at a time, so the integration steps aside
        for the few seconds it takes and reconnects afterwards. A pause the user
        asked for is left as it is.
        """
        was_paused = self.paused
        if not was_paused:
            self.auto_pause = True  # the entities keep their last state meanwhile
            await self.pause(pause_minutes)
        try:
            return await coro_factory()
        finally:
            if not was_paused:
                # The panel needs a moment to release the web login, otherwise the
                # integration's own login is refused and waits a minute.
                await asyncio.sleep(3.0)
                if self.on_web_session is not None:
                    try:
                        self.on_web_session()  # the login that follows is expected
                    except Exception:  # noqa: BLE001
                        _LOGGER.debug("Contatore sessioni web non aggiornato", exc_info=True)
                self.resume()
                self.auto_pause = False

    async def read_state(self) -> dict:
        """Read the state over one long-lived session (login + TCP kept open).

        The panel was found to stop answering after many logins, and to drop the
        TCP service shortly after the web login is released, so one session is
        kept for as long as it lasts, as Hi-Connect does. Because the panel
        serves a single web login, the connection can be paused (switch) to let
        the web page or the app in.
        """
        self._check_paused()
        async with self._op_lock:
            self._check_paused()
            try:
                return await self._read_state_locked()
            except Exception:
                await self._teardown()
                raise

    async def _read_global_state(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bytes:
        frame = await self._exchange(reader, writer, self._cmd_global_state, 0x80)
        if frame[0] != 0x16 or frame[6] != 2 or len(frame) != 14:
            raise ElkronProtocolError("Risposta stato generale non valida")
        return bytes(frame[9:11])

    async def _read_state_locked(self) -> dict:
        reader, writer = await self._ensure_tcp()
        try:
            async with self._tcp_lock:
                input_frame = await self._exchange(
                    writer=writer,
                    reader=reader,
                    command=self._cmd_inputs,
                    expected_command=0x84,
                )
                global_frame = await self._exchange(
                    writer=writer,
                    reader=reader,
                    command=self._cmd_global_state,
                    expected_command=0x80,
                )
        except Exception as err:
            _LOGGER.warning(
                "Lettura IT500WEB non riuscita (%r); sessioni aperte finora: %s",
                err,
                self.bootstraps,
            )
            raise
        # 0x84 reply: 16 81 55 55 00 00 <n> 00 84 <n input bytes> <2 checksum> 03
        input_count = input_frame[6]
        if (
            input_frame[0] != 0x16
            or input_count < 1
            or len(input_frame) != 12 + input_count
        ):
            raise ElkronProtocolError("Risposta ingressi non valida")
        if global_frame[0] != 0x16 or global_frame[6] != 2 or len(global_frame) != 14:
            raise ElkronProtocolError("Risposta stato generale non valida")
        return {
            "inputs": list(input_frame[9 : 9 + input_count]),
            "global_state": bytes(global_frame[9:11]),
        }

    async def _set_armed(self, armed: bool) -> None:
        """Send the TCP arm/disarm command and confirm it via the global state.

        /sys/mode.cgi does NOT arm or disarm: it only switches the module's
        sysmode (1 idle, 2/3 TCP service). Arm/disarm is TCP command 0x11, sent on
        the session that is already open (as in the Hi-Connect capture), so a
        command costs no extra login.
        """
        command = self._cmd_arm if armed else self._cmd_disarm
        expected = STATE_ARMED if armed else STATE_DISARMED
        self._check_paused()
        async with self._op_lock:
            self._check_paused()
            # A command is an explicit request: do not wait for the back-off of the
            # periodic readings, and try once more if another web login (app,
            # Hi-Connect, web page) is busy for a few seconds.
            self._retry_at = 0.0
            try:
                reader, writer = await self._ensure_tcp()
            except (ElkronAuthError, ElkronBusyError):
                await asyncio.sleep(5)
                self._retry_at = 0.0
                reader, writer = await self._ensure_tcp()
            try:
                async with self._tcp_lock:
                    # The 0x12 event record is not always sent (or arrives late):
                    # it is optional. The proof is the state read afterwards.
                    event = await self._exchange(
                        reader, writer, command, RESP_EVENT,
                        first_timeout=3.0, tolerate_silence=True,
                    )
                    if not event:
                        _LOGGER.debug("Nessun evento 0x12 dopo il comando: verifico lo stato")
                    state = b""
                    for attempt in range(20):
                        state = await self._read_global_state(reader, writer)
                        if state == expected:
                            return
                        if attempt < 19:
                            await asyncio.sleep(0.5)
                raise ElkronProtocolError(
                    f"Stato dopo il comando non confermato: {state.hex(' ')}"
                )
            except Exception:
                await self._teardown()
                raise

    async def arm(self) -> None:
        """Arm the system with TCP command 0x11."""
        await self._set_armed(True)

    async def disarm(self) -> None:
        """Disarm the system with TCP command 0x11."""
        await self._set_armed(False)

    async def close(self) -> None:
        await self._teardown()
