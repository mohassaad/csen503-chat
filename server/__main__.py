"""Run the chat server:  python -m server [--host 0.0.0.0] [--port 8080] [--db data/chat.db]

Prints the addresses phones on the same Wi-Fi should open.
"""

from __future__ import annotations

import argparse
import logging
import socket

from aiohttp import web

from .app import DEFAULT_CLIENT, ROOT, create_app


def lan_ip() -> str | None:
    """The laptop's address on the local network. Connecting a UDP socket sends no packet;
    it only asks the OS which interface it would use."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Zajel real-time chat server (CSEN 503)")
    parser.add_argument("--host", default="0.0.0.0", help="interface to listen on (default: all)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=str(ROOT / "data" / "chat.db"), help="SQLite file (':memory:' for none)")
    parser.add_argument("--client", default=str(DEFAULT_CLIENT), help="folder with the built client")
    parser.add_argument("--quiet", action="store_true", help="hide per-message log lines")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO, format="%(asctime)s %(name)-9s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    ip = lan_ip()
    print(f"\n  Zajel chat: http://{ip or 'localhost'}:{args.port}/")
    print(f"  Metrics:    http://{ip or 'localhost'}:{args.port}/metrics")
    print(f"  Database:   {args.db}\n")
    web.run_app(create_app(args.db, args.client), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
