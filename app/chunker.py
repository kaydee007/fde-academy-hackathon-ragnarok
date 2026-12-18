"""Cuts each document into the unit people cite, and tags it.

Wordings, manual, guidelines   one chunk per clause or section ("clause F1", "section 7.3")
SOP                            one per paragraph, under its section heading
Circulars, memos, addenda      one per numbered paragraph, carrying the subject line
Manual Annexure C              one per endorsement, with its own status
Bulletins, FAQ, transcripts    one per bullet, question or call
Excel                          one per sheet, or per row for labour rates
Papers about one claim         one per file, tagged with the claim number

Tags: type, version, start, date, status, region, access and authority. Retrieval filters on them before ranking.
"""
import re
from dataclasses import dataclass, field
from datetime import date

from ingest import strip_planted

MONTHS = "January February March April May June July August September October November December".split()
DATE = r"(\d{1,2}\s*(?:" + "|".join(MONTHS) + r")\s*\d{4})"
CLAIM = re.compile(r"CL-26-\d{7}")
STAFF_ONLY = re.compile(r"\bfraud|\bSIU\b|password", re.I)


def to_date(s):
    m = re.search(r"(\d{1,2})\s*(" + "|".join(MONTHS) + r")\s*(\d{4})", s, re.I)
    return date(int(m[3]), MONTHS.index(m[2].capitalize()) + 1, int(m[1])) if m else None


@dataclass
class Chunk:
    file: str
    locator: str
    text: str
    type: str                   # wording, addon, manual, sop, circular, bulletin, ...
    title: str = ""
    status: str = "in_force"    # in_force, draft, archived, withdrawn, lapsed, superseded, proposed, other_insurer, not_yet
    version: int = 0            # wording version; 0 when it does not depend on one
    start: str = ""             # date the rule takes effect, ISO
    date: str = ""              # date of issue, ISO
    region: str = ""            # set when it binds one region only
    access: str = "all"         # all, staff, manager
    authority: int = 3          # 5 wording, 4 circular in force, 3 manual and SOP, 2 bulletin, 1 FAQ and brochure
    claim: str = ""
    links: list = field(default_factory=list)   # locators this chunk refers to
    id: int = -1

    @property
    def source(self):
        return f"{self.file}, {self.locator}" if self.locator else self.file

    @property
    def indexed(self):
        return f"{self.title}. {self.text}" if self.title else self.text


def tidy(text):
    """Drop running headers, footers and the fictional-document line."""
    out = []
    for line in text.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s or re.search(r"Fictional ?document|Insurance is not a real|Page \d+ of \d+|^General Insurance is not|^LaneSure$", s):
            continue
        if re.match(r"LaneSure General Insurance Limited (Policy wording|Add-on wording|Guideline|Policy LS|Brochure|Claims Dep|Region)", s):
            continue
        out.append(s)
    return out


def links_in(text):
    return (re.findall(r"LS/CL/\d{4}/\d+", text) + re.findall(r"(?:section|sections|under|See|see|and) (\d{1,2}\.\d{1,2})\b", text)
            + [f"SOP {n}" for n in re.findall(r"SOP section (\d+)", text)]
            + re.findall(r"\b(Schedule [A-C]|Annexure [A-E])\b", text)
            + [f"clause {c}" for c in re.findall(r"(?:clause|exception) ([A-Z]\d{1,2}[A-Z]?)\b", text)])


def status_of(doc, head):
    """Documents that never decide a LaneSure answer, whatever they say about themselves (manual 2.4, 2.5, 2.7)."""
    if re.search(r"_archive/|archive", doc.rel, re.I):
        return "archived"
    if re.search(r"\bDRAFT\b|under review|not yet accepted|Not approved", head) or doc.note == "tracked changes":
        return "draft"
    insurer = re.search(r"([A-Z]\w+) (?:General|Health|Life) Insurance (?:Limited|Policy)", head)
    if "Other_Insurers" in doc.rel or "different insurer" in head or (insurer and insurer[1].lower() != "lanesure"):
        return "other_insurer"
    return "in_force"


