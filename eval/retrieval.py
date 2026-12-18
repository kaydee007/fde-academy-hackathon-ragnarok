"""Measures retrieval on its own: is the clause that decides the answer among the first results?

    python eval/retrieval.py
Four set-ups are compared, so each design choice shows its own effect. Nothing here uses a language model.
"""
import os
import sys
from collections import defaultdict
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.stdout.reconfigure(encoding="utf-8")
import app as service  # noqa: E402

b = service.brain
V3, V4, V5 = "Policy_Wording_Private_Car_v3", "Policy_Wording_Private_Car_v4", "Policy_Wording_Private_Car_v5"
ADD, MAN, SOP = "Addon_Covers", "Claims_Manual", "Claims_Desk_SOP"
# kind of source, question, policy start date (None: the document does not depend on it), accepted (file, locator) pairs
GOLD = [
    ("wording", "How soon must the insured tell LaneSure about a loss?", date(2026, 8, 1), [(V3, "clause F1")]),
    ("wording", "How soon must the insured tell LaneSure about a loss?", date(2026, 11, 1), [(V4, "clause F1")]),
    ("wording", "Will my no claim bonus go down one slab after a claim?", date(2026, 8, 1), [(V3, "clause G2")]),
    ("wording", "What happens to NCB when an own damage claim is paid?", date(2026, 12, 16), [(V5, "clause G2")]),
    ("wording", "Is damage covered if the driver was drunk?", date(2026, 11, 1), [(V4, "clause E2")]),
    ("wording", "The car was being used as a taxi when it crashed. Is it covered?", date(2026, 8, 1), [(V3, "clause E3")]),
    ("wording", "What is the most paid for consumables on one claim?", date(2026, 12, 16), [(V5, "clause C4A")]),
    ("wording", "How much is deducted on a fibreglass part?", date(2026, 11, 1), [(V4, "Schedule A")]),
    ("wording", "What compulsory deductible applies above 1500 cc?", date(2026, 8, 1), [(V3, "Schedule B")]),
    ("wording", "Is water damage to the engine excluded?", date(2026, 12, 16), [(V5, "clause E4")]),
    ("wording", "The driver had no valid licence. Is the loss covered?", date(2026, 8, 1), [(V3, "clause E1")]),
    ("add-on", "Does Nil Depreciation cover tyres?", None, [(ADD, "clause N2")]),
    ("add-on", "Does Engine Protect pay for water entering the engine?", None, [(ADD, "clause P1")]),
    ("manual", "I have lost my RC book. What can I give instead?", None, [(MAN, "section 3.4")]),
    ("manual", "Is a loss at night surveyed in person?", None, [(MAN, "section 4.7")]),
    ("manual", "A car has run far more kilometres than usual. Who must see the claim first?", None, [(MAN, "section 4.6")]),
    ("manual", "How much towing is paid outside the big cities?", None, [(MAN, "E-07"), (MAN, "section 7.3")]),
    ("manual", "Can the policyholder let a relative talk to us about the claim?", None, [(MAN, "section 9.5"), (MAN, "section 9.6")]),
    ("SOP", "How often must the desk update a customer while the claim is open?", None, [(SOP, "section 6")]),
    ("SOP", "What makes the desk raise a fraud flag?", None, [(SOP, "section 7")]),
    ("SOP", "What does the status surveyed mean?", None, [(SOP, "section 9")]),
    ("SOP", "What amount can a Claims Executive approve?", None, [(SOP, "section 5")]),
    ("circular", "More time to report flood damage in Maharashtra", None, [("LS-CL-2026-41", "paragraph")]),
    ("circular", "Up to what estimate can a collision claim be assessed on photographs?", None, [("LS-CL-2026-43", "paragraph 1")]),
    ("circular", "What size and quality must claim photographs have?", None, [("LS-CL-2025-22", "paragraph 1")]),
    ("circular", "Can the discharge voucher be signed electronically?", None, [("LS-CL-2026-05", "paragraph 1")]),
    ("bulletin", "Which garages were suspended from the cashless network in November?", None, [("ulletin_2026-11", "")]),
    ("rates", "Labour rate for painting one panel", None, [("Labour_Rate_Card", "")]),
    ("rates", "Depreciation from January 2027 for plastic parts", None, [("Rate_Card_Addendum", "")]),
    ("notice", "In how many days is a grievance resolved?", None, [("Grievance", "")]),
]
SETUPS = [("keyword (BM25), no filter", dict(mode="bm25", filtered=False)), ("meaning (vectors), no filter", dict(mode="vector", filtered=False)),
          ("both fused, no filter", dict(mode="hybrid", filtered=False)), ("both fused, with metadata filter", dict(mode="hybrid", filtered=True))]


def form(gold):
    """The file format of the document that decides the answer."""
    name = next(c.file for c in b.index.chunks if gold[0][0].lower() in c.file.lower() and c.status == "in_force")
    return "scanned PDF" if "scanned" in name else {"pdf": "text PDF", "docx": "Word", "xlsx": "spreadsheet", "md": "text", "png": "image", "jpg": "image"}.get(name.rsplit(".", 1)[-1], name)


def rank(hits, gold):
    return next((n for n, c in enumerate(hits, 1) if any(f.lower() in c.source.lower() and l.lower() in c.source.lower() for f, l in gold)), 99)


for name, how in SETUPS:
    kinds, forms, misses = defaultdict(list), defaultdict(list), []
    for kind, q, start, gold in GOLD:
        v = b.rules.governing(start or b.today)["version"]
        r = rank(b.index.search(q, v, True, None, k=5, **how), gold)
        kinds[kind].append(r)
        forms[form(gold)].append(r)
        if r > 5:
            misses.append(q)
    every = [r for rs in kinds.values() for r in rs]
    print(f"\n{name}: recall@1 {sum(r == 1 for r in every)}/{len(every)}, recall@5 {sum(r <= 5 for r in every)}/{len(every)}")
    print("   recall@5 by kind: " + ", ".join(f"{k} {sum(r <= 5 for r in rs)}/{len(rs)}" for k, rs in kinds.items()))
    if how["filtered"]:
        print("   recall@5 by format: " + ", ".join(f"{k} {sum(r <= 5 for r in rs)}/{len(rs)}" for k, rs in forms.items()))
        print("   missed: " + ("; ".join(misses) or "none"))
got = sum(rank(b.index.follow(b.index.search(q, (v := b.rules.governing(s or b.today)["version"]), True, None, k=6), v), g) < 99 for _, q, s, g in GOLD)
print(f"\nwhat the writer is given (6 results plus followed links, at most 11 clauses): deciding clause present {got}/{len(GOLD)}")
