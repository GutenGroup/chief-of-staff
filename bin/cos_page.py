"""The owner's HTML answer page (`cos page`): rendering and the optional overlay theme.

Pure functions only: cos.py parses the arguments, writes the file and opens it. Everything here returns text.
The page is one self-contained file: inline CSS, inline SVG charts, a small inline script for the copy button,
and a Content-Security-Policy that allows no network request at all.

Theme: the default theme ships here and carries no branding. An overlay can replace its look with
<overlay_dir>/page-theme/theme.css (required), logo.svg and theme.json (both optional); see docs/REFERENCE.md.
A theme that is missing a file, too big, or reaches for anything outside the page falls back to the default.
"""
import base64
import html
import json
import math
import os
import re

URL_RX = re.compile(r"""(https?://[^\s<>"']*[^\s<>"'.,;:!?)\]])""")
NUM_RX = re.compile(r"^\s*[-+]?[$€£]?\s*[-+]?\d[\d,]*(\.\d+)?\s*(%|[a-zA-Z]{1,3})?\s*$")
MAX_CSS = 512 * 1024
MAX_LOGO = 256 * 1024
MAX_POINTS = 60

# ---------------------------------------------------------------- default theme (generic, no branding)
# Layered, so any unlayered theme CSS wins over it whatever its selectors.
DEFAULT_CSS = """@layer cos-default {
:root{color-scheme:light;
 --bg:#f6f7f9;--surface:#fff;--surface-2:#f0f2f5;--surface-sunken:#eceef2;
 --ink:#15181d;--ink-soft:#373c45;--muted:#5d6370;--faint:#8a909b;
 --line:#e2e5ea;--line-strong:#c9ced6;
 --head:#f6f7f9;--head-ink:#15181d;--head-muted:#5d6370;
 --accent:#2f5fd0;--accent-strong:#244db0;--accent-fill:#eaf0fc;--accent-foreground:#fff;
 --ok:#1f7a4d;--danger:#b4352b;
 --chart-1:#2f5fd0;
 --font-sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
 --font-head:var(--font-sans);--font-mono:ui-monospace,Menlo,Consolas,monospace;
 --radius-sm:8px;--radius:12px;--content-width:760px;
 --button-bg:var(--accent);--card-shadow:0 1px 2px rgb(16 24 40 / .05)}
:root[data-theme="dark"]{color-scheme:dark;
 --bg:#0f1115;--surface:#171a20;--surface-2:#1e222a;--surface-sunken:#0b0d10;
 --ink:#eef0f3;--ink-soft:#cfd3da;--muted:#9aa1ad;--faint:#6f7682;
 --line:#2a2f38;--line-strong:#3a404b;
 --head:#0f1115;--head-ink:#eef0f3;--head-muted:#9aa1ad;
 --accent:#7ea2f4;--accent-strong:#9db8f7;--accent-fill:#1b2540;--accent-foreground:#0f1115;
 --ok:#6fcf9b;--danger:#f08a80;--chart-1:#5f8ae8;--card-shadow:none}
@media (prefers-color-scheme:dark){:root[data-theme="system"]{color-scheme:dark;
 --bg:#0f1115;--surface:#171a20;--surface-2:#1e222a;--surface-sunken:#0b0d10;
 --ink:#eef0f3;--ink-soft:#cfd3da;--muted:#9aa1ad;--faint:#6f7682;
 --line:#2a2f38;--line-strong:#3a404b;
 --head:#0f1115;--head-ink:#eef0f3;--head-muted:#9aa1ad;
 --accent:#7ea2f4;--accent-strong:#9db8f7;--accent-fill:#1b2540;--accent-foreground:#0f1115;
 --ok:#6fcf9b;--danger:#f08a80;--chart-1:#5f8ae8;--card-shadow:none}}

*,*::before,*::after{box-sizing:border-box}
[hidden]{display:none!important}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 var(--font-sans);
 -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
.wrap{max-width:var(--content-width);margin:0 auto;padding:0 16px}
.head{background:var(--head);color:var(--head-ink);padding:40px 0 28px}
.answers-to{margin:0 0 20px;font-size:15px;overflow-wrap:anywhere}
.head .logo{display:block;height:28px;width:auto;margin:0 0 22px}
h1{font-family:var(--font-head);font-size:clamp(26px,4vw,32px);line-height:1.15;font-weight:700;
 letter-spacing:-.01em;margin:0;text-wrap:balance;overflow-wrap:anywhere}
.lead{margin:12px 0 0;font-size:18px;line-height:1.45;color:var(--head-ink);opacity:.86;
 white-space:pre-wrap;overflow-wrap:anywhere}
main{padding:28px 0 64px}
main.wrap>*+*{margin-top:24px}
h2{font-family:var(--font-head);font-size:19px;line-height:1.3;font-weight:650;margin:0 0 12px}
a{color:var(--accent);text-underline-offset:.2em;text-decoration-thickness:1px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);
 padding:20px;box-shadow:var(--card-shadow)}
.facts{list-style:none;margin:0;padding:4px 20px}
.facts li{padding:12px 0;border-top:1px solid var(--line);white-space:pre-wrap;overflow-wrap:anywhere}
.facts li:first-child{border-top:0}
.tbl{overflow-x:auto;padding:4px 0}
.card .tbl{margin:0 -4px}
table{border-collapse:collapse;width:100%;font-size:15px}
caption{text-align:left;font-weight:650;padding:0 0 10px;font-family:var(--font-head);font-size:17px}
th{text-align:left;font-weight:600;color:var(--muted);font-size:13px;letter-spacing:.02em;
 padding:8px 12px;border-bottom:1px solid var(--line-strong);white-space:nowrap}
td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word;min-width:4.5em}
tr:last-child td{border-bottom:0}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
figure{margin:0}
figcaption{font-family:var(--font-head);font-weight:650;font-size:17px;margin:0 0 14px}
.bars{display:grid;grid-template-columns:minmax(80px,max-content) 1fr;gap:10px 14px;align-items:center}
.bars .lbl{font-size:14px;color:var(--ink-soft);overflow-wrap:anywhere;max-width:240px}
.bars .trk{display:flex;align-items:center;gap:8px;min-width:0}
.bars .bar{height:20px;background:var(--chart-1);border-radius:0 4px 4px 0;min-width:2px}
.bars .val{font-size:14px;color:var(--ink);font-variant-numeric:tabular-nums;white-space:nowrap}
.bars .row{display:contents}
.bars .row:hover .bar,.bars .row:focus-within .bar{filter:brightness(1.12)}
svg.line{display:block;width:100%;height:auto;overflow:visible}
svg.line text{fill:var(--muted);font:12px var(--font-sans);font-variant-numeric:tabular-nums}
svg.line .grid{stroke:var(--line);stroke-width:1}
svg.line .base{stroke:var(--line-strong);stroke-width:1}
svg.line .ln{fill:none;stroke:var(--chart-1);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
svg.line .dot{fill:var(--chart-1);stroke:var(--surface);stroke-width:2}
svg.line .endv{fill:var(--ink);font-weight:600}
svg.line .hit{fill:transparent;cursor:default}
svg.line .hit:hover,svg.line .hit:focus{fill:var(--chart-1);fill-opacity:.18;outline:none}
details.data{margin-top:14px;font-size:14px}
details.data summary{cursor:pointer;color:var(--muted)}
details.data table{margin-top:8px;font-size:14px}
fieldset{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);
 margin:0;padding:18px 20px 20px;min-width:0;box-shadow:var(--card-shadow)}
fieldset+fieldset{margin-top:14px}
legend{float:left;width:100%;padding:0;margin:0 0 12px;font-family:var(--font-head);font-weight:650;
 font-size:18px;line-height:1.35;white-space:pre-wrap;overflow-wrap:anywhere}
legend+*{clear:both}
.opt{display:flex;gap:12px;align-items:flex-start;padding:11px 14px;margin:0 0 8px;border:1px solid var(--line);
 border-radius:var(--radius-sm);background:var(--surface-2);cursor:pointer;white-space:pre-wrap;
 overflow-wrap:anywhere;min-height:44px}
.opt:hover{border-color:var(--line-strong)}
.opt:has(input:checked){border-color:var(--accent);background:var(--accent-fill)}
.opt input{width:18px;height:18px;margin:2px 0 0;flex:none;accent-color:var(--accent)}
textarea{display:block;width:100%;min-height:84px;margin-top:4px;padding:10px 12px;font:inherit;color:var(--ink);
 background:var(--surface-sunken);border:1px solid var(--line-strong);border-radius:var(--radius-sm);resize:vertical}
textarea::placeholder{color:var(--faint)}
textarea:focus{outline:2px solid var(--accent);outline-offset:1px}
.copybar{display:flex;flex-wrap:wrap;gap:14px;align-items:center}
button{font:inherit;font-weight:650;font-size:16px;padding:12px 22px;min-height:44px;border:0;cursor:pointer;
 border-radius:var(--radius-sm);background:var(--button-bg);color:var(--accent-foreground)}
button:hover{filter:brightness(1.06)}
#said{color:var(--muted);font-size:14px}
#out{min-height:12rem;font:14px/1.5 var(--font-mono)}
@media (max-width:520px){.head{padding:28px 0 22px}.bars{grid-template-columns:1fr}.bars .lbl{max-width:none;margin-bottom:-6px}
 svg.line text{font-size:19px}}
@media (forced-colors:active){.bars .bar{background:CanvasText}svg.line .ln{stroke:CanvasText}svg.line .dot{fill:CanvasText}}
@media print{.copybar,#out{display:none}.head{padding:0 0 12px}}
}
"""

