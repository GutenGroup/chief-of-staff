"""cos_actions.py - the action item tracker behind `cos actions <seat> ...`. Standard library only.

One file per seat, <data root>/Context/<seat>/coo/actions.json, with ACTIONS.md rendered next to it on every change.
Items are never deleted or renumbered. A change takes a file lock and replaces the files atomically.
"""
import argparse
import datetime
import fcntl
import glob
import json
import os
import re
import sys
import tempfile

import cosconfig as C

USAGE = """usage: cos actions <seat> add "<what>" --owner WHO --due YYYY-MM-DD --src "<where it came from>"
       cos actions <seat> done ID "<evidence>"
       cos actions <seat> move ID YYYY-MM-DD "<why>"
       cos actions <seat> note ID "<text>"
       cos actions <seat> list [--due]"""
VERBS = ("add", "done", "move", "note", "list")


def today():
    return datetime.date.today().isoformat()


def seat_dir(seat):
    """The seat's coo/ folder. Only an existing folder directly under Context/ is a seat."""
    name = re.sub(r"[^\w.-]+", "_", seat.strip()).strip("_")
    if not name or name.startswith(".") or "/" in seat or "\\" in seat:
        raise ValueError("not a seat name: %r" % seat)
    context = os.path.realpath(os.path.join(C.ROOT, "Context"))
    folder = os.path.join(context, name)
    if not os.path.isdir(folder):
        raise ValueError("no seat folder %s (cos list-coos shows the seats)" % folder)
    coo = os.path.join(folder, "coo")
    if not os.path.realpath(coo).startswith(context + os.sep):
        raise ValueError("seat folder leads outside %s: %s" % (context, seat))
    return coo


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            db = json.load(f)
    except FileNotFoundError:
        return {"next": 1, "items": []}
    if not (isinstance(db, dict) and isinstance(db.get("items"), list) and isinstance(db.get("next"), int)):
        raise ValueError("unexpected shape, left untouched: %s" % path)
    return db


def replace(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".actions-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def open_items(db):
    return sorted((i for i in db["items"] if i["status"] == "open"), key=lambda i: (i["due"], i["id"]))


def cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def render(seat, db):
    t = today()
    items = open_items(db)
    out = ["# Action items: %s" % seat, "",
           "Open %d, late %d. Written by `cos actions`; do not edit by hand." % (len(items), sum(i["due"] < t for i in items)),
           "", "| # | Due | What | Owner | Source / last note |", "|---|---|---|---|---|"]
    for i in items:
        flag = "**LATE** " if i["due"] < t else ("**today** " if i["due"] == t else "")
        last = i["notes"][-1]["text"] if i["notes"] else i["src"]
        out.append("| %d | %s%s | %s | %s | %s |" % (i["id"], flag, i["due"], cell(i["what"]), cell(i["owner"]), cell(last)))
    out += ["", "## Closed", "", "| # | Closed | What | Evidence |", "|---|---|---|---|"]
    for i in sorted((i for i in db["items"] if i["status"] == "done"), key=lambda i: (i["closed"], i["id"]), reverse=True):
        out.append("| %d | %s | %s | %s |" % (i["id"], i["closed"], cell(i["what"]), cell(i["evidence"])))
    return "\n".join(out) + "\n"


def late_counts():
    """({seat: LATE count, zero left out}, [seats whose file cannot be read])."""
    late, bad, t = {}, [], today()
    pattern = os.path.join(glob.escape(C.ROOT), "Context", "*", "coo", "actions.json")
    for path in sorted(glob.glob(pattern)):
        seat = os.path.basename(os.path.dirname(os.path.dirname(path)))
        try:
            n = sum(i["due"] < t for i in open_items(load(path)))
        except (OSError, ValueError, KeyError, TypeError):
            bad.append(seat)
            continue
        if n:
            late[seat] = n
    return late, bad


def parser():
    p = argparse.ArgumentParser(prog="cos actions <seat>", usage=USAGE)
    s = p.add_subparsers(dest="cmd", required=True)
    a = s.add_parser("add")
    a.add_argument("what")
    for flag in ("--owner", "--due", "--src"):
        a.add_argument(flag, required=True)
    for name, fields in (("done", ("evidence",)), ("move", ("due", "why")), ("note", ("text",))):
        v = s.add_parser(name)
        v.add_argument("id", type=int)
        for field in fields:
            v.add_argument(field)
    s.add_parser("list").add_argument("--due", action="store_true")
    return p


def change(db, x):
    """Apply one command to db and return the line to print."""
    if x.cmd == "add":
        n = max([db["next"]] + [i["id"] + 1 for i in db["items"]])
        db["items"].append({"id": n, "what": x.what, "owner": x.owner, "due": x.due, "src": x.src,
                            "status": "open", "opened": today(), "notes": []})
        db["next"] = n + 1
        return "added #%d due %s" % (n, x.due)
    it = next((i for i in db["items"] if i["id"] == x.id), None)
    if it is None:
        raise ValueError("no item %d" % x.id)
    if x.cmd != "note" and it["status"] != "open":
        raise ValueError("item %d is already closed" % x.id)
    if x.cmd == "done":
        it.update(status="done", closed=today(), evidence=x.evidence)
        return "closed #%d" % x.id
    if x.cmd == "move":
        it["notes"].append({"on": today(), "text": "moved %s -> %s: %s" % (it["due"], x.due, x.why)})
        it["due"] = x.due
        return "#%d due %s" % (x.id, x.due)
    it["notes"].append({"on": today(), "text": x.text})
    return "noted #%d" % x.id


def main(seat, args):
    x = parser().parse_args(args)
    try:
        for field in ("what", "owner", "src", "evidence", "why", "text"):
            if hasattr(x, field) and not getattr(x, field).strip():
                raise ValueError("%s may not be empty" % field)
        due = getattr(x, "due", None)
        if isinstance(due, str):
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", due):
                raise ValueError("date must be YYYY-MM-DD: %s" % due)
            datetime.date.fromisoformat(due)
        coo = seat_dir(seat)
        path = os.path.join(coo, "actions.json")
        if x.cmd == "list":
            t = today()
            for i in open_items(load(path)):
                if not (x.due and i["due"] > t):
                    tag = "LATE" if i["due"] < t else ("TODAY" if i["due"] == t else "")
                    print("%-5s #%-3d %s  [%s] %s" % (tag, i["id"], i["due"], i["owner"], i["what"]))
            return 0
        os.makedirs(coo, exist_ok=True)
        with open(os.path.join(coo, "actions.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            db = load(path)
            line = change(db, x)
            replace(path, json.dumps(db, indent=1, ensure_ascii=False) + "\n")
            replace(os.path.join(coo, "ACTIONS.md"), render(os.path.basename(os.path.dirname(coo)), db))
        print(line)
        return 0
    except (OSError, ValueError) as e:
        print("actions: %s" % e, file=sys.stderr)
        return 1
