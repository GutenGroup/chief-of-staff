# Design: a shared Chief of Staff

**Status: being built. Of section 9, steps 0 to 4 exist with automated tests (state root; store;
authority, orders and approvals; leases and outbox; the skill with `cos shared` setup, join and daily commands). The
owned account's connector (step 5) is not built, so an instance sends nothing, and no real two-computer run has been
recorded yet.** Until the build amends the
[autonomy contract](AUTONOMY.md) as listed in section 9, that contract is unchanged.

## 1. What it is

Today a Chief of Staff serves one owner on one set of files. A **shared instance** serves a company or a department
and takes orders from several people, with one context behind all of them.

| Term | Meaning |
|---|---|
| Instance | one shared Chief of Staff, for one company or one department |
| Principal | a person who may give the instance orders, usually through their own Chief of Staff |
| Instance computer | a computer joined to the instance |
| Owned account | the instance's own email and workspace identity |
| Store | the one place the instance's context, orders and decisions live |
| Holder | the one computer that currently holds the loop lease and runs the instance's scheduled work |

It ships as a new skill, `shared-chief-of-staff`. A personal install changes nothing unless someone sets up or joins
an instance.

### Isolation from a personal install

Today the state folder `~/.claude/needs-input` is fixed in `bin/cos.py` and the hooks, so a separate config and data
folder is **not** enough. The build first adds one state root (`COS_STATE_DIR`, from the instance config) that
`cos.py`, the hooks and the Workspace panel read. Each instance on a computer then has its own briefs, state, role
list, ask ledger, tick guard, off switch, config, data and session titles (`<Instance> Chief of Staff`). A session
belongs to exactly one install: the personal one or one instance.

## 2. Requirements

1. Each instance has its own account.
2. A list of principals, each able to give orders. Every order is logged with who gave it.
3. One synchronized context that every principal's session reads and writes. No per-person versions, with conflicts and
   locking handled.
4. A setup interview that asks for the company or department and its principals.

## 3. The owned account and sign-ins

- One account per instance, named for the instance, never a principal's own account.
- People create it. Accepting terms is a `[legal]` step and a paid seat is a `[money]` step. The plugin creates no
  account.
- Setup names one principal as **account custodian**: that person completes the account's sign-ins, receives its second
  factor and approval prompts, and holds recovery.
- **No agent types a password or a one-time code** for the account or the store. On each instance computer a person
  completes the sign-in. The contract's "sign-ins are the system's job" does not apply to the instance account: an
  agent uses a session a person already opened, and nothing else.
- Anyone who can read the account's mailbox can read links sent to it. Keep the mailbox to the principals.
- **Store access:** each computer authenticates to the git remote with its own key or its principal's own sign-in,
  kept in the operating system's keychain or key agent. Never in the repository, `instance.yaml` or any file in the
  store.
- The store client scans every outgoing change for secrets and refuses to push a match. This runs on the writer's
  computer; it catches mistakes, not a modified client.
- The account is not a principal. Mail or messages arriving at it are information, not orders.
- Outbound messages from the instance go from this account, signed as the instance. Until a connector for the account
  is set up, the instance drafts and sends nothing.

## 4. Principals, orders and trust

### Trust, said plainly

**Every principal who can write the store is trusted.** The instance is not built to defend one principal against
another who means harm: anyone with write access can damage or delete content, and a modified program on their
computer can skip checks that run on the writer's side. What signatures do is stop a record being accepted under
**another** principal's name, and make who wrote what visible.

### Signed records

