"""Mappa MIoT del robot Dreame (dreame.vacuum.r2338a e gran parte dei Dreame recenti).

Nel mondo MIoT ogni funzione del robot e' identificata da numeri:
  - siid = Service ID  (es. 2 = "aspirapolvere", 3 = "batteria")
  - piid = Property ID (un valore che si legge/scrive, es. livello batteria)
  - aiid = Action ID   (un comando, es. "torna alla base")

Fonte: integrazione open source Tasshack/dreame-vacuum per Home Assistant.
Alcuni modelli non hanno tutte le proprieta': usa `dreame scan` per verificare
cosa risponde davvero il TUO robot.
"""

from __future__ import annotations

from enum import IntEnum

# --- Proprieta' (siid, piid) -------------------------------------------------
PROPERTIES: dict[str, tuple[int, int]] = {
    "state": (2, 1),
    "error": (2, 2),
    "battery": (3, 1),
    "charging_status": (3, 2),
    "status": (4, 1),
    "cleaning_time": (4, 2),  # minuti
    "cleaned_area": (4, 3),  # m2
    "suction_level": (4, 4),
    "water_volume": (4, 5),
    "water_tank": (4, 6),
    "task_status": (4, 7),
    "cleaning_properties": (4, 10),  # parametri JSON per pulizie personalizzate
    "remote_control": (4, 15),
    "cleaning_mode": (4, 23),
    "child_lock": (4, 27),
    "map_data": (6, 1),  # mappa compressa (contiene la posizione del robot)
    "frame_info": (6, 2),  # parametri richiesta mappa
    "map_object_name": (6, 3),  # nome file mappa su cloud
    "robot_time": (6, 5),
    "old_map_data": (6, 13),
    "volume": (7, 1),
    "main_brush_hours_left": (9, 1),
    "main_brush_percent": (9, 2),
    "side_brush_hours_left": (10, 1),
    "side_brush_percent": (10, 2),
    "filter_percent": (11, 1),
    "filter_hours_left": (11, 2),
    "sensor_dirty_percent": (16, 1),
    "mop_pad_percent": (18, 1),
    "mop_pad_hours_left": (18, 2),
}

# Proprieta' lette dal comando "status"
STATUS_PROPERTIES = [
    "state",
    "error",
    "battery",
    "charging_status",
    "status",
    "cleaning_time",
    "cleaned_area",
    "suction_level",
    "water_volume",
    "cleaning_mode",
]

CONSUMABLE_PROPERTIES = [
    "main_brush_percent",
    "main_brush_hours_left",
    "side_brush_percent",
    "side_brush_hours_left",
    "filter_percent",
    "filter_hours_left",
    "sensor_dirty_percent",
    "mop_pad_percent",
    "mop_pad_hours_left",
]

# --- Azioni (siid, aiid) -----------------------------------------------------
ACTIONS: dict[str, tuple[int, int]] = {
    "start": (2, 1),
    "pause": (2, 2),
    "charge": (3, 1),  # torna alla base
    "start_custom": (4, 1),  # pulizia stanze/zone
    "stop": (4, 2),
    "clear_warning": (4, 3),
    "start_washing": (4, 4),  # lavaggio mop alla base (se presente)
    "request_map": (6, 1),
    "locate": (7, 1),  # "sono qui!"
    "play_sound": (7, 2),
    "reset_main_brush": (9, 1),
    "reset_side_brush": (10, 1),
    "reset_filter": (11, 1),
    "start_auto_empty": (15, 1),
    "reset_sensor": (16, 1),
    "reset_mop_pad": (18, 1),
}


# --- Valori enumerati --------------------------------------------------------
class State(IntEnum):
    UNKNOWN = -1
    SWEEPING = 1
    IDLE = 2
    PAUSED = 3
    ERROR = 4
    RETURNING = 5
    CHARGING = 6
    MOPPING = 7
    DRYING = 8
    WASHING = 9
    RETURNING_TO_WASH = 10
    BUILDING = 11
    SWEEPING_AND_MOPPING = 12
    CHARGING_COMPLETED = 13
    UPGRADING = 14
    CLEAN_SUMMON = 15
    STATION_RESET = 16
    RETURNING_INSTALL_MOP = 17
    RETURNING_REMOVE_MOP = 18
    WATER_CHECK = 19
    CLEAN_ADD_WATER = 20
    WASHING_PAUSED = 21
    AUTO_EMPTYING = 22
    REMOTE_CONTROL = 23
    SMART_CHARGING = 24
    SECOND_CLEANING = 25
    HUMAN_FOLLOWING = 26
    SPOT_CLEANING = 27
    RETURNING_AUTO_EMPTY = 28
    WAITING_FOR_TASK = 29
    STATION_CLEANING = 30
    MONITORING = 98  # in viaggio verso un punto (go-to)


