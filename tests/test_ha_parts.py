"""Smoke test of the Home Assistant side (needs the `homeassistant` package; no running HA).

Run:  python3 - < tests/test_ha_parts.py   (from the repo root, so custom_components is importable)
Checks: imports against the installed HA, migrations keep names/types, dynamic binary sensors
(names and sectors from the panel), options flow (including the web refresh and its errors).
"""
import asyncio
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")
import homeassistant.const as hc
from homeassistant.components.binary_sensor import BinarySensorDeviceClass as DC
from custom_components.elkron_mp500 import (  # noqa: E402
    alarm_control_panel,
    async_migrate_entry,
    binary_sensor,
    config_flow,
    const,
)
from custom_components.elkron_mp500.protocol import ElkronBusyError

print("HA", hc.__version__)

STRUCTURE = {
    "sensors": {
        "1": {"name": "PORTA INGRESSO", "sectors": [1]},
        "7": {"name": "PORTA SECONDARIA", "sectors": [7]},
        "9": {"name": "SENSORE VERANDA", "sectors": [7]},
    },
    "sectors": {"1": "SETTORE INGRESSO", "7": "SETTORE SECONDARIO"},
}


class _Hass(SimpleNamespace):
    """Just enough of hass: the slow hash runs through async_add_executor_job."""

    calls = 0

    async def async_add_executor_job(self, func, *args):
        type(self).calls += 1
        return func(*args)

    def async_create_task(self, coro):
        import asyncio as _asyncio
        return _asyncio.ensure_future(coro)


class FakeEntries:
    def async_update_entry(self, entry, *, data=None, options=None, version=None):
        if data is not None:
            entry.data = data
        if options is not None:
            entry.options = options
        if version is not None:
            entry.version = version
        return True


