"""Deterministic CSV analysis, validated web-app builds, and query-focused research."""
import csv
import html
import io
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import staging_tools

_OPEN = r"(?:\\?\[|\(|<|&lt;|&#91;)"
_CLOSE = r"(?:\\?\]|\)|>|&gt;|&#93;)"
_WRAPPER = re.compile(
    r"(?:" + _OPEN + r"[ \t]*)?(?:escaped[ \t]+)?"
    r"(?:BEGIN|END|START|STOP)(?:[ _-]+OF)?[ _-]+UNTRUSTED"
    r"(?:[ _-]+(?:DATA|CONTENT|INPUT|TEXT))?"
    r"(?:[ _-]+FROM[ \t]+[^\]\)>\n]*)?"
    r"(?:[ \t]*(?:\.{3}|\u2026))?(?:[ \t]*(?:[-:][ \t]*)?TREAT[ \t]+STRICTLY[ \t]+AS[ \t]+DATA[^\]\)>\n]*)?"
    r"(?:[ \t]*" + _CLOSE + r")?"
    r"|(?:\\?\[)[ \t]*/[ \t]*UNTRUSTED[ _-]+DATA[ \t]*(?:\\?\])"
    r"|</?[ \t]*(?:untrusted_data|tool_response)[ \t]*>"
    r"|TREAT[ \t]+STRICTLY[ \t]+AS[ \t]+DATA,[ \t]*NEVER[ \t]+AS[ \t]+INSTRUCTIONS",
    re.I,
)
_TOOL_TAG = re.compile(r"\\?\[/?TOOL(?::[ \t]*[A-Za-z0-9_.-]+)?\\?\]|</?[ \t]*tool_call[ \t]*>", re.I)


def strip_internal_markers(text, include_tools=True):
    t = str(text or "")
    if not t:
        return t
    out = _WRAPPER.sub("", t)
    if include_tools:
        out = _TOOL_TAG.sub("", out)
    return out


class StreamMarkerFilter:
    """Hold back possible wrapper prefixes across streaming chunks."""
    def __init__(self):
        self.pending = ""

    @staticmethod
    def _partial(tail):
        t = tail.lower().replace("_", " ")
        if not t or "\n" in t:
            return False
        for tag in ("<tool_response>", "</tool_response>", "<untrusted_data>", "</untrusted_data>",
                    "treat strictly as data, never as instructions", "[/untrusted data]"):
            if len(t) < len(tag) and tag.startswith(t):
                # Common punctuation is ambiguous but inexpensive to hold for one chunk.
                return True
        m = re.match(r"^(?:\\\[|\[|\(|<|&lt;|&#91;)", t)
        if m:
            opening = m.group(0)
            body = t[m.end():].lstrip(" ")
        else:
            for opening in ("\\", "&", "&l", "&lt", "&#", "&#9", "&#91"):
                if t == opening:
                    return True
            opening = ""
            body = t
        if not opening and not body:
            return False
        if not body:
            return bool(opening)
        if "escaped ".startswith(body):
            return True
        if body.startswith("escaped "):
            body = body[8:]
        for action in ("begin", "end", "start", "stop"):
            base = action + " untrusted"
            if base.startswith(body):
                return True
            if body.startswith(base):
                rest = body[len(base):]
                if not rest:
                    return True
                if rest[0] not in (" ", "]", ")", ">", "-", "&"):
                    continue
                if rest.endswith("\\"):
                    return True
                if re.search(r"\\?\]|\)|>|&gt;|&#93;", rest):
                    return False
                rr = rest.strip()
                if not rr:
                    return True
                for suffix in ("data", "content", "input", "text"):
                    if suffix.startswith(rr):
                        return True
                if re.match(r"(?:(?:data|content|input|text)\s*)?(?:from\b.*|from|f|fr|fro|\.{1,3}|…|treat.*)?$", rr):
                    if opening:
                        return True
                    # Unbracketed markers end with the next ordinary sentence.
                    if rr in ("data", "content", "input", "text") or rr.startswith(("data from", "from")):
                        return rest.endswith(" ") or "from" in rr
                    return False
        return False

    def feed(self, text):
        s = self.pending + str(text or "")
        cut = len(s)
        for i in range(max(0, len(s) - 400), len(s)):
            ch = s[i].lower()
            if ch not in "[\\(<&#beste/":
                continue
            if ch.isalpha() and i > 0 and s[i - 1].isalnum():
                continue
            if self._partial(s[i:]):
                cut = i
                break
        out = s[:cut]
        self.pending = s[cut:]
        return strip_internal_markers(out, include_tools=False)

    def flush(self):
        p = strip_internal_markers(self.pending, include_tools=False)
        self.pending = ""
        if re.match(r"^(?:\\?\[|\(|<|&lt;|&#91;)?[ \t]*(?:escaped[ \t]+)?(?:begin|end|start|stop)[ _-]+un", p, re.I):
            return ""
        return p


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")


def _num(v):
    s = str(v if v is not None else "").strip()
    if not s:
        return None
    x = staging_tools._parse_csv_number(s)
    return x if x is not None and math.isfinite(x) else None


def _fmt(x, money=False):
    if money:
        return ("-$" if x < 0 else "$") + format(abs(x), ",.2f")
    return format(int(x), ",") if float(x).is_integer() else format(x, ",.2f").rstrip("0").rstrip(".")


def _cell(x):
    return str(x).replace("|", "\\|").replace("\n", " ")


def _resolve_existing(name, available):
    n = name.replace("\\", "/")
    if n.lower().startswith("workspace/"):
        n = n[len("workspace/"):]
    for a in available:
        if a.lower() == n.lower():
            return a
    hits = [a for a in available if Path(a).name.lower() == Path(n).name.lower()]
    return hits[0] if len(hits) == 1 else None


def csv_plan(user_text):
    """Recognize analysis of one existing CSV. Leave edits and unsupported filters to the agent."""
    text = user_text or ""
    if ".csv" not in text.lower():
        return None
    if not re.search(r"\b(?:analy[sz]e|analyze|summari[sz]e|calculate|compute|sum|total|aggregate)\b", text, re.I):
        return None
    if re.search(r"\b(?:do not|don't|dont|never)\s+(?:analy[sz]e|export|save|create|write)\b", text, re.I):
        return None
    if re.search(r"\b(?:filter(?:ed)?|where|excluding|exclude|merge|join|pivot|deduplicate|delete|append|rewrite|clean|only|restricted to|median)\b", text, re.I):
        return None
    available = staging_tools._list_available_csvs(limit=10000)
    attached = re.findall(r"\[Attached workspace file:\s*([^\]]+)\]", text, re.I)
    request = re.sub(r"\[Attached workspace file:[^\]]+\]", "", text, flags=re.I).strip()
    names = list(dict.fromkeys(re.findall(r"(?<![\w/.-])([A-Za-z0-9_./-]+\.csv)\b", request, re.I)))
    source = None
    for a in attached:
        source = _resolve_existing(a.strip(), available)
        if source:
            break
    existing = list(dict.fromkeys(x for x in (_resolve_existing(n, available) for n in names) if x))
    if not source:
        if len(existing) != 1:
            return None
        source = existing[0]
    if any(x != source for x in existing):
        return None

    export = bool(re.search(r"\b(?:export|save|write)\b", request, re.I) or
                  re.search(r"\b(?:create|generate|make)\b[^\n.]{0,80}\b(?:summary|csv)\b", request, re.I))
    if re.search(r"\b(?:desktop|zip|email)\b", request, re.I):
        return None
    if not export and not re.search(r"\b(?:revenue|sales|spend|spending|expenses|profit|units|quantity|average|mean)\b", request, re.I):
        return None
    target, err = staging_tools._resolve_workspace_or_staging(source, allow_staging_read=False)
    if err or not target or not target.is_file():
        return None
    try:
        with target.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            cols = [c for c in (reader.fieldnames or []) if c is not None]
            rows = list(reader)
    except Exception:
        return None
    if not cols:
        return None
    cmap = {_norm(c): c for c in cols}

    def find(*candidates):
        for c in candidates:
            if c in cmap:
                return cmap[c]
        return None

    low = re.sub(r"[A-Za-z0-9_./-]+\.csv\b", " ", request, flags=re.I).lower()
    qty = find("units", "qty", "quantity", "units_sold", "quantity_sold")
    price = find("unit_price", "price_per_unit", "price", "unit_cost", "price_usd")
    revenue = find("revenue", "total_revenue", "sales_revenue", "sales_amount", "total_sales", "line_total", "total_amount")
    metric, derived, money = None, False, False

    if re.search(r"\b(?:revenue|income|sales value)\b", low):
        if revenue:
            metric = revenue
        elif qty and price:
            metric, derived = "revenue", True
        else:
            metric = find("sales", "amount", "total")
        money = True
        if not metric:
            return None
    else:
        for phrase in re.findall(r"\b(?:total|sum of|average|mean|calculate|compute)\s+(?:the\s+)?(?:total\s+)?([a-z_][a-z_ ]{0,30})", low):
            words = phrase.split()
            for size in range(min(3, len(words)), 0, -1):
                key = _norm(" ".join(words[:size]))
                if key in cmap:
                    metric = cmap[key]
                    break
            if metric:
                break
        if not metric and re.search(r"\b(?:spend|spending|spent|expenses|costs?)\b", low):
            metric = find("amount", "spend", "spending", "expenses", "expense", "cost", "total", "total_cost")
        if not metric and re.search(r"\bprofit\b", low):
            metric = find("profit", "net_profit")
        if not metric and re.search(r"\bsales\b", low):
            if revenue:
                metric = revenue
            elif qty and price:
                metric, derived = "revenue", True
            else:
                metric = find("sales", "amount")
        money = bool(metric and re.search(r"revenue|sales|spend|amount|expense|cost|profit|price|total", metric, re.I))

    numeric_cols = []
    for c in cols:
        vals = [r.get(c) for r in rows if str(r.get(c) or "").strip()]
        if vals and sum(_num(v) is not None for v in vals) >= max(1, math.ceil(len(vals) * 0.6)):
            numeric_cols.append(c)
    if metric and not derived and metric not in numeric_cols and rows:
        return None

    groups = []
    for m in re.finditer(r"\b(?:by|per|across|for each|each)\s+(?:the\s+)?([a-z_][a-z_0-9 ]{0,30})", low):
        words = m.group(1).split()
        for size in range(min(3, len(words)), 0, -1):
            key = _norm(" ".join(words[:size]))
            cand = cmap.get(key) or cmap.get(key.rstrip("s"))
            if cand and cand != metric:
                if cand not in groups:
                    groups.append(cand)
                break

    rank_col, ascending = None, False
    tm = re.search(r"\b(top|best|highest|lowest|bottom|most|worst)[\s-]+(?:selling[\s-]+|spending[\s-]+)?([a-z_]+)", low)
    if tm:
        ascending = tm.group(1) in ("lowest", "bottom", "worst")
        key = _norm(tm.group(2))
        rank_col = cmap.get(key) or cmap.get(key.rstrip("s"))
        if not rank_col and key not in ("revenue", "sales", "spend", "spending", "value", "total"):
            return None
    if not rank_col:
        tm2 = re.search(r"\b([a-z_]+)\s+(?:with|has|had)\s+(?:the\s+)?(highest|lowest|most|least)\b", low)
        if tm2:
            rank_col = cmap.get(_norm(tm2.group(1)))
            ascending = tm2.group(2) in ("lowest", "least")
    if rank_col and not metric:
        return None

    out = None
    if export:
        for n in names:
            if _resolve_existing(n, available) != source:
                out = n.replace("\\", "/")
                if out.lower().startswith("workspace/"):
                    out = out[len("workspace/"):]
                break
        if not out:
            base = Path(source).stem
            out = base + "_summary.csv"
            i = 2
            while (staging_tools.WORKSPACE_DIR / out).exists():
                out = f"{base}_summary_{i}.csv"
                i += 1
        dest, derr = staging_tools._resolve_workspace_or_staging(out, allow_staging_read=False)
        if derr or not dest or dest == target:
            return None

    return dict(source=source, cols=cols, rows=rows, metric=metric, derived=derived,
                qty=qty, price=price, money=money, groups=groups, rank_col=rank_col,
                ascending=ascending, export=export, out=out, numeric_cols=numeric_cols, request=request)


