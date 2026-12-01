"""API di alto livello: comandi "umani" invece di numeri siid/piid/aiid."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from typing import Any

from .backends import Backend
from .spec import (
    ACTIONS,
    CONSUMABLE_PROPERTIES,
    PROPERTIES,
    REMOTE_MAX_ROTATION,
    REMOTE_MAX_VELOCITY,
    STATUS_PROPERTIES,
    CleaningMode,
    Status,
    SuctionLevel,
    WaterVolume,
    enum_name,
    parse_enum,
)


class RobotError(Exception):
    pass


@dataclass
class RoomJob:
    """Una stanza da pulire, con impostazioni opzionali specifiche."""

    room_id: int
    repeats: int = 1
    suction: SuctionLevel | None = None
    water: WaterVolume | None = None


class DreameRobot:
    def __init__(self, backend: Backend):
        self.backend = backend

    # --- Primitive MIoT ------------------------------------------------------
    def read(self, *names: str) -> dict[str, Any]:
        keys = [PROPERTIES[n] for n in names]
        result = self.backend.get_properties(keys)
        by_key = {(r["siid"], r["piid"]): r for r in result}
        out: dict[str, Any] = {}
        for name, key in zip(names, keys):
            r = by_key.get(key, {})
            out[name] = r.get("value") if r.get("code") == 0 else None
        return out

    def write(self, name: str, value: Any) -> None:
        siid, piid = PROPERTIES[name]
        result = self.backend.set_property(siid, piid, value)
        if result.get("code") not in (0, 1):  # 1 = accettato, applicazione in corso
            raise RobotError(f"Impossibile impostare {name}={value}: {result}")

    def do(self, action: str, params: list[dict[str, Any]] | None = None) -> None:
        siid, aiid = ACTIONS[action]
        result = self.backend.action(siid, aiid, params)
        if isinstance(result, dict) and result.get("code") not in (0, None):
            raise RobotError(f"Il robot ha rifiutato '{action}': {result}")

    # --- Lettura stato -------------------------------------------------------
    def status(self, raw: bool = False) -> dict[str, Any]:
        values = self.read(*STATUS_PROPERTIES)
        if raw:
            return values
        return {k: enum_name(k, v) for k, v in values.items()}

    def consumables(self) -> dict[str, Any]:
        return self.read(*CONSUMABLE_PROPERTIES)

    def scan(self, siids=range(1, 20), piids=range(1, 40)) -> list[dict[str, Any]]:
        """Prova a leggere tutte le combinazioni siid/piid: scopri cosa espone il robot."""
        keys = [(s, p) for s in siids for p in piids]
        found = []
        for i in range(0, len(keys), 10):
            for r in self.backend.get_properties(keys[i : i + 10]):
                if r.get("code") == 0:
                    found.append(r)
        return found

    # --- Comandi base --------------------------------------------------------
    def start(self) -> None:
        self.do("start")

    def pause(self) -> None:
        self.do("pause")

    def stop(self) -> None:
        self.do("stop")

    def return_home(self) -> None:
        self.do("charge")

    def locate(self) -> None:
        self.do("locate")

    # --- Impostazioni --------------------------------------------------------
    def set_suction(self, level: str | int) -> SuctionLevel:
        value = parse_enum(SuctionLevel, level)
        self.write("suction_level", int(value))
        return value

    def set_water(self, level: str | int) -> WaterVolume:
        value = parse_enum(WaterVolume, level)
        self.write("water_volume", int(value))
        return value

    def set_mode(self, mode: str | int) -> CleaningMode:
        value = parse_enum(CleaningMode, mode)
        self.write("cleaning_mode", int(value))
        return value

    def set_volume(self, volume: int) -> None:
        if not 0 <= volume <= 100:
            raise ValueError("Il volume va da 0 a 100")
        self.write("volume", volume)

    def reset_consumable(self, name: str) -> None:
        action = f"reset_{name}"
        if action not in ACTIONS:
            valid = ", ".join(a[6:] for a in ACTIONS if a.startswith("reset_"))
            raise ValueError(f"Consumabile sconosciuto '{name}'. Validi: {valid}")
        self.do(action)

    # --- Pulizia per stanze --------------------------------------------------
    def clean_rooms(self, rooms: list[int | RoomJob]) -> dict[str, Any]:
        """Pulisce solo le stanze indicate (ID come da mappa nell'app).

        Formato inviato al robot (status 18 = SEGMENT_CLEANING):
            {"selects": [[id_stanza, ripetizioni, aspirazione, acqua, ordine], ...]}
        """
        if not rooms:
            raise ValueError("Indica almeno una stanza")
        current = self.read("suction_level", "water_volume")
        selects = []
        for job in rooms:
            if isinstance(job, int):
                job = RoomJob(job)
            suction = int(job.suction) if job.suction is not None else current["suction_level"]
            water = int(job.water) if job.water is not None else current["water_volume"]
            selects.append([job.room_id, max(1, job.repeats), suction, water, 1])
        data = json.dumps({"selects": selects}, separators=(",", ":"))
        params = [
            {"piid": PROPERTIES["status"][1], "value": int(Status.SEGMENT_CLEANING)},
            {"piid": PROPERTIES["cleaning_properties"][1], "value": data},
        ]
        self.do("start_custom", params)
        return {"selects": selects}

    # --- Telecomando ---------------------------------------------------------
    def remote_move(self, velocity: int = 0, rotation: int = 0, sound: bool = False) -> None:
        """Un "passo" di guida manuale.

        velocity: -600..600 (avanti +, indietro -)
        rotation: -360..360 (sinistra +, destra -)
        Il robot esegue il comando per circa 1 secondo: per muoverlo in modo
        continuo bisogna ripetere il comando (come un joystick).
        """
        if abs(velocity) > REMOTE_MAX_VELOCITY or abs(rotation) > REMOTE_MAX_ROTATION:
            raise ValueError(
                f"velocity in ±{REMOTE_MAX_VELOCITY}, rotation in ±{REMOTE_MAX_ROTATION}"
            )
        payload = json.dumps(
            {
                "spdv": int(velocity),
                "spdw": int(rotation),
                "audio": "true" if sound else "false",
                "random": random.randrange(65535),
            },
            separators=(",", ":"),
        )
        self.write("remote_control", payload)
