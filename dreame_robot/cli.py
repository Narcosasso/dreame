"""Riga di comando per controllare il robot.

Esempi:
    python -m dreame_robot --sim shell                # pratica col simulatore
    python -m dreame_robot --ip 192.168.1.50 --token <TOKEN> status
    DREAME_IP=... DREAME_TOKEN=... python -m dreame_robot rooms 1 3 --suction strong
"""

from __future__ import annotations

import argparse
import cmd
import json
import os
import shlex
import sys

from .backends import MiioBackend, SimulatorBackend
from .miio import MiioError
from .robot import DreameRobot, RobotError, RoomJob
from .spec import SuctionLevel, WaterVolume, parse_enum


def make_robot(args):
    if args.ha:
        from .ha import HomeAssistantClient, HomeAssistantRobot, load_ha_config

        try:
            url, token = load_ha_config(args.ha_env)
        except RobotError as exc:
            sys.exit(str(exc))
        return HomeAssistantRobot(HomeAssistantClient(url, token, timeout=max(args.timeout, 10)), args.ha_entity)
    if args.sim:
        speed = args.sim_speed or (1.0 if args.rest[:1] == ["gui"] else 60.0)
        return DreameRobot(SimulatorBackend(speed=speed))
    ip = args.ip or os.environ.get("DREAME_IP")
    token = args.token or os.environ.get("DREAME_TOKEN")
    if not ip or not token:
        sys.exit("Servono --ip e --token (o le variabili DREAME_IP / DREAME_TOKEN), oppure usa --sim")
    return DreameRobot(MiioBackend(ip, token, timeout=args.timeout))


def gui_password(host: str, disabled: bool) -> str | None:
    """Fuori da localhost la pagina richiede una password (DREAME_GUI_PASSWORD o chiesta ora)."""
    if host in ("127.0.0.1", "localhost", "::1") or disabled:
        return None
    password = os.environ.get("DREAME_GUI_PASSWORD")
    if password:
        return password
    import getpass

    print("La pagina sara' raggiungibile da altri dispositivi: scegli una password (min. 6 caratteri).")
    for _ in range(3):
        first = getpass.getpass("Password: ")
        if len(first) < 6:
            print("Troppo corta.")
            continue
        if getpass.getpass("Ripeti: ") == first:
            return first
        print("Non coincidono.")
    sys.exit("Password non impostata: avvio annullato.")


def print_dict(d) -> None:
    width = max((len(k) for k in d), default=0)
    for k, v in d.items():
        print(f"  {k:<{width}} : {v}")


def run_command(robot: DreameRobot, argv: list[str]) -> None:
    """Esegue un singolo comando (usato sia dalla CLI sia dalla shell interattiva)."""
    parser = build_command_parser()
    args = parser.parse_args(argv)
    c = args.command
    if c == "status":
        print_dict(robot.status(raw=args.raw))
    elif c == "consumables":
        print_dict(robot.consumables())
    elif c == "start":
        robot.start()
        print("Pulizia avviata")
    elif c == "pause":
        robot.pause()
        print("In pausa")
    elif c == "stop":
        robot.stop()
        print("Fermato")
    elif c == "home":
        robot.return_home()
        print("Rientro alla base")
    elif c == "locate":
        robot.locate()
        print("Il robot dovrebbe dire 'sono qui'")
    elif c == "suction":
        print("Aspirazione:", robot.set_suction(args.level).name)
    elif c == "water":
        print("Acqua:", robot.set_water(args.level).name)
    elif c == "mode":
        print("Modalita':", robot.set_mode(args.mode).name)
    elif c == "volume":
        robot.set_volume(args.value)
        print("Volume:", args.value)
    elif c == "rooms":
        suction = parse_enum(SuctionLevel, args.suction) if args.suction else None
        water = parse_enum(WaterVolume, args.water) if args.water else None
        jobs = [RoomJob(r, args.repeats, suction, water) for r in args.room_ids]
        sent = robot.clean_rooms(jobs)
        print("Pulizia stanze inviata:", json.dumps(sent))
    elif c == "move":
        robot.remote_move(args.velocity, args.rotation)
        print(f"Passo inviato: velocity={args.velocity} rotation={args.rotation}")
    elif c == "reset":
        robot.reset_consumable(args.consumable)
        print("Contatore azzerato:", args.consumable)
    elif c == "scan":
        for r in robot.scan():
            print(f"  siid={r['siid']:<3} piid={r['piid']:<3} value={r.get('value')!r}")
    elif c.startswith("raw-") and robot.backend is None:
        raise RobotError("I comandi raw-* funzionano solo con la connessione locale (token) o col simulatore")
    elif c == "raw-get":
        print(robot.backend.get_properties([(args.siid, args.piid)]))
    elif c == "raw-set":
        print(robot.backend.set_property(args.siid, args.piid, json.loads(args.value)))
    elif c == "raw-action":
        params = json.loads(args.params) if args.params else None
        print(robot.backend.action(args.siid, args.aiid, params))