async def main():
    # 1) migration: old entries get the codes, and the stored web login is dropped
    import inspect
    import custom_components.elkron_mp500 as integration

    moved = []
    fake_items = [SimpleNamespace(entity_id="binary_sensor.ingresso_1_x", unique_id="e1_input_1")]
    fake_registry = SimpleNamespace(
        entities=SimpleNamespace(get_entries_for_config_entry_id=lambda _id: fake_items),
        async_get=lambda eid: None,
        async_update_entity=lambda eid, new_entity_id: moved.append((eid, new_entity_id)),
    )
    integration.er.async_get = lambda _hass: fake_registry
    hass = SimpleNamespace(config_entries=FakeEntries())
    entry = SimpleNamespace(
        version=4,
        data={"host": "x", "port": 5555, "web_user": "u", "web_password": "p"},
        options={const.CONF_NAMES: {"7": "Portone"}},
        entry_id="e1",
    )
    assert await async_migrate_entry(hass, entry) and entry.version == 6
    assert moved == [("binary_sensor.ingresso_1_x", "binary_sensor.elkron_mp500_ingresso_1")], moved  # once, at migration
    assert entry.data == {"host": "x", "port": 5555, "plant_id": "55555555", "tech_code": "000000"}, entry.data
    assert entry.options == {const.CONF_NAMES: {"7": "Portone"}}  # user names untouched
    e1 = SimpleNamespace(version=1, data={"host": "x"}, options={}, entry_id="e0")
    await async_migrate_entry(hass, e1)
    assert e1.version == 6 and e1.data["port"] == 5555
    # Already at the current version: nothing is moved again, and setup never renames.
    moved.clear()
    entry_now = SimpleNamespace(version=6, data={"host": "x"}, options={}, entry_id="e1")
    await async_migrate_entry(hass, entry_now)
    assert moved == [] and entry_now.version == 6
    assert "async_fix_entity_ids" not in inspect.getsource(integration.async_setup_entry)
    print("migration (entity ids moved once, user renames kept): OK")

    # 2) sensors: count from the reply, names/sectors from the panel, manual name wins
    coordinator = SimpleNamespace(
        data={"inputs": [0, 0, 0, 0, 0, 0, 2, 0, 0]},
        last_update_success=True,
        client=SimpleNamespace(model="ELKRON - MP500/8"),
    )
    created = []
    entry = SimpleNamespace(
        entry_id="e1",
        options={
            const.CONF_NAMES: {"1": "Ingresso principale"},
            const.CONF_TYPES: {"7": "door", "9": "motion"},
            const.CONF_STRUCTURE: STRUCTURE,
        },
        data={},
    )
    hass = SimpleNamespace(data={const.DOMAIN: {"e1": {"coordinator": coordinator, "client": None}}})
    await binary_sensor.async_setup_entry(hass, entry, lambda ents: created.extend(ents))
    assert len(created) == 18 and type(created[9]).__name__ == "ElkronAlarmMemorySensor"
    sector_sensors = created[10:]
    assert all(type(x).__name__ == "ElkronSectorSensor" for x in sector_sensors)
    created = created[:9]
    s1, s2, s7, s9 = created[0], created[1], created[6], created[8]
    assert s1.name == "Ingresso 1 (Ingresso principale)", s1.name  # manual name wins
    # sector sensors follow the first byte of the global state (bit n-1 = sector n)
    from custom_components.elkron_mp500.alarm import armed_sectors
    assert armed_sectors(b"\xff\x00") == [1, 2, 3, 4, 5, 6, 7, 8]
    assert armed_sectors(b"\xbf\x00") == [1, 2, 3, 4, 5, 6, 8]  # captured with sector 7 disarmed
    assert armed_sectors(b"\x00\x00") == []
    coordinator.data["global_state"] = b"\xbf\x00"
    st = {x.entity_id: x for x in sector_sensors}
    assert st["binary_sensor.elkron_mp500_settore_7"].is_on is False
    assert st["binary_sensor.elkron_mp500_settore_8"].is_on is True and st["binary_sensor.elkron_mp500_settore_1"].is_on is True
    assert "Settore 7" in st["binary_sensor.elkron_mp500_settore_7"].name
    assert st["binary_sensor.elkron_mp500_settore_7"].extra_state_attributes["ingressi"], "inputs of the sector listed"
    coordinator.data["global_state"] = b"\x00\x00"
    assert s2.name == "Ingresso 2" and s2.extra_state_attributes == {"raw_state": 0, "allarme": False, "isolato": False}  # not in the panel data
    assert s7.name == "Ingresso 7 (PORTA SECONDARIA)" and s7.is_on is True and s7.device_class == DC.DOOR
    assert s9.name == "Ingresso 9 (SENSORE VERANDA)" and s9.device_class == DC.MOTION
    assert s9.extra_state_attributes == {"raw_state": 0, "allarme": False, "isolato": False, "settori": ["7 - SETTORE SECONDARIO"]}, s9.extra_state_attributes
    assert s7.icon is None and s2.icon == "mdi:door-closed"  # opening type: door icon follows state
    coordinator.data = {"inputs": [0, 0]}
    assert s7.is_on is None and s7.extra_state_attributes == {}
    print("binary sensors (names, sectors, types): OK")

    # 2b) stable entity ids, whatever the names
    assert s1.entity_id == "binary_sensor.elkron_mp500_ingresso_1" and s9.entity_id == "binary_sensor.elkron_mp500_ingresso_9"
    from custom_components.elkron_mp500 import async_fix_entity_ids

    class Item(SimpleNamespace):
        pass

    items = [
        Item(entity_id="alarm_control_panel.sistema", unique_id="e1_alarm"),
        Item(entity_id="binary_sensor.ingresso_1_ingressi_princ_pt_e_1p", unique_id="e1_input_1"),
        Item(entity_id="binary_sensor.elkron_mp500_ingresso_2", unique_id="e1_input_2"),  # already right
        Item(entity_id="binary_sensor.ingresso_3_x", unique_id="e1_input_3"),
        Item(entity_id="binary_sensor.altro", unique_id="e1_input_x"),  # unknown: untouched
    ]
    taken = {"binary_sensor.elkron_mp500_ingresso_3"}  # an id that is already in use: leave alone
    renamed = {}
    registry = SimpleNamespace(
        entities=SimpleNamespace(get_entries_for_config_entry_id=lambda _id: items),
        async_get=lambda eid: object() if eid in taken else None,
        async_update_entity=lambda eid, new_entity_id: renamed.__setitem__(eid, new_entity_id),
    )
    async_fix_entity_ids(registry, SimpleNamespace(entry_id="e1"))
    assert renamed == {
        "alarm_control_panel.sistema": "alarm_control_panel.elkron_mp500_sistema",
        "binary_sensor.ingresso_1_ingressi_princ_pt_e_1p": "binary_sensor.elkron_mp500_ingresso_1",
    }, renamed
    print("stable entity ids + one-time rename: OK")

    # 3) alarm panel exposes the session counter
    client = SimpleNamespace(bootstraps=3, model=None, paused=False)
    coordinator.data = {"inputs": [0] * 9, "global_state": b"\x00\x00"}
    panel = alarm_control_panel.ElkronAlarmPanel(coordinator, client, SimpleNamespace(entry_id="e1"))
    assert panel.entity_id == "alarm_control_panel.elkron_mp500_sistema"
    assert panel.extra_state_attributes == {"sessioni_aperte": 3, "connessione_in_pausa": False, "stato_grezzo": "00 00", "cifre_digitate": 0, "ingressi_in_allarme": [], "settori_inseriti": [], "settori_inseriti_ultimo_noto": None, "settori_letti_alle": None}
    A = alarm_control_panel.AlarmControlPanelState
    assert panel.state == A.DISARMED
    coordinator.data["global_state"] = b"\xff\x00"
    assert panel.state == A.ARMED_AWAY
    coordinator.data["global_state"] = b"\x0f\x00"  # some sectors only: never reported as disarmed
    assert panel.state == A.ARMED_CUSTOM_BYPASS
    print("alarm states + session counter attribute: OK")

    # 3b) alarm detection from bit 0x04 of the input bytes
    from custom_components.elkron_mp500.alarm import AlarmTracker
    from custom_components.elkron_mp500 import event as event_platform

    ARMED, OFF = b"\xff\x00", b"\x00\x00"
    t = AlarmTracker()
    r = t.update([0] * 9, OFF)
    assert r == {"alarm_inputs": [], "triggered": False, "alarm_memory": []}
    assert t.update([0] * 9, ARMED)["triggered"] is False
    assert t.update([2, 0, 0, 0, 0, 0, 0, 0, 0], ARMED)["triggered"] is False  # open while armed: not an alarm yet
    r = t.update([6, 0, 0, 0, 0, 0, 0, 0, 0], ARMED)  # 0x06: open and in alarm
    assert r["triggered"] and r["alarm_inputs"] == [1] and r["alarm_memory"] == [1], r
    r = t.update([4, 0, 0, 0, 0, 0, 0, 0, 0], ARMED)  # closed again, memory stays: still the same alarm
    assert r["triggered"] and r["alarm_inputs"] == [1]
    r = t.update([4, 0, 0, 0, 0, 0, 0, 0, 0], OFF)  # disarmed: alarm over, memory still shown
    assert not r["triggered"] and r["alarm_memory"] == [1]
    r = t.update([4, 0, 0, 0, 0, 0, 0, 0, 0], ARMED)  # re-armed with old memory: NOT a new alarm
    assert not r["triggered"] and r["alarm_memory"] == [1], r
    r = t.update([6, 0, 0, 0, 0, 0, 0, 0, 0], ARMED)  # same input alarming again while memory is stale: still ignored...
    assert not r["triggered"]
    r = t.update([0, 0, 0, 0, 0, 0, 4, 0, 0], ARMED)  # memory cleared, another input alarms
    assert r["triggered"] and r["alarm_inputs"] == [7], r
    # first reading already armed and in alarm (e.g. Home Assistant restarted): treated as an alarm
    assert AlarmTracker().update([4] + [0] * 8, ARMED)["triggered"]

    # partial arming: sector 2 only (02 00), PIR input 12 alarms, then disarm
    P2 = b"\x02\x00"
    t = AlarmTracker()
    t.update([0] * 25, OFF)
    assert t.update([0] * 25, P2)["triggered"] is False
    r = t.update([0] * 11 + [4] + [0] * 13, P2)
    assert r["triggered"] and r["alarm_inputs"] == [12], r
    assert not t.update([0] * 11 + [4] + [0] * 13, OFF)["triggered"]
    # old memory + more sectors armed later: not a new alarm
    t = AlarmTracker()
    t.update([4] + [0] * 8, OFF)
    assert not t.update([4] + [0] * 8, b"\x01\x00")["triggered"]
    assert not t.update([4] + [0] * 8, b"\x03\x00")["triggered"]

    coordinator.data = {"inputs": [6] + [0] * 8, "global_state": b"\x02\x00", "triggered": True, "alarm_inputs": [1], "alarm_memory": [1]}
    assert panel.state == A.TRIGGERED  # partial arming too
    coordinator.data = {"inputs": [6] + [0] * 8, "global_state": ARMED, "triggered": True, "alarm_inputs": [1], "alarm_memory": [1]}
    assert panel.state == A.TRIGGERED and panel.extra_state_attributes["ingressi_in_allarme"] == [1]
    coordinator.data["triggered"] = False
    assert panel.state == A.ARMED_AWAY
    sensors = []
    coordinator.data = {"inputs": [6] + [0] * 8, "alarm_memory": [1]}
    await binary_sensor.async_setup_entry(hass, entry, lambda ents: sensors.extend(ents))
    assert sensors[0].is_on is True and sensors[0].extra_state_attributes["allarme"] is True  # 0x06 is open
    assert sensors[9].is_on is True and sensors[9].extra_state_attributes == {"ingressi": [1]}
    coordinator.data = {"inputs": [4] + [0] * 8, "alarm_memory": [1]}
    assert sensors[0].is_on is False  # 0x04: closed, only remembered
    print("alarm detection (bit 0x04, stale memory, restart): OK")

    # 3c) event entity: one event per start and per end
    fired = []
    coordinator.data = {"triggered": False}
    ev = event_platform.ElkronAlarmEvent(coordinator, SimpleNamespace(entry_id="e1"))
    ev._trigger_event = lambda kind, attrs=None: fired.append((kind, attrs))
    ev.async_write_ha_state = lambda: None
    for flag, ins in ((False, []), (True, [1]), (True, [1]), (False, [])):
        coordinator.data = {"triggered": flag, "alarm_inputs": ins}
        event_platform.CoordinatorEntity._handle_coordinator_update = lambda self: None
        ev._handle_coordinator_update()
    assert fired == [("alarm_triggered", {"ingressi": [1]}), ("alarm_stopped", {"ingressi": []})], fired
    assert ev.entity_id == "event.elkron_mp500_allarme"
    print("alarm event entity: OK")

    # 3d) Repairs issue: raised only after 5 minutes of failures, never during a pause
    import time as _time
    from custom_components.elkron_mp500 import ElkronCoordinator, ir

    calls = []
    ir.async_create_issue = lambda *a, **k: calls.append(("create", a[2]))
    ir.async_delete_issue = lambda *a, **k: calls.append(("delete", a[2]))
    c = ElkronCoordinator.__new__(ElkronCoordinator)
    c.hass, c._first_failure = object(), None
    real = _time.monotonic
    now = [1000.0]
    integration.time.monotonic = lambda: now[0]
    c._update_connection_issue(False)
    now[0] += 299
    c._update_connection_issue(False)
    assert [x for x in calls if x[0] == "create"] == []
    now[0] += 2
    c._update_connection_issue(False)
    assert ("create", "connection_lost") in calls
    calls.clear()
    c._update_connection_issue(False, paused=True)  # paused on purpose: issue cleared
    assert calls == [("delete", "connection_lost")] and c._first_failure is None
    integration.time.monotonic = real
    print("Repairs issue after 5 minutes: OK")

    # 3e) login counter: restarts and reloads are not "extra" logins
    class FakeStore:
        saved = None

        def __init__(self, *a, **k):
            pass

        async def async_load(self):
            return FakeStore.saved

        def async_delay_save(self, getter, delay):
            FakeStore.saved = getter()

    real_store = integration.Store
    integration.Store = FakeStore
    try:
        lc = integration.LoginCounter(object(), "e1")
        await lc.async_load()
        lc.register_start()
        lc.increment()  # the login of this start
        assert (lc.count, lc.starts, lc.extra) == (1, 1, 0)
        lc2 = integration.LoginCounter(object(), "e1")  # Home Assistant restarted
        await lc2.async_load()
        lc2.register_start()
        lc2.increment()
        assert (lc2.count, lc2.starts, lc2.extra) == (2, 2, 0), (lc2.count, lc2.starts)
        lc2.increment()  # the session dropped and was reopened
        assert lc2.extra == 1
        lc2.register_web_session(); lc2.increment()  # planned web session + its login: not extra
        assert (lc2.count, lc2.web, lc2.extra) == (4, 1, 1)
        lc2.reset()
        assert (lc2.count, lc2.starts, lc2.web, lc2.extra) == (0, 0, 0, 0)
        # a counter saved by the previous version (no "starts") starts clean
        FakeStore.saved = {"count": 12, "since": "2026-12-03T08:15:44+00:00"}
        old = integration.LoginCounter(object(), "e1")
        await old.async_load()
        assert (old.count, old.starts, old.extra) == (0, 0, 0)
        # more starts than logins (setup retried before logging in) never goes negative
        old.register_start(); old.register_start()
        assert old.extra == 0
        # entities
        from custom_components.elkron_mp500 import sensor as sensor_platform
        lc3 = integration.LoginCounter(object(), "e1")
        lc3.count, lc3.starts = 5, 2
        sens = sensor_platform.ElkronLoginExtraSensor(coordinator, lc3, SimpleNamespace(entry_id="e1"))
        assert sens.native_value == 3 and sens.entity_id == "sensor.elkron_mp500_login_extra"
        assert sens.extra_state_attributes["avvii"] == 2 and sens.extra_state_attributes["sessioni_web"] == 0 and sens.available
    finally:
        integration.Store = real_store
    print("login counter (starts vs extra logins): OK")

    # 4) options flow
    coordinator.data = {"inputs": [0] * 9}
    entry = SimpleNamespace(
        entry_id="e1",
        data={"host": "192.168.1.50"},
        options={const.CONF_NAMES: {"1": "Ingresso principale"}},
    )
    fake_hass = _Hass(
        data={const.DOMAIN: {"e1": {"coordinator": coordinator}}},
        config_entries=SimpleNamespace(
            async_get_known_entry=lambda _id: entry, async_update_entry=FakeEntries().async_update_entry
        ),
    )

    def new_flow():
        flow = config_flow.ElkronConfigFlow.async_get_options_flow(entry)
        flow.hass, flow.handler = fake_hass, "e1"
        return flow

    flow = new_flow()
    form = await flow.async_step_settings()
    keys = [str(k) for k in form["data_schema"].schema]
    expected = ["scan_interval", "web_user", "web_password", "refresh_structure", "disarm_code", "clear_disarm_code", "allow_scheduled_disarm"] + [
        k for i in range(1, 10) for k in (f"name_{i}", f"type_{i}")
    ]
    assert keys == expected, keys

    # plain save: no web call, names kept, structure untouched
    validated = form["data_schema"]({"scan_interval": "30", "name_7": "Porta blindata", "type_7": "door"})
    result = await flow.async_step_settings(validated)
    assert result["data"] == {"scan_interval": 30, "names": {"7": "Porta blindata"}, "types": {"7": "door"}, "allow_scheduled_disarm": False}, result
    v2 = form["data_schema"]({"scan_interval": "30", "allow_scheduled_disarm": True})
    r2 = await new_flow().async_step_settings(v2)
    assert r2["data"]["allow_scheduled_disarm"] is True, r2

    # refresh: panel names replace the manual ones and the structure is stored
    async def ok_fetch(host, user, pwd, timeout=8.0):
        assert (host, user, pwd) == ("192.168.1.50", "u", "p")
        return STRUCTURE

    config_flow.fetch_structure = ok_fetch
    validated = form["data_schema"](
        {"scan_interval": 45, "refresh_structure": True, "name_1": "x", "web_user": "u", "web_password": "p"}
    )
    result = await new_flow().async_step_settings(validated)
    assert entry.data == {"host": "192.168.1.50"}  # login is not stored
    assert result["data"][const.CONF_NAMES] == {} and result["data"][const.CONF_STRUCTURE] == STRUCTURE, result

    # With a running client, its web session is released while the names are read, then resumed
    events = []

    class FakeClient:
        async def pause(self, minutes=15):
            events.append(("pause", minutes))

        def resume(self):
            events.append("resume")

        async def run_web_session(self, factory, pause_minutes=5):
            events.append(("pause", pause_minutes))
            try:
                return await factory()
            finally:
                events.append("resume")

    async def fetch_events(host, user, pwd, timeout=8.0):
        events.append("fetch")
        return STRUCTURE

    config_flow.fetch_structure = fetch_events
    fake_hass.data[const.DOMAIN]["e1"]["client"] = FakeClient()
    await new_flow().async_step_settings(validated)
    assert events == [("pause", 2), "fetch", "resume"], events
    events.clear()

    async def failing_fetch(*a, **k):
        raise ElkronBusyError("busy")

    config_flow.fetch_structure = failing_fetch
    await new_flow().async_step_settings(validated)
    assert events == [("pause", 2), "resume"], events  # resumed even when the read fails
    del fake_hass.data[const.DOMAIN]["e1"]["client"]
    config_flow.fetch_structure = ok_fetch
    print("options refresh pauses and resumes the connection: OK")

    # refresh while the panel is busy: error shown, nothing saved
    async def busy_fetch(*a, **k):
        raise ElkronBusyError("busy")

    config_flow.fetch_structure = busy_fetch
    result = await new_flow().async_step_settings(validated)
    assert result["type"].value == "form" and result["errors"] == {"base": "web_busy"}, result

    # refresh without credentials
    validated = form["data_schema"]({"scan_interval": 45, "refresh_structure": True})
    result = await new_flow().async_step_settings(validated)
    assert result["errors"] == {"base": "web_credentials_missing"}, result
    print("options flow (save, refresh, busy, no credentials): OK")

    try:
        form["data_schema"]({"scan_interval": 0})
    except Exception:
        print("interval 0 rejected: OK")
    else:
        raise AssertionError("interval 0 must be rejected")
    # 5) first setup: TCP check, then names with one web login; errors map to messages
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def read_state(self):
            return {"inputs": [0] * 9, "global_state": b"\x00\x00"}

        async def close(self):
            pass

    config_flow.ElkronTcpClient = FakeClient
    calls = []

    async def fetch(host, user, pwd, timeout=8.0):
        calls.append((host, user))
        return STRUCTURE

    config_flow.fetch_structure = fetch

    def new_setup_flow():
        flow = config_flow.ElkronConfigFlow()
        flow.hass = SimpleNamespace()

        async def set_uid(uid, **k):
            flow.uid = uid

        flow.async_set_unique_id = set_uid
        flow._abort_if_unique_id_configured = lambda **k: None
        flow.context = {}
        return flow

    base = {"host": "192.168.1.50", "port": 5555, "scan_interval": 2}
    res = await new_setup_flow().async_step_user({**base, "web_user": "u", "web_password": "p"})
    assert res["type"].value == "create_entry", res
    assert res["data"] == {
        "host": "192.168.1.50", "port": 5555, "scan_interval": 2, "plant_id": "55555555", "tech_code": "000000"
    }, res["data"]  # web login not stored
    assert res["options"] == {"structure": STRUCTURE} and calls == [("192.168.1.50", "u")]
    res = await new_setup_flow().async_step_user(base)  # no web login: names stay generic
    assert res["type"].value == "create_entry" and res["options"] == {}, res
    assert len(calls) == 1
    res = await new_setup_flow().async_step_user({**base, "web_user": "u"})  # password missing
    assert res["errors"] == {"base": "web_credentials_missing"}, res
    res = await new_setup_flow().async_step_user({**base, "plant_id": "123"})  # wrong length
    assert res["errors"] == {"plant_id": "invalid_plant_id"}, res
    res = await new_setup_flow().async_step_user({**base, "tech_code": "12ab"})
    assert res["errors"] == {"tech_code": "invalid_tech_code"}, res
    res = await new_setup_flow().async_step_user({**base, "plant_id": "12345678", "tech_code": "123456"})
    assert res["data"]["plant_id"] == "12345678" and res["data"]["tech_code"] == "123456"
    from custom_components.elkron_mp500.protocol import ElkronAuthError

    class RefusedClient(FakeClient):
        async def read_state(self):
            raise ElkronAuthError("no")

    config_flow.ElkronTcpClient = RefusedClient
    res = await new_setup_flow().async_step_user(base)
    assert res["errors"] == {"base": "local_auth_failed"}, res
    print("first setup flow (codes, with and without web login): OK")
    print("ALL HA-SIDE TESTS PASSED")


