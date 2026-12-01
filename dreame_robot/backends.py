"""Backend = "come" arrivano i comandi al robot.

- MiioBackend:      robot vero, in rete locale (serve IP + token)
- SimulatorBackend: robot finto in memoria, per fare pratica e per i test

Entrambi espongono la stessa interfaccia MIoT (get_properties / set_property /
action), cosi' il resto del codice non sa e non deve sapere con chi sta parlando.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any, Protocol

from .miio import MiioConnection
from .spec import (
    ACTIONS,
    PROPERTIES,
    ChargingStatus,
    CleaningMode,
    ErrorCode,
    State,
    Status,
    SuctionLevel,
    WaterVolume,
)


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


def _p(name: str) -> tuple[int, int]:
    return PROPERTIES[name]


class SimulatorBackend:
    """Un robot finto ma credibile.

    Il tempo simulato scorre `speed` volte piu' veloce di quello reale (default 60x:
    un minuto di pulizia simulata = un secondo reale). Con `realtime=False` il tempo
    avanza solo chiamando `advance(secondi)`: utile nei test.
    """

    ROOMS = {1: "Ufficio", 2: "Corridoio", 3: "Laboratorio", 4: "Sala riunioni"}

    def __init__(self, speed: float = 60.0, realtime: bool = True):
        self.speed = speed
        self.realtime = realtime
        self._last = time.monotonic()
        self._minutes_acc = 0.0
        self.values: dict[tuple[int, int], Any] = {
            _p("state"): State.CHARGING_COMPLETED,
            _p("error"): ErrorCode.NO_ERROR,
            _p("battery"): 100,
            _p("charging_status"): ChargingStatus.CHARGING_COMPLETED,
            _p("status"): Status.CHARGING,
            _p("cleaning_time"): 0,
            _p("cleaned_area"): 0,
            _p("suction_level"): SuctionLevel.STANDARD,
            _p("water_volume"): WaterVolume.MEDIUM,
            _p("water_tank"): 1,
            _p("task_status"): 0,
            _p("cleaning_properties"): "",
            _p("remote_control"): "",
            _p("cleaning_mode"): CleaningMode.SWEEPING_AND_MOPPING,
            _p("child_lock"): 0,
            _p("volume"): 60,
            _p("main_brush_hours_left"): 280,
            _p("main_brush_percent"): 93,
            _p("side_brush_hours_left"): 170,
            _p("side_brush_percent"): 85,
            _p("filter_percent"): 76,
            _p("filter_hours_left"): 114,
            _p("sensor_dirty_percent"): 60,
            _p("mop_pad_percent"): 40,
            _p("mop_pad_hours_left"): 32,
        }
        # Posizione del robot (metri, gradi) — utile per giocare col telecomando
        self.x = 0.0
        self.y = 0.0
        self.heading = 0.0
        self.log: list[str] = []
        self._pending_rooms: list[int] = []
        self._resume_status = Status.CLEANING
        self._return_left = 0.0

    # --- Interfaccia MIoT ----------------------------------------------------
    def get_properties(self, keys):
        self._tick()
        out = []
        for siid, piid in keys:
            if (siid, piid) in self.values:
                v = self.values[(siid, piid)]
                out.append({"siid": siid, "piid": piid, "code": 0, "value": int(v) if isinstance(v, int) else v})
            else:
                out.append({"siid": siid, "piid": piid, "code": -4004})  # proprieta' inesistente
        return out

    def set_property(self, siid, piid, value):
        self._tick()
        key = (siid, piid)
        if key == _p("remote_control"):
            self._remote_step(value)
        elif key not in self.values:
            return {"siid": siid, "piid": piid, "code": -4004}
        self.values[key] = value
        return {"siid": siid, "piid": piid, "code": 0}

    def action(self, siid, aiid, params=None):
        self._tick()
        name = next((n for n, ids in ACTIONS.items() if ids == (siid, aiid)), None)
        handler = getattr(self, f"_do_{name}", None) if name else None
        if handler is None:
            self.log.append(f"azione {siid}/{aiid} ignorata dal simulatore")
            return {"code": 0, "out": []}
        error = handler(params or [])
        return {"code": -1 if error else 0, "out": []}

    # --- Azioni --------------------------------------------------------------
    def _cleaning_state(self) -> State:
        mode = self.values[_p("cleaning_mode")]
        return {
            CleaningMode.SWEEPING: State.SWEEPING,
            CleaningMode.MOPPING: State.MOPPING,
        }.get(mode, State.SWEEPING_AND_MOPPING)

    def _set(self, name: str, value: Any) -> None:
        self.values[_p(name)] = value

    def _get(self, name: str) -> Any:
        return self.values[_p(name)]

    def _do_start(self, _params):
        if self._get("battery") < 15:
            self._set("error", ErrorCode.BATTERY_LOW)
            self.log.append("batteria troppo scarica per partire")
            return True
        if self._get("status") != Status.PAUSED:
            self._set("cleaning_time", 0)
            self._set("cleaned_area", 0)
            self._minutes_acc = 0.0
            self._pending_rooms = []
            self._set("status", Status.CLEANING)
        else:
            self._set("status", self._resume_status)
        self._set("state", self._cleaning_state())
        self._set("charging_status", ChargingStatus.NOT_CHARGING)
        self.log.append("pulizia avviata")

    def _do_pause(self, _params):
        if self._get("status") in (Status.CLEANING, Status.SEGMENT_CLEANING, Status.BACK_HOME):
            self._resume_status = self._get("status")
            self._set("status", Status.PAUSED)
            self._set("state", State.PAUSED)
            self.log.append("in pausa")

    def _do_stop(self, _params):
        self._set("status", Status.IDLE)
        self._set("state", State.IDLE)
        self._pending_rooms = []
        self.log.append("fermato")

    def _do_charge(self, _params):
        self._set("status", Status.BACK_HOME)
        self._set("state", State.RETURNING)
        self._set("charging_status", ChargingStatus.RETURN_TO_CHARGE)
        self._return_left = 1.0  # minuti simulati per tornare
        self.log.append("rientro alla base")

    def _do_locate(self, _params):
        self.log.append("🔊 'Sono qui!'")

    def _do_clear_warning(self, _params):
        self._set("error", ErrorCode.NO_ERROR)

    def _do_start_custom(self, params):
        values = {p["piid"]: p["value"] for p in params}
        status = values.get(_p("status")[1])
        if status != Status.SEGMENT_CLEANING:
            self.log.append(f"pulizia personalizzata {status} non simulata")
            return True
        data = json.loads(values[_p("cleaning_properties")[1]])
        rooms = [sel[0] for sel in data["selects"]]
        unknown = [r for r in rooms if r not in self.ROOMS]
        if unknown:
            self.log.append(f"stanze inesistenti: {unknown}")
            return True
        self._do_start([])
        self._set("cleaning_properties", values[_p("cleaning_properties")[1]])
        self._set("status", Status.SEGMENT_CLEANING)
        self._pending_rooms = list(rooms)
        self.log.append("pulizia stanze: " + ", ".join(self.ROOMS[r] for r in rooms))

    def _reset(self, prefix: str, hours: int):
        self._set(f"{prefix}_percent", 100)
        if f"{prefix}_hours_left" in PROPERTIES:
            self._set(f"{prefix}_hours_left", hours)
        self.log.append(f"contatore {prefix} azzerato")

    def _do_reset_main_brush(self, _):
        self._reset("main_brush", 300)

    def _do_reset_side_brush(self, _):
        self._reset("side_brush", 200)

    def _do_reset_filter(self, _):
        self._reset("filter", 150)

    def _do_reset_sensor(self, _):
        self._reset("sensor_dirty", 30)

    def _do_reset_mop_pad(self, _):
        self._reset("mop_pad", 80)

    # --- Telecomando ---------------------------------------------------------
    def _remote_step(self, raw: str) -> None:
        cmd = json.loads(raw)
        velocity, rotation = cmd["spdv"], cmd["spdw"]
        if self._get("status") not in (Status.REMOTE_CONTROL,):
            self._set("status", Status.REMOTE_CONTROL)
            self._set("state", State.REMOTE_CONTROL)
            self._set("charging_status", ChargingStatus.NOT_CHARGING)
        # Modello semplificato: ogni passo dura ~1 secondo.
        # velocity in mm/s, rotation in gradi/s (circa)
        self.heading = (self.heading + rotation) % 360
        dist = velocity / 1000.0
        self.x += dist * math.cos(math.radians(self.heading))
        self.y += dist * math.sin(math.radians(self.heading))
        self.log.append(f"telecomando: x={self.x:.2f} m y={self.y:.2f} m direzione={self.heading:.0f}°")

    # --- Scorrere del tempo --------------------------------------------------
    def _tick(self) -> None:
        if not self.realtime:
            return
        now = time.monotonic()
        self.advance((now - self._last) * self.speed)
        self._last = now

    def advance(self, seconds: float) -> None:
        """Fa avanzare il tempo simulato di `seconds` secondi."""
        minutes = seconds / 60.0
        status = self._get("status")
        if status in (Status.CLEANING, Status.SEGMENT_CLEANING):
            self._minutes_acc += minutes
            self._set("cleaning_time", int(self._minutes_acc))
            self._set("cleaned_area", int(self._minutes_acc * 1.2))
            drain = {0: 0.5, 1: 0.7, 2: 1.0, 3: 1.4}[int(self._get("suction_level"))]
            battery = max(0.0, self._get("battery") - drain * minutes)
            self._set("battery", int(battery))
            if status == Status.SEGMENT_CLEANING and self._pending_rooms:
                # ~8 minuti per stanza
                while self._pending_rooms and self._minutes_acc >= 8 * (self._rooms_done() + 1):
                    done = self._pending_rooms.pop(0)
                    self.log.append(f"stanza completata: {self.ROOMS[done]}")
                if not self._pending_rooms:
                    self._do_charge([])
            elif battery <= 10:
                self.log.append("batteria bassa, torno a ricaricarmi")
                self._do_charge([])
        elif status == Status.BACK_HOME:
            self._return_left -= minutes
            if self._return_left <= 0:
                self.x = self.y = self.heading = 0.0
                self._set("status", Status.CHARGING)
                self._set("state", State.CHARGING)
                self._set("charging_status", ChargingStatus.CHARGING)
                self.log.append("arrivato alla base, in carica")
        elif status == Status.CHARGING:
            battery = min(100.0, self._get("battery") + 1.5 * minutes)
            self._set("battery", int(battery))
            if battery >= 100:
                self._set("state", State.CHARGING_COMPLETED)
                self._set("charging_status", ChargingStatus.CHARGING_COMPLETED)

    def _rooms_done(self) -> int:
        selected = json.loads(self._get("cleaning_properties") or '{"selects":[]}')["selects"]
        return len(selected) - len(self._pending_rooms)
