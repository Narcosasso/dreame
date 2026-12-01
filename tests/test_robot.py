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
    sim.advance(17 * 60)  # 2 stanze x ~8 minuti
    assert robot.status()["status"] == "BACK_HOME"
    with pytest.raises(RobotError):
        robot.clean_rooms([99])


def test_low_battery_refuses_start(robot, sim):
    sim.values[(3, 1)] = 5
    with pytest.raises(RobotError):
        robot.start()
    assert robot.status()["error"] == "BATTERY_LOW"


def test_remote_control(robot, sim):
    robot.remote_move(500)
    robot.remote_move(0, 90)
    robot.remote_move(500)
    assert robot.status()["status"] == "REMOTE_CONTROL"
    assert (round(sim.x, 2), round(sim.y, 2), sim.heading) == (0.5, 0.5, 90)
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
