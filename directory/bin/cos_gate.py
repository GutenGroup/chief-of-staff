#!/usr/bin/env python3
"""cos_gate.py - rules the Chief of Staff pass must obey, enforced in code instead of left to the skill text.

  cos.py gate archive --idle-hours N [--owner-started]   exit 0 only when idle over 24 h and not owner-started
  cos.py gate pause --target T --reason R                 record a pause in cos-state.json, pinned to the session id
  cos.py gate resume --weekly-pct N --target T [--paused]  exit 0 only with known weekly usage below 100% and no pause,
                                                           said or recorded in cos-state.json "pauses"
  cos.py gate role "<title>" "<role>"                     exit 0 when the title names the role (case, _ and &amp; ignored)
  cos.py gate goals <GOALS.md> [--today YYYY-MM-DD]       print goals whose Status line is dated within 7 days
  cos.py gate pass <sessions.json> [--cursors FILE]        print the session ids to read this pass (step 3a)
  cos.py gate clear --role R --session ID --session-state idle|working|needs_input|stopped|archived|self --tokens N
                    --requested-at ISO --state-at ISO --report-at ISO --activity-at ISO --crons N --background N --subagents N
                    --queued N --on-screen yes|no --owner-active yes|no --caller-permission-mode M --remote-control yes|no [--final]
                                                           the auto-clear decision for one session from values the caller
                                                           just observed (none has a default; a missing one exits 2).
                                                           0 clear now (--final, after a passed check) | 1 below the limit
                                                           | 2 missing value | 3 state or report not newer than the request | 4 live work or the session is working/needs_input: wait |
                                                           5 skip (would prompt / Remote Control) | 6 cooldown or backoff |
                                                           7 re-observe, run --final | 8 delete crons now (last step)
  cos.py gate clear-result --session ID ok|refused|unclearable|dropped|reset
                                                           record how the clear call ended (cooldown, backoff, never retry)
  cos.py gate stall --asked-at ISO [--now ISO] [--timeout-h N]
                                                           exit 0 only when an open ask to the owner has waited
                                                           longer than owner_ask_timeout (default 4 h): the one time
                                                           the Chief of Staff steps in on a COO's own ask
  cos.py gate stall --coo <Project> [--owner-at ISO] [--now ISO] [--timeout-h N]
                                                           the same test on the COO's newest unanswered needs-owner
                                                           line in <fleet>/coo-reports/<Project>.md (its ISO line time is the ask time)
  cos.py stalls [--owner-at Project=ISO]... [--now ISO] [--timeout-h N]
                                                           list every COO with an unanswered ask and whether it has stalled
  cos.py owner-active <session> [--owner-at ISO] [--now ISO] [--window-min N]
                                                           exit 0 when the owner typed in the session within the window
                                                           (default owner_active_window, 60 min): skip that COO entirely
"""
import datetime
import glob
import json
import os
import re
import sys
import unicodedata

ARCHIVE_IDLE_HOURS = 24
GOAL_STATUS_DAYS = 7
PASS_MAX_SESSIONS = 20
PASS_MAX_CHARS = 20000
# one of these alone does not say what is paused
GENERIC_NAMES = ("agent", "bot", "chief", "coo", "cos", "job", "loop", "role", "session", "staff", "task", "the", "vp", "worker")
DATE_RX = re.compile(r"(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)")
# message openers that mean a cron, skill or summary wrote the text, not the owner
NON_OWNER_RX = re.compile(
    r"^\s*(<scheduled-task|<system-reminder|<command-|\[cron|\[scheduled|scheduled task\b|base directory for this skill|"
    r"this session is being continued|summary:|## summary|# summary)", re.I)


def may_archive(idle_hours, owner_started=False):
    return (not owner_started) and idle_hours is not None and idle_hours > ARCHIVE_IDLE_HOURS


def may_resume(weekly_pct=None, paused=False):
    """Unknown usage is a refusal: a resume needs a read figure, not a missing one."""
    return not paused and weekly_pct is not None and 0 <= weekly_pct < 100


OWNER_ACTIVE_WINDOW_MIN = 60
OWNER_ASK_TIMEOUT_H = 4


