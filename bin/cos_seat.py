#!/usr/bin/env python3
"""cos_seat.py - the accountability chart: who owns what, one short list per seat.

  cos.py seat show [<Seat>]               print one seat's list (or the whole chart); every role runs this at the start of a pass
  cos.py seat seed                        write the chart, or only the seats/sections that are missing; never touches an edited one
  cos.py seat owner-type visionary|integrator|none
                                          the owner's one setup answer; the CEO seat gets the opposite role, `none` = no CEO seat
  cos.py seat asked                       record that the question was put to the owner (it is asked once)
  cos.py seat cofounder add "<Name>" visionary|integrator | remove "<Name>"
  cos.py seat add <Seat> "<text>"         add an accountability ("deals" adds the standard deals line)
  cos.py seat remove <Seat> <number|text> remove one
  cos.py seat move <Seat from> <Seat to> <number|text>
                                          move one between seats; the move is logged in DECISIONS.md

The chart is ONE file in the data folder, ACCOUNTABILITY_CHART.md: one "### <Seat>" heading per seat, 3-5 bullets each.
Edit it by hand or with these commands. The plugin only ever adds a seat or section that is missing: an update or a
reinstall never overwrites what the owner changed. Seats: Owner, CEO, Chief of Staff, Production VP, Communication VP,
COO, and optionally "<Project> COO" for one COO that differs from the rest.
"""
import datetime
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cosconfig  # noqa: E402

CHART = "ACCOUNTABILITY_CHART.md"
TYPES = ("visionary", "integrator")
DEALS = "Deals: which deals are pursued and what happens next on each."
RIGHT = "The legal and money clicks only the owner can make."
NOAPPROVAL = "Gets outcomes against the goals, never approval requests for a seat's own work."
VISION = ["Where the company is heading: the direction everyone works toward.",
          "New ideas and new opportunities.",
          "The important outside relationships."]
RUN = ["The plan: a few goals, each with one owner.",
       "The weekly check of the goals and the numbers.",
       "Getting a goal's owner to fix it when the goal is behind."]
FIXED = {
    "Chief of Staff": ["Problems between seats.", "The owner's desk: what waits on the owner, and in what form.",
                       "Passing on the owner's orders.", "Keeping the AI seats running (sessions, sidebar, stalls)."],
    "Production VP": ["One build standard across every product.", "Nothing is done until it is live and checked at the source.",
                      "Coaching a product COO that slips.",
                      "Release, fix and design calls for the products are made here or by the product COO."],
    "Communication VP": ["Messages in and out for every seat.", "Drafting, and sending only where the owner has allowed it.",
                         "Routing what comes in to the seat that owns it.", "The wording of every text that goes out."],
    "COO": ["The goals and the outcomes of its own area.", "Its workers and what they produce.",
            "Release, fix, design and text calls inside its own lane.", "One short report line per pass."],
}
ORDER = ["Owner", "CEO", "Chief of Staff", "Production VP", "Communication VP", "COO"]
INTRO = ("# Accountability chart\n\n"
         "One list per seat. Each role reads its own section at the start of every pass and stays out of what is on\n"
         "another seat's list. Edit by hand or with `cos.py seat add|remove|move`. Updates never overwrite your edits.\n")


def opposite(t):
    return "integrator" if t == "visionary" else "visionary"


def defaults(seat, owner_type):
    """The seeded bullets for a seat, or None when it has no seat yet (Owner/CEO before the question is answered)."""
    if seat in FIXED:
        return list(FIXED[seat])
    if owner_type not in TYPES:
        return None
    if seat == "Owner":
        return (VISION if owner_type == "visionary" else RUN) + [RIGHT]
    if seat == "CEO":
        return (RUN if opposite(owner_type) == "integrator" else VISION) + [NOAPPROVAL]
    return None


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def canon(name):
    n = norm(name)
    for s in ORDER:
        if norm(s) == n:
            return s
    if n in ("cos", "chiefofstaff"):
        return "Chief of Staff"
    if n in ("vp", "productionvp"):
        return "Production VP"
    if n == "commvp":
        return "Communication VP"
    return (name or "").strip()


def owner_type():
    t = str(cosconfig.CONFIG.get("owner_type") or "unset").strip().lower()
    return t if t in TYPES else "unset"


def cofounders():
    v = cosconfig.CONFIG.get("cofounders")
    v = v if isinstance(v, list) else ([v] if v else [])
    return [str(x).strip() for x in v if str(x).strip()]


def path():
    return os.path.join(cosconfig.ROOT, CHART)


def parse(text):
    """(preamble lines, [(heading, [lines])]) split at '### ' headings; bullets are the '- ' lines of a section."""
    pre, secs = [], []
    for line in text.splitlines():
        if line.startswith("### "):
            secs.append((line[4:].strip(), []))
        elif secs:
            secs[-1][1].append(line)
        else:
            pre.append(line)
    return pre, secs


