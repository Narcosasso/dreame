"""Robot finto ma credibile, che parla la stessa "lingua" MIoT del robot vero.

- coordinate in millimetri, base di ricarica in (0, 0), come sulla mappa reale
- si muove davvero: pulizia, rientro alla base, "vai al punto", telecomando
- risponde alla richiesta mappa (siid 6 / aiid 1) con la propria posizione

Il tempo simulato scorre `speed` volte piu' veloce di quello reale. Con
`realtime=False` il tempo avanza solo chiamando `advance(secondi)` (per i test).
"""

from __future__ import annotations

import json
import math
import random
import time
from typing import Any

from .position import Pose, encode_frame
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

MOVE_SPEED = 300  # mm/s quando naviga da solo
CLEAN_SPEED = 200  # mm/s durante la pulizia
ARRIVED = 60  # mm: distanza entro cui il punto si considera raggiunto
AREA = (-1000, -2000, 6000, 3000)  # (x1, y1, x2, y2) zona in cui "pulisce"


def _p(name: str) -> tuple[int, int]:
    return PROPERTIES[name]


class SimulatorBackend:
    ROOMS = {1: "Ufficio", 2: "Corridoio", 3: "Laboratorio", 4: "Sala riunioni"}
    ROOM_CENTERS = {1: (1500, 1500), 2: (2500, 0), 3: (4500, 1500), 4: (4000, -1200)}

    def __init__(
        self,
        speed: float = 60.0,
        realtime: bool = True,
        map_mode: str = "local",
        supports_cruise: bool = True,
        seed: int = 1,
    ):
        """
        map_mode: "local" (posizione leggibile), "cloud" o "encrypted" (non leggibile)
        supports_cruise: se False rifiuta il comando "vai al punto" (come i modelli
                         senza telecamera) e bisogna usare il metodo "zone".
        """
        self.speed = speed
        self.realtime = realtime
        self.map_mode = map_mode
        self.supports_cruise = supports_cruise
        self._rng = random.Random(seed)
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
        # Posa del robot sulla mappa (mm, gradi). La base e' in (0, 0).
        self.x = 0.0
        self.y = 0.0
        self.heading = 0.0
        self.log: list[str] = []
        self._pending_rooms: list[int] = []
        self._resume_status = Status.CLEANING
        self._target: tuple[float, float] | None = None  # dove sta andando
        self._remote = (0.0, 0.0, 0.0)  # (velocita' mm/s, rotazione °/s, secondi rimasti)
        self._zone_left = 0.0  # secondi di pulizia rimasti nella zona raggiunta

    # ======================================================================
    # Interfaccia MIoT (identica a MiioBackend)
    # ======================================================================
    def get_properties(self, keys):
        self._tick()
        out = []
        for siid, piid in keys:
            if (siid, piid) in self.values:
                v = self.values[(siid, piid)]
                out.append({"siid": siid, "piid": piid, "code": 0, "value": int(v) if isinstance(v, (int, float)) else v})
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
        result = handler(params or [])
        if isinstance(result, dict):
            return result
        return {"code": -1 if result else 0, "out": []}

    def rooms(self) -> list[dict[str, Any]]:
        """Stanze come rettangoli (per disegnarle sulla mappa della GUI)."""
        return [
            {"id": rid, "name": self.ROOMS[rid], "x0": cx - 1000, "y0": cy - 1000, "x1": cx + 1000, "y1": cy + 1000}
            for rid, (cx, cy) in self.ROOM_CENTERS.items()
        ]

    # ======================================================================
    # Helpers
    # ======================================================================
    def _set(self, name: str, value: Any) -> None:
        self.values[_p(name)] = value

    def _get(self, name: str) -> Any:
        return self.values[_p(name)]

    def _set_status(self, status: Status, state: State) -> None:
        self._set("status", status)
        self._set("state", state)
        if status not in (Status.CHARGING,):
            self._set("charging_status", ChargingStatus.NOT_CHARGING)

    def _cleaning_state(self) -> State:
        mode = self._get("cleaning_mode")
        return {
            CleaningMode.SWEEPING: State.SWEEPING,
            CleaningMode.MOPPING: State.MOPPING,
        }.get(mode, State.SWEEPING_AND_MOPPING)

    def _battery_ok(self) -> bool:
        if self._get("battery") < 15:
            self._set("error", ErrorCode.BATTERY_LOW)
            self.log.append("batteria troppo scarica")
            return False
        return True

    @property
    def pose(self) -> Pose:
        return Pose(int(round(self.x)), int(round(self.y)), int(round(self.heading)) % 360)

    # ======================================================================
    # Azioni
    # ======================================================================
    def _do_start(self, _params):
        if not self._battery_ok():
            return True
        if self._get("status") == Status.PAUSED:
            self._set_status(self._resume_status, self._cleaning_state())
            self.log.append("ripresa")
            return
        self._set("cleaning_time", 0)
        self._set("cleaned_area", 0)
        self._minutes_acc = 0.0
        self._pending_rooms = []
        self._target = None
        self._set_status(Status.CLEANING, self._cleaning_state())
        self.log.append("pulizia avviata")

    def _do_pause(self, _params):
        status = self._get("status")
        if status in (
            Status.CLEANING,
            Status.SEGMENT_CLEANING,
            Status.ZONE_CLEANING,
            Status.BACK_HOME,
            Status.CRUISING_POINT,
        ):
            self._resume_status = status
            self._set_status(Status.PAUSED, State.PAUSED)
            self.log.append("in pausa")

    def _do_stop(self, _params):
        self._set_status(Status.IDLE, State.IDLE)
        self._pending_rooms = []
        self._target = None
        self._remote = (0.0, 0.0, 0.0)
        self.log.append("fermato")

    def _do_charge(self, _params):
        self._set_status(Status.BACK_HOME, State.RETURNING)
        self._set("charging_status", ChargingStatus.RETURN_TO_CHARGE)
        self._target = (0.0, 0.0)
        self._remote = (0.0, 0.0, 0.0)
        self.log.append("rientro alla base")

    def _do_locate(self, _params):
        self.log.append("🔊 'Sono qui!'")

    def _do_clear_warning(self, _params):
        self._set("error", ErrorCode.NO_ERROR)

    def _do_request_map(self, _params):
        if self.map_mode == "cloud":
            return {"code": 0, "out": [{"piid": 3, "value": "cloud/map/123"}]}
        frame = encode_frame(self.pose, Pose(0, 0, 0))
        if self.map_mode == "encrypted":
            frame += ",chiave-segreta"
        return {
            "code": 0,
            "out": [
                {"piid": 1, "value": frame},
                {"piid": 5, "value": str(int(time.time() * 1000))},
            ],
        }

    def _do_start_custom(self, params):
        values = {p["piid"]: p["value"] for p in params}
        status = values.get(_p("status")[1])
        data = json.loads(values.get(_p("cleaning_properties")[1]) or "{}")
        if not self._battery_ok():
            return True
        self._remote = (0.0, 0.0, 0.0)

        if status == Status.SEGMENT_CLEANING:
            rooms = [sel[0] for sel in data["selects"]]
            unknown = [r for r in rooms if r not in self.ROOMS]
            if unknown:
                self.log.append(f"stanze inesistenti: {unknown}")
                return True
            self._do_start([])
            self._set("cleaning_properties", json.dumps(data))
            self._set("status", Status.SEGMENT_CLEANING)
            self._pending_rooms = list(rooms)
            self._target = self.ROOM_CENTERS[rooms[0]]
            self.log.append("pulizia stanze: " + ", ".join(self.ROOMS[r] for r in rooms))
            return

        if status == Status.CRUISING_POINT:
            if not self.supports_cruise:
                self.log.append("'vai al punto' non supportato da questo modello")
                return True
            x, y = data["tpoint"][0][:2]
            self._target = (float(x), float(y))
            self._set_status(Status.CRUISING_POINT, State.MONITORING)
            self.log.append(f"vado al punto ({x}, {y})")
            return

        if status == Status.ZONE_CLEANING:
            x1, y1, x2, y2 = data["areas"][0][:4]
            self._target = ((x1 + x2) / 2, (y1 + y2) / 2)
            self._zone_left = 30.0
            self._set("cleaning_time", 0)
            self._set("cleaned_area", 0)
            self._minutes_acc = 0.0
            self._set_status(Status.ZONE_CLEANING, self._cleaning_state())
            self.log.append(f"pulizia zona attorno a ({self._target[0]:.0f}, {self._target[1]:.0f})")
            return

        self.log.append(f"pulizia personalizzata {status} non simulata")
        return True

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
        velocity, rotation = float(cmd["spdv"]), float(cmd["spdw"])
        if self._get("status") != Status.REMOTE_CONTROL:
            self._set_status(Status.REMOTE_CONTROL, State.REMOTE_CONTROL)
            self._target = None
            self._pending_rooms = []
        # Ogni comando vale per ~1 secondo: velocity in mm/s, rotation in °/s
        self._remote = (velocity, rotation, 1.0)

    # ======================================================================
    # Scorrere del tempo
    # ======================================================================
    def _tick(self) -> None:
        if not self.realtime:
            return
        now = time.monotonic()
        self.advance((now - self._last) * self.speed)
        self._last = now

    def advance(self, seconds: float) -> None:
        """Fa avanzare il tempo simulato di `seconds` secondi."""
        step = 0.1
        while seconds > 1e-9:
            dt = min(step, seconds)
            self._step(dt)
            seconds -= dt

    def _drive_towards(self, target: tuple[float, float], speed: float, dt: float) -> bool:
        """Muove il robot verso target. Restituisce True se e' arrivato."""
        dx, dy = target[0] - self.x, target[1] - self.y
        dist = math.hypot(dx, dy)
        if dist <= ARRIVED:
            return True
        self.heading = math.degrees(math.atan2(dy, dx)) % 360
        move = min(dist, speed * dt)
        self.x += dx / dist * move
        self.y += dy / dist * move
        return dist - move <= ARRIVED

    def _step(self, dt: float) -> None:
        status = self._get("status")
        minutes = dt / 60.0

        # Telecomando
        v, w, left = self._remote
        if left > 0:
            use = min(dt, left)
            self.heading = (self.heading + w * use) % 360
            self.x += v * use * math.cos(math.radians(self.heading))
            self.y += v * use * math.sin(math.radians(self.heading))
            self._remote = (v, w, left - use)

        if status in (Status.CLEANING, Status.SEGMENT_CLEANING, Status.ZONE_CLEANING):
            self._minutes_acc += minutes
            self._set("cleaning_time", int(self._minutes_acc + 1e-6))
            self._set("cleaned_area", int(self._minutes_acc * 1.2))
            drain = {0: 0.5, 1: 0.7, 2: 1.0, 3: 1.4}[int(self._get("suction_level"))]
            self._set("battery", max(0.0, self._get("battery") - drain * minutes))

        if status == Status.CLEANING:
            if self._target is None or self._drive_towards(self._target, CLEAN_SPEED, dt):
                x1, y1, x2, y2 = AREA
                self._target = (self._rng.uniform(x1, x2), self._rng.uniform(y1, y2))
            if self._get("battery") <= 10:
                self.log.append("batteria bassa, torno a ricaricarmi")
                self._do_charge([])

        elif status == Status.SEGMENT_CLEANING:
            # ~8 minuti per stanza, girando attorno al centro della stanza
            room = self._pending_rooms[0] if self._pending_rooms else None
            if room is not None:
                cx, cy = self.ROOM_CENTERS[room]
                if self._target is None or self._drive_towards(self._target, CLEAN_SPEED, dt):
                    self._target = (cx + self._rng.uniform(-800, 800), cy + self._rng.uniform(-800, 800))
            while self._pending_rooms and self._minutes_acc + 1e-6 >= 8 * (self._rooms_done() + 1):
                done = self._pending_rooms.pop(0)
                self.log.append(f"stanza completata: {self.ROOMS[done]}")
                self._target = None
            if not self._pending_rooms:
                self._do_charge([])

        elif status == Status.ZONE_CLEANING:
            if self._drive_towards(self._target, MOVE_SPEED, dt):
                self._zone_left -= dt
                if self._zone_left <= 0:
                    self._target = None
                    self._set_status(Status.IDLE, State.IDLE)
                    self.log.append("arrivato, zona pulita")

        elif status == Status.CRUISING_POINT:
            if self._drive_towards(self._target, MOVE_SPEED, dt):
                self._target = None
                self._set_status(Status.IDLE, State.IDLE)
                self.log.append("arrivato a destinazione")

        elif status == Status.BACK_HOME:
            if self._drive_towards((0.0, 0.0), MOVE_SPEED, dt):
                self.x = self.y = self.heading = 0.0
                self._target = None
                self._set_status(Status.CHARGING, State.CHARGING)
                self._set("charging_status", ChargingStatus.CHARGING)
                self.log.append("arrivato alla base, in carica")

        elif status == Status.CHARGING:
            battery = min(100.0, self._get("battery") + 1.5 * minutes)
            self._set("battery", battery)
            if battery >= 100:
                self._set("state", State.CHARGING_COMPLETED)
                self._set("charging_status", ChargingStatus.CHARGING_COMPLETED)

    def _rooms_done(self) -> int:
        selected = json.loads(self._get("cleaning_properties") or '{"selects":[]}')["selects"]
        return len(selected) - len(self._pending_rooms)
