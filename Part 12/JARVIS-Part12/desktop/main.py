#!/usr/bin/env python3
"""JARVIS PC Agent - Part 12 desktop application.

    python main.py                       open the window (default)
    python main.py --headless            console mode (like Part 11); risky commands are refused unless --confirm-mode allow
    python main.py --headless --port 8765 --root D:\\Work --new-token

Options override and are saved to the settings file.
"""
import argparse
import os
import sys

# Make the sibling packages importable when running from the project folder (python desktop/main.py).
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "..", "shared"), os.path.join(_HERE, "..", "jsr")):
    _p = os.path.abspath(_p)
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from jarvis_desktop import VERSION
from jarvis_desktop.config import Store
from jarvis_desktop.controller import Controller


def headless(controller: Controller) -> int:
    code = controller.start()
    s = controller.status()
    print("=" * 66)
    print(" JARVIS PC Agent %s (headless)" % VERSION)
    print(" Workspace : %s" % s["workspace"])
    print(" Listening : https://%s:%s" % (s["host"], s["port"]))
    print(" Risky commands: %s" % ("need approval in the window (refused here)" if s["confirm_mode"] == "ask" else "allowed after the phone's own prompt"))
    print("\n PAIRING CODE:\n\n   " + code + "\n")
    print(" Press Ctrl+C to stop.")
    print("=" * 66, flush=True)
    try:
        controller.server.thread.join()
    except KeyboardInterrupt:
        controller.stop()
        print("\nStopped.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="JARVIS PC Agent (Part 12)")
    ap.add_argument("--headless", action="store_true", help="no window")
    ap.add_argument("--classic", action="store_true", help="open the small Part 11-style PC Agent window instead of the full Hub")
    ap.add_argument("--port", type=int)
    ap.add_argument("--root")
    ap.add_argument("--unsafe", action="store_true")
    ap.add_argument("--new-token", action="store_true")
    ap.add_argument("--confirm-mode", choices=["ask", "allow"])
    ap.add_argument("--bind", help="lan | all | an IP address")
    args = ap.parse_args()

    store = Store()
    changes = {k: v for k, v in (("port", args.port), ("root", args.root), ("confirm_mode", args.confirm_mode),
                                 ("bind", args.bind)) if v is not None}
    if args.unsafe:
        changes["unsafe"] = True
    if changes:
        store.update(**changes)
    if args.new_token:
        store.new_token()

    controller = Controller(store, use_approvals=not args.headless)
    if args.headless:
        return headless(controller)
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("The window needs Tkinter, which is not installed. Falling back to console mode "
              "(install python3-tk on Debian/Ubuntu, or the python.org installer on Windows/macOS).", file=sys.stderr)
        return headless(Controller(store, use_approvals=False))
    if not args.classic:
        from jarvis_desktop import hub
        from jarvis_desktop.services import Services
        services = Services()
        controller = Controller(store, use_approvals=True, gateway=services.gateway)
        hub.Hub(services, controller).run()
        return 0
    from jarvis_desktop import gui
    gui.main(controller)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as error:
        try:
            print("The agent stopped: %s" % error)
            input("Press Enter to close...")
        except Exception:
            pass
