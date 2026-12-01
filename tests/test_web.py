"""Test dell'interfaccia web: server HTTP vero, robot simulato."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from dreame_robot import DreameRobot, SimulatorBackend
from dreame_robot.places import PlaceStore
from dreame_robot.web import Controller, make_handler


@pytest.fixture
def gui(tmp_path):
    sim = SimulatorBackend(realtime=False)
    controller = Controller(DreameRobot(sim), PlaceStore(tmp_path / "places.json"), "test")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(controller))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    yield call, sim, tmp_path
    server.shutdown()
    server.server_close()


def test_page_and_state(gui):
    call, _, _ = gui
    status, state = call("/api/state")
    assert status == 200
    assert state["sim"] and state["connected"]
    assert state["robot"] == {"x": 0, "y": 0, "angle": 0}
    assert len(state["places"]) == 4


def test_save_here_and_go(gui):
    call, sim, tmp_path = gui
    sim.x, sim.y = 1200, -800
    status, res = call("/api/places/0/save_here", {})
    assert status == 200 and res["places"][0]["x"] == 1200 and res["places"][0]["y"] == -800

    # il posto e' salvato su file e sopravvive al riavvio
    assert PlaceStore(tmp_path / "places.json").get(0).x == 1200

    sim.x, sim.y = 0, 0
    status, _ = call("/api/places/0/go", {})
    assert status == 200
    sim.advance(30)
    assert abs(sim.x - 1200) < 100 and abs(sim.y + 800) < 100


def test_manual_place_and_errors(gui):
    call, _, _ = gui
    status, res = call("/api/places/1/edit", {"name": "Caffè", "x": "-1500", "y": "1200"})
    assert status == 200 and res["places"][1] == {"name": "Caffè", "x": -1500, "y": 1200}

    status, res = call("/api/places/2/go", {})  # posto vuoto
    assert status == 400 and "posizione" in res["error"]

    status, _ = call("/api/places/9/go", {})  # posto inesistente
    assert status == 400

    status, res = call("/api/command", {"cmd": "autodistruzione"})
    assert status == 400


def test_move_is_clamped(gui):
    call, sim, _ = gui
    call("/api/move", {"velocity": 5000, "rotation": 0})  # limitato a 400 mm/s
    sim.advance(1)
    assert round(sim.x) == 400


def test_save_here_without_position(tmp_path):
    sim = SimulatorBackend(realtime=False, map_mode="cloud")
    controller = Controller(DreameRobot(sim), PlaceStore(tmp_path / "p.json"), "test")
    assert controller.state()["robot"] is None
    with pytest.raises(ValueError, match="a mano"):
        controller.place(0, "save_here", {})


def _request(url, body=None, auth=None, ctype="application/json"):
    import base64

    headers = {"Content-Type": ctype} if body is not None else {}
    if auth is not None:
        headers["Authorization"] = "Basic " + base64.b64encode(f"x:{auth}".encode()).decode()
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_password_and_csrf(tmp_path):
    sim = SimulatorBackend(realtime=False)
    controller = Controller(DreameRobot(sim), PlaceStore(tmp_path / "p.json"), "test")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(controller, password="segreta"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert _request(base + "/") == 401
        assert _request(base + "/api/state", auth="sbagliata") == 401
        assert _request(base + "/api/state", auth="segreta") == 200
        assert _request(base + "/api/command", {"cmd": "locate"}) == 401
        assert _request(base + "/api/command", {"cmd": "locate"}, auth="segreta") == 200
        # stesso comando "travestito" da form di un altro sito: rifiutato
        assert _request(base + "/api/command", {"cmd": "locate"}, auth="segreta", ctype="text/plain") == 415
    finally:
        server.shutdown()
        server.server_close()


def test_gui_password_rules(monkeypatch):
    from dreame_robot.cli import gui_password

    assert gui_password("127.0.0.1", False) is None
    assert gui_password("0.0.0.0", True) is None
    monkeypatch.setenv("DREAME_GUI_PASSWORD", "dal-env")
    assert gui_password("0.0.0.0", False) == "dal-env"
