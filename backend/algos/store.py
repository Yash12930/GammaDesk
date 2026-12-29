"""Saving and loading the algos, and their logs."""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from typing import Optional

from .. import phone
from ..greeks import IST
from .common import ACTIVE, log
from .migrate import migrate


class Store:
    def _read_state(self) -> list:
        """algos.json, else its .bak (the copy before the last save). A corrupt file is renamed to
        .corrupt-<n> first, so it is never overwritten."""
        for path in (self.state_file, self._bak):
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, list):
                    raise ValueError("not a list of algos")
                if path is self._bak:
                    log.warning("algos: loaded the backup %s", path)
                return data
            except Exception:
                log.exception("could not read %s", path)
                n = 1
                while path.with_name(f"{path.name}.corrupt-{n}").exists():
                    n += 1
                aside = path.with_name(f"{path.name}.corrupt-{n}")
                try:
                    os.replace(path, aside)
                except OSError:
                    try:
                        shutil.copyfile(path, aside)
                    except OSError:
                        log.error("could not set %s aside; algos will not be saved, to keep it", path)
                        self._no_save = True
                        continue
                log.error("algos: %s was unreadable; kept as %s", path, aside)
        return []

    def _load(self) -> None:
        self.algos = self._read_state()
        for a in self.algos:
            a.setdefault("log", [])
            if a.get("mode") == "monitor":  # the old mode: an enter algo of held legs, entering at Start
                a["mode"] = "enter"
                for l in a["legs"]:
                    l["held"] = True
                self._log(a, "Converted from Monitor positions I hold", save=False)
            if "entry" in a or "exits" in a:
                lost = migrate(a)
                self._log(a, "Converted to custom rules (the built-in entry and exit rules were removed)", save=False)
                for x in lost:
                    self._log(a, f"Not carried over: {x}", "warn", save=False)
            migrate(a)  # fills in any missing fields
            a["_prev"] = {}
            if a["state"] in ACTIVE:
                self._log(a, "Server restarted; resumed", "warn", save=False)
            if a.get("sending"):  # what went out is followed as usual, the rest wasn't sent
                a["sending"] = ""
                self._log(a, "The server stopped while orders were going out: check Orders and Positions", "error", save=False)
                a["orders"] = [o for o in a["orders"] if o["status"] != "sending" or o["id"]]
                for o in a["orders"]:
                    if o["status"] == "sending":
                        o["status"] = "sent"
                if a["state"] == "entering":
                    self._mark_unsent(a, "not sent: the server stopped", began=True)

    def _save(self) -> None:
        """Never raises (a locked file must not break order tracking): written to a temp file and swapped in,
        the previous file kept as .bak."""
        if self._no_save:
            return
        with self.lock:
            try:
                out = json.dumps([{k: v for k, v in a.items() if not k.startswith("_")} for a in self.algos], indent=1)
                tmp = self.state_file.with_name(self.state_file.name + ".tmp")
                tmp.write_text(out, encoding="utf-8")
                if self.state_file.exists():
                    os.replace(self.state_file, self._bak)
                os.replace(tmp, self.state_file)
            except Exception as e:
                log.error("could not save %s: %s", self.state_file, e)

    def _log(self, a: dict, msg: str, level: str = "info", save: bool = True, notify: Optional[str] = None) -> None:
        """notify tags what the page should make noise about: condition (a rule was met), order (an order was
        sent), fill (an order filled), error or phone (it could not be rung). Errors are always notified.
        A rule met and an error also ring the phone, if the algo is set to."""
        kind = notify or ("error" if level == "error" else None)
        entry = {"time": datetime.now(IST).strftime("%H:%M:%S"), "msg": msg, "level": level}
        a["log"] = ([entry] + a.get("log", []))[:200]
        log.info("algo %s%s: %s", "[paper] " if self.desk == "paper" else "", a.get("name"), msg)
        try:
            self.hub.event({"type": "algo_log", "desk": self.desk, "id": a["id"], "name": a.get("name"), "entry": entry,
                            "notify": kind})
        except Exception:
            log.exception("algo log event")
        if a.get("phone") and kind in ("condition", "error"):
            phone.ring(f"{a.get('name')}{' (paper)' if self.desk == 'paper' else ''}", msg, lambda why: self._not_rung(a, why))
        if save:
            self._save()

    def _not_rung(self, a: dict, why: str) -> None:
        with self.lock:
            if any(x is a for x in self.algos):
                self._log(a, f"Phone not rung: {why}", "warn", notify="phone")