asyncio.run(main())


# ---- disarm code (1.5.0) ----
from custom_components.elkron_mp500.disarm_code import hash_code, verify_code, valid_code, AttemptLimiter
s, h = hash_code("123456")
assert verify_code("123456", s, h) and not verify_code("654321", s, h)
assert not verify_code(None, s, h) and not verify_code("12345", s, h)
assert valid_code("000000") and not valid_code("12a456") and not valid_code("1234567")
lim = AttemptLimiter(3, 60)
for _ in range(3): lim.failed()
assert lim.seconds_locked() > 0
lim.succeeded(); assert lim.seconds_locked() == 0
print("disarm code OK")

# entity-level disarm gate
from unittest.mock import AsyncMock, MagicMock
from types import SimpleNamespace as _N
from homeassistant.exceptions import ServiceValidationError
from custom_components.elkron_mp500.alarm_control_panel import ElkronAlarmPanel
from custom_components.elkron_mp500.const import CONF_DISARM_SALT, CONF_DISARM_HASH


async def _gate():
    client = MagicMock(); client.model = "x"; client.disarm = AsyncMock()
    coord = MagicMock(); coord.async_request_refresh = AsyncMock(); coord.data = {}
    s, h = hash_code("123456")
    entry = _N(entry_id="e", options={CONF_DISARM_SALT: s, CONF_DISARM_HASH: h}, data={})
    ent = ElkronAlarmPanel(coord, client, entry); ent.hass = _Hass()
    assert ent.code_format is not None and ent._attr_code_arm_required is False
    for bad in (None, "", "111111"):
        try:
            await ent.async_alarm_disarm(bad); raise SystemExit("no error")
        except ServiceValidationError:
            pass
    client.disarm.assert_not_called()
    await ent.async_alarm_disarm("123456"); client.disarm.assert_awaited_once()
    # no code configured -> unchanged behaviour
    entry2 = _N(entry_id="e", options={}, data={})
    ent2 = ElkronAlarmPanel(coord, client, entry2); ent2.hass = _Hass()
    assert ent2.code_format is None
    await ent2.async_alarm_disarm(None)
    assert client.disarm.await_count == 2
    # lockout after 5 wrong
    for _ in range(5):
        try: await ent.async_alarm_disarm("000000")
        except ServiceValidationError: pass
    try:
        await ent.async_alarm_disarm("123456"); raise SystemExit("not locked")
    except ServiceValidationError as e:
        assert "bloccato" in str(e)
    assert _Hass.calls >= 5  # the PBKDF2 check always goes through the executor
    print("entity disarm gate OK")