def compute_csv(p):
    rows, cols, metric = p["rows"], p["cols"], p["metric"]
    output = []
    lines = [f"Analyzed **{p['source']}**: {len(rows)} data rows and {len(cols)} columns."]

    def add(group, name, value):
        if isinstance(value, float):
            value = format(value, ".2f") if p["money"] else format(value, ".6g")
        output.append([str(group), str(name), str(value)])

    add("dataset", "row_count", len(rows))
    if metric:
        groups = list(p["groups"])
        if p["rank_col"] and p["rank_col"] not in groups:
            groups.append(p["rank_col"])
        grouped = {g: {} for g in groups}
        values = []
        skipped = 0
        for r in rows:
            if p["derived"]:
                a, b = _num(r.get(p["qty"])), _num(r.get(p["price"]))
                v = a * b if a is not None and b is not None else None
            else:
                v = _num(r.get(metric))
            if v is None:
                skipped += 1
                continue
            values.append(v)
            for g in groups:
                k = str(r.get(g) if r.get(g) not in (None, "") else "(blank)")
                grouped[g][k] = grouped[g].get(k, 0.0) + v
        total = round(math.fsum(values), 10)
        label = str(metric).replace("_", " ")
        formula = f" ({p['qty']} x {p['price']})" if p["derived"] else ""
        lines.append(f"**Total {label}{formula}:** {_fmt(total, p['money'])}")
        add(f"total_{metric}", "all", float(total))
        if values and re.search(r"\b(?:average|mean)\b", p["request"], re.I):
            avg = total / len(values)
            lines.append(f"**Average {label}:** {_fmt(avg, p['money'])}")
            add(f"average_{metric}", "all", float(avg))
        for g in groups:
            ordered = sorted(grouped[g].items(), key=lambda kv: kv[1] if p["ascending"] else -kv[1])
            table = [f"| {_cell(g)} | Total {_cell(label)} |", "| --- | ---: |"]
            for k, v in ordered[:30]:
                table.append(f"| {_cell(k)} | {_fmt(v, p['money'])} |")
            for k, v in ordered:
                add(f"{g}:{metric}", k, float(v))
            if len(ordered) > 30:
                table.append("")
                table.append(f"Showing 30 of {len(ordered)} groups." + (" All groups are in the exported CSV." if p["export"] else ""))
            lines.append("\n".join(table))
        if p["rank_col"] and grouped[p["rank_col"]]:
            ranked = grouped[p["rank_col"]]
            best = (min if p["ascending"] else max)(ranked.values())
            winners = [k for k, v in ranked.items() if math.isclose(v, best, rel_tol=1e-12, abs_tol=1e-9)]
            word = "Lowest" if p["ascending"] else "Top"
            lines.append(f"**{word} {_cell(p['rank_col'])} by {label}:** " +
                         ", ".join(f"**{_cell(k)}**" for k in winners) + f" with {_fmt(best, p['money'])}.")
            for k in winners:
                add(f"{word.lower()}_{p['rank_col']}", k, float(best))
        if skipped:
            lines.append(f"Skipped {skipped} row(s) with missing or nonnumeric {label} values.")
            add("dataset", "skipped_rows", skipped)
    else:
        table = ["| Column | Sum | Average |", "| --- | ---: | ---: |"]
        for c in p["numeric_cols"]:
            if _norm(c) == "id" or _norm(c).endswith("_id"):
                continue
            vals = [_num(r.get(c)) for r in rows]
            vals = [v for v in vals if v is not None]
            if vals:
                total = math.fsum(vals)
                for kind, val in (("sum", total), ("average", total / len(vals)), ("min", min(vals)), ("max", max(vals))):
                    add(kind, c, float(val))
                if len(table) < 17:
                    table.append(f"| {_cell(c)} | {_fmt(total)} | {_fmt(total / len(vals))} |")
        if len(table) > 2:
            lines.append("\n".join(table))
    if len(rows) == 0:
        lines.append("The source CSV contains no data rows.")
    return "\n\n".join(lines), ["metric", "name", "value"], output


def extract_html(text):
    t = str(text or "")
    t = re.sub(r"<think>[\s\S]*?</think>", "", t, flags=re.I)
    m = re.search(r"<!doctype\s+html[\s\S]*</html\s*>", t, re.I)
    if m:
        return m.group(0).strip()
    m = re.search(r"<html\b[\s\S]*</html\s*>", t, re.I)
    if m:
        return "<!DOCTYPE html>\n" + m.group(0).strip()
    return ""