def render(pre, secs):
    out = list(pre)
    for h, body in secs:
        while body and not body[-1].strip():
            body = body[:-1]
        out += ["### " + h] + body + [""]
    return "\n".join(out).rstrip("\n") + "\n"


def bullets(body):
    return [l.strip()[2:].strip() for l in body if l.strip().startswith("- ")]


class Unreadable(Exception):
    """The chart exists but is not UTF-8 text; it is reported, never rewritten."""


def _unreadable():
    return "chart unreadable (not UTF-8 text): %s; save it as UTF-8, nothing was changed" % path()


def read():
    try:
        with open(path(), encoding="utf-8") as f:
            return parse(f.read())
    except OSError:
        return INTRO.splitlines() + [""], []
    except UnicodeDecodeError:
        raise Unreadable(_unreadable())


def _replace(tmp, dst):
    """os.replace that keeps the existing file's mode (a private chart or config stays private)."""
    try:
        os.chmod(tmp, stat.S_IMODE(os.stat(dst).st_mode))
    except FileNotFoundError:
        pass
    os.replace(tmp, dst)


def write(pre, secs):
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    tmp = "%s.%d.tmp" % (path(), os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(render(pre, secs))
    _replace(tmp, path())


def seed():
    """Add the seats that are missing; an existing section is never touched. Returns the seat names added."""
    try:
        pre, secs = read()
    except Unreadable as e:
        print(e, file=sys.stderr)
        return []
    have = {norm(h) for h, _ in secs}
    added = []
    for seat in ORDER:
        d = defaults(seat, owner_type())
        if d is None or norm(seat) in have:
            continue
        secs.append((seat, ["- " + b for b in d]))
        added.append(seat)
    if added or not os.path.exists(path()):
        secs.sort(key=lambda s: ORDER.index(s[0]) if s[0] in ORDER else len(ORDER))
        write(pre, secs)
    return added


def section(seat):
    """The bullets of one seat: its own section, else (a COO) the generic COO one; None when the seat has none."""
    try:
        _, secs = read()
    except Unreadable as e:
        print(e, file=sys.stderr)
        return None
    by = {norm(h): bullets(b) for h, b in secs}
    s = canon(seat)
    if norm(s) in by:
        return by[norm(s)]
    if norm(s).endswith("coo") and "coo" in by:
        return by["coo"]
    return None


def _set_config(key, value):
    """Rewrite one `key:` (and its list items) in the user's own config; every other line is kept."""
    p = cosconfig.config_path()
    lines = open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []
    out, skipping, done = [], False, False
    new = []
    if isinstance(value, list):
        new = ["%s:" % key] + ["  - %s" % v for v in value] if value else ["%s: []" % key]
    else:
        new = ["%s: %s" % (key, value)]
    for l in lines:
        if re.match(r"^%s\s*:" % re.escape(key), l):
            skipping, done = True, True
            out += new
            continue
        if skipping and (l.startswith((" ", "\t")) or l.lstrip().startswith("- ")) and l.strip():
            continue
        skipping = False
        out.append(l)
    if not done:
        out += new
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    _replace(tmp, p)
    cosconfig.CONFIG.clear()
    cosconfig.CONFIG.update(cosconfig.load())


def set_owner_type(t):
    """Store the answer. Owner/CEO sections that still hold a seeded default follow the new answer; edited ones stay."""
    if t in ("none", "unset", "skip"):
        _set_config("owner_type", "unset")
        return "owner_type: unset (no CEO seat; nothing else changes)"
    if t not in TYPES:
        return None
    _set_config("owner_type", t)
    try:
        pre, secs = read()
    except Unreadable as e:
        return "owner_type: %s (the CEO seat is the %s); %s" % (t, opposite(t), e)
    notes = []
    for i, (h, body) in enumerate(secs):
        if h in ("Owner", "CEO"):
            cur = bullets(body)
            if any(cur == defaults(h, x) for x in TYPES):
                secs[i] = (h, ["- " + b for b in defaults(h, t)])
            else:
                notes.append("%s section was edited: left as it is" % h)
    if secs or os.path.exists(path()):
        write(pre, secs)
    seed()
    return "owner_type: %s (the CEO seat is the %s)%s" % (t, opposite(t), "".join("; " + n for n in notes))


def _asked_file():
    return os.path.join(cosconfig.STATE, "seat-asked")


def status_lines():
    t = owner_type()
    out = []
    if t == "unset":
        asked = ""
        try:
            asked = open(_asked_file(), encoding="utf-8").read().strip()
        except OSError:
            pass
        out.append("owner type: unset (%s; no CEO seat, nothing changes until answered)" % (
            "asked " + asked if asked else "question pending: are you a Visionary or an Integrator?"))
    else:
        out.append("owner type: %s (CEO seat: %s)" % (t, opposite(t)))
    if cofounders():
        out.append("co-founders: %s" % "; ".join(cofounders()))
    return out


def _pick(items, ref):
    if ref.isdigit() and 1 <= int(ref) <= len(items):
        return int(ref) - 1
    hits = [i for i, b in enumerate(items) if ref.lower() in b.lower()]
    return hits[0] if len(hits) == 1 else None


def _sec_index(secs, seat):
    for i, (h, _) in enumerate(secs):
        if norm(h) == norm(seat):
            return i
    return None


def _text(t):
    return DEALS if t.strip().lower() == "deals" else t.strip()


def log_move(text, a, b):
    p = os.path.join(cosconfig.ROOT, "DECISIONS.md")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    head = "" if os.path.exists(p) else "# Decisions\n\n"
    with open(p, "a", encoding="utf-8") as f:
        f.write("%s- %s: accountability moved from %s to %s: %s (the owner's order)\n" % (
            head, datetime.date.today().isoformat(), a, b, text))


def main(args):
    try:
        return _main(args)
    except Unreadable as e:
        print(e)
        return 1


def _main(args):
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0 if args else 2
    sub, rest = args[0], args[1:]
    if sub == "seed":
        added = seed()
        print("chart: %s%s" % (path(), " (added: %s)" % ", ".join(added) if added else " (nothing to add)"))
        return 0
    if sub == "show":
        seed()
        if rest:
            items = section(" ".join(rest))
            if items is None:
                print("%s: no such seat in the chart%s" % (
                    " ".join(rest), " (owner type not answered: no CEO seat, nothing changes)" if norm(rest[0]) in ("ceo",) else ""))
                return 1
            print("%s accountabilities (%s):" % (canon(" ".join(rest)), path()))
            for i, b in enumerate(items, 1):
                print("%d. %s" % (i, b))
            print("What is on another seat's list is that seat's: pass it on, do not do it.")
            return 0
        _, secs = read()
        for h, body in secs:
            print("### " + h)
            for i, b in enumerate(bullets(body), 1):
                print("%d. %s" % (i, b))
        return 0
    if sub == "owner-type" and rest:
        msg = set_owner_type(rest[0].lower())
        print(msg or "usage: cos.py seat owner-type visionary|integrator|none")
        return 0 if msg else 2
    if sub == "asked":
        os.makedirs(cosconfig.STATE, exist_ok=True)
        with open(_asked_file(), "w", encoding="utf-8") as f:
            f.write(datetime.date.today().isoformat() + "\n")
        print("recorded: the owner-type question is asked once")
        return 0
    if sub == "cofounder" and len(rest) >= 2:
        cur = cofounders()
        name = rest[1]
        if rest[0] == "add" and len(rest) == 3 and rest[2].lower() in TYPES:
            cur = [c for c in cur if not c.lower().startswith(name.lower() + " (")] + ["%s (%s)" % (name, rest[2].lower())]
        elif rest[0] == "remove":
            cur = [c for c in cur if not c.lower().startswith(name.lower() + " (")]
        else:
            print('usage: cos.py seat cofounder add "<Name>" visionary|integrator | remove "<Name>"')
            return 2
        _set_config("cofounders", cur)
        print("co-founders: %s" % ("; ".join(cur) or "none"))
        return 0
    seed()
    pre, secs = read()
    if sub == "add" and len(rest) >= 2:
        i = _sec_index(secs, canon(rest[0]))
        if i is None:
            secs.append((canon(rest[0]), []))
            i = len(secs) - 1
        text = _text(" ".join(rest[1:]))
        secs[i][1].append("- " + text)
        write(pre, secs)
        print("added to %s: %s" % (secs[i][0], text))
        return 0
    if sub == "remove" and len(rest) >= 2:
        i = _sec_index(secs, canon(rest[0]))
        items = bullets(secs[i][1]) if i is not None else []
        j = _pick(items, " ".join(rest[1:]))
        if j is None:
            print("no single match in %s for: %s" % (canon(rest[0]), " ".join(rest[1:])))
            return 1
        gone = items[j]
        secs[i] = (secs[i][0], [l for l in secs[i][1] if l.strip()[2:].strip() != gone or not l.strip().startswith("- ")])
        write(pre, secs)
        print("removed from %s: %s" % (secs[i][0], gone))
        return 0
    if sub == "move" and len(rest) >= 3:
        a, b = canon(rest[0]), canon(rest[1])
        i, k = _sec_index(secs, a), _sec_index(secs, b)
        items = bullets(secs[i][1]) if i is not None else []
        j = _pick(items, " ".join(rest[2:]))
        if j is None or k is None:
            print("nothing moved: need a seat that exists and one single matching item")
            return 1
        text = items[j]
        secs[i] = (a, [l for l in secs[i][1] if not (l.strip().startswith("- ") and l.strip()[2:].strip() == text)])
        secs[k][1].append("- " + text)
        write(pre, secs)
        log_move(text, a, b)
        print("moved from %s to %s: %s (logged in DECISIONS.md)" % (a, b, text))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