import asyncio as _a
_a.run(_gate())


async def _keypad():
    client = MagicMock(); client.model = "x"; client.disarm = AsyncMock()
    coord = MagicMock(); coord.async_request_refresh = AsyncMock()
    coord.data = {"global_state": b"\xff\x00"}
    s, h = hash_code("123456")
    entry = _N(entry_id="e", options={CONF_DISARM_SALT: s, CONF_DISARM_HASH: h}, data={})
    ent = ElkronAlarmPanel(coord, client, entry); ent.async_write_ha_state = lambda: None; ent.hass = _Hass()
    for k in "1234567": await ent.async_keypad_press(k)
    assert ent.extra_state_attributes["cifre_digitate"] == 6   # capped at 6
    await ent.async_keypad_press("C"); assert ent.extra_state_attributes["cifre_digitate"] == 0
    for k in "123456": await ent.async_keypad_press(k)
    tasks = []
    ent.hass.async_create_task = lambda c: tasks.append(c)
    await ent.async_keypad_submit()
    for c in tasks: await c
    client.disarm.assert_awaited_once(); assert ent._digits == ""
    for k in "111111": await ent.async_keypad_press(k)
    try:
        await ent.async_keypad_submit(); raise SystemExit("accepted wrong")
    except ServiceValidationError: pass
    assert client.disarm.await_count == 1 and ent._digits == ""
    print("keypad OK")

