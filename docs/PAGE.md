# The answer page

`cos page` writes one HTML page for the owner. Roles use it only when a dialog cannot carry the answer: numbers and
trends, more than 4 questions, free text, or an item-by-item review. The page holds exactly what the command gives it,
nothing else.

## When it opens

A page opens in the owner's default browser (`open` on macOS) only when it carries a real question for them: at least
one `--decision`. Its title says in one line why it opened. Otherwise the file is written and the command prints
`not opened: the page asks the owner nothing`. It never opens with `--no-open` or when the environment has
`COS_NO_OPEN=1`; tests, proofs and previews use either, and are never shown in the owner's browser.
`COS_OPEN_CMD=<program>` calls that program with the path instead of the browser (the tests use a stub that logs).

The file is self-contained: inline CSS, inline SVG charts, one small script for the copy button, and a
Content-Security-Policy that allows no network request. It works opened straight from disk.

## Where the answers go

The first line of every page is `Answers go to: <session title>`, linked to that session, so the owner knows where to
paste the answers. `cos page` reads both from the desktop app's record of the session it runs in
(`claude-code-sessions/<account>/<org>/local_<id>.json`): the record named by `CLAUDE_CODE_HOST_SESSION_ID` must list
this run's `CLAUDE_CODE_SESSION_ID`; without the first, exactly one record must. The link is
`claude://claude.ai/epitaxy/local_<id>`.

On any other host (Codex, a terminal, a scheduled run), or when the record is missing, untitled or does not match, give
both `--answers-to "<title>"` and `--answers-link "<url>"` (spec keys `answers_to`, `answers_link`; environment
`COS_SESSION_TITLE`, `COS_SESSION_LINK`). Flags win over the spec, the spec over the environment, the environment over
the app record; one source gives both. A link is `claude://`, `codex://` or `https://`. Without both, no page is
written and the command exits 2 with the reason. It never picks a session by guessing. `cos answers-to` prints the same
line as text, for dialogs and packets.

## What a page can hold

| Part | Flags | Shows |
|---|---|---|
| Answers go to | `--answers-to "…" --answers-link "…"` (only when not read from the app) | the top line, linked |
| Title | `--title "…"` (required) | the page heading |
| Answer | `--answer "…"` | one line under the title: the answer first |
| Facts | `--fact "…"` (repeat) | a short list; web addresses become links |
| Table | `--table "Col \| Col"` then `--row "a \| b"` (repeat) | a table; number columns are right-aligned |
| Bar chart | `--bar-chart "Title"` then `--point "Label = 12.5"` (repeat), optional `--unit h` | one bar per point, value at the tip |
| Line chart | `--line-chart "Title"` then `--point "Mon = 10"` (2 or more), optional `--unit` | a trend, last value labelled |
| Decision, pick one | `--decision "Question?"` then `--option "Choice"` (repeat, optional) | radio buttons and a text box |
| Decision, pick many | `--decision-many "Question?"` then `--option "Choice"` (repeat) | checkboxes and a text box |
| Everything | `--spec page.json` | the same parts from one JSON file (below) |

`--out FILE` writes to that path (default: `~/.claude/needs-input/pages/`). `--no-open` writes without opening.
`--unit` `$`, `€` or `£` goes in front of the number; anything else follows it (`%`, `h`, `ms`).

With one or more decisions the page ends with **Copy answers**: it puts the title, each question, the boxes ticked and
the text typed on the clipboard as plain text (`Choice: A` for a pick-one question, `Choice: A; C` for pick-many), for the owner to paste back. Where the browser refuses the clipboard
(some browsers do for a file opened from disk), the text appears selected in a box, ready for Cmd+C.

Every chart has a **Show as a table** view with the same numbers, a text description for screen readers, and per-point
values on hover and keyboard focus. Bar values must be 0 or more; use a table for negative values. A chart takes at most
60 points.

```bash
cos page --title "Support queue: add one agent?" \
  --answer "Yes. Open tickets grew 38% in six weeks." \
  --line-chart "Open tickets" --point "Oct 13 = 212" --point "Oct 20 = 224" --point "Oct 27 = 231" \
  --table "Option | Monthly cost" --row "Hire one agent | 4,200" --row "No change | 0" \
  --decision "Which option?" --option "Hire one agent" --option "No change"
```

The same page as a spec file:

```json
{
  "title": "Support queue: add one agent?",
  "answers_to": "Support COO",
  "answers_link": "https://example.com/session",
  "answer": "Yes. Open tickets grew 38% in six weeks.",
  "facts": ["Cost: 4,200 a month."],
  "charts": [{"type": "line", "title": "Open tickets", "unit": "", "x": "Week", "y": "Tickets",
              "points": [["Oct 13", 212], ["Oct 20", 224], ["Oct 27", 231]]}],
  "tables": [{"caption": "Options", "columns": ["Option", "Monthly cost"],
              "rows": [["Hire one agent", "4,200"], ["No change", "0"]]}],
  "decisions": [{"question": "Which option?", "options": ["Hire one agent", "No change"]},
                {"question": "Which channels first?", "many": true, "options": ["Email", "Phone", "Web form"]}]
}
```

Flags given next to `--spec` add to it: facts, tables, charts and decisions come after the spec's own.

## Light, dark and your own theme

The page follows the system's light or dark setting. The default theme is plain and neutral.

To give pages your own look, add a `page-theme` folder to your [overlay](OVERLAY.md):

| File | Required | What it does |
|---|---|---|
| `page-theme/theme.css` | yes | CSS placed after the default theme; it wins wherever it sets something |
| `page-theme/logo.svg` | no | shown above the title |
| `page-theme/theme.json` | no | `{"logo_alt": "Your name"}`: the logo's alt text |

The default theme lives in a CSS cascade layer, so any rule in `theme.css` overrides it. The simplest theme only sets
the colour and type variables, for light on `:root`, for dark on `:root[data-theme="dark"]` and inside
`@media (prefers-color-scheme: dark) { :root[data-theme="system"] { … } }` (the page carries
`data-theme="system"`):

| Variable | Used for |
|---|---|
| `--bg`, `--surface`, `--surface-2`, `--surface-sunken` | page, cards, options, text boxes |
| `--ink`, `--ink-soft`, `--muted`, `--faint` | text, from strongest to faintest |
| `--line`, `--line-strong` | hairlines and borders |
| `--head`, `--head-ink`, `--head-muted` | the title band |
| `--accent`, `--accent-strong`, `--accent-fill`, `--accent-foreground` | links, focus, picked options, button text |
| `--button-bg` | the copy button (a colour or a gradient) |
| `--chart-1` | chart bars and lines; keep 3:1 contrast with `--surface` in both modes |
| `--font-sans`, `--font-head`, `--font-mono` | body, headings, the copied-text box |
| `--radius-sm`, `--radius`, `--content-width`, `--card-shadow` | shape and width |

Fonts can be embedded with `@font-face` and a `data:` URL when their licence allows it.

The theme is refused, and the page uses the default theme, when `theme.css` is missing or over 512 KB, contains
markup (`</`), `@import`, a backslash escape, `expression(` or `javascript:`, or loads a `url(...)` that is not
`data:`; when `theme.json` is not a JSON object; or when `logo.svg` is not an SVG or is over 256 KB. The command
prints which theme it used and why one was refused:

```
theme: default (overlay theme ~/.claude/cos-overlay/page-theme refused: theme.css loads https://…; only data: URLs are allowed)
page: ~/.claude/needs-input/pages/20261129-101500-support-queue.html
not opened: opening is off (--no-open or COS_NO_OPEN=1)
```
