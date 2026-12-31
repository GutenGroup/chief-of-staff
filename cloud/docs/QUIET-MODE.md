# Quiet mode

Quiet mode keeps the Chief of Staff out of a COO you are working with. It speaks when a COO is stuck waiting on you, not
on every turn a COO takes. Added in 1.15.0.

## What changes

| Situation | Before 1.15.0 | From 1.15.0 |
|---|---|---|
| A COO finishes a turn (side-session event) | The Chief of Staff read it, sometimes replied and sometimes made tool calls | No chat reply, no tool calls. The COO's report file is read on the next tick |
| You typed in a COO session in the last 60 minutes | The Chief of Staff could nudge, relay or read that COO's transcript | The COO is skipped entirely for that pass (`cos owner-active`) |
| A COO's ask to you has waited | Escalated on the next pass | Escalated only when the ask is older than `owner_ask_timeout` (4 h, `cos gate stall --coo`) |
| A panel or loop tick with nothing to answer | Posted a headline in chat | Writes the brief file and posts nothing |
| Chief of Staff context reaches its limit | Cleared, following the skill text | Cleared at `clear_at_cos` by the skill's own rule (the directory edition asks first) |
| `[legal]` and `[money]` packets, the one `[big]` packet | Raised as dialogs | Unchanged: they always reach you |

## Settings

Both keys sit in `~/.claude/cos-config.yaml` (see `config.example.yaml`):

- `owner_active_window`: minutes. Default `60`. The owner typed in a COO session this recently: skip that COO.
- `owner_ask_timeout`: hours. Default `4`. A COO's open ask to the owner unanswered this long: the Chief of Staff steps in.

`clear_at_cos` is unchanged (default `150000` tokens).

## Commands

```
cos.py owner-active <session> --owner-at <ISO>      exit 0 = owner active, skip the COO; exit 1 = carry on
cos.py gate stall --coo <Project> [--owner-at ISO]  exit 0 = that COO's ask has stalled past owner_ask_timeout; exit 1 = not
cos.py stalls [--owner-at Project=ISO]...           list every COO with an open ask, STALLED or waiting
```

`owner-active` without `--owner-at` exits 1 and says so: a COO is not skipped on an unknown signal.

## Where a COO's ask comes from

No new writer is needed. The COOs already write one line per pass to `<fleet>/coo-reports/<Project>.md`, starting with an
ISO time, and say whether they need the owner:

```
- 2026-12-28T06:00:00Z | status: green | done: ... | next: ... | needs-owner: Sign the lease? | A: yes | B: later
```

- The **ask** is the newest line whose `needs-owner:` is not `none`. Its ISO time is the ask time. The value may contain
  ` | ` (question and options), so it is everything after the field name.
- The ask is **answered** when a newer line for that COO says `needs-owner: none`, or when the owner was active in that
  session after the ask (the owner-active time passed with `--owner-at`).
- A line with no readable time is never an ask: an ask with no time is not escalated on a guess.
- `cos stalls` reads every report file (not the `_` training files, not READMEs, not `jobs/`) and lists the open asks,
  oldest first.

## Where the owner-typed time comes from

The guard needs the time the owner last typed in a COO session. This is the honest state of what the app exposes:

- **`list_events` carries no timestamps.** It returns the transcript text and speaker only. It cannot give the time.
- **`list_sessions` and `get_session` expose `lastActivityAt`.** That is the last activity of any kind, the COO's own
  turns included. Passing it as `--owner-at` makes the guard fire more often than strictly needed: a COO that just ran
  is treated as owner-active for an hour. That is the safe direction (fewer nudges), and it is what a caller should use
  when nothing better is readable.
- **The session record on this machine holds a `latestUserFrameAt` field** that tracks the newest user input. It is not
  part of the documented tool schema, so a release does not depend on it. A caller that can read it should pass it.

So the guard is accurate when the owner-typed time is readable, and conservative (skips more) when only activity time is.
Either way it never escalates on a guess: an unknown time means the COO is not skipped, and the stall rule decides on its
own clock.

## Why no hook

- **Turn-end silence is a skill rule.** A Stop hook can block a reply that ends on an offer (the stop guard already does
  this for untagged questions). It cannot tell the model to stay silent on a side-session event, and blocking a reply
  after the fact would only hide it. The rule lives in the skill, next to the rules it depends on.
- **Self-clear is a skill rule.** Hooks do not receive the context token count, so no hook can trigger the clear at
  `clear_at_cos` reliably. The skill reads the count from `cos.py status` and `get_usage`, as it did before.

## Measuring it

Measure the Chief of Staff's own transcript, not the COOs'. Count distinct assistant messages per hour (a message can span
several records, so count by message id) and the turn-ending ones (`stop_reason` = `end_turn`):

```python
import json, sys, datetime, collections
path = sys.argv[1]  # the Chief of Staff session's transcript (.jsonl)
now = datetime.datetime.now(datetime.timezone.utc)
seen = {}
for line in open(path, encoding="utf-8"):
    try:
        d = json.loads(line)
    except ValueError:
        continue
    if d.get("type") != "assistant" or not d.get("timestamp"):
        continue
    t = datetime.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))
    if (now - t).total_seconds() > 86400:
        continue
    m = d.get("message") or {}
    seen.setdefault(m.get("id") or d.get("uuid"), m.get("stop_reason"))
ends = sum(1 for s in seen.values() if s == "end_turn")
print("messages/hour: %.2f  turn-ends/hour: %.2f" % (len(seen) / 24, ends / 24))
```

**Before (measured 2026-12-28 on the 1.12.2 Chief of Staff session, last 24 hours):** 232 distinct assistant messages,
about 9.7 per hour; 90 turn-ends, about 3.75 per hour.

**Expected after 1.15.0:** fewer turn-ends on owner-active COOs and on loop and panel ticks, because those produce no reply.
Not claimed as a number until measured. Measure the same way over a 24-hour window after the release is live, on the same
machine, and compare. If turn-ends do not fall, check the transcript for replies to COO turn-end notes; those are the
regression this release targets.

## The app's turn-end prompt (1.15.1)

Every COO and VP stays nested under the Chief of Staff, because its turn end is how the Chief of Staff sees a stall.
The app's side-session text asks the session to tell the user the outcome. That prompt is overridden.

A turn-end note triggers a silent stall check, never a chat summary. The check looks at whether the COO ended on a
question to the owner, a held step, a paused cross-session channel, a failed job or a long-unfinished task. A stalled COO
is unblocked with the owner's authority: its question is answered, the order is given, or the work is resumed. Only
`[legal]`, `[money]` or `[big]` packets reach the owner. If nothing is stalled, the reply is empty: no text and no tool
call. Chat to the owner happens only for those three packet kinds.