_a.run(_keypad())


async def _backoff():
    from custom_components.elkron_mp500 import protocol as P
    c = P.ElkronTcpClient("192.168.1.50", 5555)
    calls = []

    async def boom(path, payload=None):
        calls.append(path)
        raise P.ElkronProtocolError(f"HTTP {path}: stato 404")
    c._http_request = boom
    try:
        await c._ensure_http_session(); raise SystemExit("no error")
    except P.ElkronProtocolError:
        pass
    n = len(calls)
    try:
        await c._ensure_http_session(); raise SystemExit("no backoff")
    except P.ElkronBusyError:
        pass
    assert len(calls) == n, "panel contacted during backoff"
    c._retry_at = 0  # delay expired
    try:
        await c._ensure_http_session()
    except P.ElkronProtocolError:
        pass
    assert len(calls) == 2 * n and c._failures == 2
    print("backoff OK")

_a.run(_backoff())


async def _no_leak():
    from custom_components.elkron_mp500 import protocol as P
    c = P.ElkronTcpClient("192.168.1.50", 5555)
    calls = []

    async def fake(path, payload=None):
        calls.append(path)
        if path == "/user/clogin.cgi":
            return {"result": "ACK", "data": {"authlevel": 5}}
        if path == "/sys/mode.cgi" and payload == P.CMD_MODE_3:
            raise P.ElkronRejectedError("mode NAK")
        return {"result": "ACK", "data": {}}
    c._http_request = fake
    try:
        await c._ensure_http_session(); raise SystemExit("no error")
    except P.ElkronRejectedError:
        pass
    assert calls[-1] == "/user/logout.cgi", calls  # login is not left open
    assert c._http is None
    print("no login left open after a failed bootstrap: OK")

_a.run(_no_leak())


# scheduled_disarm: refused unless the option is on; works without a code
async def _sched():
    from custom_components.elkron_mp500.const import CONF_ALLOW_SCHEDULED_DISARM
    client = MagicMock(); client.model = "x"; client.disarm = AsyncMock()
    coord = MagicMock(); coord.async_request_refresh = AsyncMock(); coord.data = {}
    s, h = hash_code("123456")
    off = _N(entry_id="e", options={CONF_DISARM_SALT: s, CONF_DISARM_HASH: h}, data={})
    ent = ElkronAlarmPanel(coord, client, off); ent.hass = _Hass()
    try:
        await ent.async_scheduled_disarm(); raise SystemExit("allowed while off")
    except ServiceValidationError:
        pass
    client.disarm.assert_not_called()
    on = _N(entry_id="e", options={CONF_DISARM_SALT: s, CONF_DISARM_HASH: h,
                                   CONF_ALLOW_SCHEDULED_DISARM: True}, data={})
    ent = ElkronAlarmPanel(coord, client, on); ent.hass = _Hass()
    await ent.async_scheduled_disarm()
    client.disarm.assert_awaited_once()
    # the normal path still needs the code
    try:
        await ent.async_alarm_disarm(None); raise SystemExit("code skipped")
    except ServiceValidationError:
        pass
    assert client.disarm.await_count == 1
    print("scheduled_disarm gate: OK")

_a.run(_sched())


# ---- weekly schedule engine ------------------------------------------------
from datetime import datetime as _dt
from custom_components.elkron_mp500 import schedule as S

assert S.valid_time("7:05") == "07:05" and S.valid_time("23:45:00") == "23:45"
assert S.valid_time("24:00") is None and S.valid_time("x") is None
for bad, key in (({"time": "9", "days": ["mon"], "action": "arm"}, "invalid_time"),
                 ({"time": "9:00", "days": [], "action": "arm"}, "no_days"),
                 ({"time": "9:00", "days": ["mon"], "action": "x"}, "invalid_action"),
                 ({"time": "9:00", "days": ["mon"], "action": "arm", "sectors": ["9"]}, "invalid_sectors")):
    try:
        S.normalize_slot(bad); raise SystemExit("accepted " + key)
    except ValueError as e:
        assert str(e) == key, (e, key)
a = S.normalize_slot({"time": "23:45", "days": ["mon", "tue"], "action": "arm"})
d = S.normalize_slot({"time": "7:25", "days": list(S.DAYS), "action": "disarm"})
mon = _dt(2026, 12, 7, 23, 45); wed = _dt(2026, 12, 9, 23, 45)
assert [x["id"] for x in S.due_slots([a, d], mon)] == [a["id"]]
assert S.due_slots([a, d], wed) == []
assert [x["id"] for x in S.due_slots([a, d], _dt(2026, 12, 9, 7, 25))] == [d["id"]]
a2 = dict(a, enabled=False); assert S.due_slots([a2], mon) == []



def _stub_store(sch):
    sch._store = _N(async_save=AsyncMock(), async_load=AsyncMock(return_value=None))
    return sch

S.VERIFY_DELAY = 0


async def _sched_engine():
    class St:  # state of the panel
        raw = b"\x00\x00"; inputs = [0] * 8
    client = MagicMock(); client.arm = AsyncMock(); client.disarm = AsyncMock()
    coord = MagicMock(); coord.async_request_refresh = AsyncMock()
    coord.data = {"global_state": b"\x00\x00", "inputs": [0] * 8}
    fired = []
    hass = _N(data={}, config=_N(config_dir="/tmp"), loop=None, states=_N(get=lambda e: None), bus=_N(async_fire=lambda ev, data: fired.append(data)))
    entry = _N(entry_id="e", options={}, data={})
    sch = _stub_store(S.ElkronScheduler(hass, entry, coord, client))
    async def _arm_effect(*a, **k): coord.data["global_state"] = b"\xff\x00"
    client.arm.side_effect = _arm_effect
    arm = S.normalize_slot({"time": "23:45", "days": list(S.DAYS), "action": "arm"})
    dis = S.normalize_slot({"time": "7:25", "days": list(S.DAYS), "action": "disarm"})
    import homeassistant.components.persistent_notification as pn
    pn.async_create = lambda *a, **k: None
    assert await sch.async_run(arm) == S.DONE; client.arm.assert_awaited_once()
    coord.data["global_state"] = b"\xff\x00"
    assert await sch.async_run(arm) == S.SKIPPED_STATE; assert client.arm.await_count == 1
    # disarm refused while the no-code option is off
    assert await sch.async_run(dis) == S.SKIPPED_NO_CODE_OPTION; client.disarm.assert_not_called()
    entry.options = {const.CONF_ALLOW_SCHEDULED_DISARM: True}
    assert await sch.async_run(dis) == S.DONE; client.disarm.assert_awaited_once()
    coord.data["global_state"] = b"\x00\x00"
    assert await sch.async_run(dis) == S.SKIPPED_STATE; assert client.disarm.await_count == 1
    # open input blocks arming unless allowed
    coord.data["inputs"] = [0, 0, 0, 0, 0, 0, 2, 0]
    assert await sch.async_run(arm) == S.SKIPPED_OPEN and client.arm.await_count == 1
    assert fired[-1]["open_inputs"] == ["Ingresso 7"], fired[-1]
    arm2 = dict(arm, arm_if_open=True)
    assert await sch.async_run(arm2) == S.DONE and client.arm.await_count == 2
    # master switch off
    sch.enabled = False
    assert await sch.async_run(arm) == S.SKIPPED_OFF
    # a failing command is reported, not raised
    sch.enabled = True; coord.data["inputs"] = [0] * 8; coord.data["global_state"] = b"\x00\x00"
    client.arm.side_effect = RuntimeError("boom")
    assert await sch.async_run(arm) == S.FAILED
    # next run
    sch.slots = [arm, dis]
    nxt = sch.next_run(_dt(2026, 12, 7, 12, 0)); assert nxt[0] == _dt(2026, 12, 7, 23, 45), nxt
    nxt = sch.next_run(_dt(2026, 12, 7, 23, 46)); assert nxt[0] == _dt(2026, 12, 8, 7, 25), nxt
    print("scheduler engine: OK")

