"""Test del collegamento Home Assistant contro un finto Home Assistant.

I dati imitano quelli letti dal vero Home Assistant (robot BOMBER, L50 Pro Ultra).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dreame_robot.ha import HomeAssistantClient, HomeAssistantError, HomeAssistantRobot, load_ha_config
from dreame_robot.places import PlaceStore
from dreame_robot.position import PositionUnavailable
from dreame_robot.robot import RoomJob
from dreame_robot.spec import SuctionLevel
from dreame_robot.web import Controller

TOKEN = "token-di-prova"

STATES = {
    "vacuum.bomber": {
        "state": "docked",
        "attributes": {
            "status": "Charging",
            "battery": 100,
            "charging": True,
            "error": "No error",
            "suction_level": "Standard",
            "fan_speed": "Standard",
            "fan_speed_list": ["Quiet", "Standard", "Strong", "Turbo"],
            "cleaning_mode": "Sweeping and mopping",
            "main_brush_left": 93,
            "filter_left": 76,
        },
    },
    "sensor.bomber_charging_status": {"state": "charging_completed", "attributes": {}},
    "camera.bomber_map": {
        "state": "2026-12-01T13:00:00",
        "attributes": {
            "vacuum_position": {"x": 5037, "y": -5896, "a": 179},
            "charger_position": {"x": 5037, "y": -5895, "a": 179},
            "rooms": {
                "9": {"room_id": 9, "name": "Sala Principale", "x0": -900, "y0": -9050, "x1": 5400, "y1": 5150},
                "4": {"room_id": 4, "name": "Sala Riunioni", "x0": 5400, "y0": -2000, "x1": 9000, "y1": 3000},
            },
            "entity_picture": "/api/camera_proxy/camera.bomber_map?token=segreto",
        },
    },
}


class FakeHA(BaseHTTPRequestHandler):
    calls: list = []
    states: dict = STATES

    def log_message(self, *a):
        pass

    def _send(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send(401, {"message": "unauthorized"})
            return False
        return True

    def do_GET(self):
        if not self._auth():
            return
        entity = self.path.removeprefix("/api/states/")
        if entity in self.states:
            self._send(200, {"entity_id": entity, **self.states[entity]})
        else:
            self._send(404, {"message": "Entity not found."})

    def do_POST(self):
        if not self._auth():
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        domain, service = self.path.removeprefix("/api/services/").split("/")
        FakeHA.calls.append((domain, service, body))
        self._send(200, [])


@pytest.fixture
def ha():
    FakeHA.calls = []
    FakeHA.states = json.loads(json.dumps(STATES))
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHA)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    yield HomeAssistantRobot(HomeAssistantClient(url, TOKEN), "vacuum.bomber")
    server.shutdown()
    server.server_close()


def test_status_is_normalized(ha):
    st = ha.status()
    assert st["status"] == "CHARGING"
    assert st["error"] == "NO_ERROR"
    assert st["suction_level"] == "STANDARD"
    assert st["battery"] == 100
    assert st["charging_status"] == "CHARGING_COMPLETED"  # dal sensore dedicato
    del FakeHA.states["sensor.bomber_charging_status"]
    fallback = HomeAssistantRobot(ha.client, "vacuum.bomber")
    assert fallback.status()["charging_status"] == "CHARGING"  # dall'attributo booleano
    assert ha.consumables() == {"filter_left": 76, "main_brush_left": 93}


def test_position_and_rooms(ha):
    frame = ha.get_map_frame()
    assert (frame.robot.x, frame.robot.y, frame.robot.angle) == (5037, -5896, 179)
    assert frame.charger.y == -5895
    names = {r["name"] for r in ha.rooms()}
    assert names == {"Sala Principale", "Sala Riunioni"}


def test_position_missing(ha):
    del FakeHA.states["camera.bomber_map"]["attributes"]["vacuum_position"]
    with pytest.raises(PositionUnavailable):
        ha.get_position()


def test_commands_call_the_right_services(ha):
    ha.locate()
    ha.return_home()
    assert ha.go_to(1500.4, -2000) == "home-assistant"
    ha.remote_move(300, -90)
    ha.clean_rooms([9, RoomJob(4, repeats=2, suction=SuctionLevel.TURBO)])
    ha.set_suction("turbo")
    assert FakeHA.calls == [
        ("vacuum", "locate", {"entity_id": "vacuum.bomber"}),
        ("vacuum", "return_to_base", {"entity_id": "vacuum.bomber"}),
        ("dreame_vacuum", "vacuum_goto", {"entity_id": "vacuum.bomber", "x": 1500, "y": -2000}),
        ("dreame_vacuum", "vacuum_remote_control_move_step",
         {"entity_id": "vacuum.bomber", "velocity": 300, "rotation": -90}),
        ("dreame_vacuum", "vacuum_clean_segment",
         {"entity_id": "vacuum.bomber", "segments": [9, 4], "repeats": [1, 2], "suction_level": [1, 3]}),
        ("vacuum", "set_fan_speed", {"entity_id": "vacuum.bomber", "fan_speed": "Turbo"}),
    ]
    with pytest.raises(ValueError):
        ha.remote_move(1000)


def test_errors(ha):
    bad = HomeAssistantRobot(HomeAssistantClient(ha.client.url, "sbagliato"), "vacuum.bomber")
    with pytest.raises(HomeAssistantError, match="401"):
        bad.status()
    other = HomeAssistantRobot(ha.client, "vacuum.inesistente")
    with pytest.raises(HomeAssistantError, match="Non trovato"):
        other.status()
    offline = HomeAssistantRobot(HomeAssistantClient("http://127.0.0.1:1", TOKEN, timeout=1), "vacuum.bomber")
    with pytest.raises(HomeAssistantError, match="non raggiungibile"):
        offline.status()
    FakeHA.states["vacuum.bomber"]["state"] = "unavailable"
    with pytest.raises(HomeAssistantError, match="offline"):
        ha.status()


def test_gui_controller_with_ha(ha, tmp_path):
    c = Controller(ha, PlaceStore(tmp_path / "p.json"), "HA")
    state = c.state()
    assert state["robot"]["x"] == 5037 and len(state["rooms"]) == 2
    assert state["goto_methods"] == []
    assert "token=" not in json.dumps(state)  # i token della camera non escono mai

    c.place(0, "save_here", {})
    assert c.places.get(0).x == 5037
    c.place(0, "go", {})
    assert FakeHA.calls[-1][1] == "vacuum_goto"
    with pytest.raises(ValueError):
        c.settings({"goto_method": "zone"})


def test_load_config(tmp_path, monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    env = tmp_path / "ha.env"
    env.write_text('# commento\nHA_URL=http://192.168.1.5:8123/\nHA_TOKEN="abc"\n')
    assert load_ha_config(env) == ("http://192.168.1.5:8123", "abc")
    monkeypatch.setenv("HA_TOKEN", "da-env")
    assert load_ha_config(env)[1] == "da-env"
    monkeypatch.delenv("HA_TOKEN")
    with pytest.raises(HomeAssistantError):
        load_ha_config(tmp_path / "manca.env")