CLEAR_ROLE_ALIAS = {"comm": "vp", "ceo": "cos"}   # the Communication VP uses the VP limit, the CEO the Chief of Staff limit
CLEAR_COOLDOWN_MIN = 30          # after a clear that went through, the same session is not cleared again sooner
CLEAR_BACKOFF_MIN = (5, 15, 45)  # after a refused call: wait this long before the next try (last value repeats)
CLEAR_RECHECK_MIN_S, CLEAR_RECHECK_MAX_S = 2, 600   # a --final run needs a passed check this old, no older
NO_PROMPT_PREFIX = "bypass"   # only these never prompt: auto mode may still prompt
CLEAR_TOOL_RULE = "mcp__ccd_session_mgmt__clear_session"
CLEAR_FLAGS = ("--role", "--session", "--session-state", "--tokens", "--requested-at", "--state-at", "--report-at", "--activity-at",
               "--crons", "--background", "--subagents", "--queued", "--on-screen", "--owner-active", "--caller-permission-mode",
               "--remote-control")
SESSION_STATES = ("idle", "working", "needs_input", "stopped", "archived", "self")   # self: the caller clears its own session
REPORT_ACTIVITY_SLACK_S = 90   # the reply that carries the report is itself the last activity; anything later means it kept working


def clear_parse(rest):
    """(observations, missing, bad). Every value is an observation the caller made just now: none has a default, so a
    caller that did not look cannot get a yes."""
    got = {f[2:]: _opt(rest, f) for f in CLEAR_FLAGS}
    missing = [f for f in CLEAR_FLAGS if got[f[2:]] is None or str(got[f[2:]]).startswith("--")]
    bad = []
    for f in ("--tokens", "--crons", "--background", "--subagents", "--queued"):
        if f not in missing and not str(got[f[2:]]).isdigit():
            bad.append(f)
    for f in ("--on-screen", "--owner-active", "--remote-control"):
        if f not in missing and got[f[2:]] not in ("yes", "no"):
            bad.append(f)
    if "--session-state" not in missing and got["session-state"] not in SESSION_STATES:
        bad.append("--session-state")
    for f in ("--requested-at", "--state-at", "--report-at", "--activity-at"):
        if f not in missing and _when(got[f[2:]]) is None:
            bad.append(f)
    return got, missing, bad


def would_prompt(mode, allow_rules):
    """True when the app would show its own approval dialog for a clear_session call. `mode` is the CALLER's permission
    mode (the session that makes the call), never the target's; auto mode may still prompt."""
    m = str(mode or "").strip().lower()
    if m.startswith(NO_PROMPT_PREFIX):
        return False
    return not any(r in (CLEAR_TOOL_RULE, CLEAR_TOOL_RULE + "(*)") for r in (allow_rules or []))