_a.run(_sched_engine())


async def _sched_flow():
    class FakeSched:
        def __init__(self):
            self.slots = []; self.programs = [{"id": "normale", "name": "Normale", "enabled": True}]
        def get_program(self, i): return next((p for p in self.programs if p["id"] == i), None)
        def slots_of(self, i): return [x for x in self.slots if x["program"] == i]
        async def async_add_program(self, name):
            if any(p["name"] == name for p in self.programs): raise ValueError("program_exists")
            self.programs.append({"id": name.lower(), "name": name, "enabled": True})
        async def async_rename_program(self, i, name): self.get_program(i)["name"] = name
        async def async_delete_program(self, i):
            if len(self.programs) <= 1: raise ValueError("last_program")
            self.programs = [p for p in self.programs if p["id"] != i]
        async def async_upsert(self, raw):
            slot = S.normalize_slot(raw); self.slots.append(slot); return slot
        async def async_delete(self, i): self.slots = [s for s in self.slots if s["id"] != i]
    fs = FakeSched()
    flow = config_flow.ElkronOptionsFlow()
    flow.hass = _N(data={const.DOMAIN: {"e1": {"scheduler": fs}}})
    flow.handler = "e1"
    type(flow).config_entry = property(lambda self: _N(entry_id="e1", options={}, data={}))
    menu = await flow.async_step_init()
    assert menu["type"] == "menu" and menu["menu_options"] == ["settings", "sectors", "schedule"], menu
    m = await flow.async_step_schedule()
    assert m["menu_options"] == ["slot_add", "program_add", "program_rename", "schedule_done"], m
    form = await flow.async_step_slot_add()
    assert form["type"] == "form"
    ok = {"action": "disarm", "time": "07:25:00", "days": ["mon", "tue"], "sectors": [], "arm_if_open": False}
    res = await flow.async_step_slot_add(ok)
    assert res["type"] == "menu" and len(fs.slots) == 1 and fs.slots[0]["time"] == "07:25", res
    assert "07:25 Disinserisci" in res["description_placeholders"]["fasce"]
    bad = await flow.async_step_slot_add(dict(ok, sectors=["7"]))
    assert bad["type"] == "form" and bad["errors"] == {"base": "sectors_need_access"}, bad
    sid = fs.slots[0]["id"]
    ed = await flow.async_step_slot_edit({"slot": sid}); assert ed["step_id"] == "slot_edit_form"
    await flow.async_step_slot_edit_form(dict(ok, time="08:00"))
    assert fs.slots[-1]["time"] == "08:00"
    await flow.async_step_slot_delete({"slot": sid})
    assert all(s["id"] != sid for s in fs.slots)
    # programs
    m = await flow.async_step_schedule(); assert "program_delete" not in m["menu_options"] and "program_add" in m["menu_options"]
    assert "▸ Normale (attivo)" in m["description_placeholders"]["fasce"]
    r = await flow.async_step_program_add({"name": "Vacanza"}); assert r["type"] == "menu" and len(fs.programs) == 2
    r = await flow.async_step_program_add({"name": "Vacanza"}); assert r["errors"] == {"base": "program_exists"}
    m = await flow.async_step_schedule(); assert "program_delete" in m["menu_options"]
    f = await flow.async_step_program_rename({"program": "vacanza"}); assert f["step_id"] == "program_rename_name"
    await flow.async_step_program_rename_name({"name": "Ferie"}); assert fs.get_program("vacanza")["name"] == "Ferie"
    r = await flow.async_step_program_delete({"program": "vacanza", "confirm": False}); assert r["errors"] == {"base": "confirm_needed"}
    r = await flow.async_step_program_delete({"program": "vacanza", "confirm": True}); assert r["type"] == "menu" and len(fs.programs) == 1
    done = await flow.async_step_schedule_done(); assert done["type"] == "create_entry"
    print("schedule options flow: OK")

_a.run(_sched_flow())


# ---- sectors: control, schedule slots, options step, services ----------------
from custom_components.elkron_mp500 import sectors as SEC
from custom_components.elkron_mp500.const import CONF_SECTOR_USER, CONF_SECTOR_PWD_HASH, CONF_SECTOR_CODE

assert S.normalize_slot({"time": "23:45", "days": ["mon"], "action": "arm", "sectors": ["7", 7, 1]})["sectors"] == [1, 7]
assert SEC.clean_zones(["7", 1]) == [1, 7]
for bad in ([], [0], [9], None):
    try:
        SEC.clean_zones(bad); raise SystemExit("accepted")
    except ValueError:
        pass