def clauses(lines, ident, heading=r"(?:Part [A-Z]\.|Section [A-Z]:|\d{1,2}\. [A-Z])"):
    """Group lines under clause numbers. Yields (number, heading, text)."""
    number, head, buf = None, "", []
    for line in lines:
        m = re.match(rf"({ident})\s+(\S.*)", line)
        if m:
            if number:
                yield number, head, " ".join(buf)
            number, buf = m[1], [m[2]]
        elif re.match(heading, line) or re.match(r"(Schedule|Annexure) [A-Z]:", line):
            if number:
                yield number, head, " ".join(buf)
            number, buf, head = None, [], re.sub(r"^(Part [A-Z]\.|Section [A-Z]:|\d{1,2}\.)\s*", "", line)
        elif number:
            buf.append(line)
    if number:
        yield number, head, " ".join(buf)


def blocks(lines, pattern):
    """Split lines into (heading, body lines) at each line that matches pattern."""
    head, body = None, []
    for line in lines:
        if re.match(pattern, line):
            if head:
                yield head, body
            head, body = line, []
        elif head:
            body.append(line)
    if head:
        yield head, body


def chunk_documents(docs, today):
    out = []

    def add(doc, locator, text, type, **kw):
        text, _ = strip_planted(text)
        if text.strip():
            c = Chunk(doc.name, locator, text.strip(), type, **kw)
            c.links = links_in(text)
            if c.access == "all" and STAFF_ONLY.search(text):
                c.access = "staff"
            out.append(c)

    for doc in docs:
        if not doc.legible:
            claim = CLAIM.search(doc.text)
            add(doc, "", f"{doc.name} is on file but cannot be read.", "unreadable", status="unreadable", access="staff",
                claim=claim[0] if claim else "")
            continue
        lines = tidy(doc.text)
        head = " ".join(lines[:12])
        base = {"status": status_of(doc, head)}

        if doc.kind == "excel":
            for sheet, rows in doc.sheets.items():
                rows = [[c for c in r if c is not None] for r in rows]
                rows = [r for r in rows if r]
                old = "superseded" in sheet.lower()
                if re.search(r"garage_id", str(rows)):
                    continue                    # the register is read by rules.py, row by row
                if re.search(r"per panel", str(rows)):
                    for r in rows[1:]:
                        if len(r) > 4:
                            add(doc, f"sheet {sheet}", "Labour rate for " + ", ".join(f"{h}: {v}" for h, v in zip(rows[0], r)),
                                "rates", status="superseded" if old else "in_force")
                else:
                    add(doc, f"sheet {sheet}", "\n".join(" | ".join(map(str, r)) for r in rows), "rates",
                        title=f"Rate table {sheet.replace('_', ' ')}", authority=3)
            continue
        if doc.kind == "csv":
            for r in doc.sheets["rows"]:
                if "claim_no" in r:
                    add(doc, f"email of {r['sent_on']}", f"{r['subject']}. {r['body']}", "email", access="staff", claim=r["claim_no"])
                else:
                    text = "; ".join(str(v) for v in r.values())
                    if "password" not in text.lower():  # a secret is used to open its file and is never indexed
                        add(doc, next(iter(r.values())), text, "it_ticket", access="staff", authority=1)
            continue

        if re.search(r"Special Investigation Unit", head):
            for claim, body in blocks(lines, r"CL-26-\d{7}$"):
                add(doc, f"case {claim}", " ".join(body), "siu", access="manager", claim=claim, title=f"SIU case summary {claim}")
        elif re.search(r"Policy Wording", doc.text) and base["status"] != "other_insurer":
            v = re.search(r"Version (\d+)", doc.text)
            when = re.search(r"on or after " + DATE, " ".join(lines))
            kw = dict(base, version=int(v[1]) if v else 0, start=str(to_date(when[1])) if when else "", authority=5)
            for n, part, text in clauses(lines, r"[A-Z]\d{1,2}[A-Z]?"):
                add(doc, f"clause {n}", text, "wording", title=f"Private car wording v{kw['version']}, {part}", **kw)
            for h, body in blocks(lines, r"Schedule [A-Z]:"):
                add(doc, h.split(":")[0], h + "\n" + "\n".join(body), "wording", title=f"Private car wording v{kw['version']}", **kw)
        elif re.search(r"Add-on wording", doc.text) and base["status"] == "in_force":
            for n, part, text in clauses([re.sub(r"^(.*add-on) \(code (\w+)\)$", r"1. A \1 (\2)", l) for l in lines], r"[A-Z]\d{1,2}"):
                add(doc, f"clause {n}", text, "addon", title=part.replace("A ", "", 1), authority=5, **base)
        elif re.search(r"Motor Claims Manual", lines[0] if lines else ""):
            chunk_manual(doc, lines, add, today)
        elif re.search(r"Standard Operating Procedure", head):
            section = ""
            for line in lines:
                m = re.match(r"(\d{1,2})\. (.+)", line)
                if m and len(line) < 60:
                    section, name = m[1], m[2]
                elif section:
                    add(doc, f"section {section}", line, "sop", title=f"Claims desk SOP, {name}", **base)
        elif doc.rel.startswith("11_") or "Weekly Bulletin" in head:
            week = re.search(r"(\d{4}-\d{2}-\d{2})", doc.name)
            items = [l[2:] for l in lines if l.startswith("- ")]
            for i, item in enumerate(items, 1):
                add(doc, f"item {i}", item, "bulletin", title=f"Weekly bulletin {week[1]}" if week else "Weekly bulletin",
                    date=week[1] if week else "", authority=2, **base)
        elif re.search(r"Circular ?LS/CL/|^Memo |Memo NR|Rate ?Card ?Addendum", " ".join(lines[:4])):
            chunk_notice(doc, lines, add, base)
        elif doc.kind in ("scan", "image", "audio") or (CLAIM.search(head) and len(doc.text) < 3000 and doc.kind != "markdown"):
            claim = CLAIM.search(re.sub(r"-\s+", "-", " ".join(lines)))
            kinds = {"audio": "recorded helpline call", "scan": "letter or scan", "image": "photo or screenshot"}
            kind = ("surveyor field note" if "Field Note" in doc.text else "customer chat" if "Chat" in doc.text
                    else "authorisation letter" if "authoris" in doc.text.lower() else kinds.get(doc.kind, "claim paper"))
            add(doc, {"audio": "recording", "scan": "page 1", "image": "image"}.get(doc.kind, "page 1"), "\n".join(lines),
                "claim_paper", title=kind.capitalize(), access="staff", claim=claim[0] if claim else "", **base)
        elif doc.kind == "markdown" and "## Call" in doc.text:
            for h, body in blocks(lines, r"## Call"):
                add(doc, h.strip("# ").split(",")[0], " ".join([h.strip("# ")] + body), "transcript", access="staff", authority=1, **base)
        elif doc.kind == "markdown":
            for h, body in blocks(lines, r"\*\*"):
                add(doc, h.strip("*"), h.strip("*") + " " + " ".join(body), "faq", title="Customer FAQ", authority=1, **base)
        else:
            found = [(n, p, t) for n, p, t in clauses(lines, r"[A-Z]\d{1,2}[A-Z]?")]
            title = lines[0] if lines else doc.name
            if len(found) > 2:
                for n, part, text in found:
                    add(doc, f"clause {n}", text, "policy", title=f"{title}, {part}".strip(", "), **base)
                if "Material" in doc.text:
                    add(doc, "section 1, material table", "Part and material group: " +
                        "; ".join(f"{r[0]}: {r[1]}".replace("\n", " ") for t in doc.tables for r in t if len(r) == 2), "policy", title=title, **base)
            else:
                add(doc, "page 1", " ".join(lines), "brochure" if "rochure" in doc.text else "notice", title=title, authority=1, **base)

    apply_circular_chain(out, today)
    for i, c in enumerate(out):
        c.id = i
    return out