class Status(IntEnum):
    UNKNOWN = -1
    IDLE = 0
    PAUSED = 1
    CLEANING = 2
    BACK_HOME = 3
    PARTIAL_CLEANING = 4
    FOLLOW_WALL = 5
    CHARGING = 6
    OTA = 7
    FCT = 8
    WIFI_SET = 9
    POWER_OFF = 10
    FACTORY = 11
    ERROR = 12
    REMOTE_CONTROL = 13
    SLEEPING = 14
    SELF_REPAIR = 15
    FACTORY_FUNCION_TEST = 16
    STANDBY = 17
    SEGMENT_CLEANING = 18  # pulizia per stanze
    ZONE_CLEANING = 19
    SPOT_CLEANING = 20
    FAST_MAPPING = 21
    CRUISING_PATH = 22  # percorso tra piu' punti
    CRUISING_POINT = 23  # vai a un punto


class ChargingStatus(IntEnum):
    UNKNOWN = -1
    CHARGING = 1
    NOT_CHARGING = 2
    CHARGING_COMPLETED = 3
    RETURN_TO_CHARGE = 5


class SuctionLevel(IntEnum):
    QUIET = 0
    STANDARD = 1
    STRONG = 2
    TURBO = 3


class WaterVolume(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3


class CleaningMode(IntEnum):
    SWEEPING = 0  # solo aspirazione
    MOPPING = 1  # solo lavaggio
    SWEEPING_AND_MOPPING = 2
    MOPPING_AFTER_SWEEPING = 3


class ErrorCode(IntEnum):
    NO_ERROR = 0
    DROP = 1
    CLIFF = 2
    BUMPER = 3
    GESTURE = 4
    BUMPER_REPEAT = 5
    DROP_REPEAT = 6
    OPTICAL_FLOW = 7
    BOX = 8
    TANKBOX = 9
    WATERBOX_EMPTY = 10
    BOX_FULL = 11
    BRUSH = 12
    SIDE_BRUSH = 13
    FAN = 14
    LEFT_WHEEL_MOTOR = 15
    RIGHT_WHEEL_MOTOR = 16
    TURN_SUFFOCATE = 17
    FORWARD_SUFFOCATE = 18
    CHARGER_GET = 19
    BATTERY_LOW = 20
    CHARGE_FAULT = 21
    BATTERY_PERCENTAGE = 22
    HEART = 23
    CAMERA_OCCLUSION = 24
    MOVE = 25
    FLOW_SHIELDING = 26


# Per il telecomando manuale (stessi limiti dell'app / Home Assistant)
REMOTE_MAX_VELOCITY = 600  # avanti(+)/indietro(-)
REMOTE_MAX_ROTATION = 360  # sinistra(+)/destra(-)

ENUMS: dict[str, type[IntEnum]] = {
    "state": State,
    "status": Status,
    "charging_status": ChargingStatus,
    "suction_level": SuctionLevel,
    "water_volume": WaterVolume,
    "cleaning_mode": CleaningMode,
    "error": ErrorCode,
}


def enum_name(prop: str, value):
    """Traduce un valore numerico nel nome leggibile, se conosciuto."""
    enum = ENUMS.get(prop)
    if enum is None or not isinstance(value, int):
        return value
    try:
        return enum(value).name
    except ValueError:
        return f"{value} (sconosciuto)"


def parse_enum(enum: type[IntEnum], value: str | int) -> IntEnum:
    """Accetta sia il nome (es. 'turbo') sia il numero (es. 3)."""
    if isinstance(value, int) or (isinstance(value, str) and value.lstrip("-").isdigit()):
        return enum(int(value))
    try:
        return enum[value.strip().upper().replace("-", "_")]
    except KeyError as exc:
        valid = ", ".join(m.name.lower() for m in enum)
        raise ValueError(f"Valore '{value}' non valido. Valori ammessi: {valid}") from exc
