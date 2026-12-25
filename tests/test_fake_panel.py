"""Offline test: a fake IT500WEB (HTTP :80 + TCP :5555) replaying the Hi-Connect capture.

Run:  python3 -I tests/test_fake_panel.py   (needs aiohttp; binds ports 80 and 5555)
"""
import asyncio
import hashlib

DBL = hashlib.md5(hashlib.md5(b"p").hexdigest().encode()).hexdigest()
import importlib.util
import pathlib

from aiohttp import web

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "protocol", ROOT / "custom_components/elkron_mp500/protocol.py"
)
proto = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proto)
proto.RELEASE_SETTLE = 0.0  # no waiting for the module in tests



def stuff(data):
    """Panel framing: 0x03 -> 11 03 and 0x11 -> 11 11 between 0x81 and the final 0x03."""
    out = bytearray()
    for byte in data:
        if byte in (0x03, 0x11):
            out.append(0x11)
        out.append(byte)
    return bytes(out)


def reply(addr, cmd, data):
    """16 81 addr 00 00 len(2) cmd data checksum 03, checksum = -(sum from addr to data), then stuffed."""
    body = addr + bytes([0, 0, len(data) & 0xFF, len(data) >> 8, cmd]) + bytes(data)
    chk = ((-sum(body)) & 0xFFFF).to_bytes(2, "big")
    return b"\x16\x81" + stuff(body + chk) + b"\x03"


def inputs_frame(values, declared=None, addr=b"\x55\x55"):
    """0x84 reply; ``declared`` lies about the length to test the client's checks."""
    frame = reply(addr, 0x84, bytes(values))
    if declared is not None:
        frame = bytearray(frame)
        frame[addr_len_index(frame)] = declared
        frame = bytes(frame)
    return frame


def addr_len_index(frame):
    return 6  # 16 81 a a 00 00 <len>  (only used with an unstuffed address)


EVENT_DATA = bytes.fromhex("38 15 10 0a 1a 3d 43 00 00 00 06 00 ff 00 04 01")


STRUCT = {
    "cfgarea": [{"NAME": "", "NID": 0, "PID": []}],
    "cfgoutput": [],
    "cfgsensor": [
        {"NAME": "Ingresso 1 - PORTA INGRESSO", "NID": 1, "PID": [1]},
        {"NAME": "Ingresso 7 - PORTA SECONDARIA", "NID": 7, "PID": [7]},
        {"NAME": "Ingresso 8 - FINESTRA SALOTTO", "NID": 8, "PID": [8]},
        {"NAME": "Ingresso 9 - SENSORE VERANDA", "NID": 9, "PID": [7]},
    ],
    "cfgzone": [
        {"NAME": "Settore 1 - SETTORE INGRESSO", "NID": 1, "PID": [0]},
        {"NAME": "Settore 7 - SETTORE SECONDARIO", "NID": 7, "PID": [0]},
    ],
}