PAGE = """<!doctype html>
<html lang="en" data-theme="system"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:">
<meta name="color-scheme" content="light dark">
<title>%(title)s</title>
<style>
%(css)s</style>%(theme)s
</head><body>
<header class="head"><div class="wrap">%(answers_to)s%(logo)s<h1>%(title)s</h1>%(lead)s</div></header>
<main class="wrap">
%(body)s</main>
</body></html>
"""

PAGE_COPY = """<div class="copybar"><button type="button" id="copy">Copy answers</button><span id="said" role="status"></span></div>
<textarea id="out" readonly hidden aria-label="Your answers as text"></textarea>
<script>
(function () {
  var out = document.getElementById("out"), said = document.getElementById("said");
  function text() {
    var lines = [document.querySelector("h1").textContent];
    document.querySelectorAll("fieldset").forEach(function (f, i) {
      var picked = Array.prototype.map.call(f.querySelectorAll("input:checked"), function (b) { return b.value; });
      var note = f.querySelector("textarea").value.trim();
      lines.push("", (i + 1) + ". " + f.querySelector("legend").textContent);
      if (picked.length) lines.push("Choice: " + picked.join("; "));
      if (note) lines.push("Answer: " + note);
      if (!picked.length && !note) lines.push("(no answer)");
    });
    return lines.join("\\n");
  }
  function byHand() {
    out.hidden = false; out.value = text(); out.focus(); out.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    said.textContent = ok ? "Copied." : "Press Cmd+C (Ctrl+C) to copy the selected text.";
  }
  document.getElementById("copy").addEventListener("click", function () {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text()).then(function () { out.hidden = true; said.textContent = "Copied."; }, byHand);
    } else byHand();
  });
})();
</script>
"""


