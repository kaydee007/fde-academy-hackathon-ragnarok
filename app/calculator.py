"""The claims database, read-only, and the arithmetic on it. Amounts never come from a language model."""
import os
import re
import sqlite3
from datetime import date, timedelta

D = date.fromisoformat


def inr(n):
    """Indian digit grouping: 109200 -> ₹1,09,200"""
    s = str(int(round(n)))
    head, tail = s[:-3], s[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return "₹" + (head + "," if head else "") + tail


def nice(d):
    d = D(d) if isinstance(d, str) else d
    return f"{d.day} {d:%B %Y}"


def completed_months(a, b):
    return (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)


class Claims:
    def __init__(self, data_dir, rules, today):
        self.path = os.path.abspath(os.path.join(data_dir, "database", "lanesure_claims.db")).replace("\\", "/")
        self.rules, self.today = rules, today

    def connect(self):
        c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        return c

    def q(self, sql, *args):
        c = self.connect()
        try:
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()

    def claim(self, no):
        r = self.q("""SELECT c.*, p.customer_id, p.start_date, p.end_date, p.wording_version, p.make, p.model, p.engine_cc,
                      p.registration_no, p.registration_date, p.idv, p.voluntary_deductible, p.addons, p.ncb_pct, u.full_name
                      FROM claims c JOIN policies p USING (policy_no) JOIN customers u USING (customer_id) WHERE claim_no = ?""", no)
        return r[0] if r else None

    def policy(self, no):
        r = self.q("SELECT * FROM policies WHERE policy_no = ?", no)
        return r[0] if r else None

    def customer(self, cid):
        r = self.q("SELECT * FROM customers WHERE customer_id = ?", cid)
        return r[0] if r else None

    def claims_of(self, cid):
        return self.q("""SELECT c.*, p.start_date, p.make, p.model FROM claims c JOIN policies p USING (policy_no)
                         WHERE customer_id = ? ORDER BY intimation_date DESC""", cid)

    def policies_of(self, cid):
        return self.q("SELECT * FROM policies WHERE customer_id = ? ORDER BY start_date DESC", cid)

    def position(self, claim):
        """Which claim of the policy year this is, in order of intimation, rejected claims not counted (add-on clause N3)."""
        rows = self.q("SELECT claim_no FROM claims WHERE policy_no = ? AND status != 'rejected' ORDER BY intimation_date, claim_no",
                      claim["policy_no"])
        nos = [r["claim_no"] for r in rows]
        return nos.index(claim["claim_no"]) + 1 if claim["claim_no"] in nos else len(nos) + 1

    def payable(self, claim):
        """Clause C8, with C7 for a total loss. Returns the amount, the working in words, and the sources."""
        R, start = self.rules, D(claim["start_date"])
        w = R.governing(start)
        rates, rate_src = R.rates(start)
        items = self.q("SELECT * FROM claim_items WHERE claim_no = ?", claim["claim_no"])
        if not items:
            return None
        addons = set((claim["addons"] or "").split(",")) - {""}
        months = completed_months(D(claim["registration_date"]), D(claim["loss_date"]))
        nth = self.position(claim)
        nil = "ZD" in addons and nth <= R.zd_claims
        parts = labour = consumables = gross = excluded = cut = 0
        lines = []
        for i in items:
            cost, work, m = i["part_cost"], i["labour_cost"], i["material"].lower()
            gross += cost + work
            if i["category"] == "engine" and claim["cause"] == "flood_engine" and "EP" not in addons:
                excluded += cost + work
                continue
            labour += work
            if m == "consumable":
                if "CON" in addons:
                    consumables += cost
                continue
            rate = R.metal_rate(rates, months) if m == "metal" else rates[m]
            if nil and m not in R.zd_excluded:
                rate = 0
            cut += cost * rate / 100
            parts += cost * (100 - rate) / 100
            lines.append(f"{i['part_name']} ({m}) {inr(cost)} less {rate}%")
        if w["cap"] is not None:
            consumables = min(consumables, w["cap"])
        limit_cc, low, high = w["deductible"]
        compulsory = low if claim["engine_cc"] <= limit_cc else high
        voluntary = claim["voluntary_deductible"] or 0
        total_loss = gross > claim["idv"] * w["total_loss"] / 100
        f = w["file"]
        src = [f"{f}, clause C8", rate_src, f"{f}, Schedule B", "database: claims, claim_items, policies"]
        if total_loss:
            value = max(0, claim["idv"] - compulsory - voluntary)
            how = (f"Repairs of {inr(gross)} exceed {w['total_loss']}% of the insured value of {inr(claim['idv'])}, so this is a constructive total "
                   f"loss under clause C7: {inr(claim['idv'])} less the compulsory deductible of {inr(compulsory)} and the voluntary "
                   f"deductible of {inr(voluntary)}.")
            src = [f"{f}, clause C7"] + src[2:]
        else:
            value = max(0, int(parts + labour + consumables - compulsory - voluntary + 0.5))
            how = (f"Parts after depreciation {inr(parts)} (depreciation {inr(cut)}), plus labour {inr(labour)}"
                   + (f", plus consumables {inr(consumables)}" if consumables else "")
                   + f", less the compulsory deductible of {inr(compulsory)}"
                   + (f" and the voluntary deductible of {inr(voluntary)}" if voluntary else "") + ".")
            if nil:
                how += f" Nil Depreciation applies: this is claim {nth} of the policy year."
                src.append(R.addon_src["covered"])
            elif "ZD" in addons:
                how += f" Nil Depreciation does not apply: it covers the first {R.zd_claims} claims of a policy year and this is claim {nth}."
                src.append(R.addon_src["count"])
            if excluded:
                how += f" Engine damage of {inr(excluded)} from water is excluded under clause E4, because the policy has no Engine Protect."
                src.append(f"{f}, clause E4")
            if any(i["material"] == "consumable" for i in items) and not consumables:
                how += " Consumables are not paid without that add-on."
        return {"value": value, "how": how, "lines": lines, "sources": src, "version": w["version"], "total_loss": total_loss}

    def approver(self, claim):
        """Who may approve: SOP section 5, as varied by a circular in force for the region and class of claim."""
        R, p = self.rules, self.payable(claim)
        value = claim["payable_amount"] if claim["payable_amount"] is not None else p and p["value"]
        if value is None:
            return None
        if p and p["total_loss"]:
            return {"role": "Head of Claims", "value": value, "sources": [R.approval["source"], p["sources"][0], "database: claims, claim_items"],
                    "why": "every constructive total loss goes to the Head of Claims"}
        day = D(claim["last_updated"]) if claim["status"] in ("approved", "settled") and claim["last_updated"] else self.today
        rule, src = R.approval, R.approval["source"]
        for a in sorted(R.authority, key=lambda a: (a["rank"], a["issued"])):
            if (claim["cause"].startswith("flood") or not a["flood"]) and claim["loss_city"] in a["cities"] \
                    and a["since"] <= D(claim["intimation_date"]) < a["until"] and a["issued"] <= day:
                rule, src = a, a["source"]
        manager = rule["manager"] or R.approval["manager"]
        role = "Claims Executive" if value <= rule["executive"] else "Claims Manager" if value <= manager else "Head of Claims"
        why = f"a Claims Executive may approve up to {inr(rule['executive'])} and a Claims Manager up to {inr(manager)} on this claim"
        return {"role": role, "value": value, "why": why, "sources": list(dict.fromkeys([src, R.approval["source"], "database: claims, claim_items, policies"]))}

    def timely(self, claim):
        """Was it intimated within clause F1 of the governing wording, or within a relief circular?"""
        w = self.rules.governing(D(claim["start_date"]))
        loss, told = D(claim["loss_date"]), D(claim["intimation_date"])
        gap = (told - loss).days
        for r in self.rules.relief:
            if claim["cause"].startswith("flood") and r["from"] <= loss <= r["to"] and claim["loss_city"] in r["cities"]:
                return {"ok": gap <= r["days"], "gap": gap, "limit": f"{r['days']} days", "relief": True,
                        "sources": [r["source"], f"{w['file']}, clause F1", "database: claims, policies"]}
        return {"ok": gap <= w["limit_days"], "gap": gap, "limit": w["limit"], "relief": False,
                "sources": [f"{w['file']}, clause F1", "database: claims, policies"]}

    def due(self, raised):
        return raised + timedelta(days=self.rules.grievance["days"])

    # ---------- free-form counts, for staff ----------

    BLOCKED = {"claims_executive": {("customers", "phone"), ("customers", "email"), ("claims", "fraud_flag"), ("staff", "email")},
               "claims_manager": set()}

    def run_select(self, sql, role):
        """Run one SELECT written by a model. SQLite itself refuses writes, other statements and columns the role may not read."""
        sql = sql.strip().rstrip(";")
        if ";" in sql or not re.match(r"(select|with)\b", sql, re.I):
            raise ValueError("only one SELECT is allowed")
        blocked = self.BLOCKED[role]
        tables = {"customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances"}

        def guard(action, a, b, *_):
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
                return sqlite3.SQLITE_OK if b != "load_extension" else sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_READ and a in tables and (a, b) not in blocked:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        c = self.connect()
        try:
            c.set_authorizer(guard)
            steps = [0]

            def stop():
                steps[0] += 1
                return steps[0] > 200
            c.set_progress_handler(stop, 100000)
            return [dict(r) for r in c.execute(sql).fetchmany(50)]
        finally:
            c.close()
