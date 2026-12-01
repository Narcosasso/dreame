"""Esempio di "missione" automatica: il tipo di logica che servira' anche col cane robot.

1. controlla lo stato e la batteria
2. se va tutto bene, imposta aspirazione e pulisce le stanze scelte
3. sorveglia il robot finche' non ha finito (o finche' qualcosa va storto)
4. se c'e' un errore o la batteria scende troppo, lo rimanda alla base

Uso:
    python examples/missione_pulizia.py --sim               # simulatore
    DREAME_IP=192.168.1.50 DREAME_TOKEN=... python examples/missione_pulizia.py 1 3
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dreame_robot import DreameRobot, MiioBackend, SimulatorBackend  # noqa: E402

MIN_BATTERY_TO_START = 40
MIN_BATTERY_DURING = 20
POLL_SECONDS = 5
MAX_MINUTES = 90


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("rooms", type=int, nargs="*", default=[1, 3])
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--suction", default="standard")
    args = ap.parse_args()

    if args.sim:
        backend = SimulatorBackend(speed=300)  # 5 minuti simulati al secondo
        poll = 1
    else:
        backend = MiioBackend(os.environ["DREAME_IP"], os.environ["DREAME_TOKEN"])
        poll = POLL_SECONDS
    robot = DreameRobot(backend)

    # 1. Controlli preliminari
    st = robot.status()
    log(f"Stato iniziale: {st['status']} / batteria {st['battery']}% / errore {st['error']}")
    if st["error"] not in ("NO_ERROR", None):
        log("Il robot segnala un errore: risolvilo prima di partire.")
        return 1
    if (st["battery"] or 0) < MIN_BATTERY_TO_START:
        log(f"Batteria sotto il {MIN_BATTERY_TO_START}%: aspetto che si ricarichi.")
        return 1

    # 2. Avvio
    robot.set_suction(args.suction)
    robot.clean_rooms(args.rooms)
    log(f"Missione avviata sulle stanze {args.rooms}")

    # 3. Sorveglianza (polling)
    started = time.monotonic()
    while True:
        time.sleep(poll)
        st = robot.status()
        log(f"{st['status']:<17} batteria {st['battery']:>3}%  {st['cleaned_area']} m²  {st['cleaning_time']} min")

        if st["error"] not in ("NO_ERROR", None):
            log(f"ERRORE {st['error']}: interrompo e rimando alla base")
            robot.return_home()
            return 2
        if (st["battery"] or 100) < MIN_BATTERY_DURING and st["status"] != "BACK_HOME":
            log("Batteria bassa: rientro anticipato")
            robot.return_home()
        if st["status"] in ("CHARGING", "IDLE", "BACK_HOME") and time.monotonic() - started > poll * 2:
            log("Missione completata ✅")
            return 0
        if not args.sim and time.monotonic() - started > MAX_MINUTES * 60:
            log("Tempo massimo superato: rientro")
            robot.return_home()
            return 3


if __name__ == "__main__":
    sys.exit(main())