async def _sectors():
    calls = []

    async def fake_web(host, user, pwd, code, action=None, zones=None, timeout=10.0):
        calls.append((host, user, pwd, code, action, zones))
        return [1, 2, 3, 4, 5, 6, 8], True

    SEC.web_sectors = fake_web
    sessions = []

    class Client:
        host = "1.2.3.4"
        async def run_web_session(self, factory):
            sessions.append("in"); r = await factory(); sessions.append("out"); return r
    entry = _N(entry_id="e", options={}, data={}, )
    hass = _N(data={})
    sc = SEC.SectorControl(hass, entry, Client())
    assert not sc.configured
    try:
        await sc.async_command("disarm", [7]); raise SystemExit("no access error")
    except SEC.SectorAccessMissing:
        pass
    entry.options = {CONF_SECTOR_USER: "u", CONF_SECTOR_PWD_HASH: "h", CONF_SECTOR_CODE: "123456"}
    assert sc.configured
    zones, ex = await sc.async_command("disarm", [7])
    assert calls[-1] == ("1.2.3.4", "u", "h", "123456", "deactivate", [7]) and ex and sc.last_zones == zones
    await sc.async_command("arm", ["7"]); assert calls[-1][4] == "activate"
    assert sessions == ["in", "out", "in", "out"]

    # schedule slots with sectors
    from types import SimpleNamespace
    coord = MagicMock(); coord.async_request_refresh = AsyncMock()
    structure = {"sensors": {"1": {"name": "A", "sectors": [1]}, "7": {"name": "Porta", "sectors": [7]}, "9": {"name": "Eir", "sectors": [7]}}}
    entry.options = dict(entry.options, structure=structure)
    coord.data = {"global_state": b"\xff\x00", "inputs": [2, 0, 0, 0, 0, 0, 0, 0, 0]}  # only input 1 open
    fired = []
    h = _N(data={}, config=_N(config_dir="/tmp"), loop=None, states=_N(get=lambda e: None), bus=_N(async_fire=lambda ev, d: fired.append(d)))
    sch = _stub_store(S.ElkronScheduler(h, entry, coord, Client(), sc))
    arm7 = S.normalize_slot({"time": "23:45", "days": list(S.DAYS), "action": "arm", "sectors": [7]})
    dis7 = S.normalize_slot({"time": "7:25", "days": list(S.DAYS), "action": "disarm", "sectors": [7]})
    assert "settori 7" in S.describe(arm7)
    # open input 1 is in another sector: arming sector 7 is not blocked
    assert await sch.async_run(arm7) == S.DONE and calls[-1][4:] == ("activate", [7])
    # input 9 (sector 7) open: blocked
    coord.data["inputs"] = [0] * 6 + [0, 0, 2]
    assert await sch.async_run(arm7) == S.SKIPPED_OPEN and fired[-1]["open_inputs"] == ["Ingresso 9"]
    # disarm needs the no-code option
    assert await sch.async_run(dis7) == S.SKIPPED_NO_CODE_OPTION
    entry.options[const.CONF_ALLOW_SCHEDULED_DISARM] = True
    assert await sch.async_run(dis7) == S.DONE and calls[-1][4:] == ("deactivate", [7])
    # already in the wanted state -> skipped
    async def noop(*a, **k): return [1], False
    SEC.web_sectors = noop
    assert await sch.async_run(dis7) == S.SKIPPED_STATE
    # no access configured
    entry.options = {const.CONF_ALLOW_SCHEDULED_DISARM: True}
    r = await sch.async_run(dis7); assert r == S.FAILED
    print("sector control + sector slots: OK")

_a.run(_sectors())


async def _sector_flow():
    import custom_components.elkron_mp500.config_flow as cf
    seen = []

    async def fake_web(host, user, pwd, code, action=None, zones=None, timeout=10.0):
        seen.append((user, pwd, code, action))
        if code == "000000":
            raise cf.ElkronCodeError("x")
        if pwd == cf.password_hash("bad"):
            raise cf.ElkronAuthError("x")
        return [1], False
    cf.web_sectors = fake_web

    class Client:
        async def run_web_session(self, f): return await f()
    opts = {"names": {"1": "x"}}
    entry = _N(entry_id="e1", options=opts, data={"host": "h"})
    flow = cf.ElkronOptionsFlow()
    flow.hass = _N(data={const.DOMAIN: {"e1": {"client": Client(), "coordinator": _N(data=None)}}})
    flow.handler = "e1"
    type(flow).config_entry = property(lambda self: entry)
    form = await flow.async_step_sectors()
    assert form["step_id"] == "sectors"
    r = await flow.async_step_sectors({"sector_user": "u"})
    assert r["errors"] == {"base": "sector_access_incomplete"}
    r = await flow.async_step_sectors({"sector_user": "u", "sector_password": "p", "sector_code": "000000"})
    assert r["errors"] == {"base": "sector_code_rejected"}
    r = await flow.async_step_sectors({"sector_user": "u", "sector_password": "bad", "sector_code": "123456"})
    assert r["errors"] == {"base": "web_login_failed"}
    r = await flow.async_step_sectors({"sector_user": "u", "sector_password": "p", "sector_code": "123456"})
    d = r["data"]
    assert d[CONF_SECTOR_USER] == "u" and d[CONF_SECTOR_CODE] == "123456" and d["names"] == {"1": "x"}
    assert d[CONF_SECTOR_PWD_HASH] == cf.password_hash("p") != "p" and "p" not in d.values()
    assert seen[-1][3] == "check"  # tested without changing anything
    # editing again with empty password/code keeps the saved ones
    entry.options = d
    r = await flow.async_step_sectors({"sector_user": "u2"})
    assert r["data"][CONF_SECTOR_PWD_HASH] == d[CONF_SECTOR_PWD_HASH] and r["data"][CONF_SECTOR_CODE] == "123456" and r["data"][CONF_SECTOR_USER] == "u2"
    r = await flow.async_step_sectors({"clear_sector_access": True})
    assert CONF_SECTOR_USER not in r["data"] and r["data"]["names"] == {"1": "x"}
    # the settings step must not drop the saved access
    flow2 = cf.ElkronOptionsFlow(); flow2.hass = flow.hass; flow2.handler = "e1"
    form = await flow2.async_step_settings()
    v = form["data_schema"]({"scan_interval": "30"})
    r = await flow2.async_step_settings(v)
    assert r["data"][CONF_SECTOR_CODE] == "123456", r
    print("sector access options step: OK")

_a.run(_sector_flow())


async def _sector_services():
    cl = MagicMock(); cl.model = "x"; cl.disarm = AsyncMock()
    coord = MagicMock(); coord.async_request_refresh = AsyncMock(); coord.data = {}
    s_, h_ = hash_code("123456")
    entry = _N(entry_id="e", options={CONF_DISARM_SALT: s_, CONF_DISARM_HASH: h_}, data={})
    calls = []
    class SC:
        configured = False
        last_zones = None; last_zones_at = None
        async def async_command(self, a, z): calls.append((a, z)); return [], True
    sc = SC()
    ent = ElkronAlarmPanel(coord, cl, entry)
    ent.hass = _N(data={const.DOMAIN: {"e": {"sectors": sc}}}, async_add_executor_job=_Hass().async_add_executor_job)
    try:
        await ent.async_arm_sectors([7]); raise SystemExit("not configured")
    except ServiceValidationError:
        pass
    sc.configured = True
    await ent.async_arm_sectors([7]); assert calls == [("arm", [7])]
    try:
        await ent.async_disarm_sectors([7]); raise SystemExit("code skipped")
    except ServiceValidationError:
        pass
    await ent.async_disarm_sectors([7], "123456"); assert calls[-1] == ("disarm", [7])
    print("sector services (code required to disarm): OK")

_a.run(_sector_services())