def build_command_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dreame", add_help=True)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status", help="stato, batteria, errori")
    s.add_argument("--raw", action="store_true", help="mostra i numeri invece dei nomi")
    sub.add_parser("consumables", help="spazzole, filtro, mop: vita residua")
    sub.add_parser("start", help="avvia pulizia completa (o riprende dalla pausa)")
    sub.add_parser("pause", help="metti in pausa")
    sub.add_parser("stop", help="ferma il lavoro in corso")
    sub.add_parser("home", help="torna alla base di ricarica")
    sub.add_parser("locate", help="fa parlare il robot per trovarlo")

    s = sub.add_parser("suction", help="potenza aspirazione")
    s.add_argument("level", help="quiet | standard | strong | turbo (o 0-3)")
    s = sub.add_parser("water", help="quantita' d'acqua per il lavaggio")
    s.add_argument("level", help="low | medium | high (o 1-3)")
    s = sub.add_parser("mode", help="modalita' di pulizia")
    s.add_argument("mode", help="sweeping | mopping | sweeping_and_mopping | mopping_after_sweeping")
    s = sub.add_parser("volume", help="volume voce 0-100")
    s.add_argument("value", type=int)

    s = sub.add_parser("rooms", help="pulisci solo alcune stanze (ID dalla mappa)")
    s.add_argument("room_ids", type=int, nargs="+")
    s.add_argument("--repeats", type=int, default=1)
    s.add_argument("--suction")
    s.add_argument("--water")

    s = sub.add_parser("move", help="telecomando: un passo di ~1 secondo")
    s.add_argument("velocity", type=int, help="-600..600 (avanti +)")
    s.add_argument("rotation", type=int, nargs="?", default=0, help="-360..360 (sinistra +)")

    s = sub.add_parser("reset", help="azzera contatore consumabile dopo la sostituzione")
    s.add_argument("consumable", help="main_brush | side_brush | filter | sensor | mop_pad")

    sub.add_parser("scan", help="elenca tutte le proprieta' che il robot espone")

    s = sub.add_parser("raw-get", help="leggi una proprieta' MIoT qualsiasi")
    s.add_argument("siid", type=int)
    s.add_argument("piid", type=int)
    s = sub.add_parser("raw-set", help="scrivi una proprieta' MIoT (valore in JSON)")
    s.add_argument("siid", type=int)
    s.add_argument("piid", type=int)
    s.add_argument("value")
    s = sub.add_parser("raw-action", help="esegui un'azione MIoT")
    s.add_argument("siid", type=int)
    s.add_argument("aiid", type=int)
    s.add_argument("params", nargs="?", help='JSON, es. [{"piid":1,"value":18}]')
    return p


