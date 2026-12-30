"""Shared helpers for the three autonomy hooks (docs/AUTONOMY.md section 7). Standard library only.

Every hook: reads the hook JSON on stdin, fails open (any exception: exit 0 with no output), stops when
~/.claude/cos-autonomy-off exists, applies only to the sessions in scope, and logs one line to
ask-ledger.jsonl in the install's state folder (bin/costate.py; personal: ~/.claude/needs-input).

Scope: `autonomy_scope` in ~/.claude/cos-config.yaml (or $COS_CONFIG).
  roles (default)  only the sessions listed in ~/.claude/needs-input/roles.json
  all              every session
roles.json schema (written by the Chief of Staff; session ids may carry the "local_" prefix or not):
  {"sessions": {"<session id>": "<role>"}}      e.g. {"sessions": {"local_ab12": "Chief of Staff"}}
A plain list of ids is accepted too: ["local_ab12", "cd34"].
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin"))
import costate  # noqa: E402

UNTAGGED = ("Autonomy contract (docs/AUTONOMY.md): only legal, money and big or irreversible steps reach the owner. "
            "Research it in the knowledge sources, decide, do it, and report it under decided with an undo line. "
            "Sign-ins go through an existing session, SSO or a magic link.")
PACKET = ("Owner-ready packet required: Recommend, What you agree to, Checked, Verify (pre-filled values), "
          "Do it (one link to the final step, all fields filled), After, Time.")
BIG_PACKET = ("One [big] packet required, as a single question: Recommend, the held actions, Checked, Verify, "
              "Undo (for each action, or that it cannot be undone), After, Time.")
TAG_RX = re.compile(r"\[(legal|money|big)\]", re.I)
PRECHECK_MAX_AGE = 15 * 60
# The first line of every ask (the role skills) names the session the answer goes to. It is never part of the ask: its
# link and the session title must not count as a packet's link, tag or offer.
ANSWERS_RX = re.compile(r"^[ \t>*_]*answers go to:.*(?:\n|$)", re.I | re.M)


# Owner sign-in asks (docs/AUTONOMY.md section 4): the system has its own access, so the owner is never told to sign in.
# The verbs, as told to somebody. "sign-in page", "the login page" and "Sign the agreement" do not match.
_CODE = r"(?:2fa|mfa|two[- ]factor|verification|one[- ]time|otp|authenticator|sms)(?:\s+code\b|\s+passcode\b)"
SIGNIN_RX = re.compile(
    r"\b(?:sign|log)(?:\s+back)?\s+(?:in|into|on|onto)\b|\b(?:sign|log)into\b|\b(?:login|sign-in|log-in)\s+to\b"
    r"|\bre-?connect\b|\bre-?auth(?:enticate|orize|orise)?\b"
    r"|\bauthori[sz]e\s+(?:[\w.&'-]+\s+){0,5}?connector\b"
    r"|\b(?:enter|send|paste|type|give|share|read|forward|provide|need)s?\s+(?:[\w']+\s+){0,3}?" + _CODE +
    r"|\bopen\s+(?:(?:the|your)\s+)?(?:[\w.&'-]+\s+){0,3}?(?:console|dashboard)\b(?=[^.\n]{0,80}?(?:\band\b|\bthen\b|, ))",
    re.I)
# Who is told: a verb counts only at the start of a sentence or clause, or after words that address the owner.
_ADDRESSED = (r"\bplease|\bkindly|\byou\b(?:\s+(?:will|would|now|just|first))?(?:\s+(?:need|have)\s+to|\s+must|\s+should)?"
              r"|\byou'll\s+need\s+to|\b(?:can|could|will|would)\s+you|\bneeds?\s+you\s+to"
              r"|\bowner\s+(?:to|must|should|needs\s+to|has\s+to)")
ADDRESSED_RX = re.compile(r"(?:^|[.!?:;,|()\[\]\u2014\"]|\band|\bthen|\bfirst|\bis to|"
                          + _ADDRESSED + r")\s*(?:(?:please|first|now|just|then|also)\s+)*$", re.I)
# In a turn-end report only an explicit "please / you need to" or a needs-owner line is an ask.
ASKED_RX = re.compile(r"(?:\bplease|\bkindly|\byou\s+(?:need|have)\s+to|\byou'll\s+need\s+to|\byou\s+must"
                      r"|\b(?:can|could|will|would)\s+you|\bneeds?\s+you\s+to)\s*(?:(?:first|now|just|also)\s+)*$", re.I)
NEEDS_OWNER_RX = re.compile(r"needs-owner(?:\[\w+\])?\s*:(?!\s*none\b)", re.I)
# What only the owner can do, so the ask passes: a legal click, a money click, a biometric step.
OWNER_ONLY_RX = re.compile(
    r"\b(?:accept|sign(?![\s-]*(?:in|into|on|up)\b))\b[^.\n]{0,60}?\b(?:agreements?|terms|licen[cs]e|contract|eula|dpa|msa|nda)\b"
    r"|\blicen[cs]e\s+agreements?\b|\b(?:pay|buy|purchase)\b|\bmove\s+(?:the\s+)?money\b|\btransfer\s+(?:money|funds)\b"
    r"|\b(?:passkey|bankid|biometric|fingerprint|touch\s?id|face\s?id|security\s+key|yubikey)\b", re.I)
SIGNIN_REFUSED = "Owner sign-in ask refused (docs/AUTONOMY.md section 4): \"%s\". "
SIGNIN_GENERIC = ("Use the system's own API key/CLI/browser session; owner-only steps are legal and money clicks and "
                  "biometrics.")


def config_value(key):
    try:
        with open(where()["config"], encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^%s\s*:\s*(.*)$" % re.escape(key), line)
                if m:
                    v = m.group(1).strip()
                    q = re.match(r"([\"'])(.*?)\1", v)
                    return q.group(2) if q else v.split(" #", 1)[0].strip()
    except OSError:
        pass
    return ""


def _plain(v):
    v = v.strip()
    q = re.match(r"([\"'])(.*)\1\s*(?:#.*)?$", v)
    return q.group(2) if q else v.split(" #", 1)[0].strip()


def _value(v):
    v = v.strip()
    m = re.match(r"\[(.*)\]\s*(?:#.*)?$", v)
    return [_plain(x) for x in m.group(1).split(",") if x.strip()] if m else _plain(v)


def parse_registry(text):
    """The registry without PyYAML: JSON, or the YAML shape in docs/REFERENCE.md (top-level lists; the items are
    strings or flat mappings whose values are a string, an inline list or a nested "- item" list)."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    out, top, item, sublist, dash = {}, None, None, None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0 and not line.startswith("-"):
            k, _, v = line.partition(":")
            v = _value(v)
            top, item, dash = k.strip(), None, None
            out[top] = v if v else []
        elif top is None:
            continue
        elif line.startswith("- ") and (dash is None or indent <= dash):
            dash, body = indent, line[2:].strip()
            m = re.match(r"([\w-]+)\s*:(?:\s+(.*))?$", body)
            item, sublist = ({} if m else None), None
            out[top].append(item if m else _plain(body))
            if m:
                item[m.group(1)] = _value(m.group(2) or "")
        elif line.startswith("- ") and item is not None and sublist:
            if not isinstance(item.get(sublist), list):
                item[sublist] = []
            item[sublist].append(_plain(line[2:]))
        elif item is not None:
            k, _, v = line.partition(":")
            sublist = k.strip()
            item[sublist] = _value(v)
    return out


