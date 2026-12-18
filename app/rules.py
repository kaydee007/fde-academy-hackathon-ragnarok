"""Turns the rules in the documents into values the code can compute with, each with the source that decides it.

Nothing here is typed in by hand: rates, limits, dates and cities are parsed from the chunks at startup, so a changed
document changes the answer. Patterns tolerate the missing spaces and o-for-0 slips of raw OCR.
"""
import re
from datetime import date

from chunker import DATE, to_date

AMOUNT = r"(?:₹|Rs\.?)?\s*([\doO][\doO,.]*[\doO])"
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def rx(pattern, text):
    """Search with every space optional, so that 'ClaimsExecutive approves' still matches."""
    return re.search(pattern.replace(" ", r"\s*"), text, re.I | re.S)


def amount(s):
    return int(re.sub(r"\D", "", s.lower().replace("o", "0")))


def percent(s):
    return 0 if s.strip().lower() == "nil" else int(re.sub(r"\D", "", s))


def rates_from(text):
    """Schedule A, or a table that replaces it: rates by material, and by age in months for metal."""
    r = {"metal": []}
    for line in text.splitlines():
        m = re.search(r"(\d+ ?%|Nil)\s*$", line)
        if not m:
            continue
        low, value = line.lower(), percent(m[1])
        if re.search(r"rubber|plastic", low):
            r["plastic"] = r["rubber"] = value
        elif "tyre" in low:
            r["tyre"] = r["battery"] = value
        elif "fibreglass" in low:
            r["fibreglass"] = value
        elif "glass" in low:
            r["glass"] = value
        elif re.search(r"exceeding|metal|above", low):
            body = low[:m.start()]
            ages = [int(n) * (12 if u.startswith("year") else 1) for n, u in re.findall(r"(\d+) ?(months?|years?)", body)]
            if ages:
                open_ended = re.match(r"exceeding|.*above", body) and len(ages) == 1
                r["metal"].append((10 ** 6 if open_ended else ages[-1], value))
    return r


