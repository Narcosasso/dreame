"""Testa il protocollo miIO contro un finto robot UDP su localhost."""

import json
import socket
import struct
import threading

import pytest

from dreame_robot.backends import MiioBackend
from dreame_robot.miio import (
    HELLO_PACKET,
    MiioConnection,
    MiioError,
    build_packet,
    decrypt,
    encrypt,
    parse_packet,
    parse_token,
)
from dreame_robot.robot import DreameRobot

TOKEN = "00112233445566778899aabbccddeeff"
DEVICE_ID = 123456789


def test_encrypt_roundtrip():
    tok = parse_token(TOKEN)
    for msg in [b"", b"x", b'{"id":1,"method":"get_properties"}' * 5]:
        assert decrypt(encrypt(msg, tok), tok) == msg


def test_packet_roundtrip_and_bad_token():
    tok = parse_token(TOKEN)
    pkt = build_packet(b'{"a":1}', tok, DEVICE_ID, 42)
    header, payload = parse_packet(pkt, tok)
    assert header["device_id"] == DEVICE_ID and header["stamp"] == 42
    assert payload == b'{"a":1}'
    with pytest.raises(MiioError, match="token"):
        parse_packet(pkt, parse_token("ff" * 16))


def test_invalid_token_format():
    with pytest.raises(ValueError):
        parse_token("abc")


class FakeDevice(threading.Thread):
    """Risponde a hello e a get_properties/set_properties/action come un robot."""

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(5)
        self.port = self.sock.getsockname()[1]
        self.token = parse_token(TOKEN)
        self.requests = []
        self.props = {(2, 1): 6, (3, 1): 87, (4, 4): 2}

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:
                return
            if data == HELLO_PACKET:
                reply = struct.pack(">HHIII", 0x2131, 32, 0, DEVICE_ID, 1000) + b"\xff" * 16
                self.sock.sendto(reply, addr)
                continue
            _, payload = parse_packet(data, self.token)
            req = json.loads(payload)
            self.requests.append(req)
            if req["method"] == "get_properties":
                result = []
                for p in req["params"]:
                    key = (p["siid"], p["piid"])
                    if key in self.props:
                        result.append({**p, "code": 0, "value": self.props[key]})
                    else:
                        result.append({**p, "code": -4004})
            elif req["method"] == "set_properties":
                for p in req["params"]:
                    self.props[(p["siid"], p["piid"])] = p["value"]
                result = [{**p, "code": 0} for p in req["params"]]
            elif req["method"] == "action":
                result = {"code": 0, "out": []}
            else:
                body = {"id": req["id"], "error": {"code": -1, "message": "unknown"}}
                self.sock.sendto(build_packet(json.dumps(body).encode(), self.token, DEVICE_ID, 1001), addr)
                continue
            body = json.dumps({"id": req["id"], "result": result}).encode() + b"\x00"
            self.sock.sendto(build_packet(body, self.token, DEVICE_ID, 1001), addr)

    def close(self):
        self.sock.close()


@pytest.fixture
def device():
    dev = FakeDevice()
    dev.start()
    yield dev
    dev.close()


def make_backend(port):
    backend = MiioBackend("127.0.0.1", TOKEN, timeout=2)
    backend.conn.port = port
    return backend


def test_robot_over_udp(device):
    robot = DreameRobot(make_backend(device.port))
    st = robot.status()
    assert st["state"] == "CHARGING"
    assert st["battery"] == 87
    assert st["suction_level"] == "STRONG"
    assert st["cleaning_time"] is None  # non esposta dal finto robot

    robot.set_suction("turbo")
    assert device.props[(4, 4)] == 3

    robot.return_home()
    action = device.requests[-1]
    assert action["method"] == "action"
    assert action["params"]["siid"] == 3 and action["params"]["aiid"] == 1
    assert action["params"]["did"] == str(DEVICE_ID)


def test_device_error(device):
    conn = MiioConnection("127.0.0.1", TOKEN, timeout=2, port=device.port)
    with pytest.raises(MiioError, match="errore"):
        conn.send("metodo_inesistente")


def test_timeout():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))  # porta aperta ma nessuno risponde
    try:
        conn = MiioConnection("127.0.0.1", TOKEN, timeout=0.3, port=sock.getsockname()[1])
        with pytest.raises(MiioError, match="Nessuna risposta"):
            conn.handshake()
    finally:
        sock.close()