def access_registry():
    """The optional `access_registry:` file of the config, or {} (unset, missing or unreadable)."""
    path = os.path.expanduser(config_value("access_registry"))
    if not path:
        return {}
    path = os.path.join(os.path.dirname(where()["config"]), path)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        try:
            import yaml  # type: ignore
            data = yaml.safe_load(text)
        except Exception:
            data = parse_registry(text)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _list(v):
    return v if isinstance(v, list) else []


def _strings(v):
    return [s for s in (v if isinstance(v, list) else [v]) if isinstance(s, str) and s.strip()]


def _says(text, phrase):
    return re.search(r"(?<!\w)%s(?!\w)" % re.escape(phrase.strip()), text, re.I) is not None


def signin_refusal(text, report=False):
    """Why this ask tells the owner to sign in (the refusal to show), or "". `text` is one ask; with report=True it is a
    turn-end message, where only needs-owner lines and explicit "please / you need to" sentences are asks."""
    text = re.sub(r"[*_`]+", "", str(text or "")).replace("\u2019", "'")
    asks = []
    if report:
        for line in text.splitlines():
            if NEEDS_OWNER_RX.search(line):
                asks.append((line, ADDRESSED_RX))
            else:
                asks.append((line, ASKED_RX))
    else:
        asks.append((text, ADDRESSED_RX))
    registry = None
    for ask, addressed in asks:
        hit = None
        for m in SIGNIN_RX.finditer(ask):
            before = ask[:m.start()].split("\n")[-1]
            before = re.sub(r"^\s*(?:[-*>#]+|\d+[.)])\s*", "", before)
            if addressed.search(before):
                hit = m
                break
        if not hit:
            continue
        if registry is None:
            registry = access_registry()
        services = [s for s in _list(registry.get("services")) if isinstance(s, dict)]
        unnamed = ask  # a service called "... Pay" is not a money click
        for name in (n for s in services for n in _strings(s.get("names"))):
            unnamed = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(name.strip()), " ", unnamed, flags=re.I)
        if OWNER_ONLY_RX.search(unnamed):
            continue
        only = [p for k, v in registry.items() if str(k).endswith("_only") for p in _strings(v)]
        if any(_says(ask, p) for p in only):
            continue
        routes = []
        for s in services:
            if not s.get("route"):
                continue
            if any(_says(ask, n) for n in _strings(s.get("names")) + _strings(s.get("id"))):
                routes.append("%s: %s" % (s.get("id") or _strings(s.get("names"))[0], s["route"]))
        said = " ".join(ask[hit.start():].split())[:80]
        return SIGNIN_REFUSED % said + ("Use your own access route. " + " | ".join(routes) if routes else SIGNIN_GENERIC)
    return ""