class FakePanel:
    def __init__(self, obey=True):
        self.armed = False
        self.obey = obey
        self.inputs = [0] * 9
        self.declared = None
        self.busy = False
        self.logins = []
        self.mode_calls = []
        self.http_paths = []
        self.event_mode = "normal"
        self.clogins = []
        self.plant_id = "55555555"
        self.tech_code = "000000"
        self.tcp_frames = []
        self.bad_frames = []  # frames whose address or checksum was wrong
        self.cookies = set()  # TRACKID values handed out and still known
        self.strict_cookie = False  # clogin answers 404 for an unknown/missing TRACKID
        self.forget_cookies_once = False  # forget every cookie right before the next clogin
        self.mode_delay = 0.0  # seconds before answering /sys/mode.cgi
        self.active_zones = set()  # sectors armed (web API "activezone")
        self.user_code = "123456"
        self.access_ok = False  # set by access.cgi, cleared by login.cgi
        self.sector_cmds = []
        self.breakings = []  # getbreakings.cgi entries (CAT 1 tamper, 2 alarm)
        self.failures = []  # getfailures.cgi entries

    async def http(self, request):
        path = request.path
        self.http_paths.append(path)
        body = {"result": "ACK", "title": path}
        track = request.cookies.get("TRACKID")
        if path == "/sys/info.cgi" and request.query_string and not getattr(self, "logged_in_web", False):
            return web.Response(status=500, text="500")  # real panel: ?_= before login -> 500
        new_cookie = None
        if path == "/sys/info.cgi" and not track and self.strict_cookie:
            new_cookie = f"T{len(self.cookies) + 1}"
            self.cookies.add(new_cookie)
        if path == "/user/clogin.cgi" and self.strict_cookie:
            if self.forget_cookies_once:
                self.forget_cookies_once = False
                self.cookies.clear()
            if track not in self.cookies:
                self.clogin_404 = getattr(self, "clogin_404", 0) + 1
                return web.Response(status=404, text="404 - Not Found")
        if self.busy and path == "/sys/info.cgi":
            return web.Response(status=503, text="503 - Service Not Available")
        if path == "/user/login.cgi":
            creds = await request.json()
            self.logins.append(creds.get("pwd"))
            if (creds.get("user"), creds.get("pwd")) != ("u", DBL):  # panel expects the MD5 hex, not clear text
                return web.json_response({"result": "NAK", "title": path})
            body["data"] = {"authlevel": 1, "userid": -1, "username": "..."}
        if path == "/spweco/plantstructure.cgi":
            body["data"] = STRUCT
        if path == "/user/login.cgi":
            self.access_ok = False
            self.structure_loaded = False
            self.logged_in_web = True
        if path == "/user/logout.cgi":
            self.logged_in_web = False
            self.last_logout_cookie = track
        if path == "/spweco/plantstructure.cgi":
            self.structure_loaded = True
        if path == "/spweco/detailedstates.cgi":
            if not (self.access_ok or getattr(self, "states_without_code", False)) or getattr(self, "refuse_states", False):
                return web.json_response({"result": "NAK", "title": path})
            body["data"] = {"activezone": sorted(self.active_zones), "sensorstate": [], "zonestate": []}
        if path == "/spweco/globalstates.cgi":
            body["data"] = {"I": 0, "A": 1 if self.breakings else 0, "F": 1 if self.failures else 0, "O": 0, "X": 0}
        if path == "/spweco/getbreakings.cgi":
            body["data"] = self.breakings
        if path == "/spweco/getfailures.cgi":
            body["data"] = self.failures
        if path == "/spweco/access.cgi":
            code = (await request.json()).get("code")
            if code != self.user_code:
                return web.json_response({"result": "NAK", "title": path})
            self.access_ok = True
            body["data"] = {"authlevel": 2, "userid": 3, "username": "X"}
        if path in ("/spweco/activate.cgi", "/spweco/deactivate.cgi"):
            zones = (await request.json()).get("zone")
            if not self.access_ok:
                return web.json_response({"result": "NAK", "title": path})
            self.sector_cmds.append((path.split("/")[-1][:-4], zones))
            if path.endswith("/activate.cgi"):
                self.active_zones |= set(zones)
            else:
                self.active_zones -= set(zones)
        if path == "/sys/info.cgi":
            polls = getattr(self, "sysmode2_polls", 0)
            if polls:
                self.sysmode2_polls = polls - 1
            body["data"] = {"cmodel": "ELKRON - MP500/8", "sysmode": 2 if polls else 1}
        if path == "/user/clogin.cgi":
            creds = await request.json()
            self.clogins.append(creds)
            if creds != {"plantid": self.plant_id, "code": self.tech_code}:
                return web.json_response({"result": "NAK", "title": path})
            body["data"] = {"authlevel": 5, "userid": 1, "username": "TECNICO"}
        if path == "/sys/mode.cgi":
            self.mode_calls.append((await request.json())["cmd"])
            if self.mode_delay:
                await asyncio.sleep(self.mode_delay)
        response = web.json_response(body)
        if new_cookie:
            response.set_cookie("TRACKID", new_cookie)
        return response

    @property
    def addr(self):
        return bytes.fromhex(self.plant_id)[:2]

    async def read_frame(self, reader):
        """Read up to the first unescaped 0x03; return (raw frame, unstuffed body)."""
        raw = bytearray(await reader.readexactly(1))  # 0x81
        body = bytearray()
        while True:
            byte = (await reader.readexactly(1))[0]
            raw.append(byte)
            if byte == 0x11:
                follower = (await reader.readexactly(1))[0]
                raw.append(follower)
                if follower in (0x03, 0x11):
                    body.append(follower)
                    continue
                body.append(0x11)
                byte = follower
            if byte == 0x03:
                return bytes(raw), bytes(body)
            body.append(byte)

    async def tcp(self, reader, writer):
        try:
            while True:
                frame, body = await self.read_frame(reader)
                self.tcp_frames.append(frame)
                cmd = body[6]
                chk = int.from_bytes(body[-2:], "big")
                total = sum(body[:-2]) - (0x11 if cmd == 0x11 else 0)  # arm/disarm quirk: its 0x11 is not summed
                if body[:2] != self.addr or (-total) & 0xFFFF != chk:
                    self.bad_frames.append(frame)
                if cmd in (0x60, 0x49):
                    writer.write(b"\x06")
                elif cmd == 0x65:
                    writer.write(b"\x16")
                elif cmd == 0x84:
                    writer.write(inputs_frame(self.inputs, self.declared, self.addr))
                elif cmd == 0x80:
                    writer.write(reply(self.addr, 0x80, b"\xff\x00" if self.armed else b"\x00\x00"))
                elif cmd == 0x11:
                    arming = body[10] == 0xFF
                    if self.obey:
                        self.armed = arming
                    # Like the real panel: a lone 0x16 ~0.3 s after the command,
                    # then the 0x12 event ~0.2 s later.
                    await asyncio.sleep(0.3)
                    writer.write(b"\x16")
                    await writer.drain()
                    event = reply(self.addr, 0x12, EVENT_DATA)
                    if self.event_mode == "normal":
                        await asyncio.sleep(0.2)
                        writer.write(event)
                    elif self.event_mode == "late":
                        # Arrives after the client stopped waiting for it.
                        asyncio.get_running_loop().call_later(3.6, writer.write, event)
                    # "none": the panel never sends the 0x12 event
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass


async def main():
    panel = FakePanel()
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", panel.http)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 80).start()
    tcp = await asyncio.start_server(panel.tcp, "127.0.0.1", 5555)

    # Frame sanity: 16 bytes, 1.0.0 had 15.
    assert len(proto.CMD_ARM) == len(proto.CMD_DISARM) == 16
    # The session frame built from the factory plant code is the captured one.
    assert proto.CMD_SESSION == bytes.fromhex("81 55 55 00 00 07 00 49 55 55 55 55 00 00 00 fd b2 03")
    other = proto.build_session_frame("12345678")
    # Bytes 1-2 are the first two bytes of the plant code, not a constant 55 55.
    assert other[1:3] == bytes.fromhex("1234") and other[8:12] == bytes.fromhex("12345678") and len(other) == 18
    assert (-sum(other[1:-3])) & 0xFFFF == int.from_bytes(other[-3:-1], "big")
    # Factory code: every re-addressed frame is the captured one.
    for template in (proto.CMD_START, proto.CMD_KEEPALIVE, proto.CMD_INPUTS, proto.CMD_GLOBAL_STATE, proto.CMD_ARM, proto.CMD_DISARM):
        assert proto.readdress_frame(template, "55555555") == template
    # A plant code containing 0x11 and 0x03 is escaped (address 12 11, plant 03 11 ..).
    esc = proto.build_session_frame("12110311")
    assert esc[1:5] == bytes.fromhex("12 11 11 00") or esc[1:4] == bytes.fromhex("12 11 11"), esc.hex(" ")
    assert esc.count(b"\x03") == esc.count(b"\x11\x03") + 1 and esc[-1] == 3
    arm = proto.readdress_frame(proto.CMD_ARM, "12110311")
    assert arm[1:4] == bytes.fromhex("12 11 11") and b"\x11\x81\xff\x00\xff" in arm  # payload untouched
    assert proto.valid_plant_id("55555555") and not proto.valid_plant_id("5555")
    assert proto.valid_tech_code("000000") and not proto.valid_tech_code("12a")

    client = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
    try:
        s = await client.read_state()
        assert s["global_state"] == proto.STATE_DISARMED and s["inputs"] == [0] * 9, s
        assert panel.mode_calls == [2, 3], panel.mode_calls  # one login, kept open
        assert client._http is not None and client._writer is not None
        await client.read_state()
        assert panel.mode_calls == [2, 3] and len(panel.clogins) == 1  # second reading: no new login
        assert client.model == "ELKRON - MP500/8" and panel.clogins == [{"plantid": "55555555", "code": "000000"}]
        print("read disarmed (model read from info.cgi): OK")

        await client.arm()
        assert panel.armed and proto.CMD_ARM in panel.tcp_frames
        assert panel.mode_calls == [2, 3] and len(panel.clogins) == 1, panel.mode_calls  # same session
        assert (await client.read_state())["global_state"] == proto.STATE_ARMED
        print("arm over TCP + state confirmed: OK")

        await client.disarm()
        assert not panel.armed and proto.CMD_DISARM in panel.tcp_frames
        assert (await client.read_state())["global_state"] == proto.STATE_DISARMED
        print("disarm over TCP + state confirmed: OK")

        # The 0x12 event is optional: no event at all, or one that arrives late.
        for mode in ("none", "late"):
            panel.event_mode = mode
            await client.arm()
            assert panel.armed and (await client.read_state())["global_state"] == proto.STATE_ARMED
            await client.disarm()
            assert not panel.armed and (await client.read_state())["global_state"] == proto.STATE_DISARMED
            print(f"arm/disarm with event mode '{mode}': OK")
        panel.event_mode = "normal"

        # Pause: the login is released (web/app can enter), reads are refused, then resume.
        await client.pause(15)
        assert panel.mode_calls[-1] == 2 and client._http is None and client._writer is None
        try:
            await client.read_state()
        except proto.ElkronPausedError:
            print("pause releases the login and refuses reads: OK")
        else:
            raise AssertionError("read during pause must raise ElkronPausedError")
        client.resume()
        n = len(panel.clogins)
        assert (await client.read_state())["global_state"] == proto.STATE_DISARMED
        assert len(panel.clogins) == n + 1
        print("resume logs in again: OK")

        panel.obey = False
        try:
            await client.arm()
        except proto.ElkronProtocolError as err:
            print("unconfirmed command raises:", err)
        else:
            raise AssertionError("arm() must fail when the state does not change")
        assert not panel.armed

        # Inputs are taken from the reply, not from a fixed list.
        panel.obey = True
        panel.inputs = [0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 2]  # 12 bytes, 7 and 12 open
        s = await client.read_state()
        assert len(s["inputs"]) == 12 and s["inputs"][6] == 2 and s["inputs"][11] == 2, s
        print("12-byte inputs reply read as 12 inputs: OK")
        panel.inputs = [0, 0, 0, 0]
        s = await client.read_state()
        assert s["inputs"] == [0, 0, 0, 0], s
        print("4-byte inputs reply read as 4 inputs: OK")

        # A reply whose declared length does not match is rejected.
        panel.inputs = [0] * 9
        panel.declared = 7
        try:
            await client.read_state()
        except proto.ElkronProtocolError as err:
            print("inconsistent inputs frame raises:", err)
        else:
            raise AssertionError("inconsistent 0x84 frame must be rejected")

        # Web API: names and sectors with one short login.
        panel.http_paths.clear()
        st = await proto.fetch_structure("127.0.0.1", "u", "p")
        assert st["sensors"]["9"] == {"name": "SENSORE VERANDA", "sectors": [7]}, st
        assert st["sensors"]["7"]["name"] == "PORTA SECONDARIA"
        assert st["sectors"] == {"1": "SETTORE INGRESSO", "7": "SETTORE SECONDARIO"}, st
        assert panel.http_paths[-1] == "/user/logout.cgi", panel.http_paths
        assert panel.http_paths.count("/user/login.cgi") == 1
        print("fetch_structure (names, sectors, logout): OK")
        assert panel.logins[-1] == DBL  # never sent in clear
        try:
            await proto.fetch_structure("127.0.0.1", "u", "wrong")
        except proto.ElkronAuthError:
            print("wrong web password -> ElkronAuthError: OK")
        else:
            raise AssertionError("wrong password must raise ElkronAuthError")
        panel.busy = True
        try:
            await proto.fetch_structure("127.0.0.1", "u", "p")
        except proto.ElkronBusyError:
            print("503 -> ElkronBusyError: OK")
        else:
            raise AssertionError("503 must raise ElkronBusyError")
        panel.busy = False

        # Sectors through the web user session.
        sleep_real = asyncio.sleep
        async def quick(_t): await sleep_real(0)
        proto.asyncio.sleep = quick
        panel.active_zones = {1, 2, 3, 4, 5, 6, 7, 8}
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456")
        assert panel.http_paths[-4:] == ["/spweco/access.cgi", "/spweco/plantstructure.cgi", "/spweco/detailedstates.cgi", "/user/logout.cgi"], panel.http_paths[-4:]
        assert zones == [1, 2, 3, 4, 5, 6, 7, 8] and ex is False and panel.sector_cmds == []
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "deactivate", [7])
        assert zones == [1, 2, 3, 4, 5, 6, 8] and ex is True and panel.sector_cmds[-1] == ("deactivate", [7]), panel.sector_cmds
        assert panel.http_paths[-1] == "/user/logout.cgi"
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "deactivate", [7])
        assert ex is False and len(panel.sector_cmds) == 1  # already disarmed: nothing sent
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "activate", [7, 1])
        assert ex is True and panel.active_zones == {1, 2, 3, 4, 5, 6, 7, 8}
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "activate", [7, 1])
        assert ex is False  # all armed already: nothing sent
        await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "deactivate", [8, 7])
        assert panel.sector_cmds[-1] == ("deactivate", [8, 7]), panel.sector_cmds[-1]
        try:
            await proto.web_sectors("127.0.0.1", "u", DBL, "999999", "activate", [7])
        except proto.ElkronCodeError:
            assert panel.http_paths[-1] == "/user/logout.cgi"  # logs out even on a wrong code
        else:
            raise AssertionError("wrong user code must raise ElkronCodeError")
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "check")
        assert ex is False and panel.active_zones == {1, 2, 3, 4, 5, 6}
        try:
            await proto.web_sectors("127.0.0.1", "u", DBL, "999999", "check"); raise AssertionError("code")
        except proto.ElkronCodeError:
            pass
        try:
            await proto.web_sectors("127.0.0.1", "u", DBL, "999999"); raise AssertionError("read needs the code")
        except proto.ElkronCodeError:
            pass
        # detailedstates refused for good: check passes, a command is sent without read-back
        panel.refuse_states = True
        panel.active_zones = {1, 2, 3, 4, 5, 6, 7, 8}
        assert await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "check") == (None, False)
        assert await proto.web_sectors("127.0.0.1", "u", DBL, "123456", "deactivate", [7]) == (None, True)
        assert panel.sector_cmds[-1] == ("deactivate", [7]) and panel.http_paths[-1] == "/user/logout.cgi"
        panel.refuse_states = False
        # module still in TCP service mode: wait (without sending commands) until it is idle again
        panel.sysmode2_polls = 3
        n = len(panel.http_paths)
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456")
        assert panel.http_paths[n:].count("/sys/info.cgi") == 4 and zones is not None
        assert panel.http_paths[n:].index("/user/login.cgi") > 3  # login only after sysmode is 1
        panel.sysmode2_polls = 10**6  # never idle: stop waiting after mode_wait and go on
        zones, ex = await proto.web_sectors("127.0.0.1", "u", DBL, "123456", mode_wait=9.0)
        assert zones is not None
        panel.sysmode2_polls = 0
        assert proto.password_hash("p") == DBL
        # tamper / alarm / fault lists: no user code needed, lists read only when the flags are set
        panel.states_without_code = True
        n = len(panel.http_paths)
        res = await proto.web_panel_lists("127.0.0.1", "u", DBL)
        assert res == {"allarmi": [], "manomissioni": [], "guasti": [], "flag_allarme": False, "flag_guasto": False}, res
        assert "/spweco/getbreakings.cgi" not in panel.http_paths[n:] and panel.http_paths[-1] == "/user/logout.cgi"
        panel.breakings = [
            {"CAT": 1, "CODE": "Tamper", "DT": 1, "ID": 18, "NAME": "PIR cucina", "DATE": {"DAY": 9, "HR": 7, "MIN": 5, "MT": 12, "SEC": 3, "YR": 26}},
            {"CAT": 2, "CODE": "Allarme", "DT": 1, "ID": 12, "NAME": "PIR sopra", "DATE": {}},
        ]
        panel.failures = [{"CAT": 0, "CODE": "Guasto PSTN", "DT": 0, "ID": 0, "NAME": "Centrale - UC"}]
        res = await proto.web_panel_lists("127.0.0.1", "u", DBL)
        assert [e["numero"] for e in res["manomissioni"]] == [18] and res["manomissioni"][0]["ora_centrale"] == "2026-12-09T07:05:03"
        assert [e["numero"] for e in res["allarmi"]] == [12] and res["allarmi"][0]["ora_centrale"] is None
        assert res["guasti"][0]["descrizione"] == "Guasto PSTN" and res["flag_allarme"] and res["flag_guasto"]
        panel.states_without_code = False  # detailedstates refused: the lists are read anyway
        assert (await proto.web_panel_lists("127.0.0.1", "u", DBL))["flag_guasto"]
        panel.breakings, panel.failures = [], []
        print("web_panel_lists (flags, tamper/alarm/fault, no code): OK")
        print("web_sectors (read, deactivate, activate, no-op, wrong code, check): OK")
        proto.asyncio.sleep = sleep_real

        # Other plant/technical code: the panel's codes are used, the right frame is sent.
        panel.declared = None
        panel.plant_id, panel.tech_code = "12345678", "654321"
        wrong = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
        try:
            await wrong.read_state()
        except proto.ElkronAuthError:
            print("wrong plant/technical code -> ElkronAuthError: OK")
        else:
            raise AssertionError("wrong codes must raise ElkronAuthError")
        finally:
            await wrong.close()
        mine = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4, plant_id="12345678", tech_code="654321")
        try:
            assert (await mine.read_state())["global_state"] == proto.STATE_DISARMED
            assert proto.build_session_frame("12345678") in panel.tcp_frames
            await mine.arm()
            assert panel.armed and (await mine.read_state())["global_state"] == proto.STATE_ARMED
            await mine.disarm()
            assert not panel.armed
            assert panel.bad_frames == [], panel.bad_frames  # every frame carried the right address and checksum
            print("custom plant/technical code (also arm/disarm): OK")
        finally:
            await mine.close()

        # Plant code with 0x11 and 0x03 in it: frames and replies carry escaped bytes.
        panel.plant_id, panel.tech_code = "12110311", "654321"
        panel.tcp_frames.clear()
        panel.inputs = [0, 3, 0x11, 0, 6, 0, 0, 0, 0, 0x03, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]  # 25 inputs, with 03 and 11 as data
        esc_client = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4, plant_id="12110311", tech_code="654321")
        try:
            state = await esc_client.read_state()
            assert state["inputs"] == panel.inputs and len(state["inputs"]) == 25, state
            assert state["global_state"] == proto.STATE_DISARMED
            await esc_client.arm()
            assert panel.armed
            await esc_client.disarm()
            assert not panel.armed and panel.bad_frames == [], panel.bad_frames
            assert any(b"\x12\x11\x11" in f for f in panel.tcp_frames)
            print("plant code with 0x11/0x03 and escaped data (25 inputs): OK")
        finally:
            await esc_client.close()

        # --- issue #1: cookie handling, cancelled login, refused TCP port -----------------
        panel.plant_id, panel.tech_code = "55555555", "000000"
        panel.inputs = [0] * 9
        panel.strict_cookie = True
        # (a) a module that wants its TRACKID: the normal flow carries it
        ck = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
        cookies = []
        ck.on_trackid = cookies.append
        try:
            await ck.read_state()
            assert getattr(panel, "clogin_404", 0) == 0
            assert cookies and cookies[0] in panel.cookies, cookies  # the open session's cookie is reported
            await ck.close()
            assert cookies[-1] is None, cookies  # and cleared after a clean logout
            print("module that requires the TRACKID cookie: OK")
        finally:
            await ck.close()
        # (b) the cookie is forgotten by the module right before CLOGIN (404): one retry on a fresh cookie works
        panel.forget_cookies_once = True
        ck = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
        try:
            assert (await ck.read_state())["global_state"] == proto.STATE_DISARMED
            assert panel.clogin_404 == 1
            print("clogin 404 -> fresh cookie -> retry: OK")
        finally:
            await ck.close()
        # (c) wrong codes WITH a valid cookie are not tried twice
        panel.clogins.clear()
        panel.tech_code = "999999"
        bad = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
        try:
            await bad.read_state()
            raise AssertionError("wrong codes must be refused")
        except proto.ElkronAuthError:
            pass
        finally:
            await bad.close()
        assert len(panel.clogins) == 1, panel.clogins  # NAK with a valid cookie: no second try
        panel.tech_code = "000000"
        panel.strict_cookie = False
        print("wrong codes are tried once: OK")
        # (d) a login cancelled in the middle (HA restart) still logs out
        panel.http_paths.clear()
        panel.mode_delay = 3.0
        slow = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=8)
        task = asyncio.ensure_future(slow.read_state())
        await asyncio.sleep(1.0)  # clogin done, waiting for mode.cgi
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        for _ in range(100):
            if "/user/logout.cgi" in panel.http_paths:
                break
            await asyncio.sleep(0.1)
        assert "/user/logout.cgi" in panel.http_paths, panel.http_paths
        panel.mode_delay = 0.0
        print("cancelled login still logs out: OK")
        # a hard kill left our session open: its cookie is logged out at the next start
        panel.strict_cookie = True
        panel.cookies.add("OLD")
        panel.http_paths.clear()
        seen = []
        lonely = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=8)
        lonely.on_trackid = seen.append
        await lonely.release_stale_session("OLD")
        assert panel.http_paths == ["/user/logout.cgi"] and panel.last_logout_cookie == "OLD", (panel.http_paths, panel.last_logout_cookie)
        panel.strict_cookie = False
        print("stale session of a hard kill logged out with its stored cookie: OK")
        # (e) the TCP port refuses once right after the mode change: retried
        real_open = asyncio.open_connection
        refused = []

        async def flaky(*a, **k):
            if not refused:
                refused.append(1)
                raise ConnectionRefusedError(111, "refused")
            return await real_open(*a, **k)

        proto.asyncio.open_connection = flaky
        try:
            rc = proto.ElkronTcpClient("127.0.0.1", 5555, timeout=4)
            try:
                assert (await rc.read_state())["global_state"] == proto.STATE_DISARMED and refused
                print("TCP port refused once -> retried: OK")
            finally:
                await rc.close()
        finally:
            proto.asyncio.open_connection = real_open
        print("ALL TESTS PASSED")
    finally:
        await client.close()
        tcp.close()
        await runner.cleanup()


asyncio.run(main())