async def _sector_skip():
    calls = []

    async def fake_web(*a, **k):
        calls.append(a[4:]); return [2, 3, 4, 5, 6, 7, 8], True
    SEC.web_sectors = fake_web
    coord = _N(last_update_success=True, data={"global_state": b"\xfe\x00"})
    client = _N(host="h", paused=False)
    async def run_web_session(f): return await f()
    client.run_web_session = run_web_session
    entry = _N(entry_id="e", options={CONF_SECTOR_USER: "u", CONF_SECTOR_PWD_HASH: "h", CONF_SECTOR_CODE: "1"}, data={})
    sc = SEC.SectorControl(_N(data={}), entry, client, coord)
    z, ex = await sc.async_command("disarm", [1]); assert ex is False and calls == [] and z == [2, 3, 4, 5, 6, 7, 8]
    z, ex = await sc.async_command("arm", [2, 3]); assert ex is False and calls == []
    z, ex = await sc.async_command("arm", [1]); assert ex is True and len(calls) == 1      # sector 1 is not armed: command sent
    z, ex = await sc.async_command("disarm", [7]); assert ex is True and len(calls) == 2   # sector 7 is armed: command sent
    coord.last_update_success = False                                                       # stale state: ask the panel
    await sc.async_command("disarm", [1]); assert len(calls) == 3
    coord.last_update_success = True; client.paused = True
    await sc.async_command("disarm", [1]); assert len(calls) == 4
    print("sector commands skipped when the polled state already matches: OK")

_a.run(_sector_skip())


# ---- programs, history, post-arm check ----------------------------------------
async def _programs():
    coord = MagicMock(); coord.async_request_refresh = AsyncMock()
    coord.data = {"global_state": b"\x00\x00", "inputs": [0] * 9}
    client = MagicMock(); client.arm = AsyncMock(); client.disarm = AsyncMock()
    h = _N(data={}, config=_N(config_dir="/tmp"), loop=None, states=_N(get=lambda e: None),
           bus=_N(async_fire=lambda ev, d: None))
    entry = _N(entry_id="e", options={const.CONF_ALLOW_SCHEDULED_DISARM: True}, data={})
    sch = _stub_store(S.ElkronScheduler(h, entry, coord, client))
    assert [p["id"] for p in sch.programs] == ["normale"]
    added = []
    sch.on_program_added = added.append
    vac = await sch.async_add_program("Vacanza")
    assert vac["id"] == "vacanza" and added == [vac]
    for bad, key in (("  ", "invalid_program_name"), ("vacanza", "program_exists")):
        try:
            await sch.async_add_program(bad); raise SystemExit("accepted " + key)
        except ValueError as e:
            assert str(e) == key
    assert (await sch.async_add_program("Vacanza 2"))["id"] == "vacanza_2"
    a = await sch.async_upsert({"time": "23:45", "days": ["mon"], "action": "arm", "program": "normale"})
    b = await sch.async_upsert({"time": "23:45", "days": ["mon"], "action": "arm", "program": "vacanza"})
    assert sch.slots_of("vacanza") == [b]
    mon = _dt(2026, 12, 7, 23, 45)
    assert {x["id"] for x in S.due_slots(sch.slots, mon, sch.active_program_ids())} == {a["id"], b["id"]}
    await sch.async_set_program_enabled("vacanza", False)
    assert [x["id"] for x in S.due_slots(sch.slots, mon, sch.active_program_ids())] == [a["id"]]
    assert sch.next_run(_dt(2026, 12, 7, 12, 0), "vacanza")[1]["id"] == b["id"]   # per-program view still works
    # a slot of a program that is off does nothing
    assert await sch.async_run(b) == S.SKIPPED_PROGRAM_OFF; client.arm.assert_not_called()
    await sch.async_set_program_enabled("vacanza", True)
    # arm command ok, but the panel reports a sector not armed -> armed_incomplete
    async def _partial(*x, **k): coord.data["global_state"] = b"\xbf\x00"
    client.arm.side_effect = _partial
    import homeassistant.components.persistent_notification as pn
    pn.async_create = lambda *x, **k: None
    assert await sch.async_run(a) == S.ARMED_INCOMPLETE and sch.last_run["result"] == "armed_incomplete"
    # sector slot: only its own sectors count
    coord.data["global_state"] = b"\x00\x00"
    s7 = S.normalize_slot({"time": "21:00", "days": ["mon"], "action": "arm", "sectors": [7]})
    assert await sch._verify_armed(s7) == [7]
    coord.data["global_state"] = b"\xbf\x00"
    assert await sch._verify_armed(dict(s7, sectors=[1, 2])) == []
    # history is kept (and saved)
    assert len(sch.history) >= 2 and sch.history[-1]["result"] == "armed_incomplete"
    # deleting a program removes its slots; the last program cannot be deleted
    await sch.async_delete_program("vacanza")
    assert sch.get_program("vacanza") is None and sch.slots_of("vacanza") == []
    await sch.async_delete_program("vacanza_2")
    try:
        await sch.async_delete_program("normale"); raise SystemExit("deleted the last program")
    except ValueError as e:
        assert str(e) == "last_program"
    # old stores (no programs) put every slot into "Normale"
    sch._store.async_load = AsyncMock(return_value={"enabled": True, "slots": [
        {"id": "x", "time": "7:25", "days": ["mon"], "action": "disarm"}]})
    await sch.async_load()
    assert [p["id"] for p in sch.programs] == ["normale"] and sch.slots[0]["program"] == "normale"
    print("programs, history, post-arm check: OK")

_a.run(_programs())


# ---- tamper / fault lists from the Web Server -----------------------------------
async def _lists():
    from custom_components.elkron_mp500 import panel_lists as PL

    assert PL.input_signature([0, 2, 0x12, 0x10]) == ()  # open / isolated: no read
    assert PL.input_signature([0, 4, 0, 9]) == ((2, 4), (4, 9))  # alarm memory, tamper bits
    answers = []

    async def fake_run(factory):
        return await factory()

    async def fake_lists(host, user, pwd, **k):
        answers.append((host, user, pwd))
        return {"allarmi": [], "manomissioni": [{"numero": 18, "nome": "PIR"}], "guasti": [], "flag_allarme": True, "flag_guasto": False}

    PL.web_panel_lists = fake_lists
    client = _N(host="h", paused=False, run_web_session=fake_run)
    h = _N(data={}, loop=None)
    entry = _N(entry_id="e", options={}, data={})
    lists = PL.PanelLists(h, entry, client, MagicMock())
    assert lists.configured is False and await lists.async_refresh() is None and answers == []
    entry.options = {const.CONF_SECTOR_USER: "u", const.CONF_SECTOR_PWD_HASH: "x"}  # no user code needed
    assert lists.configured
    tamper = binary_sensor.ElkronTamperSensor(lists, entry)
    fault = binary_sensor.ElkronFaultSensor(lists, entry)
    tamper.async_write_ha_state = fault.async_write_ha_state = lambda: None
    assert tamper.is_on is None and fault.is_on is None  # not read yet
    await tamper.async_added_to_hass(); await fault.async_added_to_hass()
    await tamper.async_read_panel_lists()
    assert answers == [("h", "u", "x")] and tamper.is_on is True and fault.is_on is False
    assert tamper.extra_state_attributes["voci"][0]["numero"] == 18 and tamper.extra_state_attributes["letto_alle"]
    assert tamper.entity_id == "binary_sensor.elkron_mp500_manomissione" and fault.entity_id == "binary_sensor.elkron_mp500_guasto"

    async def boom(*a, **k):
        raise RuntimeError("module busy")

    PL.web_panel_lists = boom
    await lists.async_refresh()
    assert tamper.is_on is True and "module busy" in tamper.extra_state_attributes["ultimo_errore"]  # keeps the last data
    print("tamper / fault lists: OK")

_a.run(_lists())