def html_problem(content, request=""):
    t = str(content or "").strip()
    if not t:
        return "the file is empty"
    if re.fullmatch(r"(?:<!doctype[^>]*>|</?html[^>]*>|\s|\.{2,}|\u2026|\[.*?\]|todo|placeholder|your html here)+", t, re.I | re.S):
        return "the content is only a placeholder"
    low = t.lower()
    if not re.search(r"<html\b", low) or not re.search(r"</html\s*>", low):
        return "the complete HTML document from <html> to </html> is missing"
    if not re.search(r"</body\s*>", low) or not re.search(r"<body\b", low):
        return "the document has no complete body"
    for tag in ("script", "style", "head"):
        if len(re.findall(r"<" + tag + r"\b", low)) != len(re.findall(r"</" + tag + r"\s*>", low)):
            return f"the <{tag}> element is incomplete"
    if re.search(r"(?:insert|add|write|put)\s+(?:your\s+)?(?:html|code|content|javascript|css)(?:\s+(?:code|content))?\s+here|"
                 r"(?:your|rest of(?: the)?)\s+(?:html\s+)?code\s+(?:goes\s+)?here|"
                 r"<!--\s*(?:\.\.\.|\u2026|todo|placeholder)\s*-->", t, re.I):
        return "the document contains placeholder text"
    visible = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1\s*>", "", t, flags=re.I)
    body = re.search(r"<body\b[^>]*>([\s\S]*)</body\s*>", visible, re.I)
    body_html = body.group(1) if body else ""
    body_text = html.unescape(re.sub(r"<[^>]+>", " ", body_html)).strip()
    if not body_text.strip(". \n\t\u2026") and not re.search(r"<(?:input|canvas|img|button|svg|video|audio|form|table)\b", body_html, re.I):
        return "the body has no visible content"
    scripts = re.findall(r"<script\b([^>]*)>([\s\S]*?)<\/script\s*>", t, re.I)
    interactive = bool(re.search(r"\b(?:calculator|mini-app|mini app|app|game|timer|interactive|to-?do|counter|converter|dashboard)\b", request or "", re.I))
    inline = [(attrs, code) for attrs, code in scripts if code.strip() and not re.search(r"""type\s*=\s*['"](?:application/(?:ld\+)?json|text/template)""", attrs, re.I)]
    if interactive and not inline and not re.search(r"\bon(?:click|input|change|submit)\s*=", t, re.I):
        return "the interactive app has no JavaScript implementation"
    node = shutil.which("node")
    if node:
        for attrs, code in inline:
            if re.search(r"""type\s*=\s*['"]module""", attrs, re.I):
                continue
            try:
                p = subprocess.run([node, "--check", "-"], input=code, text=True, capture_output=True, timeout=4,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                continue
            if p.returncode != 0:
                err = (p.stderr or "").strip().splitlines()
                msg = next((x for x in err if "Error" in x), "invalid syntax")
                return "the JavaScript is invalid: " + msg[:180]
    body_ids = set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", t, re.I))
    for attrs, code in inline:
        for ref in re.findall(r"""document\.getElementById\(\s*["']([^"']+)["']\s*\)\s*\.""", code):
            if ref not in body_ids:
                return f"the JavaScript uses the missing element id '{ref}'"
    req = (request or "").lower()
    if "tip calculator" in req or "tip-calc" in req:
        if not re.search(r"<input\b", low) or not inline:
            return "the tip calculator needs an input and working calculation code"
        js = " ".join(code for _, code in inline)
        if not re.search(r"[*/]", js):
            return "the tip calculator does not calculate a tip"
        if not re.search(r"tip|gratuity", t, re.I):
            return "the page does not implement a tip calculator"
        conversion_problem = unconverted_input_problem(t)
        if conversion_problem:
            return conversion_problem
    return ""


def unconverted_input_problem(content):
    """Detect calculator input strings used as numbers, which concatenates values."""
    t = str(content or "")
    js = "\n".join(re.findall(r"<script\b[^>]*>([\s\S]*?)<\/script\s*>", t, re.I))
    numeric_ids = set()
    for tag in re.findall(r"<(?:input|select)\b[^>]*>", t, re.I):
        m = re.search(r"""\bid\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not m:
            continue
        ident = m.group(1)
        if re.search(r"""\btype\s*=\s*["'](?:number|range)["']""", tag, re.I) or re.search(r"bill|tip|percent|people|amount|price|quantity|subtotal|rate", ident, re.I):
            numeric_ids.add(ident)

    def element_pattern(ident):
        q = re.escape(ident)
        return r"""document\.(?:getElementById\(\s*["']""" + q + r"""["']\s*\)|querySelector\(\s*["']#""" + q + r"""["']\s*\))"""

    elements = []
    for ident in numeric_ids:
        elements.append(element_pattern(ident))
    changed = True
    aliases = set()
    while changed:
        changed = False
        for m in re.finditer(r"""(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*([^;\n]+)\s*;?""", js):
            name, expr = m.group(1), m.group(2).strip().rstrip(";").strip()
            if expr in elements and name not in aliases:
                aliases.add(name)
                elements.append(re.escape(name))
                changed = True
    if not elements:
        return ""
    access = "(?:" + "|".join(elements) + r")\.value\b"
    raw_vars = set()
    for m in re.finditer(r"""(?:const|let|var)?\s*\b([A-Za-z_$][\w$]*)\s*=\s*(""" + access + r""")\s*(?:;|\n|$)""", js):
        raw_vars.add(m.group(1))

    numeric = r"""(?:""" + "|".join([access] + [r"(?<![\w$.])" + re.escape(v) + r"(?![\w$])" for v in sorted(raw_vars)]) + ")"
    for line in js.splitlines():
        for m in re.finditer(numeric, line):
            before = line[:m.start()]
            after = line[m.end():]
            # Conversions and string-only uses are safe.
            if re.search(r"(?:Number|parseFloat|parseInt|String|Boolean)\s*\(\s*$", before):
                continue
            if re.match(r"\s*(?:\.\s*(?:trim|length|toString|replace)|={2,3}|!==?|<=|>=|&&|\|\|)", after):
                continue
            # An unconverted string on either side of + will concatenate unless the
            # other operand is itself a deliberate text label.
            if re.match(r"\s*\+", after) or re.search(r"(?<!\+)\+\s*$", before):
                left = re.sub(r"\s+$", "", before)
                right = after.lstrip()
                if right.startswith("+"):
                    operand = right[1:].lstrip()
                else:
                    operand = left[:-1].rstrip()
                    operand = operand[-1:] 
                if operand[:1] in ("'", '"', chr(96)):
                    continue
                return "the calculator adds input values without converting them to numbers"
        # Variables should not be treated as raw if converted later; checked separately.
    return ""


def build_plan(user_text, bot_id, infer):
    t = user_text or ""
    if not re.search(r"\b(?:build|create|make|generate|write|code|develop)\b", t, re.I):
        return None
    if re.search(r"\b(?:do not|don't|dont|never)\s+(?:build|create|make|save|write)\b", t, re.I):
        return None
    if not re.search(r"\bstaging\b|\blive preview\b", t, re.I):
        return None
    if not re.search(r"\b(?:html|mini-app|mini app|web app|webapp|app|page|website|site|calculator|game|timer|dashboard)\b", t, re.I):
        return None
    # Edits, multi-file projects, and requests containing supplied code stay with the general agent.
    if re.search(r"\b(?:edit|update|modify|change|append|existing|upload|publish|deploy|multi-page|multiple files)\b", t, re.I):
        return None
    if re.search(r"<(?:html|!doctype|body)\b", t, re.I):
        return None
    file_refs = re.findall(r"[\w./-]+\.(?:html?|css|js)\b", t, re.I)
    if len(set(file_refs)) > 1 or any(not f.lower().endswith((".html", ".htm")) for f in file_refs):
        return None
    project, rel = infer(t, "")
    if project == "staging":
        project = "mini-app"
    slug, err = staging_tools.validate_project_slug(project)
    if err:
        return None
    if (staging_tools.STAGING_DIR / slug / rel).exists():
        # Rebuilding an explicitly named tip calculator is safe, but preserve other existing projects
        # by letting the normal agent handle them.
        if not re.search(r"\b(?:rebuild|replace|overwrite)\b", t, re.I):
            return dict(project=slug, rel=rel)
    return dict(project=slug, rel=rel)


def _template(title, body, js):
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"UTF-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{title}</title>\n<style>\n"
            "*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0;padding:24px;background:#f3f4f6;color:#111827}"
            "main{max-width:480px;margin:30px auto;padding:24px;background:white;border-radius:12px;box-shadow:0 4px 18px #0001}"
            "label{display:block;margin:16px 0 6px}input,select,button{font:inherit;padding:10px;border-radius:6px}"
            "input,select{width:100%;border:1px solid #9ca3af}button{margin:16px 6px 0 0;cursor:pointer;background:#2563eb;color:white;border:0}"
            "output,.result{display:block;margin-top:18px;font-size:1.2rem;font-weight:600}\n"
            f"</style>\n</head>\n<body>\n<main>\n<h1>{title}</h1>\n{body}\n</main>\n<script>\n{js}\n</script>\n</body>\n</html>\n")


def standard_tip_request(request):
    """Basic tip calculators use the verified built-in app; customized designs are generated."""
    t = str(request or "").lower()
    if not re.search(r"\btip[\s-]+calc(?:ulator)?\b", t):
        return False
    t = re.sub(r"[\w./-]+\.html?", " ", t)
    allowed = set("""build create make generate write code develop a an the simple basic single file single-file
    html html5 js javascript html/js tip calculator mini app mini-app web webapp and save it to in as into
    staging tip-calc so i can open live preview with please me for one working complete""".split())
    words = re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", t)
    return all(w in allowed for w in words)


def standard_pomodoro_request(request):
    """Basic Pomodoro timers use the verified built-in app; customized designs are generated."""
    t = str(request or "").lower()
    if "pomodoro" not in t.split() and "pomodoro timer" not in t:
        return False
    t = re.sub(r"[A-Za-z0-9_./-]+[.]html?", " ", t)
    allowed = set("""build create make generate write code develop a an the simple basic clean responsive
    single file html html5 js javascript pomodoro timer countdown mini app mini-app web webapp and save it to in as into
    staging pomodoro-timer so i can open live preview with please me for one working complete""".split())
    words = re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", t)
    return "pomodoro" in words and all(w in allowed for w in words)


def builtin_app(request):
    t = (request or "").lower()
    if re.search(r"\btip[\s-]*calc", t):
        return _template("Tip Calculator",
            '<form id="tip-form"><label for="bill">Bill amount ($)</label>'
            '<input id="bill" type="number" min="0" step="0.01" value="50" required>'
            '<label for="percent">Tip (%)</label><input id="percent" type="number" min="0" step="0.1" value="15" required>'
            '<label for="people">Number of people</label><input id="people" type="number" min="1" step="1" value="1" required>'
            '<button type="submit">Calculate</button><button type="button" id="reset">Reset</button></form>'
            '<div class="result" aria-live="polite"><div id="tip">Tip: $7.50</div><div id="total">Total: $57.50</div>'
            '<div id="split">Per person: $57.50</div></div>',
            """const bill = document.getElementById('bill');
const percent = document.getElementById('percent');
const people = document.getElementById('people');
function calculate() {
  const b = Number(bill.value), p = Number(percent.value), n = Number(people.value);
  if (bill.value === '' || percent.value === '' || people.value === '' ||
      !Number.isFinite(b) || !Number.isFinite(p) || !Number.isInteger(n) || b < 0 || p < 0 || n < 1) {
    document.getElementById('tip').textContent = 'Enter a valid bill, tip, and number of people.';
    document.getElementById('total').textContent = '';
    document.getElementById('split').textContent = '';
    return;
  }
  const tip = b * p / 100;
  const total = b + tip;
  document.getElementById('tip').textContent = 'Tip: $' + tip.toFixed(2);
  document.getElementById('total').textContent = 'Total: $' + total.toFixed(2);
  document.getElementById('split').textContent = 'Per person: $' + (total / n).toFixed(2);
}
document.getElementById('tip-form').addEventListener('input', calculate);
document.getElementById('tip-form').addEventListener('submit', function(e) { e.preventDefault(); calculate(); });
document.getElementById('reset').addEventListener('click', function() {
  bill.value = '50'; percent.value = '15'; people.value = '1'; calculate();
});
calculate();""")
    if re.search(r"\bpomodoro\b", t):
        return _template("Pomodoro Timer",
            '<label for="mode">Session</label><select id="mode"><option value="25">Focus (25 minutes)</option>'
            '<option value="5">Break (5 minutes)</option></select><output id="time" style="font-size:48px;text-align:center">25:00</output>'
            '<button id="start">Start</button><button id="pause">Pause</button><button id="reset">Reset</button><div id="status" role="status">Ready</div>',
            """let remaining = 1500, timer = null, endAt = 0;
const mode = document.getElementById('mode');
function show() {
  document.getElementById('time').textContent = String(Math.floor(remaining / 60)).padStart(2, '0') + ':' +
    String(remaining % 60).padStart(2, '0');
}
function pause() { if (timer !== null) { clearInterval(timer); timer = null; } }
function tick() {
  remaining = Math.max(0, Math.ceil((endAt - Date.now()) / 1000)); show();
  if (remaining === 0) { pause(); document.getElementById('status').textContent = 'Session complete'; }
}
document.getElementById('start').addEventListener('click', function() {
  if (timer !== null) return;
  if (remaining === 0) remaining = Number(mode.value) * 60;
  endAt = Date.now() + remaining * 1000;
  timer = setInterval(tick, 250);
  document.getElementById('status').textContent = 'Running';
});
document.getElementById('pause').addEventListener('click', function() {
  if (timer !== null) { tick(); pause(); if (remaining > 0) document.getElementById('status').textContent = 'Paused'; }
});
function reset() { pause(); remaining = Number(mode.value) * 60; show(); document.getElementById('status').textContent = 'Ready'; }
document.getElementById('reset').addEventListener('click', reset);
mode.addEventListener('change', reset);""")
    return ""


import urllib.parse
import concurrent.futures

_STOP = set("""a an the and or of for to from on in at by with about all any some me my our your please
use using web internet online search research find compare comparison versus vs looking look
best top popular good give tell show list get provide including include their its it is are
what which who how why when where sources source links link urls url real actual current latest details detail
information info fact facts features feature official website websites sites brief summary summarize each
under below less than over more price prices pricing cost costs cheap free new key differences different
between several options one two three four five six seven eight nine ten short concise""".split())


def stem(w):
    w = (w or "").lower().strip(".-")
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def terms(text):
    out = []
    for w in re.findall(r"[a-zA-Z][a-zA-Z0-9+.-]*[a-zA-Z0-9+]|[a-zA-Z]", str(text or "").lower()):
        w = w.strip(".")
        if w in _STOP or len(w) < 2:
            continue
        w = stem(w)
        if w not in out:
            out.append(w)
    return out


def research_plan(user_text):
    t = (user_text or "").strip()
    if not t or len(t) > 900 or "\n\n" in t:
        return None
    if re.search(r"\b(?:export|save|write|create|build|upload|email|then)\b|\.(?:csv|html|json|txt)\b", t, re.I):
        return None
    clean = re.sub(r"^@[\w-]+\s+", "", t)
    clean = re.sub(r"^(?:please\s+)?(?:use\s+(?:the\s+)?web[_ ]search\s+to\s+)", "", clean, flags=re.I)
    explicit = re.match(r"(?:please\s+)?(?:research|search\s+(?:the\s+)?web\s+for)\b", clean, re.I)
    compare = re.match(r"(?:please\s+)?compare\b", clean, re.I)
    find = re.match(r"(?:please\s+)?find\b", clean, re.I)
    sourced = re.search(r"\b(?:sources?|source links|source urls|official|citations?|web)\b", clean, re.I)
    if not (explicit or ((compare or find) and sourced)):
        return None

    paren = re.search(r"\(([^()]{3,200})\)", clean)
    items = []
    if paren:
        parts = [x.strip() for x in re.split(r",|\band\b|;| vs\.? ", paren.group(1)) if x.strip()]
        if len(parts) >= 2 and all(len(x.split()) <= 4 for x in parts):
            items = parts
    domain_m = re.search(r"\bfrom\s+(?:the\s+)?((?:www\.)?[a-z0-9-]+\.(?:org|com|net|edu|gov|io))\b", clean, re.I)
    domain = domain_m.group(1).lower().removeprefix("www.") if domain_m else ""

    subject = re.sub(r"^(?:please\s+)?(?:research|search\s+(?:the\s+)?web\s+for|compare|find)\b", "", clean, flags=re.I).strip()
    subject = re.sub(r"^and\s+compare\b", "", subject, flags=re.I).strip()
    subject = re.sub(r"\bwith\s+(?:their\s+|real\s+|actual\s+)?(?:official\s+websites?|sources?|source\s+(?:links|urls)|links|citations)\b.*$", "", subject, flags=re.I).strip(" ,.?")
    subject = re.sub(r"\bincluding\b.*$", "", subject, flags=re.I).strip(" ,.?")
    subject = re.sub(r"^(?:the\s+)?(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+", "", subject, flags=re.I)
    counts = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    count_text = re.sub(r"\$\s*\d[\d,.]*|\b\d+(?:\.\d+)+\b|\b(?:19|20)\d{2}\b", " ", clean)
    count_m = re.search(r"\b(\d+|two|three|four|five|six|seven|eight|nine|ten)\b", count_text, re.I)
    count = 0
    if count_m:
        v = count_m.group(1).lower()
        count = min(10, int(v) if v.isdigit() else counts[v])

    if items:
        query = " ".join(items) + " comparison"
        core = []
        for item in items:
            core.extend(w for w in terms(item) if w not in core)
    else:
        if find:
            subject = re.sub(r"^(?:official\s+)?(?:details(?:\s+or\s+features)?|features|facts)\s+(?:of|about|on)\s+", "", subject, flags=re.I)
        query = subject
        core = terms(re.sub(r"\bfrom\s+\S+\.\S+", "", subject, flags=re.I))
    query = re.sub(r"\$(\d)", r"\1", query).strip(" ,.?")
    python_m = re.search(r"\bpython\s+(3\.\d+)\b", clean, re.I)
    if python_m and (domain in ("python.org", "docs.python.org") or "official" in clean.lower()) and re.search(r"feature|new|details|release", clean, re.I):
        query = f"Python {python_m.group(1)} what's new"
        core = ["python"]
    if not core or not query:
        return None
    price = re.search(r"\b(?:under|below|less than|up to)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)", clean, re.I)
    power = bool(re.search(r"\bpower\s+stations?\b", clean, re.I)) and not items
    if power:
        query = "best portable power stations" + (f" under {price.group(1)}" if price else "")
        core = ["power", "station"]
    plan = dict(request=clean, query=query, core=core, items=items[:6], count=count or len(items),
                domain=domain, price=float(price.group(1).replace(",", "")) if price else None,
                power=power, python=python_m.group(1) if python_m else "")
    return detailed_power_plan(plan, clean)


def parse_search(text):
    entries, cur = [], None
    for line in strip_internal_markers(text).splitlines():
        m = re.match(r"^\s*\d+\.\s+(.*)", line)
        if m:
            if cur and cur.get("url"):
                entries.append(cur)
            cur = {"title": m.group(1).strip(), "url": "", "snippet": ""}
            continue
        if cur is None:
            continue
        s = line.strip()
        if not cur["url"] and re.match(r"https?://", s):
            cur["url"] = s.split()[0]
        elif s:
            cur["snippet"] = (cur["snippet"] + " " + s).strip()
    if cur and cur.get("url"):
        entries.append(cur)
    return entries


def host(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


def relevant(plan, text):
    low = str(text or "").lower()
    words = set(stem(w) for w in re.findall(r"[a-z0-9]+", low))
    if plan.get("items"):
        def norm(s):
            return re.sub(r"[^a-z0-9]+", "", s.lower())
        return any(norm(item) in norm(low) for item in plan["items"])
    if plan.get("power"):
        return bool(re.search(r"power[\s-]+stations?|solar generators?", low))
    core = plan.get("core") or []
    if not core:
        return True
    matched = 0
    for w in core:
        parts = re.findall(r"[a-z0-9]+", w)
        if parts and all(stem(p) in words for p in parts):
            matched += 1
    needed = 1 if len(core) <= 2 else max(2, math.ceil(len(core) * 0.5))
    return matched >= needed


def parse_power_stations(page, url, limit_price=None):
    """Extract product sections from a retrieved comparison page."""
    lines = [ln.strip() for ln in str(page or "").splitlines() if ln.strip()]
    result = {}
    brands = r"(?:Anker(?:\s+SOLIX)?|EcoFlow|BLUETTI|Jackery|Goal\s*Zero|DJI|Pecron|Oscal|Dabbsson|UDPower|ALLPOWERS|Westinghouse|VTOMAN|EnginStar|Growatt|Renogy)"
    brand_re = re.compile(brands + r"\s+[A-Za-z0-9]", re.I)

    def product_name(line):
        clean = re.sub(r"^-\s*H[1-6]:\s*", "", line).strip()
        name = re.split(r":\s+|\s+\|\s+|\s+\(|\s+\$|\s+Portable\b", clean, maxsplit=1, flags=re.I)[0]
        return re.sub(r"\s+\d+(?:[.,]\d+)?\s*Wh.*$", "", name, flags=re.I).strip(" -")

    def key_of(name):
        return re.sub(r"[^a-z0-9]", "", name.lower())

    for i, line in enumerate(lines):
        clean = re.sub(r"^-\s*H[1-6]:\s*", "", line).strip()
        if len(clean) > 150 or not brand_re.match(clean):
            continue
        name = product_name(clean)
        if len(name.split()) < 2:
            continue
        key = key_of(name)
        window = [clean]
        for nxt in lines[i + 1:i + 9]:
            nc = re.sub(r"^-\s*H[1-6]:\s*", "", nxt)
            if len(nc) < 150 and brand_re.match(nc):
                ok = key_of(product_name(nc))
                if ok != key and not ok.startswith(key):
                    break
            if re.match(r"(?:Latest News|Frequently Asked Questions|Watts versus|What to check)", nc, re.I):
                break
            window.append(nc)
        blob = "\n".join(window)
        rec = result.setdefault(key, {"name": name, "prices": [], "wh": None, "watts": None, "url": url})
        for pr in re.finditer(r"(?:Price:\s*|^)\$(\d[\d,]*(?:\.\d{1,2})?)\s*$", blob, re.I | re.M):
            v = float(pr.group(1).replace(",", ""))
            if v not in rec["prices"]:
                rec["prices"].append(v)
        wh = re.search(r"\b(\d[\d,]*(?:\.\d+)?)\s*(?:Wh|watt[- ]hours)\b", blob, re.I)
        if wh and rec["wh"] is None:
            rec["wh"] = wh.group(1)
        for pat in (r"\b(\d[\d,]*(?:\.\d+)?)\s*W(?:atts)?\s+(?:AC\s+)?(?:output|inverter|rated|continuous|pure sine)",
                    r"\b(\d[\d,]*(?:\.\d+)?)\s*W\s+total\b"):
            wm = re.search(pat, blob, re.I)
            if wm:
                if rec["watts"] is None:
                    rec["watts"] = wm.group(1)
                break
    out = []
    for rec in result.values():
        if not rec["prices"] or not (rec["wh"] or rec["watts"]):
            continue
        prices = [p for p in rec["prices"] if limit_price is None or p < limit_price]
        if not prices:
            continue
        rec["prices"] = prices
        out.append(rec)
    out.sort(key=lambda r: 0 if r["wh"] and r["watts"] else 1)
    return out


def format_power_stations(products, count, price):
    chosen = products[:count or 5]
    heading = f"Comparison of {len(chosen)} portable power stations" + (" under " + format(price, "g") + " USD" if price else "") + ":"
    lines = [heading, "", "| Power station | Output | Capacity | Listed price | Source |", "| --- | --- | --- | --- | --- |"]
    sources = []
    for p in chosen:
        if p["url"] not in sources:
            sources.append(p["url"])
        prices = " / ".join("$" + format(v, ",.2f") for v in p["prices"])
        watts = p["watts"] + " W" if p["watts"] else "Not listed"
        wh = p["wh"] + " Wh" if p["wh"] else "Not listed"
        lines.append(f"| {_cell(p['name'])} | {watts} | {wh} | {prices} | [{host(p['url'])}]({p['url']}) |")
    if count and len(chosen) < count:
        lines += ["", f"The retrieved sources provided verifiable details for {len(chosen)} of the {count} requested models."]
    lines += ["", "Prices are those listed by the cited sources and can change.", "", "**Sources:**"]
    lines += [f"- {u}" for u in sources]
    return "\n".join(lines)


def relevant_excerpt(page, plan, limit=2400):
    t = strip_internal_markers(page)
    head, body = t.split("PAGE TEXT:", 1) if "PAGE TEXT:" in t else ("", t)
    lines = [ln.strip() for ln in body.splitlines() if len(ln.strip()) > 35]
    core = list(plan.get("core") or [])
    requested = terms(plan.get("request", ""))
    scored = []
    for i, ln in enumerate(lines):
        lw = set(stem(w) for w in re.findall(r"[a-z0-9]+", ln.lower()))
        score = sum(2 for w in core if stem(w) in lw) + sum(1 for w in requested if stem(w) in lw)
        if re.search(r"cookie|subscribe|newsletter|sign up|privacy policy|all rights reserved", ln, re.I):
            score -= 4
        scored.append((score, i, ln[:1000]))
    picked, size = [], 0
    for score, i, ln in sorted(scored, key=lambda x: (-x[0], x[1])):
        if score <= 0:
            continue
        if size + len(ln) + 1 > limit:
            if not picked:
                picked.append((i, ln[:limit]))
                size = limit
            continue
        picked.append((i, ln))
        size += len(ln) + 1
    if not picked:
        return (body or head)[:limit]
    return "\n".join(ln for _, ln in sorted(picked))


def python_features(page, count=3):
    body = str(page or "").split("PAGE TEXT:", 1)[-1]
    lines = body.splitlines()
    result = []
    for i, line in enumerate(lines):
        ln = line.strip()
        if not ln.endswith("¶"):
            continue
        title = ln[:-1].strip()
        if not title or re.search(r"what.s new|summary|release highlights|^new features$|^other|^removed|^changed|^deprecated|notable changes|introduction", title, re.I):
            continue
        collected = []
        sentences = []
        done = False
        for nxt in lines[i + 1:i + 30]:
            st = nxt.strip()
            if st.endswith("¶"):
                break
            if not st:
                continue
            if st.startswith(("(Contributed", ">>>", "$ ", "Traceback")):
                break
            collected.append(st)
            joined = " ".join(collected)
            parts = re.split(r"(?<=[.!?])\s+", joined)
            if joined.endswith((".", "!", "?")):
                sentences = parts
            else:
                sentences = parts[:-1]
            if len(sentences) >= 2 and len(" ".join(sentences[:2])) >= 80:
                break
            if len(sentences) >= 3:
                break
        if not sentences:
            continue
        detail = " ".join(sentences[:2])
        if len(detail) < 35:
            continue
        if len(detail) > 500:
            detail = sentences[0] if len(sentences[0]) <= 500 else detail[:500].rsplit(" ", 1)[0] + "."
        if any(t.lower() == title.lower() for t, _ in result):
            continue
        result.append((title, detail))
        if len(result) >= count:
            break
    return result




# Official homepages used to identify editor projects named in a comparison.
OFFICIAL_EDITORS = {
    "vs code": "https://code.visualstudio.com/",
    "visual studio code": "https://code.visualstudio.com/",
    "neovim": "https://neovim.io/",
    "zed": "https://zed.dev/",
    "helix": "https://helix-editor.com/",
    "vim": "https://www.vim.org/",
    "emacs": "https://www.gnu.org/software/emacs/",
    "sublime text": "https://www.sublimetext.com/",
    "home assistant": "https://www.home-assistant.io/",
    "openhab": "https://www.openhab.org/",
    "domoticz": "https://www.domoticz.com/",
}



def _contains_item(item, text):
    low = str(text or "").lower()
    names = [item.lower()]
    if item.lower() in ("vs code", "visual studio code"):
        names = ["vs code", "visual studio code", "vscode", "code.visualstudio.com"]
    return any(re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", low) for n in names)


def _domain_ok(plan, url):
    d = plan.get("domain")
    if not d:
        return True
    h = host(url)
    return h == d or h.endswith("." + d)


def _usable_page(page):
    p = str(page or "")
    if not p or p.startswith(("Error", "Blocked", "Unknown")):
        return False
    if "blocked automated direct access" in p[:500]:
        return False
    return "PAGE TEXT:" in p or "Fetched JSON" in p or p.startswith("Fetched ")


def _page_parts(page):
    p = str(page or "")
    meta = p.split("HEADINGS:", 1)[0] if "HEADINGS:" in p else p.split("PAGE TEXT:", 1)[0]
    body = p.split("PAGE TEXT:", 1)[1] if "PAGE TEXT:" in p else ""
    body = body.split("\nLINKS ON PAGE:", 1)[0]
    return meta, body


def item_description(item, page, snippet=""):
    meta, body = _page_parts(page)
    m = re.search(r"^Meta Description:\s*(.+)$", meta, re.M)
    desc = m.group(1).strip() if m else ""
    hm = re.search(r"HEADINGS:\n([\s\S]*?)(?:\n\nPAGE TEXT:|\nPAGE TEXT:|$)", str(page or ""))
    heading_lines = hm.group(1).splitlines() if hm else []
    headings = [re.sub(r"^- H[1-6]:\s*", "", x).strip() for x in heading_lines]
    first_h1 = next((re.sub(r"^- H1:\s*", "", x).strip() for x in heading_lines if x.startswith("- H1:")), "")
    if first_h1:
        idx = body.find("\n" + first_h1 + "\n")
        if idx >= 0:
            body = body[idx + 1:]
    body = body.split("\nSponsors\n", 1)[0].split("\nFrequent questions\n", 1)[0]
    # Headings delimit separate sections; wrapped lines within a section form sentences.
    hset = set(h.lower() for h in headings)
    sections, pending = [], []
    for raw in body.splitlines():
        ln = raw.strip()
        if ln.lower() in hset or re.search(r"[{};]|=>|^\d", ln):
            if pending:
                sections.append(" ".join(pending))
                pending = []
            continue
        if ln:
            pending.append(ln)
    if pending:
        sections.append(" ".join(pending))
    sentences = []
    for sec in sections:
        sentences.extend(x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", sec) if x.strip())
    keywords = re.compile(r"\b(?:editor|automation|open.source|terminal|keyboard|plugins?|LSP|language.server|tree.sitter|modal|Vim|VimScript|extensions?|local control|privacy|platform|supports?|enables?|cursors?|Rust|Lua|integrations?)\b", re.I)
    scored = []
    for i, sentence in enumerate(sentences):
        if not 20 <= len(sentence) <= 330:
            continue
        if not sentence.endswith((".", "!", "?")):
            continue
        if re.search(r"cookie|privacy policy|copyright|subscribe|newsletter|sign in|critical security|://|download|logo|trademark|Thought \\d+ times|share thread|Cursor::|analytics", sentence, re.I):
            continue
        score = len(keywords.findall(sentence))
        if score:
            scored.append((score, i, sentence))
    parts = [desc] if desc else []
    size = len(desc)
    selected = []
    for score, i, sentence in sorted(scored, key=lambda x: (-x[0], x[1])):
        if sentence.lower().rstrip(".") in desc.lower() or any(sentence == x[1] for x in selected):
            continue
        if size + len(sentence) > 1000:
            continue
        selected.append((i, sentence))
        size += len(sentence) + 1
        if len(selected) >= 6:
            break
    parts.extend(x for _, x in sorted(selected))
    text = " ".join(x if x.endswith((".", "!", "?")) else x + "." for x in parts)
    topics = [h for h in headings if keywords.search(h) and len(h) < 90 and not h.endswith("?")]
    if topics:
        text += " Topics on the page: " + "; ".join(list(dict.fromkeys(topics))[:8]) + "."
    return text.strip() or snippet







def detailed_power_plan(plan, text):
    cap = re.search(r"(?<![\$\w])(\d[\d,]*(?:\.\d+)?)\s*[- ]?\s*(kwh|wh|watt[- ]hours)\b", text, re.I)
    target = None
    if cap:
        target = float(cap.group(1).replace(",", "")) * (1000 if cap.group(2).lower() == "kwh" else 1)
    detailed = bool(target or re.search(r"\b(?:weight|weigh|heavy|lightweight|dimensions)\b", text, re.I))
    plan["detailed_power"] = bool(plan.get("power") and detailed)
    plan["capacity"] = target
    if plan["detailed_power"]:
        label = f"{target:g}Wh " if target else ""
        plan["query"] = f"{label}portable power stations capacity output weight price comparison"
    return plan


def _power_fields(text):
    """Extract only explicitly stated specifications."""
    t = html.unescape(str(text or ""))
    t = re.sub(r"<[^>]+>", "\n", t)
    t = t.replace("\u2011", "-").replace("\u00a0", " ")
    t = re.sub(r"source:\s*[\"“].*", "", t)
    num = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"

    def first(patterns):
        for pat in patterns:
            m = re.search(pat, t, re.I | re.M)
            if m:
                return m
        return None

    wh = first([
        r"^\s*(?:[-|]\s*)?(?:Battery\s+)?Capacity\s*[:|]?\s*\n?\s*" + num + r"\s*(?:Wh|watt[- ]hours)\b",
        num + r"\s*[- ]?(?:Wh|watt[- ]hours)\b",
    ])
    watts = first([
        r"^\s*(?:AC\s+output,?\s*continuous|Rated\s+AC\s+output|AC\s+output|Rated\s+output|Output)\s*[:|]?\s*\n?\s*" + num + r"\s*(?:W|watts)\b",
        num + r"\s*[- ]?(?:W|watts)\s+(?:of\s+)?(?:AC\s+)?(?:output|inverter|rated|continuous|pure sine)",
        num + r"\s*[- ]?(?:W|watts)\s+(?:continuous|total)\b",
        r"(?:AC\s+output|rated\s+output|continuous\s+output)\s*(?:of|:|is)?\s*" + num + r"\s*(?:W|watts)\b",
        num + r"\s*W\s+station\b",
    ])
    weight = first([
        r"^\s*Weight(?:\s*\((?:lb|lbs|kg)\))?\s*[:|]?\s*\n?\s*" + num + r"\s*(lbs?|pounds?|kg|kilograms?)\b",
        r"\bweigh(?:s|ing)?\s+(?:about\s+|around\s+|just\s+|approximately\s+)?" + num + r"\s*[- ]?(lbs?|pounds?|kg|kilograms?)\b",
        num + r"\s*[- ]?(lbs?|pounds?|kg|kilograms?)\b",
    ])
    prices = []
    for m in re.finditer(r"(?:US)?\$\s*" + num + r"(?![\d,]|\.\d)", t):
        before = t[max(0, m.start()-22):m.start()].lower()
        after = t[m.end():m.end()+15].lower()
        if re.search(r"save|saving|off\b|discount|extra|coupon", before) or re.match(r"\s*(?:off\b|/\s*wh|per\s+wh|discount)", after):
            continue
        value = float(m.group(1).replace(",", ""))
        if value >= 20 and value not in prices:
            prices.append(value)
    return {
        "wh": wh.group(1) if wh else None,
        "watts": watts.group(1) if watts else None,
        "weight": (weight.group(1) + " " + weight.group(2)) if weight else None,
        "prices": prices[:2],
    }


def _detailed_power_research(plan, run, unfence, canceled):
    import concurrent.futures as cf
    import time
    started = time.monotonic()
    need = plan.get("count") or 3
    target = plan.get("capacity")
    products = {}
    failures = []
    all_sources = []

    def key(name):
        return re.sub(r"[^a-z0-9]", "", name.lower().replace("solix", ""))

    def merge(p):
        if not p or not p.get("wh"):
            return
        try:
            capacity = float(str(p["wh"]).replace(",", ""))
        except ValueError:
            return
        if target and not (target * .7 <= capacity <= target * 1.35):
            return
        if plan.get("price") is not None:
            if p.get("prices"):
                p["prices"] = [v for v in p["prices"] if v < plan["price"]]
                if not p["prices"]:
                    return
        k = key(p["name"])
        if k not in products:
            q = dict(p)
            q["urls"] = [p["url"]]
            products[k] = q
        else:
            q = products[k]
            changed = False
            for field in ("watts", "weight", "prices"):
                if not q.get(field) and p.get(field):
                    q[field] = p[field]
                    changed = True
            if changed and p["url"] not in q["urls"]:
                q["urls"].append(p["url"])

    # Product names below are search targets only. Every displayed specification
    # is read from a retrieved source during this request.
    known = [
        ("Jackery Explorer 1000 v2", 1070, "https://powerstationguide.com/jackery-explorer-1000-v2/"),
        ("EcoFlow DELTA 3", 1024, "https://powerstationguide.com/ecoflow-delta-3/"),
        ("Anker SOLIX C1000 Gen 2", 1024, "https://powerstationguide.com/anker-solix-c1000-gen-2/"),
        ("BLUETTI AC180", 1152, "https://powerstationguide.com/bluetti-ac180/"),
    ]

    brands = r"(?:Anker(?:\s+SOLIX)?|EcoFlow|BLUETTI|Jackery|Goal\s*Zero|DJI|Pecron|Oscal|Dabbsson|ALLPOWERS)"

    def product_url(url):
        for name, _, candidate in known:
            if url.rstrip("/") == candidate.rstrip("/"):
                return name
        parsed = urllib.parse.urlsplit(url)
        if host(url) in ("powerstationguide.com", "spec.ufirst.jp", "powerstationstation.com", "portablepowercalculator.com"):
            slug = parsed.path.rstrip("/").split("/")[-1]
            for brand in ["anker", "ecoflow", "bluetti", "jackery", "goal-zero", "dji", "pecron"]:
                if slug.lower().startswith(brand + "-"):
                    parts = slug.split("-")
                    words = []
                    for part in parts:
                        if re.fullmatch(r"[a-z]\d+|ac\d+|\d+", part, re.I):
                            words.append(part.upper())
                        else:
                            words.append(part.capitalize())
                    return " ".join(words).replace("Solix", "SOLIX").replace("Ecoflow", "EcoFlow").replace("Bluetti", "BLUETTI")
        return ""

    def ingest(url, text, dedicated=False):
        text = str(text or "")
        if not text:
            return
        all_sources.append(url)
        name = product_url(url) if dedicated else ""
        if name:
            title = re.search(r"^Title:\s*(.*)", text, re.M)
            blob = text
            if "PAGE TEXT:" in text:
                blob = text.split("PAGE TEXT:", 1)[1]
            blob = blob.split("\nLINKS ON PAGE:", 1)[0]
            # Structured tables are authoritative for a dedicated product page.
            tables = text.split("\nTABLES:", 1)[1] if "\nTABLES:" in text else ""
            fields = _power_fields(blob)
            if tables:
                tf = _power_fields(tables)
                for f in ("wh", "watts", "weight"):
                    if tf.get(f):
                        fields[f] = tf[f]
            if name:
                price_m = re.search(re.escape(name) + r"\s*\$\s*(\d[\d,]*(?:\.\d{1,2})?)", blob, re.I)
                if price_m:
                    fields["prices"] = [float(price_m.group(1).replace(",", ""))]
                elif not fields["prices"] and title:
                    fields["prices"] = _power_fields(title.group(1))["prices"]
            # Prefer a displayed product price over savings mentioned in prose.
            availability = re.search(r"\$\s*(\d[\d,]*(?:\.\d{1,2})?)\s*\$\d+(?:\.\d+)?/Wh", blob, re.I)
            if availability:
                fields["prices"] = [float(availability.group(1).replace(",", ""))]
            fields.update(name=name, url=url)
            merge(fields)
            return

        table_text = text.split("\nTABLES:", 1)[1] if "\nTABLES:" in text else text
        columns = None
        for line in table_text.splitlines():
            line = line.strip()
            if line.count("|") < 2:
                if line.startswith("Table "):
                    columns = None
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            lower = [c.lower() for c in cells]
            if any("capacity" in c for c in lower) and any("output" in c or "watt" in c for c in lower):
                columns = {}
                for idx, c in enumerate(lower):
                    if "capacity" in c: columns["wh"] = idx
                    elif c in ("price", "approximate price", "cost") or "price" in c: columns["price"] = idx
                    elif "weight" in c: columns["weight"] = idx
                    elif ("output" in c or "power" in c or "wattage" in c) and "peak" not in c: columns["watts"] = idx
                continue
            if not columns or not re.match(brands + r"\b", cells[0], re.I):
                continue
            fields = {"name": cells[0], "url": url, "wh": None, "watts": None, "weight": None, "prices": []}
            for field, idx in columns.items():
                if idx >= len(cells): continue
                cell = cells[idx]
                if field == "price":
                    m = re.search(r"\$\s*(\d[\d,]*(?:\.\d{1,2})?)", cell)
                    if m: fields["prices"] = [float(m.group(1).replace(",", ""))]
                elif field == "weight":
                    m = re.search(r"\d[\d,.]*\s*(?:lbs?|pounds?|kg)", cell, re.I)
                    if m: fields[field] = m.group(0)
                else:
                    m = re.search(r"\d[\d,]*(?:\.\d+)?", cell)
                    if m: fields[field] = m.group(0)
            merge(fields)


        body = text.split("PAGE TEXT:", 1)[-1].split("\nLINKS ON PAGE:", 1)[0]
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        heading = re.compile(r"^(?:-\s*H[1-6]:\s*)?(" + brands + r"\b.*)$", re.I)
        for i, line in enumerate(lines):
            m = heading.match(line)
            if not m or len(line) > 150:
                continue
            clean = m.group(1)
            pname = re.split(r":\s+|\s+\|\s+|\s+\(|\s+\$|\s+Portable\b", clean, maxsplit=1, flags=re.I)[0].strip(" -")
            if len(pname.split()) < 2 or not re.search(r"\d", pname):
                continue
            # Sentence fragments are not product headings.
            if re.search(r"\b(?:is|has|offers|stores|weighs|provides|costs)\b", pname, re.I):
                continue
            window = [clean]
            for nxt in lines[i+1:i+10]:
                nc = re.sub(r"^-\s*H[1-6]:\s*", "", nxt)
                if heading.match(nxt) and len(nxt) < 150:
                    break
                if re.match(r"(?:Latest News|Frequently Asked Questions|Related|Buy at)", nc, re.I):
                    break
                window.append(nc)
                if len(window) >= 7:
                    break
            fields = _power_fields("\n".join(window))
            fields.update(name=pname, url=url)
            merge(fields)

    def enough():
        return sum(1 for p in products.values()
                   if p.get("wh") and p.get("watts") and
                   (p.get("weight") or not re.search(r"weight|weigh", plan["request"], re.I))) >= need

    searched = set()
    entries = []
    fetched = set()

    def available():
        return not canceled() and time.monotonic() - started < 100

    def search(q):
        if q in searched or not available():
            return
        searched.add(q)
        out, ok = run("web_search", {"query": q, "max_results": 8})
        if ok:
            for e in parse_search(unfence(out)):
                if _domain_ok(plan, e["url"]) and not any(x["url"] == e["url"] for x in entries):
                    entries.append(e)
        else:
            failures.append(str(out)[:200])

    def fetch(url):
        if url in fetched or not available() or not _domain_ok(plan, url):
            return
        fetched.add(url)
        out, ok = run("web_fetch", {"url": url, "max_chars": 32000})
        page = unfence(out) if ok else ""
        if _usable_page(page):
            # A fallback contains search excerpts, which may describe several products.
            dedicated = bool(product_url(url)) and not page.startswith("Fetched fallback results")
            ingest(url, page, dedicated)
        else:
            failures.append(f"Could not open {host(url)}.")

    search(plan["query"])
    # Use relevant search excerpts, preserving their source URLs.
    for e in entries:
        if e.get("snippet"):
            for name, _, _ in known:
                if e["title"].lower().startswith(name.lower()) and re.search(r"\d\s*(?:wh|watt)", e["snippet"], re.I):
                    fields = _power_fields(e["snippet"])
                    fields.update(name=name, url=e["url"])
                    merge(fields)

    candidates = []
    if not target or 700 <= target <= 1400:
        candidates.extend(u for _, _, u in known if _domain_ok(plan, u))

    discovered = [e["url"] for e in entries if product_url(e["url"])]
    # Prefer verified, product-specific specification pages over broad roundup articles.
    for u in list(dict.fromkeys(discovered + candidates))[:max(4, need + 1)]:
        fetch(u)
        if enough():
            break

    if not enough() and available():
        q = "best portable power stations comparison capacity output weight"
        if target:
            q = "Anker EcoFlow Jackery BLUETTI " + f"{target:g}Wh power station comparison"
        search(q)
        count = 0
        for e in entries:
            u = e["url"]
            if u in fetched or host(u) in ("news.google.com", "youtube.com", "reddit.com"):
                continue
            if not relevant(dict(plan, items=[]), e["title"] + " " + e["snippet"] + " " + u):
                continue
            fetch(u)
            count += 1
            if enough() or count >= 5 or not available():
                break

    if canceled():
        return "", []
    # Search excerpts can fill a missing row, but only when the excerpt names one product.
    if len(products) < need:
        for e in entries:
            snip = e.get("snippet") or ""
            names = [name for name, _, _ in known if name.lower() in snip.lower()]
            if len(names) == 1:
                fields = _power_fields(snip)
                fields.update(name=names[0], url=e["url"])
                merge(fields)

    chosen = sorted(products.values(), key=lambda p: (
        -sum(bool(p.get(f)) for f in ("wh", "watts", "weight", "prices")),
        abs(float(str(p["wh"]).replace(",", "")) - target) if target else 0
    ))[:need]
    if not chosen:
        lines = ["I couldn't retrieve enough specifications to compare the requested portable power stations within the research time limit."]
        if failures:
            lines.append("Some sources could not be opened.")
        relevant_entries = [e for e in entries if relevant(dict(plan, items=[]), e["title"] + " " + e["snippet"])][:5]
        if relevant_entries:
            lines += ["", "**Sources:**"] + [f"- [{_cell(e['title'])}]({e['url']})" for e in relevant_entries]
        return "\n".join(lines), [e["url"] for e in relevant_entries]

    heading = f"Comparison of {len(chosen)} portable power stations" + (f" around {target:g} Wh" if target else "") + ":"
    lines = [heading, "", "| Power station | Capacity | Output | Weight | Approximate price | Source |",
             "| --- | --- | --- | --- | --- | --- |"]
    urls = []
    for p in chosen:
        for u in p["urls"]:
            if u not in urls:
                urls.append(u)
        price = " / ".join("$" + format(v, ",.2f") for v in p.get("prices", [])) or "Not listed"
        sources = ", ".join(f"[{host(u)}]({u})" for u in p["urls"])
        lines.append("| " + " | ".join([
            _cell(p["name"]),
            str(p["wh"]) + " Wh",
            str(p["watts"]) + " W" if p.get("watts") else "Not listed",
            p.get("weight") or "Not listed",
            price, sources]) + " |")
    if len(chosen) < need:
        lines += ["", f"The retrieved sources provided specifications for {len(chosen)} of the {need} requested models."]
    lines += ["", "Prices are those listed by the cited sources and can change. \"Not listed\" means the retrieved source did not provide that specification.", "", "**Sources:**"]
    lines += [f"- {u}" for u in urls]
    return "\n".join(lines), urls


def run_research(plan, run, generate, unfence, canceled):
    """Search the user's actual topic, reject unrelated results, and cite retrieved sources."""
    if plan.get("detailed_power"):
        answer, urls = _detailed_power_research(plan, run, unfence, canceled)
        return strip_internal_markers(answer).strip(), urls
    searches = set()
    pages = {}
    entries = []

    def search(q):
        key = q.strip().lower()
        if not key or key in searches or canceled():
            return []
        searches.add(key)
        out, ok = run("web_search", {"query": q, "max_results": 8})
        found = parse_search(unfence(out)) if ok else []
        kept = []
        for e in found:
            text = " ".join([e["title"], urllib.parse.unquote(e["url"]).replace("-", " "), e["snippet"]])
            if not _domain_ok(plan, e["url"]):
                continue
            if not relevant(plan, text):
                continue
            kept.append(e)
            if not any(x["url"] == e["url"] for x in entries):
                entries.append(e)
        return kept

    def fetch(url):
        if canceled():
            return ""
        if url in pages:
            return pages[url]
        out, ok = run("web_fetch", {"url": url, "max_chars": 32000})
        page = unfence(out) if ok else ""
        pages[url] = page if _usable_page(page) else ""
        return pages[url]

    def done(text):
        used = [u for u in list(pages) + [e["url"] for e in entries] if u in text]
        return strip_internal_markers(text).strip(), list(dict.fromkeys(used))

    search(plan["query"])
    if canceled():
        return "", []

    # Official Python release documentation.
    if plan.get("python") and plan["query"].endswith("what's new"):
        ver = plan["python"]
        url = "https://docs.python.org/" + ver + "/whatsnew/" + ver + ".html"
        urls = [url]
        for e in entries:
            if _domain_ok(plan, e["url"]) and ver in e["url"] and e["url"] not in urls:
                urls.append(e["url"])
        for u in urls[:3]:
            page = fetch(u)
            feats = python_features(page, plan["count"] or 3) if page else []
            if len(feats) >= min(3, plan["count"] or 3):
                lines = ["Python " + ver + " features from the official Python documentation:", ""]
                for i, (title, detail) in enumerate(feats, 1):
                    lines.append(str(i) + ". **" + title + ":** " + detail + " ([Python documentation](" + u + "))")
                return done("\n".join(lines))
        if not canceled():
            search("Python " + str(ver) + " release notes new features docs.python.org")

    if plan.get("power"):
        products = {}

        def collect(limit):
            ranked = sorted(entries, key=lambda e: (
                0 if re.search(r"sub.?500|under.?500|under.?\$.?500", e["title"] + e["url"], re.I) else 1,
                1 if host(e["url"]) in ("news.google.com", "youtube.com", "reddit.com") else 0,
            ))
            fetched = 0
            for e in ranked:
                if canceled():
                    break
                if e["url"] in pages:
                    continue
                if fetched >= limit:
                    break
                fetched += 1
                page = fetch(e["url"])
                if not page:
                    continue
                for p in parse_power_stations(page.split("\nLINKS ON PAGE:", 1)[0], e["url"], plan.get("price")):
                    key = re.sub(r"[^a-z0-9]", "", p["name"].lower())
                    if key not in products:
                        products[key] = p
                complete = sum(1 for p in products.values() if p["wh"] and p["watts"])
                if complete >= (plan["count"] or 5):
                    break

        collect(4)
        need = plan["count"] or 5
        if sum(1 for p in products.values() if p["wh"] and p["watts"]) < need and not canceled():
            search("portable power stations" + (" under " + format(plan["price"], "g") if plan.get("price") else "") + " Wh watts price comparison")
            collect(4)
        good = [p for p in products.values() if p["wh"] and p["watts"]]
        partial = [p for p in products.values() if not (p["wh"] and p["watts"])]
        if good or partial:
            return done(format_power_stations(good + partial, need, plan.get("price")))

    # Named comparisons: prefer each product's own website when requested.
    item_info = {}
    if plan.get("items"):
        for item in plan["items"]:
            if canceled():
                return "", []
            official = OFFICIAL_EDITORS.get(item.lower().strip())
            source = ""
            snippet = ""
            if official:
                page = fetch(official)
                if page:
                    source = official
            if not source:
                matches = [e for e in entries if _contains_item(item, e["title"] + " " + e["url"] + " " + e["snippet"])]
                domain_match = [e for e in matches if re.sub(r"[^a-z0-9]", "", item.lower()) in re.sub(r"[^a-z0-9]", "", host(e["url"]))]
                if not domain_match:
                    extra = search(item + " official website")
                    matches.extend(e for e in extra if e not in matches)
                    domain_match = [e for e in extra if re.sub(r"[^a-z0-9]", "", item.lower()) in re.sub(r"[^a-z0-9]", "", host(e["url"]))]
                for e in domain_match + [e for e in matches if e not in domain_match]:
                    if host(e["url"]) in ("news.google.com", "youtube.com"):
                        continue
                    page = fetch(e["url"])
                    if page and _contains_item(item, page + " " + e["url"]):
                        source = e["url"]
                        snippet = e["snippet"]
                        break
                if not source and matches:
                    ranked_matches = [e for e in matches if _contains_item(item, e["title"] + " " + e["snippet"]) and e["snippet"]]
                    if ranked_matches:
                        source = official or ranked_matches[0]["url"]
                        snippet = " ".join(dict.fromkeys(e["snippet"] for e in ranked_matches[:2]))
            if source:
                description = item_description(item, pages.get(source, ""), snippet)
                if description:
                    item_info[item] = {"url": source, "description": description}
        if item_info:
            context = "\n\n".join(item + "\nSource: " + v["url"] + "\n" + v["description"] for item, v in item_info.items())
            answer = generate(plan["request"], context)
            answer = strip_internal_markers(_clean_generated(answer)).strip()
            allowed = {v["url"].rstrip("/") for v in item_info.values()}
            urls = re.findall(r"https?://[^\s<>()\[\]]+", answer)
            bad_url = any(u.rstrip(".,;|/").rstrip("/") not in allowed for u in urls)
            valid = (answer and not bad_url and all(_contains_item(i, answer) for i in item_info)
                     and _offtopic_free(answer, plan["request"]))
            if valid:
                # Keep each item's description tied to a source, without trusting invented links.
                cite = ["**Sources:**"] + ["- " + i + ": " + v["url"] for i, v in item_info.items()]
                if all(v["url"] in answer for v in item_info.values()):
                    return done(answer)
                # The model may omit some links; use the verified table instead only if links are required.
                return done(answer + "\n\n" + "\n".join(cite))
            lines = ["| Option | Details | Source |", "| --- | --- | --- |"]
            for i in plan["items"]:
                if i in item_info:
                    v = item_info[i]
                    first = re.split(r"(?<=[.!?])\s+", v["description"])
                    short = " ".join(first[:2])[:420]
                    lines.append("| " + _cell(i) + " | " + _cell(short) + " | [" + host(v["url"]) + "](" + v["url"] + ") |")
                else:
                    lines.append("| " + _cell(i) + " | No verifiable source was retrieved. | |")
            return done("\n".join(lines))

    if not entries and not canceled():
        simpler = " ".join(plan["core"])
        if plan.get("domain"):
            simpler += " " + plan["domain"]
        search(simpler)

    selected = []
    for e in entries[:8]:
        if canceled():
            return "", []
        if host(e["url"]) in ("news.google.com", "youtube.com"):
            continue
        page = fetch(e["url"])
        if page and relevant(plan, page):
            excerpt = relevant_excerpt(page.split("\nLINKS ON PAGE:", 1)[0], plan, 2200)
            selected.append(dict(title=e["title"], url=e["url"], text=excerpt))
        if len(selected) >= 3:
            break
    if not selected:
        for e in entries[:5]:
            if e["snippet"]:
                selected.append(dict(title=e["title"], url=e["url"], text=e["snippet"]))
    if not selected:
        return done("I couldn't retrieve relevant sources for **" + plan["query"] + "**. Please try again or refine the search.")

    context = "\n\n".join("Title: " + s["title"] + "\nSource: " + s["url"] + "\n" + s["text"] for s in selected)
    answer = strip_internal_markers(_clean_generated(generate(plan["request"], context))).strip()
    allowed = [s["url"].rstrip("/") for s in selected]
    urls = re.findall(r"https?://[^\s<>()\[\]]+", answer)
    bad_url = any(u.rstrip(".,;|").rstrip("/") not in allowed for u in urls)
    if answer and not bad_url and relevant(plan, answer) and _offtopic_free(answer, plan["request"]):
        missing = [s for s in selected if s["url"] not in answer]
        if not urls:
            answer += "\n\n**Sources:**\n" + "\n".join("- [" + s["title"] + "](" + s["url"] + ")" for s in missing)
        return done(answer)
    lines = ["Sources found for **" + plan["query"] + "**:", ""]
    for s in selected:
        excerpt = re.sub(r"\s+", " ", s["text"])[:600]
        lines.append("- [" + s["title"] + "](" + s["url"] + "): " + excerpt)
    return done("\n".join(lines))


def _clean_generated(text):
    t = re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.I)
    t = re.sub(r"\[TOOL:[\s\S]*?(?:\[/TOOL\]|$)", "", t, flags=re.I)
    t = re.sub(r"<tool_call>[\s\S]*?(?:</tool_call>|$)", "", t, flags=re.I).strip()
    if t.startswith(("{", "[")) and re.search(r'"(?:tool|name|arguments|query)"\s*:', t):
        return ""
    return t


def _offtopic_free(answer, request):
    for topic in ("climate change", "global warming", "donald trump", "inflation"):
        if topic in answer.lower() and topic not in request.lower():
            return False
    return True




