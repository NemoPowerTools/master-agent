"""python -m masteragent [serve | password | token LABEL [--read-only] [--secrets]]"""
from __future__ import annotations

import argparse
import logging

from . import config


def main() -> None:
    ap = argparse.ArgumentParser(prog="masteragent", description="Send one message to all your AI agents and watch them answer.")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the web app (the default)")
    sub.add_parser("password", help="print the page's sign-in password")
    t = sub.add_parser("token", help="make an advisor token for an agent")
    t.add_argument("label")
    t.add_argument("--read-only", action="store_true")
    t.add_argument("--secrets", action="store_true", help="this token may read and store secrets")
    a = ap.parse_args()
    if a.cmd == "password":
        print(config.password())
        return
    if a.cmd == "token":
        from . import advisor, store
        store.init()
        print(advisor.new_token(a.label, not a.read_only, a.secrets))
        return
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    pw = config.password()
    print(f"\n  {config.TITLE} on http://{config.HOST}:{config.PORT}\n  Sign-in password: {pw}\n"
          f"  (set MASTERAGENT_PASSWORD to choose your own; data in {config.DATA})\n", flush=True)
    uvicorn.run("masteragent.app:app", host=config.HOST, port=config.PORT, log_level="warning", proxy_headers=True)


if __name__ == "__main__":
    main()
