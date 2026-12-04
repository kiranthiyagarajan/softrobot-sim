"""
Markdown -> HTML for the app's help pages and reports (no extra dependency).

Covers what the documentation and reports use: headings (with GitHub-style anchors), paragraphs,
nested bullet and numbered lists, tables, fenced code blocks, block quotes, horizontal rules, inline
code, bold, italics, links, images and raw HTML lines such as <a id="..."></a>.
"""
from __future__ import annotations

import html
import re

NAV = [("TUTORIALS.md", "Tutorials"), ("USER_GUIDE.md", "User guide"), ("DESIGN_FILES.md", "Design files"),
       ("../examples/README.md", "Examples"), ("TEST_PROCEDURE.md", "Test prints"), ("VALIDATION.md", "Validation")]

CSS = """
:root { color-scheme: dark; }
body { margin: 0; background: #262626; color: #dcdcdc; font: 14px/1.6 "Segoe UI", system-ui, -apple-system, sans-serif; }
nav { position: sticky; top: 0; background: #1e1e1e; border-bottom: 1px solid #3a3a3a; padding: 8px 24px; z-index: 2; }
nav a { color: #9cc4ff; margin-right: 18px; text-decoration: none; font-size: 13px; }
nav a.cur { color: #fff; font-weight: 600; }
nav .raw { float: right; color: #888; margin: 0; }
main { max-width: 980px; margin: 0 auto; padding: 16px 32px 80px; }
h1, h2, h3, h4 { color: #f2f2f2; line-height: 1.3; margin: 1.6em 0 .5em; }
h1 { font-size: 26px; margin-top: .6em; } h2 { font-size: 20px; border-bottom: 1px solid #3a3a3a; padding-bottom: 4px; }
h3 { font-size: 16px; } h4 { font-size: 14px; }
a { color: #9cc4ff; } a:hover { color: #c5dcff; }
code { font-family: Consolas, "Cascadia Mono", Menlo, monospace; font-size: 12.5px; background: #333; padding: 1px 5px; border-radius: 3px; }
pre { background: #1c1c1c; border: 1px solid #383838; border-radius: 5px; padding: 10px 14px; overflow-x: auto; }
pre code { background: none; padding: 0; font-size: 12.5px; line-height: 1.5; }
table { border-collapse: collapse; margin: .8em 0; font-size: 13px; display: block; overflow-x: auto; }
th, td { border: 1px solid #404040; padding: 5px 10px; vertical-align: top; text-align: left; }
th { background: #303030; color: #f0f0f0; } tr:nth-child(even) td { background: #2a2a2a; }
blockquote { margin: .8em 0; padding: 4px 14px; border-left: 3px solid #4a7fd0; color: #bdbdbd; background: #2c2c2c; }
img { max-width: 100%; border-radius: 4px; }
hr { border: 0; border-top: 1px solid #3a3a3a; margin: 1.6em 0; }
li { margin: .15em 0; } ul, ol { padding-left: 1.6em; }
"""


def slug(text):
    """GitHub-style heading anchor."""
    t = re.sub(r"<[^>]+>", "", text).strip().lower()
    t = re.sub(r"[^\w\- ]", "", t)
    return t.replace(" ", "-")


