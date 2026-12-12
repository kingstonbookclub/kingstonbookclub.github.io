#!/usr/bin/env python3
"""
Sync the club's discussion questions from the published Google Doc.

The questions live in "Kingston Book Club Discussion Questions", which is
published to the web ("File > Share > Publish to web"). This reads that
published page and writes _data/discussion-questions.yml, which questions.html
renders.

Shape of the doc, which this relies on:

    HEADING 1   Kingston Book Club Discussion Questions     (ignored)
    HEADING 2   "Book Title" Chapters 3 & 4 Discussion Questions
    HEADING 3   Meeting: Saturday, December 12, 2026 @ 10AM
    body        Discussion writer: Name
    body        Chapter 3: "Brambles"               bold + italic
    body        Question 1                          bold
    body        context / background                italic
    body        the question itself                 plain
    body        a passage quoted from the book      indented + italic

Sections run newest first in the doc; this sorts by the meeting date anyway, so
a section inserted in the wrong place still lands correctly on the site.

Google rewrites its CSS class names on every publish, so nothing here keys off
them by name: the page's own <style> block is parsed and each class resolved to
the properties that matter (italic, bold, indent).

Needs QUESTIONS_DOC_URL (repository variable) - the .../pub address of the
published doc. No API key: the published page is public.
"""

import datetime
import html
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_YML = REPO_ROOT / "_data" / "discussion-questions.yml"

DOC_URL = os.environ.get("QUESTIONS_DOC_URL", "").strip()
DRY_RUN = os.environ.get("DRY_RUN", "").lower() == "true"

# Paragraphs indented by at least this much are the book passages being quoted.
QUOTE_INDENT_PT = 18.0


def fail(msg):
    print("error: %s" % msg, file=sys.stderr)
    sys.exit(1)


# --------------------------------------------------------------------------
# the published page
# --------------------------------------------------------------------------

def fetch(url):
    r = requests.get(url, timeout=60, headers={"User-Agent": "kbc-questions-sync"})
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def parse_classes(page):
    """Resolve the page's .cN classes to the properties we care about."""
    classes = {}
    for block in re.findall(r"<style[^>]*>(.*?)</style>", page, re.S):
        for name, decls in re.findall(r"\.([A-Za-z0-9_-]+)\s*\{([^}]*)\}", block):
            props = classes.setdefault(name, {})
            for decl in decls.split(";"):
                if ":" not in decl:
                    continue
                key, _, value = decl.partition(":")
                props[key.strip().lower()] = value.strip().lower()
    return classes


def props_for(class_attr, classes):
    merged = {}
    for name in (class_attr or "").split():
        merged.update(classes.get(name, {}))
    return merged


def pt(value):
    m = re.match(r"^(-?[\d.]+)pt$", (value or "").strip())
    return float(m.group(1)) if m else 0.0


def is_italic(props):
    return props.get("font-style") == "italic"


def is_bold(props):
    weight = props.get("font-weight", "")
    if weight in ("bold", "bolder"):
        return True
    return weight.isdigit() and int(weight) >= 600


def unwrap_link(href):
    """Google routes links through google.com/url?q=... - give back the target."""
    if not href:
        return ""
    parts = urlparse(href)
    if parts.netloc.endswith("google.com") and parts.path == "/url":
        target = parse_qs(parts.query).get("q", [""])[0]
        if target:
            return target
    return href


# --------------------------------------------------------------------------
# paragraphs -> runs -> inline html
# --------------------------------------------------------------------------

TAG_RE = re.compile(r"<(/?)(span|a)\b([^>]*)>|<[^>]+>", re.S)


def runs_of(inner, classes, inherited):
    """Walk a paragraph's markup into (text, italic, bold, href) runs."""
    runs = []
    stack = [dict(props=inherited, href="")]
    pos = 0
    for m in TAG_RE.finditer(inner):
        text = inner[pos:m.start()]
        if text:
            top = stack[-1]
            runs.append((html.unescape(text), is_italic(top["props"]),
                         is_bold(top["props"]), top["href"]))
        pos = m.end()
        closing, tag, attrs = m.group(1), m.group(2), m.group(3)
        if not tag:
            continue                      # some other tag: ignored, text still kept
        if closing:
            if len(stack) > 1:
                stack.pop()
        else:
            props = dict(stack[-1]["props"])
            cls = re.search(r'class="([^"]*)"', attrs or "")
            props.update(props_for(cls.group(1) if cls else "", classes))
            href = stack[-1]["href"]
            if tag == "a":
                h = re.search(r'href="([^"]*)"', attrs or "")
                href = unwrap_link(html.unescape(h.group(1))) if h else href
            stack.append(dict(props=props, href=href))
    tail = inner[pos:]
    if tail:
        top = stack[-1]
        runs.append((html.unescape(tail), is_italic(top["props"]),
                     is_bold(top["props"]), top["href"]))
    return [r for r in runs if r[0]]


def to_html(runs):
    """Inline HTML for a paragraph. Only em/strong/a are ever emitted."""
    out = []
    for text, italic, bold, href in runs:
        piece = html.escape(text, quote=False)
        if bold:
            piece = "<strong>%s</strong>" % piece
        if italic:
            piece = "<em>%s</em>" % piece
        if href.startswith(("http://", "https://")):
            piece = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (
                html.escape(href, quote=True), piece)
        out.append(piece)
    return "".join(out).strip()