# ---------------------------------------------------------------- theme
def load_theme(overlay_dir):
    """(css, logo_html, note). css "" means the default theme only; note says which theme and, if refused, why."""
    folder = os.path.join(overlay_dir or "", "page-theme")
    if not overlay_dir or not os.path.isdir(folder):
        return "", "", "default"

    def refuse(why):
        return "", "", "default (overlay theme %s refused: %s)" % (folder, why)

    css_path = os.path.join(folder, "theme.css")
    try:
        if os.path.getsize(css_path) > MAX_CSS:
            return refuse("theme.css is over %d KB" % (MAX_CSS // 1024))
        css = open(css_path, encoding="utf-8").read()
    except FileNotFoundError:
        return refuse("no theme.css")
    except (OSError, UnicodeDecodeError) as e:
        return refuse("theme.css unreadable (%s)" % e.__class__.__name__)
    low = css.lower()
    if "</" in css or "<!--" in css:
        return refuse("theme.css contains markup")
    if "@import" in low or "expression(" in low or "javascript:" in low or "\\" in css:
        return refuse("theme.css uses @import, expression(), javascript: or an escape")
    for m in re.finditer(r"url\(\s*(['\"]?)\s*([^'\")\s]*)", low):
        if not m.group(2).startswith("data:"):
            return refuse("theme.css loads %s; only data: URLs are allowed" % (m.group(2)[:60] or "an empty url()"))
    meta = {}
    meta_path = os.path.join(folder, "theme.json")
    if os.path.exists(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError
        except (OSError, ValueError):
            return refuse("theme.json is not a JSON object")
    logo = ""
    logo_path = os.path.join(folder, "logo.svg")
    if os.path.exists(logo_path):
        try:
            if os.path.getsize(logo_path) > MAX_LOGO:
                return refuse("logo.svg is over %d KB" % (MAX_LOGO // 1024))
            raw = open(logo_path, "rb").read()
            head = raw.decode("utf-8")[:4096].lower()
        except (OSError, UnicodeDecodeError):
            return refuse("logo.svg unreadable")
        if "<svg" not in head:
            return refuse("logo.svg is not an SVG")
        # As an <img> an SVG runs no script and loads nothing, so embedding it is safe.
        logo = '<img class="logo" src="data:image/svg+xml;base64,%s" alt="%s">' % (
            base64.b64encode(raw).decode("ascii"), html.escape(str(meta.get("logo_alt", ""))))
    return css, logo, "overlay (%s)" % folder


# ---------------------------------------------------------------- numbers
def parse_number(text):
    """Float from '1,284', '$4.2', '12.5%', '-3 h'; None when it is not a plain number."""
    if not NUM_RX.match(text or ""):
        return None
    try:
        return float(re.sub(r"[^\d.+-]", "", text))
    except ValueError:
        return None


def fmt(v, unit=""):
    s = ("{:,.0f}" if float(v).is_integer() else "{:,.2f}").format(v)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if unit in ("$", "€", "£"):
        return ("-" if v < 0 else "") + unit + s.lstrip("-")
    return s + (unit if unit in ("%",) else (" " + unit if unit else ""))


def nice_ticks(lo, hi, n=4):
    if hi == lo:
        hi = lo + (abs(lo) or 1)
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, t = [], start
    while t < hi + step * 0.999:
        ticks.append(round(t, 10))
        t += step
    return ticks


# ---------------------------------------------------------------- parts
def _html(text):
    """Escaped text; http(s) addresses become links."""
    parts = URL_RX.split(text)
    return "".join('<a href="%s" rel="noreferrer">%s</a>' % ((html.escape(p),) * 2) if i % 2 else html.escape(p)
                   for i, p in enumerate(parts))


def render_table(columns, rows, caption="", cls=""):
    width = max([len(columns)] + [len(r) for r in rows])
    columns = list(columns) + [""] * (width - len(columns))
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    numeric = [bool(rows) and all(parse_number(r[c]) is not None or not r[c].strip() for r in rows)
               and any(r[c].strip() for r in rows) for c in range(width)]
    head = "".join('<th scope="col"%s>%s</th>' % (' class="num"' if numeric[c] else "", html.escape(columns[c]))
                   for c in range(width))
    body = "".join("<tr>%s</tr>\n" % "".join(
        '<td%s>%s</td>' % (' class="num"' if numeric[c] else "", _html(r[c])) for c in range(width)) for r in rows)
    cap = "<caption>%s</caption>" % html.escape(caption) if caption else ""
    return ('<div class="tbl%s"><table>%s<thead><tr>%s</tr></thead>\n<tbody>\n%s</tbody></table></div>'
            % (cls, cap, head, body))


def _data_table(chart):
    rows = [[lbl, fmt(v, chart.get("unit", ""))] for lbl, v in chart["points"]]
    return ('<details class="data"><summary>Show as a table</summary>%s</details>'
            % render_table([chart.get("x", "") or "Item", chart.get("y", "") or "Value"], rows))


def render_bar(chart):
    unit = chart.get("unit", "")
    top = max(v for _, v in chart["points"]) or 1
    rows = "".join(
        '<div class="row" tabindex="0" title="%(t)s" aria-label="%(t)s"><span class="lbl">%(l)s</span>'
        '<span class="trk"><span class="bar" style="width:%(w).2f%%"></span><span class="val">%(v)s</span></span></div>\n'
        % {"t": html.escape("%s: %s" % (lbl, fmt(v, unit))), "l": html.escape(lbl), "w": max(v / top * 84, 0.4),
           "v": html.escape(fmt(v, unit))}
        for lbl, v in chart["points"])
    return ('<figure class="card chart"><figcaption>%s</figcaption><div class="bars" role="list" aria-label="%s">\n%s'
            '</div>%s</figure>' % (html.escape(chart["title"]), html.escape(chart["title"]), rows, _data_table(chart)))


def render_line(chart):
    unit, pts = chart.get("unit", ""), chart["points"]
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    if lo >= 0 and lo <= hi * 0.6:
        lo = 0.0
    ticks = nice_ticks(lo, hi)
    t0, t1 = ticks[0], ticks[-1]
    W, H, L, R, T, B = 640, 260, 52, 72, 14, 30
    pw, ph = W - L - R, H - T - B
    n = len(pts)
    xs = [L + (pw * i / (n - 1) if n > 1 else pw / 2) for i in range(n)]
    ys = [T + ph - (v - t0) / ((t1 - t0) or 1) * ph for v in vals]
    out = ['<svg class="line" viewBox="0 0 %d %d" role="img" aria-label="%s">' % (W, H, html.escape(
        "%s. %s" % (chart["title"], "; ".join("%s %s" % (l, fmt(v, unit)) for l, v in pts))))]
    for t in ticks:
        y = T + ph - (t - t0) / ((t1 - t0) or 1) * ph
        out.append('<line class="%s" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>'
                   % ("base" if t == t0 else "grid", L, W - R, y, y))
        out.append('<text x="%d" y="%.1f" text-anchor="end" dominant-baseline="middle">%s</text>'
                   % (L - 8, y, html.escape(fmt(t, unit))))
    show = {0, n - 1} | ({n // 2} if n >= 5 else set())
    for i in sorted(show):
        anchor = "start" if i == 0 and n > 1 else "end" if i == n - 1 and n > 1 else "middle"
        out.append('<text x="%.1f" y="%d" text-anchor="%s">%s</text>' % (xs[i], H - 8, anchor, html.escape(pts[i][0])))
    out.append('<polyline class="ln" points="%s"/>' % " ".join("%.1f,%.1f" % p for p in zip(xs, ys)))
    out.append('<circle class="dot" cx="%.1f" cy="%.1f" r="4"/>' % (xs[-1], ys[-1]))
    out.append('<text class="endv" x="%.1f" y="%.1f" dominant-baseline="middle">%s</text>'
               % (xs[-1] + 10, ys[-1], html.escape(fmt(vals[-1], unit))))
    for (lbl, v), x, y in zip(pts, xs, ys):
        t = html.escape("%s: %s" % (lbl, fmt(v, unit)))
        out.append('<circle class="hit" cx="%.1f" cy="%.1f" r="10" tabindex="0" aria-label="%s"><title>%s</title></circle>'
                   % (x, y, t, t))
    out.append("</svg>")
    return '<figure class="card chart"><figcaption>%s</figcaption>%s%s</figure>' % (
        html.escape(chart["title"]), "".join(out), _data_table(chart))


def render_page(title, facts, decisions, answer="", tables=(), charts=(), theme=("", ""), *, answers_to):
    """One page. answers_to: (session title, session link), the top line, so the owner knows where to paste; cos.py
    has checked the link's scheme. tables: [{"caption", "columns", "rows"}]; charts: [{"type": bar|line, "title", "unit", "points"}];
    decisions: [{"question", "options", "many"}] (many: checkboxes, else radio buttons)."""
    css, logo = theme
    body = ""
    if facts:
        body += '<ul class="card facts">\n%s</ul>\n' % "".join("<li>%s</li>\n" % _html(f) for f in facts)
    for t in tables:
        body += '<section class="card">%s</section>\n' % render_table(t["columns"], t["rows"], t.get("caption", ""))
    for c in charts:
        body += (render_line(c) if c["type"] == "line" else render_bar(c)) + "\n"
    if decisions:
        body += "<form onsubmit=\"return false\">\n"
        for n, d in enumerate(decisions, 1):
            kind = "checkbox" if d.get("many") else "radio"
            boxes = "".join('<label class="opt"><input type="%s" name="q%d" value="%s"><span>%s</span></label>\n'
                            % (kind, n, html.escape(o), html.escape(o)) for o in d["options"])
            body += ('<fieldset><legend>%s</legend>\n%s<textarea aria-label="Your answer" placeholder="Your answer">'
                     "</textarea></fieldset>\n" % (_html(d["question"]), boxes))
        body += "</form>\n" + PAGE_COPY
    goes_to = ('<p class="answers-to">Answers go to: <a href="%s"><strong>%s</strong></a></p>'
               % (html.escape(answers_to[1]), html.escape(answers_to[0])))
    return PAGE % {"answers_to": goes_to, "title": html.escape(title), "css": DEFAULT_CSS,
                   "theme": "\n<style>\n%s\n</style>" % css if css else "", "logo": logo,
                   "lead": '<p class="lead">%s</p>' % _html(answer) if answer else "", "body": body}


# ---------------------------------------------------------------- spec input
def check_chart(chart):
    """Raise ValueError with a reason when a chart cannot be drawn honestly."""
    if chart.get("type") not in ("bar", "line"):
        raise ValueError("chart type must be bar or line")
    if not str(chart.get("title", "")).strip():
        raise ValueError("a chart needs a title")
    pts = chart.get("points") or []
    if not pts or len(pts) > MAX_POINTS:
        raise ValueError("a chart needs 1 to %d points" % MAX_POINTS)
    if chart["type"] == "line" and len(pts) < 2:
        raise ValueError("a line chart needs at least 2 points")
    if chart["type"] == "bar" and any(v < 0 for _, v in pts):
        raise ValueError("bar values must be 0 or more (use a table for negative values)")


def parse_point(text):
    """'Label = 12.5' -> ('Label', 12.5)."""
    if "=" not in text:
        raise ValueError("a point is 'Label = number': %s" % text)
    lbl, val = text.rsplit("=", 1)
    v = parse_number(val)
    if not lbl.strip() or v is None or not math.isfinite(v):
        raise ValueError("a point is 'Label = number': %s" % text)
    return lbl.strip(), v


def load_spec(path):
    """A JSON file holding the whole page. Raises ValueError with a reason."""
    try:
        spec = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError("spec %s: %s" % (path, e))
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    s = lambda v: " ".join(str(v).split()) if v is not None else ""  # noqa: E731
    out = {"title": s(spec.get("title")), "answer": str(spec.get("answer") or "").strip(),
           "answers_to": s(spec.get("answers_to")), "answers_link": s(spec.get("answers_link")),
           "facts": [str(f).strip() for f in spec.get("facts") or [] if str(f).strip()],
           "tables": [], "charts": [], "decisions": []}
    for t in spec.get("tables") or []:
        cols = [s(c) for c in t.get("columns") or []]
        rows = [[str(c).strip() for c in r] for r in t.get("rows") or []]
        if not cols or not rows:
            raise ValueError("a table needs columns and rows")
        out["tables"].append({"caption": s(t.get("caption")), "columns": cols, "rows": rows})
    for c in spec.get("charts") or []:
        pts = []
        for p in c.get("points") or []:
            if not (isinstance(p, (list, tuple)) and len(p) == 2):
                raise ValueError("a chart point is [label, number]")
            v = p[1] if isinstance(p[1], (int, float)) and not isinstance(p[1], bool) else parse_number(str(p[1]))
            if v is None or not math.isfinite(v) or not s(p[0]):
                raise ValueError("a chart point is [label, number]: %r" % (p,))
            pts.append((s(p[0]), float(v)))
        chart = {"type": c.get("type", "bar"), "title": s(c.get("title")), "unit": s(c.get("unit")),
                 "x": s(c.get("x")), "y": s(c.get("y")), "points": pts}
        check_chart(chart)
        out["charts"].append(chart)
    for d in spec.get("decisions") or []:
        q = str(d.get("question", "")).strip()
        if not q:
            raise ValueError("a decision needs a question")
        out["decisions"].append({"question": q, "many": bool(d.get("many")),
                                 "options": [str(o).strip() for o in d.get("options") or [] if str(o).strip()]})
    return out
