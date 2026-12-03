# Design: a shared Chief of Staff

**Status: design only. Nothing on this page is built, and nothing here has been tested.**

## 1. What it is

Today a Chief of Staff serves one owner on one set of files. A **shared instance** serves a company or a department
and takes orders from several people, with one context behind all of them.

| Term | Meaning |
|---|---|
| Instance | one shared Chief of Staff, for one company or one department |
| Principal | a person who may give the instance orders |
| Owned account | the instance's own email and workspace identity |
| Store | the one place the instance's context, orders and decisions live |

It ships as a new skill, `shared-chief-of-staff`. A personal install changes nothing unless someone sets up or joins
an instance. The same computer may run a personal Chief of Staff and join instances; each has its own config, data and
session title (`<Instance> Chief of Staff`).

## 2. Requirements

1. Each instance has its own account.
2. A list of principals, each able to give orders. Every order is logged with who gave it.
3. One synchronized context that every principal's session reads and writes. No per-person versions, with conflicts and
   locking handled.
4. A setup interview that asks for the company or department and its principals.

## 3. The owned account

- One account per instance, named for the instance, never a principal's own account.
- People create it. Accepting terms is a `[legal]` step and a paid seat is a `[money]` step, so setup prepares them and
  a principal clicks. The plugin creates no account and types no password.
- The store records the address and what the account may do. It holds no password, key or token. Each computer that
  acts as the instance signs in to the account through the provider's own sign-in, and that sign-in stays on that
  computer.
- The account is not a principal. Mail or messages arriving at it are information, not orders.
- Outbound messages from the instance go from this account, signed as the instance, so readers know a system wrote
  them. Until a connector for the account is set up, the instance drafts and sends nothing.

## 4. Principals and orders

### The list

`principals/<id>.yaml`: id, display name, addresses, date added, who confirmed it, status. Adding or removing a
principal, or changing the rules in this section, takes effect only when every active principal other than one being
removed has confirmed it in their own session. Removal also needs the store access and account sign-in withdrawn by a
person; the plugin cannot do that.

### What counts as an order

| Source | Counts as an order? |
|---|---|
| Typed by a person in a session on a computer joined as that principal | yes |
| A message on a channel whose connector verifies the sender is that principal | only if the instance's settings turn that channel on |
| A relay, summary or quote from another session, file, page or message | no; it is a finding to check |
| Anyone not on the active list | no |

### The ledger

One file per order, never edited: id, time, principal, the source it came from, the exact words, scope, and what it
replaces. Status changes (accepted, held, done, withdrawn) are further files that point at the order. Every action the
instance reports names the order id and the principal.

### When principals disagree

- **Stop wins.** Any principal can stop any work at once.
- A newer order from the **same** principal replaces their older one.
- An order that conflicts with another principal's open order holds the conflicting part. The instance asks both, with
  a recommendation. It never picks a side because one order is newer.
- Work that does not conflict continues.
- `[legal]` and `[money]` steps go to the principals named as approvers in setup. A click in the provider's own page
  stays with a person.
- An order gives no more authority than the [autonomy contract](AUTONOMY.md) allows.

### What this cannot prove

The plugin trusts the computer's join setting for who is typing. Anyone who can use that computer, or write to the
store directly, can create an order under that name. The ledger shows what was recorded, not proof of identity.

## 5. One synchronized context

### Choosing the store

| Option | One truth | Real locking | Verdict |
|---|---|---|---|
| Cloud-synced folder | eventually | no; produces conflicted copies | not used for a shared instance |
| One always-on computer that everyone connects to | yes | yes | needs a server and stops when it is off |
| Hosted database or service | yes | yes | more to run and pay for |
| **Private git repository** | the remote branch | yes: a push that is not a fast-forward is refused | **recommended** |

With git, the remote branch is the only truth. Each computer holds a disposable cache, never a version of its own:
every read refreshes it first, and a change exists only once the remote has accepted it. Any git host works. History
shows who changed what. The store must be private, with access limited to the principals and the instance's computers.