def clear_decision(role, obs, limit, record=None, final=False, now=None, allow_rules=None):
    """(exit code, line) for one role's auto-clear. Nothing here is a question to the owner: a yes means clear, anything
    else means wait, fix one named thing, or skip the call, and the next tick decides again.
      0 clear now (final check passed)        1 below the limit            2 an observation is missing or unreadable
      3 state file missing or stale           4 live work: wait            5 skip the call (it would prompt, or the
      session cannot be cleared)              6 cooldown or backoff        7 passed, re-observe and run --final
      8 delete the crons now (last step), then re-run"""
    record = record or {}
    tokens = int(obs["tokens"])
    if tokens < limit:
        return 1, "not needed (%s at %d of %d tokens)" % (role, tokens, limit)
    now_dt = _now(now)
    if obs["remote-control"] == "yes":
        return 5, "skip: a session served by a Remote Control client cannot be cleared"
    if record.get("unclearable"):
        return 5, "skip: the app refused to clear this session once and is not asked again (cos gate clear-result --session ID reset)"
    last_final = _when(record.get("final_at"))
    if last_final and (now_dt - last_final).total_seconds() < CLEAR_COOLDOWN_MIN * 60 and not record.get("failures"):
        return 6, "cooldown: cleared %d min ago, not again within %d min" % ((now_dt - last_final).total_seconds() // 60, CLEAR_COOLDOWN_MIN)
    fails = int(record.get("failures") or 0)
    last_fail = _when(record.get("last_failure_at"))
    if fails and last_fail:
        wait = CLEAR_BACKOFF_MIN[min(fails, len(CLEAR_BACKOFF_MIN)) - 1]
        if (now_dt - last_fail).total_seconds() < wait * 60:
            return 6, "backoff: %d refused call(s), next try %d min after the last one" % (fails, wait)
    st = obs["session-state"]
    if st in ("stopped", "archived"):
        return 5, "skip: the session is %s" % st
    if st in ("working", "needs_input"):
        return 4, "live work: the session is %s; nothing is stopped or killed; retry next tick" % st
    requested, state_at, report_at, activity_at = (_when(obs[k]) for k in ("requested-at", "state-at", "report-at", "activity-at"))
    if not (state_at > requested and report_at > requested and (activity_at - report_at).total_seconds() <= REPORT_ACTIVITY_SLACK_S):
        return 3, ("over the limit (%d of %d): ask the session for a fresh state file and report now, every time; the file and the "
                   "report must be newer than that request, with no later activity; then run this again" % (tokens, limit))
    wait_for = [n for n, v in (("background tasks", obs["background"]), ("subagents", obs["subagents"]), ("queued messages", obs["queued"])) if int(v)]
    if obs["on-screen"] == "yes":
        wait_for.append("the owner's screen (an open session is never touched)")
    if obs["owner-active"] == "yes":
        wait_for.append("the owner typing in it")
    if wait_for:
        return 4, "live work: wait for %s to finish; nothing is stopped or killed; retry next tick" % ", ".join(wait_for)
    if would_prompt(obs["caller-permission-mode"], allow_rules):
        return 5, "skip the call: the caller's permission mode %r with no allow rule would show the app's own approval dialog; retry only when the mode changes" % obs["caller-permission-mode"]
    if int(obs["crons"]):
        return 8, "delete the %d cron(s) now, as the last step before the clear (CronList, CronDelete), then re-observe and run again; if the clear then does not happen, re-arm them" % int(obs["crons"])
    if not final:
        return 7, "checked and ready: re-observe everything and run again with --final right before the clear call"
    ready = _when(record.get("ready_at"))
    age = (now_dt - ready).total_seconds() if ready else None
    if age is None or age < CLEAR_RECHECK_MIN_S or age > CLEAR_RECHECK_MAX_S:
        return 7, "no passed check between %d s and %d min old: run the check, re-observe, then --final" % (CLEAR_RECHECK_MIN_S, CLEAR_RECHECK_MAX_S // 60)
    return 0, "clear now (%s at %d of %d tokens, state newer than the last activity, nothing live, re-checked)" % (role, tokens, limit)


def _clear_record_path():
    import cosconfig
    return os.path.join(cosconfig.STATE, "clear-gate.json")


def _clear_records():
    try:
        d = json.load(open(_clear_record_path()))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_clear_records(d):
    path = _clear_record_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, path)


def _allow_rules():
    home = os.environ.get("HOME") or os.path.expanduser("~")
    try:
        st = json.load(open(os.path.join(home, ".claude", "settings.json")))
        rules = (st.get("permissions") or {}).get("allow") or []
        return rules if isinstance(rules, list) else []
    except (OSError, ValueError, AttributeError):
        return []


def _when(text, now=None):
    """An ISO time as an aware datetime; a naive one is read as UTC. None when it does not parse."""
    if not text:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.replace(tzinfo=datetime.timezone.utc) if t.tzinfo is None else t


def _now(now=None):
    return _when(now) or datetime.datetime.now(datetime.timezone.utc)


def owner_active(owner_at, now=None, window_min=OWNER_ACTIVE_WINDOW_MIN):
    """True only when the owner's last typed message is no older than the window. Unknown or unreadable
    time is False here; the caller decides what to do with an unknown signal (see docs/QUIET-MODE.md)."""
    t = _when(owner_at)
    if t is None:
        return False
    age = (_now(now) - t).total_seconds()
    return 0 <= age <= window_min * 60


def ask_stalled(asked_at, now=None, timeout_h=OWNER_ASK_TIMEOUT_H):
    """True only when a COO's open ask to the owner has waited longer than the timeout. Unknown time = False:
    an ask with no readable time is not escalated on a guess."""
    t = _when(asked_at)
    if t is None:
        return False
    return (_now(now) - t).total_seconds() > timeout_h * 3600


# A COO report line: "- <ISO time> | status: ... | needs-owner: <none | question | options>". The needs-owner value may
# itself contain " | " (question | options), so it is everything after the field name.
REPORT_LINE_RX = re.compile(r"^-\s+(\S+)\s*\|.*?\bneeds-owner:\s*(.*)$")


def report_entries(text):
    """(time, needs-owner value) for each report line that starts with an ISO time and carries needs-owner:,
    oldest first. Lines without a readable time are skipped: an ask with no time is never escalated."""
    out = []
    for line in str(text or "").splitlines():
        m = REPORT_LINE_RX.match(line.strip())
        t = _when(m.group(1)) if m else None
        if t is not None:
            out.append((t, m.group(2).strip()))
    return sorted(out, key=lambda e: e[0])


def _is_none(needs):
    return not needs or re.match(r"none\b", needs, re.I) is not None


def open_ask(entries, owner_at=None):
    """The COO's newest unanswered ask as (time, text), or None. The newest ask is answered when a newer report line
    says needs-owner: none, or when the owner was active in that session after the ask (owner_at, from the guard)."""
    asks = [e for e in entries if not _is_none(e[1])]
    if not asks:
        return None
    t, text = asks[-1]
    if any(when > t and _is_none(needs) for when, needs in entries):
        return None
    owner = _when(owner_at)
    if owner is not None and owner > t:
        return None
    return t, text


def reports_dir():
    import cosconfig
    return os.path.join(cosconfig.FLEET, "coo-reports")


def read_report(project):
    """The text of <fleet>/coo-reports/<Project>.md, or "" when there is none. The name must be one file name, no path."""
    if not project or os.path.basename(project) != project or project.startswith("_"):
        return ""
    try:
        with open(os.path.join(reports_dir(), project + ".md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def coo_asks(reports, owners=None, now=None, timeout_h=OWNER_ASK_TIMEOUT_H):
    """reports: {Project: report text}. Returns [(Project, ask time or None, ask text, stalled)] for each COO with an
    open ask, oldest ask first. owners: {Project: owner-active ISO time} from the guard."""
    rows = []
    for project, text in reports.items():
        ask = open_ask(report_entries(text), (owners or {}).get(project))
        if ask is not None:
            rows.append((project, ask[0], ask[1], ask_stalled(ask[0].isoformat(), now, timeout_h)))
    return sorted(rows, key=lambda r: r[1])


def _words(text):
    """Lower-case words only: styled letters, emoji and punctuation never hide a paused name."""
    t = unicodedata.normalize("NFKC", str(text)).lower().replace("&amp;", "&").replace("&", " and ")
    return " %s " % " ".join(re.findall(r"[^\W_]+", t))


def _name(text):
    """A title or id as compared: the words, with an id's "local" prefix dropped."""
    w = _words(text)
    return " " + w[7:] if w.startswith(" local ") else w


def session_names(sessions_path, target):
    """(ids, names): the ids of the sessions `target` names by title or id in sessions.json (beside cos-state.json),
    and every title and id those sessions have. Raises ValueError when the file cannot be read or names no such session."""
    try:
        with open(sessions_path, encoding="utf-8") as f:
            data = json.load(f)
        rows = [r for key in ("all", "recent", "needsInput") for r in data.get(key) or []]
        pairs = [(str(r["id"]), str(r["title"])) for r in rows if isinstance(r, dict) and r.get("id") and r.get("title")]
    except (OSError, ValueError, AttributeError, TypeError) as e:
        raise ValueError("sessions.json cannot be read (%s)" % e)
    wanted = _name(target)
    ids = {i for i, t in pairs if wanted in (_name(i), _name(t))}
    if not ids:
        raise ValueError("sessions.json lists no session with that title or id")
    return sorted(ids), {_name(x) for i, t in pairs if i in ids for x in (i, t)}


def _read_state(state_path):
    """cos-state.json and its "pauses", or ({}, {}) when there is no file. Raises ValueError when unreadable."""
    if not os.path.lexists(state_path):
        return {}, {}
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except OSError as e:
        raise ValueError(str(e))
    if not isinstance(state, dict):
        raise ValueError("not an object")
    pauses = state.get("pauses") or {}
    if not isinstance(pauses, dict):
        raise ValueError("pauses is not an object")
    return state, pauses


def _stored_ids(name, row):
    """The session ids a pause is pinned to: those recorded on it, or its own name when that is an id."""
    ids = row.get("ids") if isinstance(row, dict) else None
    ids = [i for i in ids if isinstance(i, str) and i.strip()] if isinstance(ids, list) else []
    if re.match(r"\s*local_[0-9a-f-]+\s*$", name):
        ids.append(name)
    return {_name(i) for i in ids}


def recorded_pause(state_path, target):
    """Why the pauses recorded in cos-state.json ("pauses": {name: {...}}) refuse starting `target` again, or "".
    A pause matches on the session ids stored on it (`cos gate pause`, so a rename changes nothing) or on a title or
    id resolved through sessions.json (styled letters, case and punctuation ignored); either is enough. "all" or "*"
    pauses everything. While any pause is recorded, an unresolvable target refuses, and so does a pause with no
    stored id whose name sessions.json no longer lists. No state file means nothing is recorded: allowed. A state
    file that cannot be read as expected, or a pause named with one generic word, refuses."""
    try:
        pauses = _read_state(state_path)[1]
    except ValueError as e:
        return "cos-state.json cannot be read for recorded pauses (%s)" % e
    if not pauses:
        return ""

    def refusal(name):
        row = pauses[name]
        reason = row.get("reason") if isinstance(row, dict) else row
        return "a pause is recorded for %r: %s" % (name, reason or "no reason given")

    for name, row in pauses.items():
        if name.strip().lower() in ("all", "*") or _name(name) == _name(target) or _name(target) in _stored_ids(name, row):
            return refusal(name)
        if _words(name).strip() in GENERIC_NAMES + ("",):
            return "the pause named %r is too generic to match: rename it to the full title or id, or \"all\"" % name
    sessions = os.path.join(os.path.dirname(state_path), "sessions.json")
    try:
        ids, names = session_names(sessions, target)
    except ValueError as e:
        return "pauses are recorded and the target cannot be resolved to its title and id: %s" % e
    wanted = {_name(i) for i in ids}
    for name, row in pauses.items():
        stored = _stored_ids(name, row)
        if stored & wanted or _name(name) in names:
            return refusal(name)
        if not stored:
            try:
                session_names(sessions, name)
            except ValueError as e:
                return ("the pause named %r is not pinned to a session id and cannot be resolved (%s): record it again "
                        "with `cos gate pause`" % (name, e))
    return ""


def record_pause(state_path, target, reason, at=None):
    """Write pauses[target] with the ids sessions.json gives for it. Raises ValueError and writes nothing when the
    state file or the target cannot be read."""
    state, pauses = _read_state(state_path)
    row = {"at": at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "reason": reason}
    if target.strip().lower() not in ("all", "*"):
        row["ids"] = session_names(os.path.join(os.path.dirname(state_path), "sessions.json"), target)[0]
    state["pauses"] = dict(pauses, **{target: row})
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    tmp = "%s.%d.tmp" % (state_path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, ensure_ascii=False)
    os.replace(tmp, state_path)
    return row


def norm_role(text):
    t = str(text).lower().replace("&amp;", "&").replace("_", " ")
    t = t.replace("&", " and ")
    return " ".join(t.split())


def role_match(title, role):
    return norm_role(title) == norm_role(role)


def owner_text_ok(text):
    """False for text a cron, skill or summary injected; only typed owner words may back an `owner:` basis."""
    return bool(str(text).strip()) and not NON_OWNER_RX.search(str(text))


def cap_text(messages, max_chars=PASS_MAX_CHARS):
    """Newest-first messages kept until the character budget is spent."""
    out, used = [], 0
    for m in messages:
        if used + len(m) > max_chars:
            room = max_chars - used
            if room > 0:
                out.append(m[:room])
            break
        out.append(m)
        used += len(m)
    return out


def plan_pass(sessions, cursors, limit=PASS_MAX_SESSIONS):
    """sessions: [{id, lastActivityAt (ISO), running}]; cursors: {id: lastActivityAt read last}.
    Skip a session whose lastActivityAt has not moved; running first, then longest unread (oldest cursor);
    among never-read sessions the most recently active first."""
    todo = [s for s in sessions if s.get("lastActivityAt") and cursors.get(s["id"]) != s["lastActivityAt"]]
    todo.sort(key=lambda s: s["id"])
    todo.sort(key=lambda s: s["lastActivityAt"], reverse=True)  # among equals, the most recently active first
    todo.sort(key=lambda s: (not s.get("running"), cursors.get(s["id"], "")))
    return [s["id"] for s in todo[:limit]]


def finding_date(session):
    """Findings are dated from the session's lastActivityAt: list_events carries no ids or timestamps."""
    m = DATE_RX.search(str(session.get("lastActivityAt") or ""))
    return m.group(1) if m else ""


NUM_ITEM_RX = re.compile(r"^\d+\.\s+(\S.*)$")
INLINE_STATUS_RX = re.compile(r"^(.*?)[\s,;|\-\u2013\u2014]*\bstatus\s*:(.*)$", re.I)


def fresh_goals(text, today, days=GOAL_STATUS_DAYS):
    """Goal names whose Status carries a date no older than `days`; undated or older are skipped.
    Goals are "## <goal>" blocks with an indented "- Status:" line, or top-level numbered items ("N. goal")
    with either an indented "- Status:" line below or "Status: ... (date)" on the same line."""
    def fresh(line):
        m = DATE_RX.search(line)
        return bool(m) and 0 <= (today - datetime.date.fromisoformat(m.group(1))).days <= days

    out, name, item, in_block = [], None, None, False
    for line in text.splitlines():
        if line.startswith("## "):
            name, item, in_block = line[3:].strip(), None, True
        elif line.startswith("#"):
            if not line.startswith("###"):
                in_block = False
            name, item = (name if in_block else None), None
        elif re.match(r"\s*-\s*status\s*:", line, re.I):
            if name:
                if fresh(line):
                    out.append(name)
                name = None
            elif item:
                if fresh(line):
                    out.append(item)
                item = None
        elif not in_block and (m := NUM_ITEM_RX.match(line)):
            item = None
            inline = INLINE_STATUS_RX.match(m.group(1))
            if inline:
                if inline.group(1).strip() and fresh(inline.group(2)):
                    out.append(inline.group(1).strip())
            else:
                item = m.group(1).strip()
    return out


def _opt(args, flag):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None


def _all_opts(args, flag):
    """Every value given for a repeated flag, e.g. --owner-at Project=ISO."""
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a == flag]


def _coo_reports():
    """{Project: text} for every <fleet>/coo-reports/<Project>.md; READMEs, _coo-training files and jobs/ are not COOs."""
    out = {}
    for path in glob.glob(os.path.join(reports_dir(), "*.md")):
        name = os.path.basename(path)[:-3]
        if not name.startswith("_") and name != "README":
            out[name] = read_report(name)
    return out


def main(args):
    if not args:
        print(__doc__)
        return 2
    sub, rest = args[0], args[1:]
    if sub == "stalls":
        import cosconfig
        h = _opt(rest, "--timeout-h")
        timeout = float(h) if h is not None else float(cosconfig.CONFIG.get("owner_ask_timeout") or OWNER_ASK_TIMEOUT_H)
        owners = {}
        for pair in _all_opts(rest, "--owner-at"):
            name, _, when = pair.partition("=")
            if name and when:
                owners[name] = when
        rows = coo_asks(_coo_reports(), owners, _opt(rest, "--now"), timeout)
        if not rows:
            print("stalls: no COO has an unanswered ask")
        for project, asked, text, stalled in rows:
            print("%s: %s since %s (%s); %s" % (project, "STALLED" if stalled else "waiting", asked.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                             "over %g h" % timeout if stalled else "within %g h" % timeout, text[:160]))
        return 0
    if sub == "archive":
        h = _opt(rest, "--idle-hours")
        ok = may_archive(float(h) if h is not None else None, "--owner-started" in rest)
        print("archive: %s" % ("allowed" if ok else "refused (idle must exceed %d h, never owner-started)" % ARCHIVE_IDLE_HOURS))
        return 0 if ok else 1
    if sub == "pause":
        target, reason = _opt(rest, "--target"), _opt(rest, "--reason")
        if not (target and target.strip() and reason and reason.strip()):
            print("pause: needs --target and --reason")
            return 2
        import cosconfig
        try:
            row = record_pause(os.path.join(cosconfig.STATE, "cos-state.json"), target.strip(), reason.strip())
        except (ValueError, OSError) as e:
            print("pause: not recorded (%s)" % e)
            return 1
        print("pause: recorded for %r (ids: %s)" % (target.strip(), ", ".join(row.get("ids") or ["all"])))
        return 0
    if sub == "resume":
        p = _opt(rest, "--weekly-pct")
        target = _opt(rest, "--target")
        why = "name what you are resuming with --target"
        if target and target.strip():
            import cosconfig  # the same state folder finding_error reads (cos.FLAGS is cosconfig.STATE)
            why = recorded_pause(os.path.join(cosconfig.STATE, "cos-state.json"), target)
        ok = not why and may_resume(float(p) if p is not None else None, "--paused" in rest)
        print("resume: %s" % ("allowed" if ok else "refused (%s)" % (why or "weekly usage unknown or at 100%, or paused")))
        return 0 if ok else 1
    if sub == "stall":
        import cosconfig
        h = _opt(rest, "--timeout-h")
        timeout = float(h) if h is not None else float(cosconfig.CONFIG.get("owner_ask_timeout") or OWNER_ASK_TIMEOUT_H)
        if _opt(rest, "--coo"):
            ask = open_ask(report_entries(read_report(_opt(rest, "--coo"))), _opt(rest, "--owner-at"))
            if ask is None:
                print("stall: not stalled (no unanswered needs-owner line in %s's report)" % _opt(rest, "--coo"))
                return 1
            asked = ask[0].strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            asked = _opt(rest, "--asked-at")
            if not asked or _when(asked) is None:
                print("stall: needs --asked-at with the time the ask was made (ISO 8601), or --coo <Project>")
                return 2
        ok = ask_stalled(asked, _opt(rest, "--now"), timeout)
        print("stall: %s" % ("escalate (open ask older than %g h)" % timeout if ok
                             else "not stalled (owner_ask_timeout %g h, or ask time unreadable)" % timeout))
        return 0 if ok else 1
    if sub == "clear-result":
        sid = _opt(rest, "--session")
        res = next((a for a in rest if a in ("ok", "refused", "unclearable", "dropped", "reset")), "")
        if not sid or not res:
            print("clear-result: needs --session ID and ok|refused|unclearable|dropped|reset")
            return 2
        recs = _clear_records()
        r = recs.setdefault(sid, {})
        now = _now(_opt(rest, "--now")).strftime("%Y-%m-%dT%H:%M:%SZ")
        if res == "ok":
            r.update({"failures": 0, "cleared_at": now})
        elif res == "refused":     # a tool error: back off
            r.update({"failures": int(r.get("failures") or 0) + 1, "last_failure_at": now})
            r.pop("final_at", None)
        elif res == "unclearable":   # the app will not clear this session: never tried again
            r.update({"unclearable": True, "last_failure_at": now})
            r.pop("final_at", None)
        elif res == "dropped":     # the call returned no error but the queued clear never ran: no failure
            r.pop("final_at", None)
        else:
            r.clear()
        r.pop("ready_at", None)
        _save_clear_records(recs)
        print("clear-result: %s recorded for %s (failures %d)" % (res, sid, int(r.get("failures") or 0)))
        return 0
    if sub == "clear":
        import cosconfig
        got, missing, bad = clear_parse(rest)
        role = CLEAR_ROLE_ALIAS.get(got["role"], got["role"])
        if missing or bad or role not in cosconfig.CLEAR_AT:
            print("clear: refused, observe and pass every value (no defaults): %s" %
                  ("; ".join(filter(None, ["missing " + ", ".join(missing) if missing else "", "unreadable " + ", ".join(bad) if bad else "",
                                           "" if role in cosconfig.CLEAR_AT else "--role must be cos|vp|coo|worker|comm|ceo"]))))
            return 2
        recs = _clear_records()
        rec = recs.get(got["session"], {})
        final = "--final" in rest
        now = _opt(rest, "--now")
        code, text = clear_decision(role, got, cosconfig.CLEAR_AT[role], rec, final, now, _allow_rules())
        stamp = _now(now).strftime("%Y-%m-%dT%H:%M:%SZ")
        if code == 7 and not final:
            recs.setdefault(got["session"], {})["ready_at"] = stamp
            _save_clear_records(recs)
        elif code == 0:
            recs.setdefault(got["session"], {})["final_at"] = stamp
            _save_clear_records(recs)
        print("clear: %s" % text)
        return code
    if sub == "role" and len(rest) == 2:
        return 0 if role_match(rest[0], rest[1]) else 1
    if sub == "goals" and rest:
        today = _opt(rest, "--today")
        today = datetime.date.fromisoformat(today) if today else datetime.date.today()
        for g in fresh_goals(open(rest[0]).read(), today):
            print(g)
        return 0
    if sub == "pass" and rest:
        cur = _opt(rest, "--cursors")
        for sid in plan_pass(json.load(open(rest[0])), json.load(open(cur)) if cur else {}):
            print(sid)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