def chunk_manual(doc, lines, add, today):
    start = max(i for i, l in enumerate(lines) if l.startswith("1. Definitions"))
    body = lines[start:]
    cut = next(i for i, l in enumerate(body) if l.startswith("Annexure A:"))
    notes = [l for l in body[:cut] if l.startswith("†")]
    for n, part, text in clauses([l for l in body[:cut] if l not in notes], r"\d{1,2}\.\d{1,2}"):
        if "†" in text:                         # a footnote belongs to the clause that carries the dagger
            text += " " + " ".join(notes)
        add(doc, f"section {n}", text, "manual", title=f"Motor Claims Manual, {part}")
    for h, rows in blocks(body[cut:], r"Annexure [A-Z]:"):
        name = h.split(":")[0]
        if "endorsement" in h.lower():
            for t in doc.tables:
                for r in t:
                    if len(r) == 5 and re.match(r"E-\s*\d+", r[0] or ""):
                        no, amends, change, eff, state = (re.sub(r"\s+", " ", x or "") for x in r)
                        no, when = no.replace(" ", ""), to_date(eff)
                        status = ("withdrawn" if "Withdrawn" in state else "proposed" if not state.startswith("Approved")
                                  else "not_yet" if when and when > today else "in_force")
                        target = f"section {amends}" if re.match(r"\d", amends) else amends
                        add(doc, f"{name}, endorsement {no}", f"Endorsement {no} amends {target}: {change} Effective {eff}. Status: {state}.",
                            "endorsement", title="Motor Claims Manual, register of endorsements", status=status, start=str(when or ""), authority=4)
        else:
            parts = list(blocks(rows, r"Situation [A-Z]$|Q\. "))
            if parts:
                for sub, txt in parts:
                    add(doc, f"{name}, {sub}" if sub.startswith("Sit") else name, f"{sub} {' '.join(txt)}", "manual", title=f"Motor Claims Manual, {h}")
            else:
                add(doc, name, "\n".join(dict.fromkeys(rows)), "manual", title=f"Motor Claims Manual, {h}")