def classify(runs, indented):
    """Which of the doc's five paragraph roles this is."""
    if indented:
        return "quote"
    body = [r for r in runs if r[0].strip()]
    if not body:
        return "text"
    all_bold = all(r[2] for r in body)
    all_italic = all(r[1] for r in body)
    if all_bold and all_italic:
        return "subhead"     # a chapter, article, poem or story title
    if all_bold:
        return "label"        # "Question 1"
    if all_italic:
        return "note"         # background / context
    return "text"


# --------------------------------------------------------------------------
# document -> sections
# --------------------------------------------------------------------------

ELEMENT_RE = re.compile(r"<(h[1-6]|p)\b([^>]*)>(.*?)</\1>", re.S)
DATE_RE = re.compile(
    r"^\s*Meeting:\s*(?:(?P<weekday>\w+),\s*)?(?P<month>[A-Za-z]+)\s+(?P<day>\d{1,2})"
    r"(?:st|nd|rd|th)?,?\s*(?P<year>\d{4})\s*(?:@\s*(?P<time>.+?))?\s*$")
WRITER_RE = re.compile(r"^\s*Discussion writers?:\s*(.+?)\s*$", re.I)


def parse_doc(page):
    classes = parse_classes(page)
    start = page.find("doc-content")
    if start == -1:
        fail("the published page has no doc-content block - is the URL the .../pub address?")
    body = page[start:]

    sections = []
    current = None
    for m in ELEMENT_RE.finditer(body):
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        cls = re.search(r'class="([^"]*)"', attrs or "")
        props = props_for(cls.group(1) if cls else "", classes)
        runs = runs_of(inner, classes, props)
        text = "".join(r[0] for r in runs).strip()

        if tag == "h1":
            continue
        if tag == "h2":
            current = {"title": text, "blocks": []}
            sections.append(current)
            continue
        if current is None:
            continue
        if tag == "h3":
            d = DATE_RE.match(text)
            if d:
                current["date_text"] = text
                try:
                    current["date"] = datetime.date(
                        int(d.group("year")),
                        datetime.datetime.strptime(d.group("month")[:3], "%b").month,
                        int(d.group("day")))
                except ValueError:
                    pass
                current["time"] = (d.group("time") or "").strip()
            else:
                current["date_text"] = text
            continue
        if not text:
            continue
        w = WRITER_RE.match(text)
        if w and not current["blocks"]:
            current["writer"] = w.group(1)
            continue
        indented = pt(props.get("margin-left")) >= QUOTE_INDENT_PT
        current["blocks"].append({"kind": classify(runs, indented),
                                  "text": text,
                                  "html": to_html(runs)})
    return sections


def tidy_title(title):
    """'"Born Fi' Dead" Chapters 3 & 4 Discussion Questions' -> drop the boilerplate."""
    return re.sub(r"\s*Discussion Questions\s*$", "", title).strip()


def build(sections):
    out = []
    for sec in sections:
        if not sec.get("blocks"):
            continue
        date = sec.get("date")
        out.append({
            "title": tidy_title(sec["title"]),
            "date": date.isoformat() if date else "",
            "date_label": date.strftime("%B %-d, %Y") if date else sec.get("date_text", ""),
            "short_date": date.strftime("%b %-d").upper() if date else "",
            "year": date.strftime("%Y") if date else "",
            "time": sec.get("time", ""),
            "writer": sec.get("writer", ""),
            "slug": date.isoformat() if date else re.sub(r"[^a-z0-9]+", "-", sec["title"].lower()).strip("-"),
            "count": sum(1 for b in sec["blocks"] if b["kind"] == "label"),
            "blocks": sec["blocks"],
        })
    out.sort(key=lambda s: s["date"], reverse=True)
    return out


HEADER = """\
# GENERATED FILE - DO NOT EDIT BY HAND.
#
# Rewritten by .github/workflows/sync-questions.yml from the club's published
# Google Doc of discussion questions. To change what's here, edit the doc.
"""


def main():
    if not DOC_URL:
        fail("QUESTIONS_DOC_URL is not set")
    if "/pub" not in DOC_URL:
        fail("QUESTIONS_DOC_URL should be the published .../pub address of the doc")

    sections = build(parse_doc(fetch(DOC_URL)))
    if not sections:
        fail("no question sets found - the doc's layout may have changed")

    kinds = {}
    for sec in sections:
        for block in sec["blocks"]:
            kinds[block["kind"]] = kinds.get(block["kind"], 0) + 1
    print("%d question sets, %s to %s" % (len(sections), sections[-1]["date"], sections[0]["date"]))
    print("%d questions, paragraphs by kind: %s"
          % (sum(s["count"] for s in sections), kinds))

    payload = {"source": DOC_URL,
               "updated": datetime.date.today().isoformat(),
               "sets": sections}
    text = HEADER + "\n" + yaml.safe_dump(payload, allow_unicode=True, sort_keys=False,
                                          default_flow_style=False, width=100000)
    if DRY_RUN:
        print("dry run: %s left alone (%d bytes would be written)" % (OUT_YML.name, len(text)))
        return
    OUT_YML.write_text(text, encoding="utf-8")
    print("wrote %s" % OUT_YML.relative_to(REPO_ROOT))


if __name__ == "__main__":
    main()
