"""Interfaccia grafica web: python -m dreame_robot [--sim] gui

Un piccolo server HTTP (solo libreria standard) che serve una pagina con:
mappa, joystick, stato del robot e i posti memorizzati.
"""

from __future__ import annotations

import base64
import binascii
import json
import secrets
import socket
import threading
import time
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .miio import MiioError
from .places import PlaceStore
from .position import PositionUnavailable
from .robot import DreameRobot, RobotError
from .simulator import SimulatorBackend

STATIC = Path(__file__).parent / "static"
POSITION_RETRY_SECONDS = 30
MAX_VELOCITY = 400  # limite di sicurezza per il joystick (il robot accetta fino a 600)


class Controller:
    """Tutta la logica dell'interfaccia, separata dall'HTTP (cosi' e' testabile)."""

    def __init__(self, robot: DreameRobot, places: PlaceStore, label: str):
        self.robot = robot
        self.places = places
        self.label = label
        self.goto_method = "auto"
        self.events: deque[dict[str, Any]] = deque(maxlen=40)
        self._lock = threading.Lock()  # una richiesta alla volta verso il robot
        self._position_error: str | None = None
        self._position_retry_at = 0.0
        self._last_frame = None

    @property
    def is_sim(self) -> bool:
        return isinstance(self.robot.backend, SimulatorBackend)

    def _event(self, text: str, level: str = "info") -> None:
        self.events.append({"t": time.strftime("%H:%M:%S"), "text": text, "level": level})

    def _drain_sim_log(self) -> None:
        if self.is_sim:
            for line in self.robot.backend.log:
                self._event(line, "sim")
            self.robot.backend.log.clear()

    def _rooms(self) -> list[dict[str, Any]]:
        fn = getattr(self.robot, "rooms", None) or getattr(self.robot.backend, "rooms", None)
        if fn is None:
            return []
        try:
            return fn()
        except Exception:  # noqa: BLE001 - le stanze sono solo decorative
            return []

    def _read_position(self):
        if self._position_error and time.monotonic() < self._position_retry_at:
            return None
        try:
            self._last_frame = self.robot.get_map_frame()
            self._position_error = None
            return self._last_frame
        except (PositionUnavailable, RobotError, MiioError) as exc:
            if self._position_error != str(exc):
                self._event(f"Posizione non disponibile: {exc}", "warn")
            self._position_error = str(exc)
            self._position_retry_at = time.monotonic() + POSITION_RETRY_SECONDS
            return None

    # --- API -----------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self._lock:
            error = None
            try:
                status = self.robot.status()
            except (RobotError, MiioError) as exc:
                status, error = None, str(exc)
            frame = self._read_position() if status is not None else None
            rooms = self._rooms() if status is not None else []
            self._drain_sim_log()
        return {
            "label": self.label,
            "sim": self.is_sim,
            "connected": status is not None,
            "error": error,
            "status": status,
            "robot": frame.robot.to_dict() if frame else None,
            "charger": frame.charger.to_dict() if frame and frame.charger else None,
            "rooms": rooms,
            "position_error": self._position_error,
            "places": self.places.to_list(),
            "goto_method": self.goto_method,
            "goto_methods": list(getattr(self.robot, "goto_methods", ())),
            "max_velocity": MAX_VELOCITY,
            "events": list(self.events),
        }

    def command(self, cmd: str) -> str:
        actions = {
            "start": (self.robot.start, "Pulizia avviata"),
            "pause": (self.robot.pause, "Pausa"),
            "stop": (self.robot.stop, "Stop"),
            "home": (self.robot.return_home, "Rientro alla base"),
            "locate": (self.robot.locate, "'Sono qui!'"),
        }
        if cmd not in actions:
            raise ValueError(f"Comando sconosciuto: {cmd}")
        fn, text = actions[cmd]
        with self._lock:
            fn()
            self._event(text)
        return text

    def move(self, velocity: int, rotation: int) -> None:
        velocity = max(-MAX_VELOCITY, min(MAX_VELOCITY, int(velocity)))
        rotation = max(-180, min(180, int(rotation)))
        with self._lock:
            self.robot.remote_move(velocity, rotation)

    def go_to_point(self, x: int, y: int, label: str) -> str:
        with self._lock:
            used = self.robot.go_to(x, y, self.goto_method)
        self._event(f"Vado a {label} ({x}, {y}) [metodo: {used}]")
        return used

    def place(self, index: int, action: str, body: dict[str, Any]) -> dict[str, Any]:
        place = self.places.get(index)
        if action == "go":
            if not place.is_set:
                raise ValueError(f"'{place.name}' non ha ancora una posizione: usa 'Salva qui' prima")
            self.go_to_point(place.x, place.y, place.name)
        elif action == "save_here":
            with self._lock:
                try:
                    pose = self.robot.get_position()
                except PositionUnavailable as exc:
                    raise ValueError(
                        f"{exc}. Inserisci le coordinate a mano con 'Modifica'."
                    ) from exc
            place = self.places.update(index, x=pose.x, y=pose.y)
            self._event(f"Memorizzato '{place.name}' in ({pose.x}, {pose.y})")
        elif action == "edit":
            x, y = body.get("x"), body.get("y")
            has_xy = x not in (None, "") and y not in (None, "")
            place = self.places.update(
                index,
                name=body.get("name"),
                x=float(x) if has_xy else None,
                y=float(y) if has_xy else None,
            )
            self._event(f"Aggiornato '{place.name}'")
        elif action == "clear":
            place = self.places.update(index, clear=True)
            self._event(f"Cancellata la posizione di '{place.name}'")
        else:
            raise ValueError(f"Azione sconosciuta: {action}")
        return {"places": self.places.to_list()}

    def settings(self, body: dict[str, Any]) -> None:
        method = body.get("goto_method")
        allowed = getattr(self.robot, "goto_methods", ())
        if method not in allowed:
            raise ValueError(f"goto_method non valido per questo collegamento (ammessi: {', '.join(allowed) or 'nessuno'})")
        self.goto_method = method
        self._event(f"Metodo 'vai al punto': {method}")