def chunk_notice(doc, lines, add, base):
    text = "\n".join(lines)
    number = re.search(r"LS/CL/\d{4}/\d+|[A-Z]{2}-\d/\d{4}/\d+|RC-\d{4}-\d+", text)
    issued = re.search(r"(?:Date:|Approved) ?" + DATE, text)
    subject = re.search(r"Subject: ?(.+(?:\n(?!\d\.).+)?)", text)
    title = re.sub(r"\s+", " ", subject[1]) if subject else lines[0]
    kind = "circular" if number and number[0].startswith("LS/CL") else "memo" if number and "/" in number[0] else "addendum"
    region = re.search(r"Region (\w+-\d)", text) if kind == "memo" else None
    kw = dict(base, date=str(to_date(issued[1])) if issued else "", region=region[1] if region else "", authority=4)
    for h, body in blocks([l for l in lines if not re.match(r"Head of Claims|Regional Claims Head|HEAD ?OF", l)], r"\d\. ?\D"):
        m = re.match(r"(\d)\. ?(.*)", h)
        add(doc, f"paragraph {m[1]}", " ".join([m[2]] + body) if kind != "addendum" else "\n".join([m[2]] + body),
            kind, title=f"{kind.capitalize()} {number[0] if number else ''}: {title}", **kw)


def apply_circular_chain(chunks, today):
    """Work out which circulars are still in force: withdrawn by a later one, or lapsed at the end of their period."""
    def number(c):
        m = re.search(r"LS/CL/\d{4}/\d+", c.title)
        return m[0] if m else None
    for c in [c for c in chunks if c.type == "circular"]:
        gone = re.search(r"(LS/CL/\d{4}/\d+).{0,60}withdrawn", c.text)
        when = to_date(c.text) if gone else None
        if gone and (when is None or when <= today):
            for o in chunks:
                if o.type == "circular" and number(o) == gone[1]:
                    o.status = "withdrawn"
        lapse = re.search(r"lapses on " + DATE, c.text)
        if lapse and to_date(lapse[1]) < today:
            for o in chunks:
                if o.type == "circular" and number(o) == number(c):
                    o.status = "lapsed"
        begins = re.search(r"[Ww]ith effect from " + DATE, c.text)
        if begins and not gone:
            c.start = str(to_date(begins[1]))
            if to_date(begins[1]) > today:
                c.status = "not_yet"
