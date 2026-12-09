from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_ALLOW_SCHEDULED_DISARM,
    CONF_CLEAR_DISARM_CODE,
    CONF_DISARM_CODE,
    CONF_DISARM_HASH,
    CONF_DISARM_SALT,
    CONF_NAMES,
    CONF_PLANT_ID,
    CONF_PORT,
    CONF_CLEAR_SECTOR_ACCESS,
    CONF_REFRESH,
    CONF_SECTOR_CODE,
    CONF_SECTOR_PWD_HASH,
    CONF_SECTOR_USER,
    CONF_SCAN_INTERVAL,
    CONF_STRUCTURE,
    CONF_TECH_CODE,
    CONF_TYPES,
    CONF_WEB_PASSWORD,
    CONF_WEB_USER,
    DEFAULT_HOST,
    DEFAULT_INPUT_TYPE,
    DEFAULT_PLANT_ID,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TECH_CODE,
    DOMAIN,
    INPUT_TYPES,
    MAX_NAMED_INPUTS,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .disarm_code import hash_code, valid_code
from .schedule import ACTION_ARM, ACTIONS, DAYS, describe
from .protocol import (
    ElkronAuthError,
    ElkronBusyError,
    ElkronCodeError,
    ElkronTcpClient,
    fetch_structure,
    password_hash,
    web_sectors,
    valid_plant_id,
    valid_tech_code,
)

_LOGGER = logging.getLogger(__name__)

_INTERVAL = vol.All(
    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
)
_PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


async def _web_structure(host: str, user: str, password: str) -> tuple[dict | None, str | None]:
    """Fetch names/sectors; return (structure, error_key)."""
    if not user or not password:
        return None, "web_credentials_missing"
    try:
        return await fetch_structure(host, user, password), None
    except ElkronBusyError:
        return None, "web_busy"
    except ElkronAuthError:
        return None, "web_login_failed"
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Lettura nomi dal Web Server IT500WEB fallita su %s: %r", host, err)
        return None, "web_failed"


class ElkronConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle configuration of the local Elkron MP500 TCP connection."""

    VERSION = 6

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return ElkronOptionsFlow()

    async def async_step_user(self, user_input=None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            plant_id = (user_input.get(CONF_PLANT_ID) or DEFAULT_PLANT_ID).strip()
            tech_code = (user_input.get(CONF_TECH_CODE) or DEFAULT_TECH_CODE).strip()
            if not valid_plant_id(plant_id):
                errors[CONF_PLANT_ID] = "invalid_plant_id"
            if not valid_tech_code(tech_code):
                errors[CONF_TECH_CODE] = "invalid_tech_code"
            client = ElkronTcpClient(
                host,
                int(user_input[CONF_PORT]),
                timeout=5,
                plant_id=plant_id if not errors else DEFAULT_PLANT_ID,
                tech_code=tech_code if not errors else DEFAULT_TECH_CODE,
            )
            try:
                if not errors:
                    await client.read_state()
            except ElkronBusyError:
                errors["base"] = "web_busy"
            except ElkronAuthError as err:
                _LOGGER.warning("IT500WEB ha rifiutato l'accesso locale su %s: %s", host, err)
                errors["base"] = "local_auth_failed"
            except ConnectionRefusedError as err:
                _LOGGER.warning(
                    "IT500WEB rifiuta la connessione TCP su %s:%s: %s",
                    host,
                    user_input[CONF_PORT],
                    err,
                )
                errors["base"] = "connection_refused"
            except TimeoutError as err:
                _LOGGER.warning(
                    "Timeout collegando IT500WEB su %s:%s: %s",
                    host,
                    user_input[CONF_PORT],
                    err,
                )
                errors["base"] = "cannot_connect"
            except Exception as err:
                _LOGGER.warning(
                    "Connessione IT500WEB fallita su %s:%s (%s): %r",
                    host,
                    user_input[CONF_PORT],
                    type(err).__name__,
                    err,
                )
                errors["base"] = "cannot_connect"
            finally:
                await client.close()

            structure = None
            web_user = (user_input.get(CONF_WEB_USER) or "").strip()
            if not errors and web_user:
                structure, error = await _web_structure(
                    host, web_user, user_input.get(CONF_WEB_PASSWORD) or ""
                )
                if error:
                    errors["base"] = error

            if not errors:
                await self.async_set_unique_id(f"{host}:{user_input[CONF_PORT]}")
                self._abort_if_unique_id_configured()
                # The web user and password are used once, to read the names,
                # and are NOT stored.
                data = {
                    CONF_HOST: host,
                    CONF_PORT: int(user_input[CONF_PORT]),
                    CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    CONF_PLANT_ID: plant_id,
                    CONF_TECH_CODE: tech_code,
                }
                return self.async_create_entry(
                    title=f"Elkron MP500 ({host})",
                    data=data,
                    options={CONF_STRUCTURE: structure} if structure else {},
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.Coerce(int),
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): _INTERVAL,
                vol.Optional(CONF_WEB_USER): str,
                vol.Optional(CONF_WEB_PASSWORD): _PASSWORD,
                vol.Optional(CONF_PLANT_ID, default=DEFAULT_PLANT_ID): str,
                vol.Optional(CONF_TECH_CODE, default=DEFAULT_TECH_CODE): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class ElkronOptionsFlow(config_entries.OptionsFlow):
    """Polling interval, web login for names, and name/type of each input."""

    def _count(self) -> int:
        runtime = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        data = runtime["coordinator"].data if runtime else None
        return min(len(data["inputs"]) if data else 8, MAX_NAMED_INPUTS)

    def _form(self, defaults: dict, errors: dict | None = None) -> FlowResult:
        entry = self.config_entry
        count = self._count()
        names = defaults.get(CONF_NAMES, entry.options.get(CONF_NAMES, {}))
        types = defaults.get(CONF_TYPES, entry.options.get(CONF_TYPES, {}))
        type_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(INPUT_TYPES),
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key="input_type",
            )
        )
        schema: dict = {
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=defaults.get(
                    CONF_SCAN_INTERVAL,
                    entry.options.get(
                        CONF_SCAN_INTERVAL,
                        entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ),
                ),
            ): _INTERVAL,
            vol.Optional(
                CONF_WEB_USER,
                description={"suggested_value": defaults.get(CONF_WEB_USER, "")},
            ): str,
            vol.Optional(CONF_WEB_PASSWORD): _PASSWORD,
            vol.Optional(CONF_REFRESH, default=False): bool,
            vol.Optional(CONF_DISARM_CODE): _PASSWORD,
            vol.Optional(CONF_CLEAR_DISARM_CODE, default=False): bool,
            vol.Optional(
                CONF_ALLOW_SCHEDULED_DISARM,
                default=entry.options.get(CONF_ALLOW_SCHEDULED_DISARM, False),
            ): bool,
        }
        for i in range(1, count + 1):
            schema[
                vol.Optional(
                    f"name_{i}", description={"suggested_value": names.get(str(i), "")}
                )
            ] = str
            schema[
                vol.Optional(f"type_{i}", default=types.get(str(i), DEFAULT_INPUT_TYPE))
            ] = type_selector
        return self.async_show_form(
            step_id="settings", data_schema=vol.Schema(schema), errors=errors or {}
        )

    async def async_step_init(self, user_input=None) -> FlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "sectors", "schedule"])

    async def async_step_settings(self, user_input=None) -> FlowResult:
        entry = self.config_entry
        if user_input is None:
            return self._form({})

        count = self._count()
        names = {
            str(i): user_input[f"name_{i}"].strip()
            for i in range(1, count + 1)
            if user_input.get(f"name_{i}", "").strip()
        }
        types = {
            str(i): user_input[f"type_{i}"]
            for i in range(1, count + 1)
            if user_input.get(f"type_{i}", DEFAULT_INPUT_TYPE) != DEFAULT_INPUT_TYPE
        }
        # User and password are only used when "Rileggi i nomi" is ticked, and
        # are never stored.
        web_user = (user_input.get(CONF_WEB_USER) or "").strip()
        web_password = user_input.get(CONF_WEB_PASSWORD) or ""
        structure = entry.options.get(CONF_STRUCTURE)

        disarm = {
            k: entry.options[k]
            for k in (CONF_DISARM_SALT, CONF_DISARM_HASH)
            if k in entry.options
        }
        new_code = (user_input.get(CONF_DISARM_CODE) or "").strip()
        if user_input.get(CONF_CLEAR_DISARM_CODE):
            disarm = {}
        elif new_code:
            if not valid_code(new_code):
                return self._form(
                    {
                        CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                        CONF_WEB_USER: web_user,
                        CONF_NAMES: names,
                        CONF_TYPES: types,
                    },
                    {CONF_DISARM_CODE: "invalid_disarm_code"},
                )
            # PBKDF2 is slow on purpose: keep it off the event loop.
            salt, digest = await self.hass.async_add_executor_job(hash_code, new_code)
            disarm = {CONF_DISARM_SALT: salt, CONF_DISARM_HASH: digest}

        if user_input.get(CONF_REFRESH):
            # The panel allows one web login at a time: while the integration holds its
            # own session any other login is refused (and the attempt would break it).
            # Leave the panel for the few seconds the name reading takes.
            client = self.hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("client")

            async def _read_names():
                return await _web_structure(entry.data[CONF_HOST], web_user, web_password)

            # run_web_session pauses the integration, keeps the entities' last state
            # and waits for the panel to release the web login before reconnecting.
            if client is not None:
                new_structure, error = await client.run_web_session(_read_names, pause_minutes=2)
            else:
                new_structure, error = await _read_names()
            if error:
                return self._form(
                    {
                        CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                        CONF_WEB_USER: web_user,
                        CONF_NAMES: names,
                        CONF_TYPES: types,
                    },
                    {"base": error},
                )
            structure = new_structure
            # Names typed by hand are replaced by the panel's names.
            names = {}

        options = {
            CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
            CONF_NAMES: names,
            CONF_TYPES: types,
            CONF_ALLOW_SCHEDULED_DISARM: bool(user_input.get(CONF_ALLOW_SCHEDULED_DISARM)),
        }
        if structure:
            options[CONF_STRUCTURE] = structure
        options.update(disarm)
        # Sector access is edited in its own step: keep it here.
        options.update(
            {
                k: entry.options[k]
                for k in (CONF_SECTOR_USER, CONF_SECTOR_PWD_HASH, CONF_SECTOR_CODE)
                if k in entry.options
            }
        )
        return self.async_create_entry(title="", data=options)

    # ---- weekly schedule ----------------------------------------------------
    _editing: str | None = None
    _editing_program: str = ''

    async def async_step_schedule_done(self, user_input=None) -> FlowResult:
        # Slots are saved as they are edited; options are unchanged, so no reload.
        return self.async_create_entry(title="", data=dict(self.config_entry.options))

    def _scheduler(self):
        return self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id, {}).get("scheduler")

    def _sector_options(self) -> list[dict]:
        structure = self.config_entry.options.get(CONF_STRUCTURE) or {}
        sectors = structure.get("sectors") or {}
        return [
            {"value": str(i), "label": f"{i} - {sectors.get(str(i), f'Settore {i}')}"}
            for i in range(1, 9)
        ]

    async def async_step_schedule(self, user_input=None) -> FlowResult:
        sched = self._scheduler()
        if sched is None:
            return self.async_abort(reason="schedule_unavailable")
        options = ["slot_add"]
        if sched.slots:
            options += ["slot_edit", "slot_delete"]
        options += ["program_add", "program_rename"]
        if len(sched.programs) > 1:
            options.append("program_delete")
        options.append("schedule_done")
        blocks = []
        for p in sched.programs:
            head = f"▸ {p['name']} ({'attivo' if p['enabled'] else 'spento'})"
            lines = [f"   • {describe(sl)}" for sl in sched.slots_of(p["id"])] or ["   (nessuna fascia)"]
            blocks.append("\n".join([head, *lines]))
        summary = "\n".join(blocks)
        return self.async_show_menu(
            step_id="schedule",
            menu_options=options,
            description_placeholders={"fasce": summary},
        )

    def _program_options(self) -> list[dict]:
        return [{"value": p["id"], "label": p["name"]} for p in self._scheduler().programs]

    def _slot_form(self, step: str, defaults: dict, errors: dict | None = None) -> FlowResult:
        sched = self._scheduler()
        program_default = defaults.get("program")
        if not sched.get_program(program_default or ""):
            program_default = sched.programs[0]["id"]
        schema = vol.Schema(
            {
                vol.Required("program", default=program_default): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._program_options(), mode=selector.SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Required("action", default=defaults.get("action", ACTION_ARM)): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(ACTIONS),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                        translation_key="schedule_action",
                    )
                ),
                vol.Required("time", default=defaults.get("time", "23:45")): selector.TimeSelector(),
                vol.Required("days", default=defaults.get("days", list(DAYS))): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(DAYS),
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                        translation_key="schedule_days",
                    )
                ),
                vol.Optional(
                    "sectors", default=[str(x) for x in defaults.get("sectors", [])]
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._sector_options(),
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional("arm_if_open", default=defaults.get("arm_if_open", False)): bool,
                vol.Optional("name", description={"suggested_value": defaults.get("name", "")}): str,
                vol.Optional("enabled", default=defaults.get("enabled", True)): bool,
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors or {})

    async def _save_slot(self, user_input: dict, slot_id: str | None, step: str) -> FlowResult:
        sched = self._scheduler()
        raw = dict(user_input, id=slot_id)
        if raw.get("sectors"):
            sc = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id, {}).get("sectors")
            if sc is None or not sc.configured:
                return self._slot_form(step, user_input, {"base": "sectors_need_access"})
        try:
            await sched.async_upsert(raw)
        except ValueError as err:
            return self._slot_form(step, user_input, {"base": str(err)})
        return await self.async_step_schedule()

    async def async_step_slot_add(self, user_input=None) -> FlowResult:
        if user_input is None:
            return self._slot_form("slot_add", {})
        return await self._save_slot(user_input, None, "slot_add")

    async def async_step_slot_edit(self, user_input=None) -> FlowResult:
        sched = self._scheduler()
        if user_input is not None and "slot" in user_input:
            self._editing = user_input["slot"]
            slot = next((s for s in sched.slots if s["id"] == self._editing), None)
            if slot is None:
                return await self.async_step_schedule()
            return self._slot_form("slot_edit_form", slot)
        return self.async_show_form(
            step_id="slot_edit", data_schema=self._pick_schema(sched)
        )

    async def async_step_slot_edit_form(self, user_input=None) -> FlowResult:
        if user_input is None:
            return await self.async_step_schedule()
        return await self._save_slot(user_input, self._editing, "slot_edit_form")

    def _pick_schema(self, sched) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required("slot"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[{"value": s["id"], "label": describe(s)} for s in sched.slots],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )

    async def async_step_slot_delete(self, user_input=None) -> FlowResult:
        sched = self._scheduler()
        if user_input is not None and "slot" in user_input:
            await sched.async_delete(user_input["slot"])
            return await self.async_step_schedule()
        return self.async_show_form(
            step_id="slot_delete", data_schema=self._pick_schema(sched)
        )

    # ---- sector access (Web Server user) -------------------------------------
    def _sectors_form(self, defaults: dict, errors: dict | None = None) -> FlowResult:
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SECTOR_USER, description={"suggested_value": defaults.get(CONF_SECTOR_USER, "")}
                ): str,
                vol.Optional("sector_password"): _PASSWORD,
                vol.Optional(CONF_SECTOR_CODE): _PASSWORD,
                vol.Optional(CONF_CLEAR_SECTOR_ACCESS, default=False): bool,
            }
        )
        return self.async_show_form(step_id="sectors", data_schema=schema, errors=errors or {})

    async def async_step_sectors(self, user_input=None) -> FlowResult:
        entry = self.config_entry
        opts = entry.options
        if user_input is None:
            return self._sectors_form({CONF_SECTOR_USER: opts.get(CONF_SECTOR_USER, "")})
        base = {
            k: v
            for k, v in opts.items()
            if k not in (CONF_SECTOR_USER, CONF_SECTOR_PWD_HASH, CONF_SECTOR_CODE)
        }
        if user_input.get(CONF_CLEAR_SECTOR_ACCESS):
            return self.async_create_entry(title="", data=base)
        user = (user_input.get(CONF_SECTOR_USER) or "").strip()
        password = user_input.get("sector_password") or ""
        code = (user_input.get(CONF_SECTOR_CODE) or opts.get(CONF_SECTOR_CODE) or "").strip()
        pwd_hash = password_hash(password) if password else opts.get(CONF_SECTOR_PWD_HASH, "")
        if not (user and pwd_hash and code):
            return self._sectors_form({CONF_SECTOR_USER: user}, {"base": "sector_access_incomplete"})
        # Test it now: login, user code and read of the sectors (nothing is changed).
        client = self.hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("client")
        host = entry.data[CONF_HOST]

        async def _check():
            return await web_sectors(host, user, pwd_hash, code, "check")

        try:
            if client is not None:
                await client.run_web_session(_check)
            else:
                await _check()
        except ElkronBusyError:
            error = "web_busy"
        except ElkronCodeError:
            error = "sector_code_rejected"
        except ElkronAuthError:
            error = "web_login_failed"
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Prova accesso utente Web Server fallita su %s: %r", host, err)
            error = "sector_failed"
        else:
            error = None
        if error:
            return self._sectors_form({CONF_SECTOR_USER: user}, {"base": error})
        return self.async_create_entry(
            title="",
            data={**base, CONF_SECTOR_USER: user, CONF_SECTOR_PWD_HASH: pwd_hash, CONF_SECTOR_CODE: code},
        )

    # ---- programs ----------------------------------------------------------------
    def _program_pick_schema(self, confirm: bool = False) -> vol.Schema:
        fields = {
            vol.Required("program"): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=self._program_options(), mode=selector.SelectSelectorMode.LIST
                )
            )
        }
        if confirm:
            fields[vol.Required("confirm", default=False)] = bool
        return vol.Schema(fields)

    async def async_step_program_add(self, user_input=None) -> FlowResult:
        schema = vol.Schema({vol.Required("name"): str})
        if user_input is not None:
            try:
                await self._scheduler().async_add_program(user_input["name"])
            except ValueError as err:
                return self.async_show_form(step_id="program_add", data_schema=schema, errors={"base": str(err)})
            return await self.async_step_schedule()
        return self.async_show_form(step_id="program_add", data_schema=schema)

    async def async_step_program_rename(self, user_input=None) -> FlowResult:
        if user_input is not None:
            self._editing_program = user_input["program"]
            current = self._scheduler().get_program(self._editing_program)
            return self.async_show_form(
                step_id="program_rename_name",
                data_schema=vol.Schema({vol.Required("name", default=current["name"] if current else ""): str}),
            )
        return self.async_show_form(step_id="program_rename", data_schema=self._program_pick_schema())

    async def async_step_program_rename_name(self, user_input=None) -> FlowResult:
        schema = vol.Schema({vol.Required("name"): str})
        try:
            await self._scheduler().async_rename_program(self._editing_program, (user_input or {}).get("name", ""))
        except ValueError as err:
            return self.async_show_form(step_id="program_rename_name", data_schema=schema, errors={"base": str(err)})
        return await self.async_step_schedule()

    async def async_step_program_delete(self, user_input=None) -> FlowResult:
        if user_input is not None:
            error = None
            if not user_input.get("confirm"):
                error = "confirm_needed"
            else:
                try:
                    await self._scheduler().async_delete_program(user_input["program"])
                except ValueError as err:
                    error = str(err)
            if error is None:
                return await self.async_step_schedule()
            return self.async_show_form(
                step_id="program_delete", data_schema=self._program_pick_schema(True), errors={"base": error}
            )
        return self.async_show_form(step_id="program_delete", data_schema=self._program_pick_schema(True))