def strip_answers_line(text):
    return ANSWERS_RX.sub("", str(text or ""))


def home():
    return os.path.expanduser("~")


WHERE = None  # the install of the session this hook run serves (costate.resolve)


def where():
    return WHERE or costate.resolve()


def ni(*parts):
    return os.path.join(where()["state_dir"], *parts)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_id(s):
    return re.sub(r"^local_", "", str(s or ""))


def id_variants(s):
    b = strip_id(s)
    return [v for v in dict.fromkeys([str(s or ""), b, "local_" + b]) if v and v != "local_"]


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def kill_switch():
    return not costate.autonomy_on(where())


def config_scope():
    here = where()
    if here["instance"]:  # an instance never widens to every session on the computer
        return "roles"
    path = here["config"]
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r"^autonomy_scope\s*:\s*[\"']?(\w+)", line)
            if m:
                return m.group(1).lower()
    except OSError:
        pass
    return "roles"


def in_scope(session):
    if config_scope() == "all":
        return True
    roles = read_json(ni("roles.json"), {})
    ids = roles.get("sessions", roles) if isinstance(roles, dict) else roles
    keys = list(ids.keys()) if isinstance(ids, dict) else list(ids or [])
    have = {strip_id(k) for k in keys}
    # The hook input carries the CLI session id; the Chief of Staff lists desktop app ids (local_...), which the
    # desktop app passes to every hook as CLAUDE_CODE_HOST_SESSION_ID. Either one in roles.json puts the session in scope.
    cands = [session, os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", "")]
    return any(c and strip_id(c) in have for c in cands)


def setup_done():
    st = read_json(ni("cos-state.json"), {})
    return isinstance(st, dict) and bool(st.get("setupDoneAt"))


def interview_active():
    return os.path.exists(ni("interview-active"))


def _atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def record_mode(session, mode):
    if not session or not mode:
        return
    path = ni("permission-modes.json")
    cur = read_json(path, {})
    if not isinstance(cur, dict):
        cur = {}
    cur[str(session)] = {"mode": str(mode), "at": now_iso()}
    if len(cur) > 200:  # keep the newest 200
        keep = sorted(cur.items(), key=lambda kv: str((kv[1] or {}).get("at", "")), reverse=True)[:200]
        cur = dict(keep)
    _atomic(path, json.dumps(cur, indent=1))


def ledger(session, hook, typ, decision, summary, **extra):
    row = {"ts": now_iso(), "session": session, "hook": hook, "type": typ, "decision": decision,
           "summary": " ".join(str(summary or "").split())[:160]}
    row.update(extra)
    path = ni("ask-ledger.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def run(hook, handler):
    """Run handler(data, session) -> dict|None. Prints its dict as JSON. Never raises, always exits 0."""
    try:
        try:
            data = json.load(sys.stdin)
        except Exception:
            return 0
        if not isinstance(data, dict):
            return 0
        session = str(data.get("session_id") or "")
        global WHERE
        WHERE = costate.resolve(session)
        costate.ensure_state(WHERE)
        if kill_switch():
            return 0
        try:
            record_mode(session, data.get("permission_mode"))
        except Exception:
            pass
        if not in_scope(session):
            return 0
        out = handler(data, session)
        if out:
            sys.stdout.write(json.dumps(out))
    except Exception:
        return 0
    return 0