def _inline(s):
    codes = []

    def keep(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"
    s = re.sub(r"`([^`]+)`", keep, s)
    raw = []

    def keep_html(m):
        raw.append(m.group(0))
        return f"\x01{len(raw) - 1}\x01"
    s = re.sub(r"</?(a|br|b|i|kbd|sub|sup)\b[^>]*>", keep_html, s)
    s = html.escape(s, quote=False)
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", lambda m: f'<img alt="{m.group(1)}" src="{m.group(2)}">', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"\x01(\d+)\x01", lambda m: raw[int(m.group(1))], s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


def _cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    out, cur, code = [], "", False
    for ch in line:                                    # a | inside `code` is not a separator
        if ch == "`":
            code = not code
        if ch == "|" and not code:
            out.append(cur.strip()); cur = ""
        else:
            cur += ch
    out.append(cur.strip())
    return out


def render(md, title="", nav_current=None, raw_link=None):
    lines = md.replace("\r\n", "\n").split("\n")
    out, i, n = [], 0, len(lines)
    seen = {}

    def heading_id(text):
        b = slug(text)
        k = seen.get(b, 0)
        seen[b] = k + 1
        return b if k == 0 else f"{b}-{k}"

    def list_block(i):
        """Nested lists from indentation; returns (html, next index)."""
        items = []                                      # (indent, ordered, text)
        while i < n:
            ln = lines[i]
            m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
            if m:
                items.append([len(m.group(1)), m.group(2)[-1] == ".", m.group(3)])
                i += 1
                continue
            if ln.strip() and items and (len(ln) - len(ln.lstrip())) > items[-1][0]:
                items[-1][2] += " " + ln.strip()        # continuation line
                i += 1
                continue
            break
        h, stack = [], []
        for ind, ordered, text in items:
            while stack and ind < stack[-1][0]:
                h.append("</li></%s>" % stack.pop()[1])
            if not stack or ind > stack[-1][0]:
                tag = "ol" if ordered else "ul"
                stack.append((ind, tag))
                h.append(f"<{tag}><li>")
            else:
                h.append("</li><li>")
            h.append(_inline(text))
        while stack:
            h.append("</li></%s>" % stack.pop()[1])
        return "".join(h), i

    while i < n:
        ln = lines[i]
        s = ln.strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            lang = s[3:].strip()
            j = i + 1
            buf = []
            while j < n and not lines[j].strip().startswith("```"):
                buf.append(lines[j]); j += 1
            out.append(f'<pre><code class="{html.escape(lang)}">{html.escape(chr(10).join(buf))}</code></pre>')
            i = j + 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            lvl, text = len(m.group(1)), m.group(2).strip()
            out.append(f'<h{lvl} id="{heading_id(text)}">{_inline(text)}</h{lvl}>')
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,})$", s):
            out.append("<hr>")
            i += 1
            continue
        if s.startswith("<") and re.match(r"^<(a|div|img|br|p|details|summary|/)", s):
            out.append(s)
            i += 1
            continue
        if s.startswith("|") and i + 1 < n and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            head = _cells(s)
            rows, j = [], i + 2
            while j < n and lines[j].strip().startswith("|"):
                rows.append(_cells(lines[j])); j += 1
            t = ["<table><thead><tr>", "".join(f"<th>{_inline(c)}</th>" for c in head), "</tr></thead><tbody>"]
            for r in rows:
                t.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            i = j
            continue
        if re.match(r"^([-*]|\d+\.)\s+", s):
            h, i = list_block(i)
            out.append(h)
            continue
        if s.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip()); i += 1
            out.append(f"<blockquote>{_inline(' '.join(buf))}</blockquote>")
            continue
        buf = []
        while i < n and lines[i].strip() and not re.match(r"^(#{1,4}\s|```|\||([-*]|\d+\.)\s+|>|<a |-{3,}$)",
                                                          lines[i].strip()):
            buf.append(lines[i].strip()); i += 1
        if not buf:                      # a line no rule took (e.g. a lone "|"): show it as text
            buf.append(s); i += 1
        out.append(f"<p>{_inline(' '.join(buf))}</p>")

    nav = ""
    if nav_current is not None:
        nav = "<nav>" + "".join(
            f'<a href="/docs/{href}"{" class=cur" if href == nav_current else ""}>{label}</a>' for href, label in NAV)
        nav += (f'<a class="raw" href="{raw_link}">plain text</a>' if raw_link else "") + "</nav>"
    elif raw_link:
        nav = f'<nav><a class="raw" href="{raw_link}">plain text</a></nav>'
    title = title or next((re.sub(r"^#+\s*", "", x) for x in lines if x.startswith("#")), "SoftRobot Sim")
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body>{nav}<main>{''.join(out)}</main></body></html>")