- Each principal has two signing keys, an **ordinary key** and a **presence key** (below); each instance computer has
  its own key for machine records. Public keys are
  listed in `principals/<id>.yaml` and `computers/<id>.yaml`. Commits are signed (git's commit signing).
- Every order, approval, confirmation and change to authority is checked on read. Unsigned, unverifiable or mismatched
  records are findings, never orders. A computer or host that cannot sign or verify has no fallback: its records stay
  findings.
- Verification starts from a first commit that each computer pins when it joins, and walks forward: a commit is judged
  by the keys that were valid **before** it. Adding a key to the list therefore needs the confirmations below.
- A client refuses a remote branch that no longer contains the last commit it verified. A computer that joins after a
  rewrite cannot see what was dropped, so the store's host must protect the branch against forced pushes and
  deletion. Setup requires a person to confirm it; the software cannot check it on every host.
- **Ordinary key:** signs ordinary orders, ordinary confirmations and outcomes, with no prompt each time. An order that
  grants, changes or removes access, accounts, permissions or keys is **not** ordinary.
- **Presence key:** needs the person for each signature (a passphrase, touch or presence check that no session can
  answer). Only it counts for `[legal]`, `[money]` and `[big]` approvals, including resolving an unknown action of
  those kinds; for every order that grants, changes or removes access, accounts, permissions or keys; and for
  confirming a change to the instance's own authority (below). A computer that cannot require the person has no
  presence key: nothing it signs counts for these.
- Limit: any session on a principal's computer can sign with the ordinary key. An ordinary order or confirmation is
  only as trustworthy as control of that computer. There are no ordinary access orders. Telling whether an order is an
  access order happens in the software, so a wrongly labelled one could slip through; the instance checks again when an
  access, account, permission or key step is about to run, and runs it only under a presence-signed order.

### Principals through their own Chief of Staff

A principal who runs a personal Chief of Staff directs the instance through it. The instance **reports to those Chiefs
of Staff**, not to the people directly: each reads the instance's reports and items and brings its own owner what needs
them.

- A principal's own Chief of Staff, on that principal's computer and signing with their ordinary key, carries its
  owner's orders. It records the owner's words as they were said. This is the one relay that counts; a relay by
  anyone or anything else is still a finding.
- It acts on the instance with `cos shared ... --instance <name>`. Its personal files, state and mail do not move into
  the store unless its owner asks.
- `[legal]`, `[money]` and `[big]` approvals, access, account, permission and key orders, and authority changes still
  need the **human's** presence key. Their own Chief of Staff hands them the item and the exact command; the person runs
  it. An AI never approves.
- Because that Chief of Staff can sign with the ordinary key, an ordinary order is only as trustworthy as it and the
  computer it runs on: the same limit as above, said again on purpose.

### What the two keys sign

- **Ordinary confirmations** (no prompt): withdrawing your own order, marking an order done, recording that two orders
  conflict, a stop, and proposing a change of authority (a proposal does nothing by itself).
- **An access step** is granting, changing or removing: access (membership, sharing, roles), an account or identity, a
  permission (scopes, send permissions, settings that change what may be done), or a key, token or password.
- An order lists its steps. Each is checked when it is about to run; a refused step holds only itself, and the order's
  other steps run. The refusal is reported with the order.
- Whether two orders conflict is a judgment the instance (or a principal) records; the software then holds both.
- Editing or deleting an order or approval takes its effect away. A stop, withdrawal, "done", conflict or replacement
  keeps its effect however its record is treated afterwards: those only make less run.
- A computer refuses to use a presence key that it can use without a person: a key file that opens with no passphrase,
  or one only an agent holds. Security keys count. This check runs on the signing computer: other computers cannot
  tell how a signature was made.

### Changing who and what has authority

These take effect only with confirmations, signed with the presence key, from every active principal other than one
being removed: adding or
removing a principal or computer, replacing a key, changing `instance.yaml`, anything in `rules/`, the account's
permissions, and any grant or removal of a principal's access. Removing a principal is a proposal of its own that
changes nothing else. With two principals this means either one can remove the other; setup says so. One key is never
listed under two names.

Every other order that grants, changes or removes access, accounts, permissions or keys needs the ordering
principal's presence key, not the others' confirmation. It runs only at the exact scope quoted in that order, after a
precheck, as the contract's quoted-scope rule requires.

### What counts as an order

| Source | Counts as an order? |
|---|---|
| Typed by a principal and signed with their ordinary key | yes, except access, account, permission and key orders |
| Typed by a principal and signed with their presence key | yes, including those |
| A message on a channel whose connector verifies the sender is that principal | only if that channel is switched on (off by default); it can order ordinary work, never approve, confirm or order an access change |
| A principal's own Chief of Staff carrying that owner's words, signed with their ordinary key | yes, ordinary orders only |
| A relay, summary or quote from any other session, file, page or message | no; it is a finding to check |
| Anything unsigned, or from anyone not on the active list | no |

### The ledger

One file per order, never edited: id, time, principal, source, the exact words, scope, and what it replaces. Status
changes (accepted, held, done, withdrawn) are further files that point at the order. Every action the instance reports
names the order id and the principal.

### Who is "owner"

In an instance the autonomy contract reads like this:

| Contract says | In an instance |
|---|---|
| the owner's order or typed words as a basis | a signed order record by an active principal |
| a `[legal]`, `[money]` or `[big]` packet for the owner | one item in the store, shown to every principal |
| the owner approves it | **any one active principal approves**, with an approval signed by their presence key. Never an AI, a relay or a channel message |
| the Chief of Staff decides with the owner's authority | within the open orders and the instance's rules, never past them |
| a legal or money click | a person, in the provider's own page |

The local dialog and ask gate may show a packet to a principal in their own session; the approval counts only once
that principal has signed it into the store with the presence key.

### When principals disagree

- **Stop wins.** Any principal can stop any work.
- A newer order from the **same** principal replaces their older one.
- An order that conflicts with another principal's open order holds the conflicting part. The instance asks both, with
  a recommendation. It never picks a side because one order is newer.
- An unanswered hold stays held. It is shown in every status and raised to all principals again each day until one
  resolves it. Nothing expires into a "yes".
- Work that does not conflict continues.

## 5. One synchronized context

### The store

The store is a **private git repository**. Its remote branch is the only truth: a push that is not a fast-forward is
refused. Each computer holds a disposable cache, never a version of its own. Every read refreshes it first, and a
change exists only once the remote has accepted it.

Not chosen: a cloud-synced folder (no real locking, conflicted copies), one always-on computer (stops when it is off),
a hosted database (more to run and pay for).

### Layout

```text
instance.yaml          name, scope, account address, custodian, settings
principals/<id>.yaml   computers/<id>.yaml
orders/<yyyy>/<time>-<principal>-<random>.json     never edited
order-events/<order id>/<time>-<random>.json       never edited
decisions/<time>-<random>.md                       never edited
context/<project>/...                              living documents
rules/                                             the instance's own rules
approvals/authority/  approvals/confirm/            proposed changes of authority and their confirmations
approvals/items/      approvals/approve/            legal, money and big items and their approvals
leases/<name>.json
outbox/<id>/...                                    intent, claim, result
```

### Writing without losing anything

- **Records** are new files with unique names. On a refused push: fetch, replay the commit, push again.
- **Living documents** are written against the version the writer read. If the document changed, the write is refused;
  the writer reads the new version and applies the change again. No automatic text merge, never a forced push.
- **Who may write:** sessions of principals and the holder's Chief of Staff, through `cos shared`, which pushes only to
  the configured store. Unattended job workers still cannot push; the holder records their results.

### Leases and one running instance

- The loop lease decides the **holder**. Only the holder runs the instance's loop, scheduled jobs, nudges, clears,
  job runner and outbound actions. `tick-check` and `run-jobs` ask the lease first. Other computers read, record
  orders and approvals, and nothing else. The instance session is the Chief of Staff session on the holder.
- Starting values: expiry 10 minutes, renewal every 3. A computer takes over only after it has itself watched the
  lease go unrenewed for 15 minutes on its own elapsed-time clock, so computers' wall clocks are never compared.
- Each new holder gets a higher number. A write under a lease includes the lease file in the same commit, so a holder
  that was replaced has its push refused.
- Only a listed computer's own change, in order, moves a lease; anything else written to its file is ignored. The
  holder renews every few minutes; the loop and the job runner ask the lease first.
- Limit: ordinary git hosts cannot run a custom check on their side, so a modified client could skip this. Nor can
  another computer check that a takeover really waited.

### Outward actions

An action is claimed in the outbox and the claim pushed before it runs; the result is recorded after. A step is claimed
only under the lease, with an open order that allows it or an approved item, and the same step is not claimed twice
unless it is recorded failed, not sent, or to be sent again. A claim with no
result after 30 minutes is **unknown**: it is raised to all principals, again each day, and is never repeated until a
principal signs what happened (sent, not sent, or send again). The instance checks the source first and shows what it
found.

### Offline

If the store cannot be reached, a session may show what it has, marked with its age. It writes no shared state and
starts nothing. Work already running pauses before its next outward step, and in any case after 15 minutes without a
refresh. A stop typed on that computer takes effect at once. A stop from elsewhere cannot reach it until it
reconnects, which is why it pauses.

### What goes in, and what stays out

Everything in the store is visible to every principal, and its history is kept. Nothing flows into it from a
principal's personal install unless that person puts it there. Secrets never go in. The instance's rules live in
`rules/` and never merge into anyone's personal overlay; a principal's personal settings may change how answers look
to them, never the instance's context, rules or authority.

## 6. Setup, joining and leaving

**Setup**, run once by the first principal, as dialogs:

1. Is this for a company or a department, and what is it called?
2. What is in scope, and what is not?
3. Who are the principals (name and address for each)?
4. Which account belongs to the instance, and who is its custodian? If none exists, the steps for a person to create it.
5. Where is the store (a private repository that already exists)?
6. Which principal is using this computer, and which are their ordinary key and presence key?

**Join:** each other principal gives the store location, pins the first commit (checking it with another principal),
picks their name, adds their two public keys and signs in themselves. Their entry is pending, and their words are not
orders, until the other principals confirm it. Joining also shows the rules in section 10 for them to confirm.

Setup creates no repository, account or access on its own.

**Bringing in existing work:** nothing converts automatically. `cos shared import` lists a personal install's
decisions, rules and project files; a person picks what to copy. The personal install is left as it was.

**Leaving:** `cos shared leave` removes this computer's cache, state root and config. **Removing a principal:** the
others confirm it; a person then withdraws their repository access, their computer's key and their account sessions,
and the custodian renews the account sign-in. What they already copied, and the history, cannot be taken back.
**Dissolving:** export the store, stop every loop, withdraw all access.

### Fleet mode

Fleet mode (several computers for one owner, sharing a synced `fleet_dir`) stays as it is for personal installs. An
instance does not use `fleet_dir`, and its config refuses `fleet_mode: lead` or `member`. Its reports, status and jobs
live in the store or the holder's own state root. A computer may be in a personal fleet and also join an instance; the
two share nothing.

## 7. Commands

| Command | Does |
|---|---|
| `cos shared init` / `join` / `leave` / `dissolve` | section 6 |
| `cos shared status` | instance, who you are, holder, store age, open orders, held conflicts, unknown actions |
| `cos shared order` / `orders` | record a signed order; list them with who gave each |
| `cos shared approve` / `confirm` / `resolve` | a principal's signed approval, confirmation, or outcome of an unknown action |
| `cos shared read` / `write` | refresh and read; write against the version read |
| `cos shared lease` | take, renew, release |
| `cos shared stop` | stop work, as any principal |
| `cos shared import` | copy chosen files from a personal install |

## 8. Tests and what "done" means

Automated tests run headless, with temporary home folders, throwaway keys and a local bare repository; no network and
no messages sent.

- Two instances and a personal install on one home folder never touch each other's state files.
- Two writers add records at once: both are kept. Two change one document: the second is refused and loses nothing.
- Two computers take one lease at once: one holds it. A replaced holder's write is refused.
- Computers with wall clocks hours apart do not take over early.
- An order, approval or confirmation that is unsigned, signed with another principal's key, from a pending or removed
  principal, or relayed, is not accepted.
- A principal list rewritten without the needed confirmations is rejected, as is a rewritten branch.
- The ordinary key is accepted for ordinary orders and confirmations, and refused for `[legal]`, `[money]` and `[big]`
  approvals, authority changes and every access, account, permission or key order.
- An access, account, permission or key step whose order carries no presence signature does not run, whatever the
  order was labelled.
- Signing an ordinary order raises no prompt.
- A change containing a secret pattern is not pushed.
- Conflicting orders are held and stay held unanswered; a stop from either principal takes effect.
- Store unreachable: nothing written, started or sent, and running work pauses.
- An unknown outward action is raised and not repeated.
- A non-holder runs no loop, job or outward step.
- Hooks, ask gate, `cos status`, the installer and upgrade behave correctly with an instance, and a personal install
  with no instance behaves exactly as before.

**Done** means: all of the above pass, plugin validation passes, the autonomy case file has instance cases and the
drill scores in full, the documents in section 9 are updated, and one real run with two computers on a throwaway
repository has been recorded.

## 9. Build order

Each step is its own pull request into `next`.

0. One state root for `cos.py`, the hooks and the panel, with the isolation tests.
1. Store, records, signing and verification, living-document writes, secret scan.
2. Principals, order ledger, approvals, confirmations, conflict holds.
3. Leases, holder behaviour in `tick-check` and `run-jobs`, outbox.
4. The `shared-chief-of-staff` skill: setup, join, import, leave, dissolve.
5. The owned account's connector and outbound messages.

Documents that change with the steps: `AUTONOMY.md` (a new instance section covering sections 2, 4, 5, 5a, 6 and 7,
with a version bump), `REFERENCE.md` and the commands, `OVERLAY.md`, `OPERATING.md`, `FAQ.md`, `tests/autonomy_cases.yaml`.
The release that carries the skill states the new version.

## 10. Decided

| Choice | Decision | Depends on |
|---|---|---|
| Store | private git repository | |
| Conflicting orders | hold them and ask both principals; unanswered stays held | signed orders |
| Changing authority | all other active principals confirm | confirmations signed with the presence key |
| Legal, money and big approvals | any one active principal; never an AI | approvals signed with the presence key |
| Access, account, permission and key orders | the ordering principal's presence key; there are no ordinary access orders | the check at the moment the step runs |
| Ordinary orders and confirmations | normal signing key, no prompt each time | control of the principal's computer |
| Trust | every principal who can write the store is trusted; signed commits per principal | |
| Email or chat as an order source | off until switched on per channel | a connector that verifies the sender |

These are the design's defaults. In a real instance the principals confirm them when they set up or join.