class RuleBook:
    def __init__(self, chunks, docs, today):
        self.chunks, self.today = chunks, today
        self.notes = []
        for name in ("wordings", "addons", "materials", "limits", "circulars", "manual", "garages", "labour"):
            try:
                getattr(self, "_" + name)(docs)
            except Exception as e:              # a changed document must not stop the service
                self.notes.append(f"{name}: {type(e).__name__}: {e}")
                print(f"rule book: could not read {name}: {type(e).__name__}: {e}")

    def find(self, type, pattern, status="in_force", **match):
        for c in self.chunks:
            if c.type == type and (status is None or c.status == status) and all(getattr(c, k) == v for k, v in match.items()) \
                    and rx(pattern, c.text):
                return c

    # ---------- wordings ----------

    def _wordings(self, docs):
        self.wordings = {}
        for c in self.chunks:
            if c.type != "wording" or c.status != "in_force":
                continue
            w = self.wordings.setdefault(c.version, {"version": c.version, "file": c.file, "start": date.fromisoformat(c.start),
                                                     "cap": None, "clauses": {}})
            w["clauses"][c.locator.replace("clause ", "")] = c
        for w in self.wordings.values():
            cl = w["clauses"]
            n, unit = rx(r"within (\d+) (hours|days) of the loss", cl["F1"].text).groups()
            w["limit"], w["limit_days"] = f"{n} {unit.lower()}", int(n) / (24 if unit.lower() == "hours" else 1)
            w["rates"] = rates_from(cl["Schedule A"].text)
            rows = re.findall(r"(?:Up to[^\n]*?|Above) ([\d,]+) cc\s*₹?([\d,]+)", cl["Schedule B"].text)
            w["deductible"] = (amount(rows[0][0]), amount(rows[0][1]), amount(rows[1][1]))   # cc limit, up to it, above it
            cap = rx(r"up to ₹([\d,]+) per claim", cl["C4A"].text)
            w["cap"] = amount(cap[1]) if cap else None
            w["total_loss"] = int(rx(r"exceeds (\d+) ?%", cl["C7"].text)[1])
        # A rate card that replaces Schedule A for policies from a later date
        self.rate_cards = []
        for c in self.chunks:
            if c.type == "addendum" and rx(r"replace Schedule A", c.text) and (m := rx(r"on or after " + DATE, c.text)):
                table = next(t for t in self.chunks if t.file == c.file and "%" in t.text)
                self.rate_cards.append({"start": to_date(m[1]), "rates": rates_from(table.text), "chunk": table})

    def governing(self, start):
        """Clause A2: the policy start date picks the wording."""
        fit = [w for w in self.wordings.values() if w["start"] <= start]
        return max(fit, key=lambda w: w["start"]) if fit else None

    def rates(self, start):
        """(rates, source) for a policy that starts on this date."""
        fit = [r for r in self.rate_cards if r["start"] <= start]
        if fit:
            card = max(fit, key=lambda r: r["start"])
            return card["rates"], card["chunk"].source
        w = self.governing(start)
        return w["rates"], f"{w['file']}, Schedule A"

    @staticmethod
    def metal_rate(rates, months):
        return next(r for limit, r in rates["metal"] if months <= limit)

    # ---------- add-ons and materials ----------

    def _addons(self, docs):
        n3 = self.find("addon", r"first \w+ own-damage claims")
        self.zd_claims = WORDS[rx(r"first (\w+?) own-damage", n3.text)[1].lower()]
        n2 = self.find("addon", r"not covered by this add-on")
        self.zd_excluded = {m for w, m in (("tyre", "tyre"), ("batter", "battery"), ("plastic", "plastic"), ("glass", "glass"))
                            if w in n2.text.lower().split("not covered")[0]}
        self.addon_src = {"covered": self.find("addon", r"not deduct depreciation").source, "excluded": n2.source, "count": n3.source,
                          "consumables": self.find("addon", r"pays for consumables").source,
                          "engine": self.find("addon", r"damage to the engine").source}

    def _materials(self, docs):
        """Part name -> material, from the manual's parts reference (Annexure E)."""
        c = next(c for c in self.chunks if c.type == "manual" and c.locator == "Annexure E")
        self.parts, self.parts_src = {}, c.source
        for line in c.text.splitlines():
            m = re.fullmatch(r"(.+?) (Plastic|Metal|Fibreglass|Glass|Tyre|Battery|Rubber|Consumable)", line)
            if m:
                self.parts[m[1].lower()] = m[2].lower()
        self.tiers = {m[1]: int(m[2]) for m in re.finditer(r"^([A-Z][a-z]+) ([123])$", c.text, re.M)}

    # ---------- desk limits and circulars ----------

    def _limits(self, docs):
        ex = self.find("sop", r"Claims Executive approves a payable amount up to")
        mg = self.find("sop", r"Claims Manager approves up to")
        self.approval = {"executive": amount(rx("up to " + AMOUNT, ex.text)[1]), "manager": amount(rx("up to " + AMOUNT, mg.text)[1]),
                         "source": ex.source}
        ph = self.find("sop", r"physical survey when the garage estimate exceeds")
        self.photo_sop = {"limit": amount(rx("exceeds " + AMOUNT, ph.text)[1]), "source": ph.source}
        g = self.find("policy", r"resolves it within \d+ days")
        self.grievance = {"days": int(rx(r"resolves it within (\d+) days", g.text)[1]), "source": g.source}
        esc = self.find("policy", r"within \d+ days of escalation")
        self.grievance["officer_days"] = int(rx(r"within (\d+) days of escalation", esc.text)[1]) if esc else None

    def _circulars(self, docs):
        self.relief, self.photo, self.authority = [], [], []
        self.regions = {}
        for c in self.chunks:
            m = re.match(r"Region (\w+-\d): The claims region made up of (.+?)\.", c.text)
            if c.type == "manual" and m:
                self.regions[m[1]] = [x.strip() for x in re.split(r",| and ", m[2]) if x.strip()]
        by_file = {}
        for c in self.chunks:
            if c.type in ("circular", "memo"):
                by_file.setdefault(c.file, []).append(c)
        for group in by_file.values():
            text = "\n".join(c.text for c in group)
            first, flood = group[0], bool(rx(r"flood|rainfall|waterlogging", text))
            issued = date.fromisoformat(first.date) if first.date else date.min
            region = next((r for r in self.regions if rx(r"Region " + r, first.title + text)), None)
            cities = [x for r in self.regions.values() for x in r if x in text] or self.regions.get(region, [])
            # relief from the intimation limit
            on_time = next((c for c in group if rx(r"intimated within (\d+) days of the loss is treated", c.text)), None)
            span = rx(r"between " + DATE + " and " + DATE, text)
            if on_time and span:
                named = rx(r"between.*?\d{4} in ([^.]+)", text)
                self.relief.append({"days": int(rx(r"within (\d+) days", on_time.text)[1]), "from": to_date(span[1]), "to": to_date(span[2]),
                                    "cities": [x.strip() for x in re.split(r",|(?<=[a-z]) ?and ", named[1])], "source": on_time.source})
            # photo assessment limit
            for c in group:
                m = rx(r"collision claim may be assessed on photographs when the garage estimate is (?:up)? ?(?:to)? ?" + AMOUNT, c.text)
                when = rx(r"with effect from " + DATE, c.text)
                if m and when:
                    end = next((to_date(x.text) for x in self.chunks if x.type == "circular" and "withdrawn" in x.text
                                and (n := re.search(r"LS/CL/\d{4}/\d+", c.title)) and n[0] in x.text), None)
                    self.photo.append({"limit": amount(m[1]), "from": to_date(when[1]), "to": end, "source": c.source})
            # approval authority
            for c in group:
                m = rx(r"Claims Executive (?:approves|may approve) a payable amount up to " + AMOUNT, c.text)
                since = rx(r"intimated on or after\.? ?" + DATE, text)
                if m and c.status == "in_force" and since:
                    until = rx(r"and before " + DATE, text)
                    mg = rx(r"and up to " + AMOUNT + " is approved by a Claims Manager", c.text)
                    self.authority.append({"executive": amount(m[1]), "manager": amount(mg[1]) if mg else None, "flood": flood,
                                           "since": to_date(since[1]), "until": to_date(until[1]) if until else date.max,
                                           "issued": issued, "cities": cities, "source": c.source, "rank": c.authority + (c.type == "circular")})

    def photo_limit(self, day):
        """The limit for collision claims on a day, following the chain of circulars (manual 2.3 and 4.2)."""
        live = [p for p in self.photo if p["from"] <= day and (p["to"] is None or day < p["to"])]
        return max(live, key=lambda p: p["from"]) if live else self.photo_sop

    # ---------- manual ----------

    def _manual(self, docs):
        metro = self.find("manual", r"Metro City: Each of the following cities")
        self.metro = [x.strip() for x in re.split(r",| and ", rx(r"no wider area: (.+?)\.", metro.text)[1]) if x.strip()]
        self.metro_src = metro.source
        tow = self.find("manual", r"reimburses towing up to")
        self.towing = {"metro": (amount(rx("up to " + AMOUNT, tow.text)[1]), tow.source),
                       "other": (amount(rx("and up to " + AMOUNT, tow.text)[1]), tow.source)}
        self.towing_base, self.towing_proposed = dict(self.towing), {}
        for e in sorted((c for c in self.chunks if c.type == "endorsement" and "amends section 7.3" in c.text), key=lambda c: c.start):
            key = "metro" if rx(r"within a Metro City", e.text) else "other"
            value = re.search(r"₹([\d,]+)", e.text)
            if value and e.status == "in_force":
                self.towing[key] = (amount(value[1]), e.source)
            elif value and e.status in ("proposed", "not_yet"):
                self.towing_proposed[key] = (amount(value[1]), e.source, e.status)
        odo = self.find("manual", r"odometer reading exceeds")
        self.high_use = {"km": amount(rx("exceeds " + AMOUNT, odo.text)[1]), "source": odo.source}
        night = self.find("manual", r"Night-time loss: A loss")
        a, b = re.search(r"between (\d+) PM and (\d+) AM", night.text).groups()
        self.night = {"from": int(a) + 12, "to": int(b), "source": self.find("manual", r"night-time loss.*always surveyed physically").source}

    # ---------- garages and labour ----------

    def _garages(self, docs):
        self.register, self.events, self.register_src, self.register_date = {}, {}, "", None
        for d in docs:
            for sheet, rows in d.sheets.items():
                if d.kind != "excel" or not any(r and "garage_id" in [str(c) for c in r] for r in rows):
                    continue
                head = next(i for i, r in enumerate(rows) if r and r[0] == "garage_id")
                self.register_src = f"{d.name}, sheet {sheet}"
                self.register_date = to_date(str(rows[0][0])) or date(2026, 11, 1)
                for r in rows[head + 1:]:
                    if r[0]:
                        self.register[r[0]] = {"name": r[1], "city": r[2], "cashless": str(r[3]).lower() == "yes", "since": str(r[4])}
        for c in self.chunks:
            if c.type != "bulletin":
                continue
            g, days = re.search(r"G-\d{3}", c.text), [to_date(x) for x in re.findall(DATE, c.text)]
            if not g or not days or not re.search(r"cashless network", c.text):
                continue
            on = not re.search(r"is suspended", c.text)
            log = self.events.setdefault(g[0], [])
            if c.text.startswith("Correction") and len(days) > 1:   # "from 15 June 2026, not 8 June 2026"
                log[:] = [e for e in log if not (e["day"] == days[1] and e["on"] == on)]
            log.append({"day": days[0], "on": on, "source": c.source, "text": c.text})
        for log in self.events.values():
            log.sort(key=lambda e: e["day"])

    def garage_on(self, gid, day):
        """Is this garage cashless on this day? Register as changed by the bulletins up to that day (manual 12.1)."""
        entry = self.register.get(gid)
        log = self.events.get(gid, [])
        past = [e for e in log if e["day"] <= day]
        if past and (day < self.register_date or past[-1]["day"] > self.register_date):
            return past[-1]["on"], past[-1]
        if day < self.register_date and log and log[0]["day"] <= self.register_date:
            return not log[0]["on"], log[0]         # before the first change it was the other way round
        if entry is None:
            return None, None
        return entry["cashless"], past[-1] if past and past[-1]["on"] == entry["cashless"] else None

    def _labour(self, docs):
        self.labour = {}
        for c in self.chunks:
            if c.type == "rates" and c.status == "in_force" and c.text.startswith("Labour rate for"):
                op = re.search(r"Operation: ([^,]+), Unit: ([^,]+)", c.text)
                self.labour[op[1].lower()] = {"unit": op[2], "source": c.source,
                                              **{int(t): int(float(v)) for t, v in re.findall(r"Tier (\d) \(₹\): ([\d.]+)", c.text)}}
