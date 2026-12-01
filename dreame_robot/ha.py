"""Controllo del robot tramite Home Assistant (integrazione Tasshack "Dreame Vacuum").

Serve quando il robot e' sull'app Dreamehome e quindi non abbiamo il token
locale: Home Assistant parla con il cloud Dreame, noi parliamo con Home Assistant
tramite la sua API REST (https://developers.home-assistant.io/docs/api/rest).

Credenziali: file ~/.config/dreame/ha.env con
    HA_URL=http://localhost:8123
    HA_TOKEN=<token di accesso a lunga durata>
(oppure variabili d'ambiente HA_URL / HA_TOKEN, che hanno la precedenza).

Questa classe offre gli stessi metodi di DreameRobot, cosi' CLI, shell e
interfaccia grafica funzionano senza modifiche.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .position import Pose, PositionUnavailable
from .robot import RobotError, RoomJob
from .spec import REMOTE_MAX_ROTATION, REMOTE_MAX_VELOCITY, SuctionLevel, WaterVolume, parse_enum

DEFAULT_ENV_FILE = Path.home() / ".config" / "dreame" / "ha.env"


class HomeAssistantError(RobotError):
    pass


def load_ha_config(env_file: str | Path | None = None) -> tuple[str, str]:
    """Legge HA_URL e HA_TOKEN da variabili d'ambiente o dal file .env."""
    values: dict[str, str] = {}
    path = Path(env_file).expanduser() if env_file else DEFAULT_ENV_FILE
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    url = os.environ.get("HA_URL") or values.get("HA_URL")
    token = os.environ.get("HA_TOKEN") or values.get("HA_TOKEN")
    if not url or not token:
        raise HomeAssistantError(
            f"Mancano HA_URL/HA_TOKEN: mettili in {path} (permessi 600) o nelle variabili d'ambiente"
        )
    return url.rstrip("/"), token