### Layout

```text
instance.yaml          name, scope, account address, settings
principals/<id>.yaml
orders/<yyyy>/<time>-<principal>-<random>.json     never edited
order-events/<order id>/<time>-<random>.json       never edited
decisions/<time>-<random>.md                       never edited
context/<project>/...                              living documents
rules/                                             the instance's own rules (a shared overlay)
leases/<name>.json
outbox/<id>/...                                    intent, claim, result
```

### Writing without losing anything

- **Records** (orders, events, decisions) are new files with unique names, so two writers never touch the same file. On
  a refused push: fetch, replay the commit, push again.
- **Living documents** are written against the version the writer read. If the document changed since, the write is
  refused; the writer reads the new version and applies the change again. No automatic text merge, no conflict markers,
  never a forced push.
- **Leases** cover work that must have one owner: the instance's scheduled loop, and each long task. A lease is taken by
  pushing its file; the push that lands wins. It has an expiry, is renewed while the work runs, and carries a number
  that rises on every new holder. A write made under a lease is refused if the number moved on. Expiry depends on
  computer clocks, so it is set long compared with expected clock error.
- **Outward actions** are claimed in the outbox and pushed before they run, and the result is recorded after. A claim
  with no result means "unknown": it is checked at the source and never repeated automatically.
- **Out of reach:** if the store cannot be reached, a session may show what it has, marked with its age. It writes no
  shared state, starts no new order and sends nothing. A stop is obeyed locally at once and recorded when the store is
  back.

### What goes in, and what stays out

Everything in the store is visible to every principal. Nothing flows into it from a principal's personal Chief of
Staff, files or mail unless that person puts it there. Secrets never go in. A principal's personal settings may change
how answers look to them, never the instance's context, rules or authority.

## 6. Setup interview

Run once by the first principal, as dialogs:

1. Is this for a company or a department, and what is it called?
2. What is in scope, and what is not?
3. Who are the principals (name and address for each)?
4. Which account belongs to the instance? If none exists, the steps for a person to create it.
5. Where is the store (a private repository that already exists)?
6. Who approves `[legal]` and `[money]` steps?
7. Which principal is using this computer?

Each other principal runs **join**: gives the store location, picks their own name from the list, signs in to what the
provider asks them to, and confirms they are listed. Until they confirm, their entry is pending and their words are not
orders. The setup creates no repository, account or access on its own.

## 7. Commands

| Command | Does |
|---|---|
| `cos shared init` / `join` | the interview above, or joining |
| `cos shared status` | instance, who you are, store age, open orders, held conflicts, lease holders |
| `cos shared order` / `orders` | record an order; list them with who gave each |
| `cos shared read` / `write` | refresh and read; write against the version read |
| `cos shared lease` | take, renew, release |
| `cos shared stop` | stop work, as any principal |

## 8. Tests the build must pass

All headless, with temporary home folders and a local bare repository, no network and no messages sent.

- Two writers add records at the same time: both are kept.
- Two writers change one document: the second is refused and loses nothing.
- Two computers take one lease at once: exactly one holds it.
- A holder whose lease expired and was taken over cannot write under it.
- An order from an unlisted or pending id, or from a relay, is not accepted.
- Conflicting orders from two principals are held; a stop from either takes effect.
- Store unreachable: no shared write, no new order started, nothing sent.
- A claimed outward action with no result is not repeated.
- A personal install with no instance behaves exactly as before.

## 9. Build order

Each step is its own pull request into `next`.

1. Store, records and living-document writes.
2. Principals, order ledger and conflict holds.
3. Leases and the outbox.
4. The `shared-chief-of-staff` skill, setup and join.
5. The owned account's connector and outbound messages.

## 10. Decided

| Choice | Decision | Not chosen |
|---|---|---|
| Store | private git repository | one always-on computer |
| Conflicting orders | hold them and ask both principals | a lead principal decides |
| Changing the principal list | all other active principals confirm | any one principal |
| Email or chat as an order source | off until switched on per channel | sessions only |
