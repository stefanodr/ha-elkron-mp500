"""Alarm detection from the input bytes of the 0x84 reply."""
from __future__ import annotations

from .const import INPUT_ALARM
from .protocol import STATE_ARMED


class AlarmTracker:
    """Work out which inputs raised the alarm from the panel readings.

    The panel sets bit 0x04 on the input that triggered the alarm and keeps it
    (as a memory) after the input closes. If that memory also survives the next
    arming, it must not look like a new alarm: the bits already set at the
    moment of arming are ignored until they clear.
    """

    def __init__(self) -> None:
        self._armed: bool | None = None
        self._mask = 0
        self._stale: set[int] = set()

    def update(self, inputs: list[int], global_state: bytes) -> dict:
        # Armed means at least one sector armed (partial arming included).
        mask = global_state[0] if global_state else 0
        armed = mask != 0 or global_state[:2] == STATE_ARMED
        flagged = {i for i, value in enumerate(inputs, 1) if value & INPUT_ALARM}
        if armed and (self._armed is False or (self._armed and mask & ~self._mask)):
            # Disarmed -> armed, or more sectors armed: memory left over from
            # before is not a new alarm.
            self._stale = set(flagged)
        elif not armed:
            self._stale = set()
        self._stale &= flagged  # a bit that cleared is no longer stale
        self._armed = armed
        self._mask = mask
        active = sorted(flagged - self._stale) if armed else []
        return {
            "alarm_inputs": active,
            "triggered": bool(active),
            "alarm_memory": sorted(flagged),
        }


def armed_sectors(global_state: bytes, count: int = 8) -> list[int]:
    """Sectors armed according to the panel's global state (0x80 reply).

    Seen on a real MP500/8: all sectors armed = ``ff 00``, all but sector 7 =
    ``bf 00``, disarmed = ``00 00``. The first byte is a bit mask, sector n is
    bit n-1 (0x01 = sector 1 ... 0x80 = sector 8). Only one sector (7) has been
    checked so far.
    """
    mask = global_state[0] if global_state else 0
    return [n for n in range(1, count + 1) if mask & (1 << (n - 1))]
