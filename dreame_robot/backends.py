"""Backend = "come" arrivano i comandi al robot.

- MiioBackend:      robot vero, in rete locale (serve IP + token)
- SimulatorBackend: robot finto in memoria, per fare pratica e per i test

Entrambi espongono la stessa interfaccia MIoT (get_properties / set_property /
action), cosi' il resto del codice non sa e non deve sapere con chi sta parlando.
"""

from __future__ import annotations

from typing import Any, Protocol

from .miio import MiioConnection
from .simulator import SimulatorBackend

__all__ = ["Backend", "MiioBackend", "SimulatorBackend"]


class Backend(Protocol):
    def get_properties(self, keys: list[tuple[int, int]]) -> list[dict[str, Any]]: ...
    def set_property(self, siid: int, piid: int, value: Any) -> dict[str, Any]: ...
    def action(self, siid: int, aiid: int, params: list[dict[str, Any]] | None = None) -> dict[str, Any]: ...


class MiioBackend:
    """Robot reale via protocollo miIO in LAN."""

    def __init__(self, ip: str, token: str, timeout: float = 5.0):
        self.conn = MiioConnection(ip, token, timeout=timeout)

    def _did(self) -> str:
        if self.conn.device_id is None:
            self.conn.handshake()
        return str(self.conn.device_id)

    def get_properties(self, keys):
        did = self._did()
        result: list[dict[str, Any]] = []
        # Meglio non chiedere troppe proprieta' in un colpo solo: alcuni firmware le rifiutano
        for i in range(0, len(keys), 10):
            chunk = keys[i : i + 10]
            params = [{"did": did, "siid": s, "piid": p} for s, p in chunk]
            result.extend(self.conn.send("get_properties", params))
        return result

    def set_property(self, siid, piid, value):
        params = [{"did": self._did(), "siid": siid, "piid": piid, "value": value}]
        return self.conn.send("set_properties", params)[0]

    def action(self, siid, aiid, params=None):
        payload = {"did": self._did(), "siid": siid, "aiid": aiid, "in": params or []}
        return self.conn.send("action", payload)
