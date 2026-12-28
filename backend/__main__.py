import logging
import os
import socket
import sys
import time

import uvicorn

if len(sys.argv) > 1:  # python -m backend NAME: the account in .env.NAME
    os.environ["ACCOUNT"] = sys.argv[1]

from . import config  # noqa: E402

log = logging.getLogger("terminal")


def _listen(host: str, port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind((host, port))
    s.listen(128)
    s.set_inheritable(True)
    return s


class Server(uvicorn.Server):
    """Ctrl+C stops it cleanly (main._close); a second one stops it at once."""
    asked = 0.0

    def handle_exit(self, sig, frame) -> None:
        if not self.should_exit:
            self.should_exit, self.asked = True, time.monotonic()  # not re-raised at the end, as uvicorn's own does
            for d in self.desks.values():
                d.algos.closing = True
            _say("Stopping. Ctrl+C again stops at once.")
        elif time.monotonic() - self.asked > 1:  # not the same press twice
            _say("Stopped at once. Check Orders for anything that was being sent.")
            os._exit(1)


def _say(text: str) -> None:
    try:
        print(f"\n{text}", flush=True)
    except RuntimeError:  # from a signal, in the middle of another print
        pass


def main() -> None:
    from .main import app, desks  # after config, so the desks are set up from .env

    try:
        sockets = [_listen(config.HOST, config.PORT)]
    except OSError as e:
        raise SystemExit(f"Not started: port {config.PORT} is busy ({e.strerror}). Is this account already running? "
                         f"Otherwise change PORT in {config.ENV_FILE.name}.")
    lines = [f"Account: {config.ACCOUNT_NAME}"] if config.ACCOUNT_NAME else []
    lines += [f"Gamma Desk on    http://{config.HOST}:{config.PORT}  (data={config.DATA_PROVIDER}, broker={config.BROKER})"]
    if "paper" in desks:
        try:
            sockets.append(_listen(config.HOST, config.PAPER_PORT))
            lines.append(f"Paper desk on   http://{config.HOST}:{config.PAPER_PORT}  (same prices and login, simulated orders)")
        except OSError as e:
            desks.pop("paper")  # nothing would reach it: no algo loop, no link in the page
            lines.append(f"Paper desk NOT started: port {config.PAPER_PORT} is busy ({e.strerror}). Set PAPER_PORT in {config.ENV_FILE.name}.")
    print("\n".join(lines), flush=True)
    # one server, one process: both ports share the feed; the port a request arrives on picks its desk
    server = Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_level="info"))
    server.desks = desks
    server.run(sockets=sockets)
    if server.asked:
        _say("Stopped.")
    logging.shutdown()
    sys.stdout.flush()
    os._exit(0 if server.started else 3)  # not held up by history downloads still queued


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:  # before the server was up
        _say("Stopped.")
