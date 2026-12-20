# The Communication VP

Every install has a Communication VP next to the Production VP. It handles all of your communication: what goes out,
to whom, on which channel, and what comes in and where it goes. Your COOs never message people themselves; they hand
the Communication VP what should be said, and it drafts and routes, sends only after your yes to the exact text and recipient, and logs.

```
you
 └─ Chief of Staff
     ├─ Production VP        build quality across the product COOs
     ├─ Communication VP     every message in and out, for every role
     └─ COOs ── workers
```

Session title: `Communication VP` (Opus, medium). It reports to the Chief of Staff.

## You decide who gets what

Its configuration is three plain files in `<data>/Context/Communication_VP/comms/`:

| File | What you write | Example line |
|---|---|---|
| `CHANNELS.md` | the channels it may use, and what goes in each | `- dev | google_chat | spaces/AAAA1234 | updates for the dev team` |
| `CONTACTS.md` | the people, their channel, and what they get | `- Sam | dev | release notes and anything that needs a developer` |
| `PERMISSIONS.md` | places where you said "always ask first" (it writes this as you tell it) | `- verify | dev | * | since 2026-11-24 | always ask first` |

The Chief of Staff fills the first two with you in one dialog when it starts the Communication VP. Change them any time,
by editing the files or by telling the Communication VP.

## Channels

At launch: **Google Chat** spaces, **botreeve** groups and a **shared folder**, all behind one connector interface: each
channel type can list, read and post (botreeve can also create a group). The MCP tool names for each type are lines in
`CHANNELS.md`, so another connector is a config change.

**botreeve is the bridge.** You name the botreeve groups it reads and writes and what goes in each, and it can set up a
new group when you ask for one. Because everyone's Chief of Staff can join the same groups, botreeve is how people and
teams connect: each person keeps their own Chief of Staff and their own rules, and their Communication VPs talk to each
other in shared groups.

## Send authority: none without your yes

- **Every message waits for your yes** to its exact text and its exact recipient or channel, shown to you first. That includes
  your own words relayed to the person who asked, status, scheduling, answers and replies in a thread you already engaged in.
- **To you as a packet** when the message commits money or a legal term: a `[money]` or `[legal]` packet with the draft ready,
  and you make the final click.
- **Everything else unclear** goes to the Chief of Staff, which researches; it never decides to send.
- There is no standing permission to send: no standing permission of any kind and no auto-approval for a person, a group or a kind of
  message. You can say **"always verify"** for a person, a group or a kind of message; that is one line in `PERMISSIONS.md`.
- The caps per yes: one recipient or channel per message, at most 5 messages in one list.
- Every edit you make to a draft becomes a lesson the same turn.

`comms.py can-send <target> [--kind K]` answers ASK, OWNER or COS, never SEND. `comms.py done <request> --sent` records a send only
with `--user-yes "<your answer, quoted>"`.

Every message ends with a signature line, by default "Written and drafted by <your name>'s Communication VP.", so
readers know a system wrote it. Change it with `comms_signature` in `~/.claude/cos-config.yaml`.

## Drafting is pluggable

By default the Communication VP drafts with its own model and learns your register from what you edit. If you have your
own drafting tool, plug it in: set `comms_drafter` in `~/.claude/cos-config.yaml` to a command that reads the brief on
stdin and prints the draft (it also gets `COMMS_TO`, `COMMS_KIND` and `COMMS_SIGNATURE` in its environment). Describe how
to use it in your overlay (`communication-vp.md`, see [Add your own rules](OVERLAY.md)).

## How the other roles use it

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/comms.py queue --from Acme --to team-chat --kind update "Release 2 is live; the import bug is fixed"
```

(Every COO's skill already says to do this.) Group first: a person's name resolves to the `group=` channel on their CONTACTS row; a DM needs `--private "<reason>"`, and a person with no group is held for the Chief of Staff. Inbound messages on your
channels are read each pass and routed to the COO that owns the topic.

## Commands

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/comms.py outbox        # what is waiting to go out
python3 ${CLAUDE_PLUGIN_ROOT}/bin/comms.py permissions   # your "always ask first" lines
python3 ${CLAUDE_PLUGIN_ROOT}/bin/comms.py verify Board "always check with me"
python3 ${CLAUDE_PLUGIN_ROOT}/bin/comms.py channels
```

The log of everything sent, held and received is `<data>/fleet/comms/LOG.md`.