class HomeAssistantClient:
    """Client minimale per l'API REST di Home Assistant (solo libreria standard)."""

    def __init__(self, url: str, token: str, timeout: float = 10.0):
        self.url = url.rstrip("/")
        self._token = token
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.url + path,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            if exc.code == 401:
                raise HomeAssistantError("Token Home Assistant non valido o scaduto (HTTP 401)") from exc
            if exc.code == 404:
                raise HomeAssistantError(f"Non trovato su Home Assistant: {path}") from exc
            raise HomeAssistantError(f"Home Assistant ha risposto HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HomeAssistantError(f"Home Assistant non raggiungibile su {self.url}: {exc}") from exc
        return json.loads(raw) if raw else None

    def state(self, entity_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/states/{entity_id}")

    def call(self, domain: str, service: str, data: dict[str, Any]) -> Any:
        return self._request("POST", f"/api/services/{domain}/{service}", data)


@dataclass
class HAFrame:
    robot: Pose
    charger: Pose | None


def _norm(value: Any) -> Any:
    """'Segment cleaning' -> 'SEGMENT_CLEANING' (cosi' la GUI li riconosce)."""
    if isinstance(value, str):
        return value.strip().upper().replace(" ", "_").replace("-", "_")
    return value


def _pose(raw: Any) -> Pose | None:
    if not isinstance(raw, dict) or raw.get("x") is None or raw.get("y") is None:
        return None
    return Pose(int(raw["x"]), int(raw["y"]), int(raw.get("a") or 0))


class HomeAssistantRobot:
    """Stessa interfaccia di DreameRobot, ma i comandi passano da Home Assistant."""

    backend = None  # non c'e' un backend MIoT diretto (niente raw-get/raw-set)
    goto_methods: tuple[str, ...] = ()  # sceglie l'integrazione

    def __init__(self, client: HomeAssistantClient, entity_id: str = "vacuum.bomber", map_entity: str | None = None):
        if not entity_id.startswith("vacuum."):
            raise ValueError("entity_id deve essere del tipo vacuum.<nome>")
        self.client = client
        self.entity_id = entity_id
        self.map_entity = map_entity or f"camera.{entity_id.split('.', 1)[1]}_map"
        self._rooms: list[dict[str, Any]] = []
        self._no_charging_sensor = False

    # --- helper --------------------------------------------------------------
    def _vacuum(self) -> dict[str, Any]:
        st = self.client.state(self.entity_id)
        if st.get("state") == "unavailable":
            raise HomeAssistantError(f"{self.entity_id} non disponibile in Home Assistant (robot offline?)")
        return st

    def _service(self, domain: str, service: str, **data: Any) -> None:
        self.client.call(domain, service, {"entity_id": self.entity_id, **data})

    # --- lettura stato -------------------------------------------------------
    def status(self, raw: bool = False) -> dict[str, Any]:
        st = self._vacuum()
        a = st.get("attributes", {})
        values = {
            "state": st.get("state"),
            "error": a.get("error"),
            "battery": a.get("battery", a.get("battery_level")),
            "charging_status": self._charging_status(a),
            "status": a.get("status"),
            "cleaning_time": a.get("cleaning_time"),
            "cleaned_area": a.get("cleaned_area"),
            "suction_level": a.get("suction_level", a.get("fan_speed")),
            "water_volume": a.get("water_volume", a.get("mop_pad_humidity")),
            "cleaning_mode": a.get("cleaning_mode"),
        }
        if raw:
            return values
        return {k: (v if k in ("battery", "cleaning_time", "cleaned_area") else _norm(v)) for k, v in values.items()}

    def _charging_status(self, attrs: dict[str, Any]) -> Any:
        """Stato di carica: preferisce il sensore dedicato (es. 'charging_completed').

        L'attributo booleano 'charging' del vacuum e' False anche a carica
        completata, quindi lo usiamo solo come ripiego.
        """
        sensor = f"sensor.{self.entity_id.split('.', 1)[1]}_charging_status"
        if not self._no_charging_sensor:
            try:
                value = self.client.state(sensor).get("state")
                if value not in (None, "unknown", "unavailable"):
                    return value
            except HomeAssistantError:
                self._no_charging_sensor = True
        charging = attrs.get("charging")
        if charging is None:
            return None
        return "charging" if charging else "not_charging"

    def consumables(self) -> dict[str, Any]:
        a = self._vacuum().get("attributes", {})
        return {k: v for k, v in sorted(a.items()) if k.endswith("_left") or k.endswith("_time_left")}

    def get_map_frame(self) -> HAFrame:
        st = self.client.state(self.map_entity)
        a = st.get("attributes", {})
        self._rooms = self._parse_rooms(a.get("rooms"))
        robot = _pose(a.get("vacuum_position"))
        if robot is None:
            raise PositionUnavailable(
                f"{self.map_entity} non riporta vacuum_position (mappa non ancora caricata o robot non localizzato)"
            )
        return HAFrame(robot=robot, charger=_pose(a.get("charger_position")))

    def get_position(self) -> Pose:
        return self.get_map_frame().robot

    @staticmethod
    def _parse_rooms(raw: Any) -> list[dict[str, Any]]:
        rooms = []
        if isinstance(raw, dict):
            for key, r in raw.items():
                if not isinstance(r, dict) or r.get("x0") is None:
                    continue
                rooms.append(
                    {
                        "id": r.get("room_id", key),
                        "name": r.get("custom_name") or r.get("name") or f"Stanza {key}",
                        "x0": r["x0"], "y0": r["y0"], "x1": r["x1"], "y1": r["y1"],
                    }
                )
        return rooms

    def rooms(self) -> list[dict[str, Any]]:
        if not self._rooms:
            try:
                self.get_map_frame()
            except PositionUnavailable:
                pass
        return self._rooms

    # --- comandi base --------------------------------------------------------
    def start(self) -> None:
        self._service("vacuum", "start")

    def pause(self) -> None:
        self._service("vacuum", "pause")

    def stop(self) -> None:
        self._service("vacuum", "stop")

    def return_home(self) -> None:
        self._service("vacuum", "return_to_base")

    def locate(self) -> None:
        self._service("vacuum", "locate")

    # --- impostazioni --------------------------------------------------------
    def set_suction(self, level: str | int) -> SuctionLevel:
        value = parse_enum(SuctionLevel, level)
        speeds = self._vacuum().get("attributes", {}).get("fan_speed_list") or []
        match = next((s for s in speeds if _norm(s) == value.name), value.name.capitalize())
        self._service("vacuum", "set_fan_speed", fan_speed=match)
        return value

    def set_water(self, level):
        raise HomeAssistantError("Via Home Assistant usa le entita' select.* del robot per l'acqua")

    def set_mode(self, mode):
        raise HomeAssistantError("Via Home Assistant usa l'entita' select.*_cleaning_mode del robot")

    def set_volume(self, volume):
        raise HomeAssistantError("Via Home Assistant usa l'entita' number.*_volume del robot")

    def reset_consumable(self, name: str) -> None:
        self._service("dreame_vacuum", "vacuum_reset_consumable", consumable=name)

    def scan(self):
        raise HomeAssistantError("scan funziona solo con la connessione locale (token)")

    # --- stanze, punti, telecomando -----------------------------------------
    def clean_rooms(self, rooms: list[int | RoomJob]) -> dict[str, Any]:
        if not rooms:
            raise ValueError("Indica almeno una stanza")
        jobs = [RoomJob(r) if isinstance(r, int) else r for r in rooms]
        data: dict[str, Any] = {
            "segments": [j.room_id for j in jobs],
            "repeats": [max(1, j.repeats) for j in jobs],
        }
        if any(j.suction is not None for j in jobs):
            data["suction_level"] = [int(j.suction) if j.suction is not None else 1 for j in jobs]
        if any(j.water is not None for j in jobs):
            data["water_volume"] = [int(j.water) if j.water is not None else int(WaterVolume.MEDIUM) for j in jobs]
        self._service("dreame_vacuum", "vacuum_clean_segment", **data)
        return data

    def go_to(self, x: int, y: int, method: str = "auto") -> str:
        """Vai al punto: l'integrazione sceglie da sola il metodo giusto per il modello."""
        self._service("dreame_vacuum", "vacuum_goto", x=int(round(x)), y=int(round(y)))
        return "home-assistant"

    def remote_move(self, velocity: int = 0, rotation: int = 0, sound: bool = False) -> None:
        if abs(velocity) > REMOTE_MAX_VELOCITY or abs(rotation) > REMOTE_MAX_ROTATION:
            raise ValueError(f"velocity in ±{REMOTE_MAX_VELOCITY}, rotation in ±{REMOTE_MAX_ROTATION}")
        self._service(
            "dreame_vacuum", "vacuum_remote_control_move_step", velocity=int(velocity), rotation=int(rotation)
        )
