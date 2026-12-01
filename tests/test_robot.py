import json

import pytest

from dreame_robot import DreameRobot, RobotError, RoomJob, SimulatorBackend
from dreame_robot.spec import SuctionLevel


@pytest.fixture
def sim():
    return SimulatorBackend(realtime=False)


@pytest.fixture
def robot(sim):
    return DreameRobot(sim)


def test_full_cycle(robot, sim):
    assert robot.status()["status"] == "CHARGING"
    robot.start()
    sim.advance(20 * 60)
    st = robot.status()
    assert st["status"] == "CLEANING"
    assert st["cleaning_time"] == 20
    assert st["battery"] < 100

    robot.pause()
    assert robot.status()["state"] == "PAUSED"
    robot.start()  # riprende
    assert robot.status()["status"] == "CLEANING"
    assert robot.status()["cleaning_time"] == 20  # non riparte da zero

    robot.return_home()
    assert robot.status()["status"] == "BACK_HOME"
    sim.advance(120)
    assert robot.status()["status"] == "CHARGING"


def test_settings(robot):
    robot.set_suction("turbo")
    robot.set_water(1)
    robot.set_mode("sweeping")
    st = robot.status()
    assert (st["suction_level"], st["water_volume"], st["cleaning_mode"]) == ("TURBO", "LOW", "SWEEPING")
    with pytest.raises(ValueError):
        robot.set_suction("bomba")
    robot.start()
    assert robot.status()["state"] == "SWEEPING"


def test_clean_rooms(robot, sim):
    sent = robot.clean_rooms([1, RoomJob(3, repeats=2, suction=SuctionLevel.TURBO)])
    assert sent["selects"] == [[1, 1, 1, 2, 1], [3, 2, 3, 2, 1]]
    assert robot.status()["status"] == "SEGMENT_CLEANING"
    sim.advance(17 * 60)  # 2 stanze x ~8 minuti, poi rientro
    assert robot.status()["status"] in ("BACK_HOME", "CHARGING")
    assert "stanza completata: Laboratorio" in sim.log
    with pytest.raises(RobotError):
        robot.clean_rooms([99])


def test_low_battery_refuses_start(robot, sim):
    sim.values[(3, 1)] = 5
    with pytest.raises(RobotError):
        robot.start()
    assert robot.status()["error"] == "BATTERY_LOW"


def test_remote_control(robot, sim):
    # ogni comando dura ~1 secondo: velocity in mm/s, rotation in gradi/s
    robot.remote_move(500)
    sim.advance(1)
    robot.remote_move(0, 90)
    sim.advance(1)
    robot.remote_move(500)
    sim.advance(1)
    assert robot.status()["status"] == "REMOTE_CONTROL"
    assert (round(sim.x), round(sim.y), round(sim.heading)) == (500, 500, 90)
    payload = json.loads(sim.values[(4, 15)])
    assert payload["spdv"] == 500 and payload["spdw"] == 0
    with pytest.raises(ValueError):
        robot.remote_move(1000)


def test_consumables_reset(robot):
    assert robot.consumables()["filter_percent"] == 76
    robot.reset_consumable("filter")
    assert robot.consumables()["filter_percent"] == 100
    with pytest.raises(ValueError):
        robot.reset_consumable("motore")


def test_scan_finds_known_properties(robot):
    found = {(r["siid"], r["piid"]) for r in robot.scan()}
    assert (3, 1) in found and (2, 1) in found


def test_position_and_go_to(robot, sim):
    pos = robot.get_position()
    assert (pos.x, pos.y) == (0, 0)  # sulla base

    assert robot.go_to(2000, 1000) == "cruise"
    assert robot.status()["status"] == "CRUISING_POINT"
    sim.advance(30)
    assert robot.status()["status"] == "IDLE"
    pos = robot.get_position()
    assert abs(pos.x - 2000) < 100 and abs(pos.y - 1000) < 100


def test_go_to_falls_back_to_zone():
    sim = SimulatorBackend(realtime=False, supports_cruise=False)
    robot = DreameRobot(sim)
    assert robot.go_to(-1500, 500) == "zone"
    assert robot.status()["status"] == "ZONE_CLEANING"
    sim.advance(60)
    assert robot.status()["status"] == "IDLE"
    pos = robot.get_position()
    assert abs(pos.x + 1500) < 100 and abs(pos.y - 500) < 100
    with pytest.raises(RobotError):
        robot.go_to(0, 0, method="cruise")


@pytest.mark.parametrize("mode, message", [("cloud", "cloud"), ("encrypted", "cifrata")])
def test_position_unavailable(mode, message):
    from dreame_robot.position import PositionUnavailable

    robot = DreameRobot(SimulatorBackend(realtime=False, map_mode=mode))
    with pytest.raises(PositionUnavailable, match=message):
        robot.get_position()


def test_map_frame_roundtrip():
    from dreame_robot.position import Pose, decode_frame, encode_frame

    frame = decode_frame(encode_frame(Pose(-1234, 5678, 270), Pose(10, -20, 90)))
    assert frame.robot == Pose(-1234, 5678, 270)
    assert frame.charger == Pose(10, -20, 90)
    assert frame.frame_type == "I"
