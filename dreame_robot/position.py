"""Posizione del robot letta dalla mappa che il robot stesso costruisce (LiDAR).

Il robot sa sempre dove si trova sulla sua mappa. Per chiederglielo si usa
l'azione "request_map" (siid 6 / aiid 1): la risposta contiene un "frame" di
mappa compresso (zlib + base64). I primi 27 byte del frame sono un header:

    offset  campo
    0       map_id         (int16 LE)
    2       frame_id       (int16 LE)
    4       frame_type     (int8: 'I' = completo, 'P' = parziale)
    5,7,9   robot x, y, angolo   (int16 LE, millimetri / gradi)
    11,13,15 base x, y, angolo   (int16 LE)
    17      grid_size      (mm per pixel)
    19,21   larghezza, altezza immagine
    23,25   left, top      (origine immagine)

Le coordinate sono in millimetri nel sistema di riferimento della mappa: sono le
stesse che si usano per mandare il robot in un punto.

Limiti noti (da verificare sul proprio modello):
- alcuni modelli rispondono solo con un riferimento a un file sul cloud;
- alcuni modelli cifrano la mappa con una chiave specifica del modello.
In questi casi la posizione non e' leggibile in locale e i posti vanno inseriti
a mano (coordinate lette per esempio da Home Assistant).
"""

from __future__ import annotations

import base64
import json
import struct
import zlib
from dataclasses import asdict, dataclass

HEADER_SIZE = 27
HEADER_FORMAT = "<hhBhhhhhhhhhhh"  # 2+2+1+2*11 = 27 byte


class PositionUnavailable(Exception):
    """La posizione non e' ottenibile in locale per questo robot/firmware."""


@dataclass
class Pose:
    x: int  # mm
    y: int  # mm
    angle: int  # gradi

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MapFrame:
    map_id: int
    frame_id: int
    frame_type: str
    robot: Pose
    charger: Pose
    grid_size: int
    width: int
    height: int


def request_params() -> dict:
    """Parametri della richiesta di un frame completo ("I") della mappa."""
    return {"req_type": 1, "frame_type": "I", "force_type": 1}


def decode_frame(raw: str) -> MapFrame:
    data = raw.strip().replace("_", "/").replace("-", "+")
    if "," in data:
        raise PositionUnavailable(
            "La mappa e' cifrata con una chiave specifica del modello: posizione non leggibile in locale"
        )
    data += "=" * (-len(data) % 4)
    try:
        blob = zlib.decompress(base64.b64decode(data))
    except Exception as exc:  # noqa: BLE001
        raise PositionUnavailable(f"Mappa in formato non riconosciuto ({exc})") from exc
    if len(blob) < HEADER_SIZE:
        raise PositionUnavailable("Mappa troppo corta")
    f = struct.unpack(HEADER_FORMAT, blob[:HEADER_SIZE])
    return MapFrame(
        map_id=f[0],
        frame_id=f[1],
        frame_type=chr(f[2]) if 32 <= f[2] < 127 else str(f[2]),
        robot=Pose(f[3], f[4], f[5]),
        charger=Pose(f[6], f[7], f[8]),
        grid_size=f[9],
        width=f[10],
        height=f[11],
    )


def encode_frame(robot: Pose, charger: Pose, map_id: int = 1, frame_id: int = 0) -> str:
    """Il contrario di decode_frame: usato dal simulatore (mappa senza immagine)."""
    header = struct.pack(
        HEADER_FORMAT,
        map_id,
        frame_id,
        ord("I"),
        robot.x,
        robot.y,
        robot.angle,
        charger.x,
        charger.y,
        charger.angle,
        50,
        0,
        0,
        0,
        0,
    )
    blob = header + json.dumps({"sim": True}).encode()
    return base64.b64encode(zlib.compress(blob)).decode().replace("/", "_").replace("+", "-")


def extract_raw_map(action_out: list[dict]) -> str:
    """Trova il frame di mappa nella risposta dell'azione request_map."""
    raw = None
    cloud_only = False
    for prop in action_out or []:
        piid, value = prop.get("piid"), prop.get("value")
        if not value:
            continue
        if piid == 1:  # map_data
            raw = value
        elif piid == 3:  # nome di un file sul cloud
            cloud_only = True
        elif piid == 13 and raw is None:  # old_map_data: "0,<mappa>" oppure "1,<file cloud>"
            kind, _, rest = str(value).partition(",")
            if kind == "0":
                raw = rest
            else:
                cloud_only = True
    if raw:
        return raw
    if cloud_only:
        raise PositionUnavailable("Il robot fornisce la mappa solo tramite cloud")
    raise PositionUnavailable("Il robot non ha restituito nessuna mappa (mappa non ancora creata?)")