def make_handler(controller: Controller, password: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DreameGUI/1.0"

        def _authorized(self) -> bool:
            """Password con HTTP Basic auth (il nome utente e' ignorato)."""
            if not password:
                return True
            header = self.headers.get("Authorization", "")
            if header.startswith("Basic "):
                try:
                    _, _, given = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                except (binascii.Error, UnicodeDecodeError):
                    given = ""
                if secrets.compare_digest(given.encode(), password.encode()):
                    return True
                time.sleep(1)  # rallenta chi prova password a raffica
            body = b'{"error": "password richiesta"}'
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="Robot Dreame", charset="UTF-8"')
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False

        def log_message(self, fmt, *args):  # niente log per ogni richiesta
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._authorized():
                return
            if self.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(controller.state())
            else:
                self._json({"error": "non trovato"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if not self._authorized():
                return
            # Solo richieste JSON: un altro sito aperto nel browser non puo' inviarle
            # senza permesso (protezione CSRF, dato che il browser ricorda la password).
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._json({"ok": False, "error": "richiesta non valida"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                parts = self.path.strip("/").split("/")
                if parts == ["api", "command"]:
                    self._json({"ok": True, "message": controller.command(body.get("cmd", ""))})
                elif parts == ["api", "move"]:
                    controller.move(body.get("velocity", 0), body.get("rotation", 0))
                    self._json({"ok": True})
                elif parts == ["api", "goto"]:
                    used = controller.go_to_point(int(body["x"]), int(body["y"]), "punto sulla mappa")
                    self._json({"ok": True, "method": used})
                elif len(parts) == 4 and parts[:2] == ["api", "places"]:
                    self._json({"ok": True, **controller.place(int(parts[2]), parts[3], body)})
                elif parts == ["api", "settings"]:
                    controller.settings(body)
                    self._json({"ok": True})
                else:
                    self._json({"error": "non trovato"}, HTTPStatus.NOT_FOUND)
            except (ValueError, IndexError, KeyError, RobotError, MiioError) as exc:
                controller._event(str(exc), "error")
                self._json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    return Handler


def lan_ip() -> str | None:
    """IP di questa macchina sulla rete locale (nessun pacchetto viene inviato)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def serve(
    robot: DreameRobot, places_path: str, host: str, port: int, label: str, password: str | None = None
) -> None:
    controller = Controller(robot, PlaceStore(places_path), label)
    try:
        server = ThreadingHTTPServer((host, port), make_handler(controller, password))
    except OSError as exc:
        raise SystemExit(
            f"Impossibile usare la porta {port} ({exc.strerror}). Prova con un'altra porta, es. --port {port + 1}"
        ) from exc
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print(f"Interfaccia pronta: apri http://{shown}:{port} nel browser  (Ctrl+C per uscire)")
    if host == "0.0.0.0":
        ip = lan_ip()
        if ip:
            print(f"Da altri dispositivi sulla stessa rete: http://{ip}:{port}")
            print("  (se gira in una VM VMware/VirtualBox in NAT, usa invece l'IP del PC host")
            print("   e configura l'inoltro della porta)")
        if password:
            print("Accesso protetto da password (nome utente: qualsiasi).")
        else:
            print("ATTENZIONE: nessuna password, chiunque sulla tua rete puo' muovere il robot.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nChiuso.")
    finally:
        server.server_close()
