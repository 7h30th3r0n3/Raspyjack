"""Entry point: `python3 -m quartermaster`, installed as /usr/share/APPLaunch/bin/quartermaster."""

import argparse
from contextlib import ExitStack
import os
import signal
import sys
import tempfile
import threading


def main(argv=None, *, scout_profile=None):
    parser = argparse.ArgumentParser(prog="quartermaster", description="Quartermaster wardriver")
    parser.add_argument("--display", choices=("cardputer", "st7735-128", "st7789-240", "r36max"), default="cardputer",
                        help="CardputerZero, Waveshare 1.44-inch / 1.3-inch LCD HAT, or R36MAX")
    parser.add_argument("--no-splash", action="store_true", help="skip the boot animation")
    parser.add_argument("--probe", action="store_true", help="print the adapters and GPS ports found, then exit")
    parser.add_argument("--version", action="store_true", help="print the version, then exit")
    args = parser.parse_args(argv)
    os.umask(0o077)
    # iw and the other radio tools live in /usr/sbin. The launcher's PATH has it, but a login shell's PATH on
    # Raspberry Pi OS does not, and without it a `quartermaster` started from a terminal finds no Wi-Fi bands
    # and cannot scan.
    path = [d for d in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep) if d]
    os.environ["PATH"] = os.pathsep.join(path + [d for d in ("/usr/sbin", "/sbin") if d not in path])

    from quartermaster import __version__
    from quartermaster.system import config, hardware, topboard
    if args.version:
        print(__version__)
        return 0
    cardputer = args.display == "cardputer"
    handheld = args.display == "r36max"
    cfg = config.load()
    if cardputer and scout_profile is None:
        from quartermaster.nodes.scout_profile import approved
        scout_profile = approved(cardputer=True)
        if scout_profile is None:
            from quartermaster.nodes.scout_companion_profile import approved as companion_approved
            scout_profile = companion_approved(cardputer=True, cfg=cfg)
    companion_top_reserved = False
    if cardputer:
        from quartermaster.nodes.scout_companion_profile import companion_reserved
        companion_top_reserved = companion_reserved(scout_profile, cardputer=True)
    board = topboard.TopBoard(cfg.get("top_board", "standard"), module=cfg.get("top_module", "none"),
                             cardputer=cardputer and not companion_top_reserved)
    usb_gps_serial = os.environ.get("QUARTERMASTER_USB_GPS_SERIAL", "")

    def gps_ports():
        ports = hardware.gps_candidates(cardputer=cardputer and not board.active)
        if board.gps_enabled:
            port = board.gps_port()
            if port:
                ports.append({"path": port, "kind": "uart", "usb_id": "", "label": "PALPack GPIO GPS", "likely": True})
        if handheld and usb_gps_serial:
            from quartermaster.system import cp2104_gps
            ports.extend(cp2104_gps.candidate(usb_gps_serial))
        return ports

    if args.probe:
        from quartermaster.lora import sx1262
        print("display  %s" % args.display)
        for adapter in hardware.wifi_adapters():
            print("wifi  %(interface)s  %(label)s  bands=%(bands)s  usb=%(usb_id)s  driver=%(driver)s" % adapter)
        for adapter in hardware.stalled_usb_adapters():
            title, detail = hardware.stall_words(hardware.explain(adapter))
            print("wifi  (not starting)  %s  usb=%s  port=%s  %s" % (title, adapter["usb_id"], adapter["port"], detail))
        for port in gps_ports():
            print("gps   %(path)s  %(label)s" % port)
        if companion_top_reserved:
            print("top   Pingequa Companion approved; top USB and LoRa cap probes paused")
        elif board.gps_enabled:
            print("top   PALPack selected; USB scanner + GPIO GPS, manual power; LoRa cap probes paused")
        elif board.active:
            print("top   %s selected; Cap/Grove UART and LoRa cap probes paused" % board.label)
        elif cardputer:
            cap = sx1262.Cap()
            cap.start()
            cap.wait(10)
            print("lora  Cap LoRa-1262: %s" % ("found" if cap.found else sx1262.WORDS.get(cap.state, cap.state)))
        from quartermaster.lora import usbstick
        for stick in usbstick.find():
            print("lora  %s  usb=%s  port=%s  serial=%s" % (usbstick.label(stick), stick.product or "(no name)",
                                                           stick.port, stick.serial or "-"))
        return 0

    if not cardputer and cfg.get("gps_source") == "/dev/ttyS0":
        cfg["gps_source"] = "auto"  # A setting carried over from a Cardputer's Cap / Grove connector.
    linked_hat = not cardputer and not handheld and "QUARTERMASTER_HAT_FD" in os.environ
    with ExitStack() as cleanup:
        try:
            if cardputer:
                from quartermaster.ui.display import FramebufferDisplay
                from quartermaster.ui.keys import EvdevInput
                display = FramebufferDisplay()
                cleanup.callback(display.close)
                keyboard = EvdevInput()
            elif handheld:
                from quartermaster.ui.r36max import HandheldIO
                display = keyboard = HandheldIO()
            elif linked_hat:
                from quartermaster.ui.hat_link import HatLink
                display = keyboard = HatLink(args.display)
            else:
                # lgpio opens a notification FIFO relative to its working directory at import.
                # Keep the pipe private, then return to the caller's directory before opening logs.
                gpio_dir = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="quartermaster-gpio-"))
                with ExitStack() as startup:
                    startup.callback(os.chdir, os.getcwd())
                    os.chdir(gpio_dir)
                    if "LG_WD" in os.environ:
                        startup.callback(os.environ.__setitem__, "LG_WD", os.environ.pop("LG_WD"))
                    from quartermaster.ui.hat import HatDisplay, HatInput
                    display = HatDisplay(args.display)
                    cleanup.callback(display.close)
                    keyboard = HatInput()
            cleanup.callback(keyboard.close)
        except (OSError, ImportError) as exc:
            print("Cannot open %s display or controls: %s" % (args.display, exc), file=sys.stderr)
            return 2
        intro = None
        if not cardputer and not handheld and cfg.get("hat_rotation", 0):
            from quartermaster.ui.orientation import apply
            apply(display, keyboard, cfg["hat_rotation"])
        # SDL display calls stay on the main thread, including any splash frames.
        if not handheld and not args.no_splash and cfg.get("splash", True):
            from quartermaster.ui.splash import Intro
            intro = Intro(display, None if cardputer else display.width)
            cleanup.callback(intro.stop)

        from quartermaster.lora import sx1262
        from quartermaster.online import updates_check
        from quartermaster.system import faults, selfupdate
        from quartermaster.logbook import wigle
        from quartermaster.ui.gfx import GREEN
        from quartermaster.modes.engine import DEFAULT_ROOT
        from quartermaster.logbook.gnss import GPS
        from quartermaster.system.power import Rails
        from quartermaster.ui.app import App, HardwareWatch
        faults.path = DEFAULT_ROOT / "errors.log"
        from quartermaster.alerts import tones
        try:
            (DEFAULT_ROOT / tones.SOUNDS).mkdir(parents=True, exist_ok=True)   # there to copy your own sounds into
        except OSError:
            pass
        from quartermaster.system.power import RAILS
        rails = Rails(()) if board.gps_enabled else Rails(RAILS[1:]) if board.active else Rails() if cardputer else Rails(())
        cleanup.callback(rails.restore_all)
        cleanup.callback(board.close)
        board.prepare()
        gps = GPS(cfg.get("gps_source", "auto"), candidates=gps_ports, rails=rails, power=cfg.get("gps_power", True))
        if board.active:
            gps.allow_uart = board.gps_enabled
            if board.gps_enabled:
                gps.uart_guard = board.gps_port
        stopped = threading.Event()
        worker = threading.Thread(target=gps.run, args=(stopped,), daemon=True, name="gps")
        worker.start()
        cleanup.callback(worker.join, 3)
        cleanup.callback(stopped.set)
        updates = updates_check.check if cardputer else updates_check.check_pi
        extra, watch = {}, {}
        if not cardputer and not handheld and cfg.get("pi_hat") == "hg":
            from quartermaster.system.hg_hat import HGHat
            hat = HGHat(args.display, selected=True)
            extra["diy_hat"], watch["battery_reader"] = hat, hat.battery
        if board.active:
            extra["top_board"] = board
        if cardputer and scout_profile is not None:
            extra["scout_profile"] = scout_profile
        app = App(display, keyboard, gps, cfg, root=DEFAULT_ROOT, splash=not args.no_splash, intro=intro,
                  hw=HardwareWatch(gps_ports=gps_ports, **watch),
                  cap=sx1262.Cap(rails, cardputer=cardputer, reserved=board.active or companion_top_reserved),
                  updates=None if handheld else updates, **extra)
        wigle.prune_empty(app.logs_dir)

        def stop(*_):
            app.running = False
            stopped.set()
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, stop)
        replaced = selfupdate.updated_from()
        if replaced and replaced != __version__:
            app.toast("Updated from %s to %s." % (replaced, __version__), GREEN, 6)
        app.run()
        if linked_hat and isinstance(getattr(app, "restart_for", None), str):
            # The app is updating in place. Keep only the HAT link across this exec.
            with display.link.dup() as link:
                cleanup.close()
                link.set_inheritable(True)
                os.environ["QUARTERMASTER_HAT_FD"] = str(link.fileno())
                try:
                    selfupdate.restart()
                finally:
                    os.environ.pop("QUARTERMASTER_HAT_FD", None)
            return 0
    if isinstance(getattr(app, "restart_for", None), str):
        selfupdate.restart()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