class Shell(cmd.Cmd):
    intro = (
        "Shell robot Dreame. Scrivi 'help' per i comandi, 'exit' per uscire.\n"
        "Scorciatoie telecomando: w (avanti) s (indietro) a (sinistra) d (destra)\n"
    )
    prompt = "dreame> "

    def __init__(self, robot: DreameRobot):
        super().__init__()
        self.robot = robot

    def default(self, line: str) -> None:
        shortcuts = {"w": "move 300", "s": "move -300", "a": "move 0 90", "d": "move 0 -90"}
        line = shortcuts.get(line.strip(), line)
        try:
            run_command(self.robot, shlex.split(line))
        except SystemExit:
            pass  # argparse ha gia' stampato l'errore
        except (RobotError, MiioError, ValueError) as exc:
            print("Errore:", exc)
        self._show_sim_log()

    def _show_sim_log(self) -> None:
        backend = self.robot.backend
        if isinstance(backend, SimulatorBackend):
            for line in backend.log:
                print("  [sim]", line)
            backend.log.clear()

    def do_help(self, arg: str) -> None:
        build_command_parser().print_help()
        print("\nAltri: w/a/s/d (telecomando), exit")

    def do_exit(self, arg: str) -> bool:
        return True

    do_quit = do_exit
    do_EOF = do_exit

    def emptyline(self) -> None:
        self._show_sim_log()


def main(argv: list[str] | None = None) -> None:
    root = argparse.ArgumentParser(
        prog="dreame",
        description="Controllo locale robot Dreame (es. dreame.vacuum.r2338a)",
    )
    root.add_argument("--ip", help="IP del robot (o variabile DREAME_IP)")
    root.add_argument("--token", help="token 32 caratteri esadecimali (o DREAME_TOKEN)")
    root.add_argument("--timeout", type=float, default=5.0)
    root.add_argument("--sim", action="store_true", help="usa il simulatore invece del robot vero")
    root.add_argument("--ha", action="store_true", help="passa da Home Assistant (robot su app Dreamehome)")
    root.add_argument("--ha-entity", default="vacuum.bomber", help="entita' vacuum in Home Assistant")
    root.add_argument("--ha-env", help="file con HA_URL e HA_TOKEN (default ~/.config/dreame/ha.env)")
    root.add_argument(
        "--sim-speed", type=float, default=None,
        help="velocita' del tempo simulato (default: 60x nella shell, tempo reale nella GUI)",
    )
    root.add_argument("rest", nargs=argparse.REMAINDER, help="comando (usa 'help' per l'elenco)")
    args = root.parse_args(argv)

    if not args.rest or args.rest[0] in ("help", "-h", "--help"):
        root.print_help()
        print()
        build_command_parser().print_help()
        print("\n  shell                 modalita' interattiva (consigliata col simulatore)")
        print("  gui [--port 8080] [--host 127.0.0.1] [--places places.json]")
        print("                        interfaccia grafica nel browser")
        return

    robot = make_robot(args)
    if args.rest[0] == "shell":
        Shell(robot).cmdloop()
        return
    if args.rest[0] == "gui":
        from .web import serve

        gui = argparse.ArgumentParser(prog="dreame gui")
        gui.add_argument("--port", type=int, default=8080)
        gui.add_argument(
            "--host", default="127.0.0.1",
            help="0.0.0.0 per aprirla da telefono/tablet sulla stessa rete (chiede una password)",
        )
        gui.add_argument("--places", default="places.json", help="file dove salvare i posti")
        gui.add_argument(
            "--no-password", action="store_true",
            help="sconsigliato: rete aperta senza password",
        )
        g = gui.parse_args(args.rest[1:])
        password = gui_password(g.host, g.no_password)
        if args.ha:
            label = f"Home Assistant · {args.ha_entity}"
        elif args.sim:
            label = "SIMULATORE"
        else:
            label = args.ip or os.environ.get("DREAME_IP", "robot")
        serve(robot, g.places, g.host, g.port, label, password)
        return
    try:
        run_command(robot, args.rest)
    except (RobotError, MiioError, ValueError) as exc:
        sys.exit(f"Errore: {exc}")


if __name__ == "__main__":
    main()
