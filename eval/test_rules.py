"""Checks the rule book and the calculator without a language model.   python eval/test_rules.py"""
import os
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
sys.stdout.reconfigure(encoding="utf-8")
from calculator import Claims  # noqa: E402
from chunker import chunk_documents  # noqa: E402
from ingest import load_documents  # noqa: E402
from rules import RuleBook  # noqa: E402

TODAY = date(2026, 12, 18)
DATA = os.environ.get("DATA_DIR", os.path.join(HERE, "..", "data"))
docs = load_documents(DATA)
R = RuleBook(chunk_documents(docs, TODAY), docs, TODAY)
C = Claims(DATA, R, TODAY)

assert not R.notes, R.notes
assert {v: w["limit"] for v, w in R.wordings.items()} == {3: "7 days", 4: "48 hours", 5: "48 hours"}
assert [R.wordings[v]["rates"]["plastic"] for v in (3, 4, 5)] == [50, 40, 40] and R.rates(date(2027, 1, 1))[0]["plastic"] == 35
assert [R.wordings[v]["cap"] for v in (3, 4, 5)] == [None, None, 5000]
assert [R.metal_rate(R.wordings[4]["rates"], m) for m in (6, 7, 24, 25, 43, 60, 61, 120, 121)] == [0, 5, 10, 15, 25, 35, 40, 40, 50]
assert R.metal_rate(R.rates(date(2027, 1, 1))[0], 130) == 50
assert R.towing["other"][0] == 2500 and R.towing["metro"][0] == 3000 and R.towing_proposed["metro"][0] == 4000
assert [R.photo_limit(date(2026, *d))["limit"] for d in ((9, 1), (9, 20), (10, 20), (12, 13), (12, 14))] == [50000, 75000, 50000, 50000, 60000]
assert [r["days"] for r in R.relief] == [45, 30] and R.relief[1]["cities"] == ["Pune", "Kolhapur", "Satara"], R.relief
assert sorted(a["executive"] for a in R.authority) == [100000, 200000]
assert R.labour["painting"][3] == 2040 and R.high_use["km"] == 150000 and R.grievance["days"] == 14
on = lambda g, *d: R.garage_on(g, date(2026, *d))[0]
assert [on("G-185", *d) for d in ((2, 1), (3, 10), (5, 20), (8, 20), (10, 10), (12, 18))] == [True, False, True, False, True, True]
assert [on("G-220", *d) for d in ((6, 10), (6, 16))] == [False, True] and [on("G-114", *d) for d in ((11, 5), (12, 18))] == [True, False]
assert [on("G-131", *d) for d in ((11, 20), (12, 18))] == [False, True] and [on("G-108", *d) for d in ((12, 8), (12, 9))] == [True, False]

rows = C.q("SELECT claim_no, payable_amount FROM claims WHERE payable_amount IS NOT NULL")
wrong = [r["claim_no"] for r in rows if abs(C.payable(C.claim(r["claim_no"]))["value"] - r["payable_amount"]) > 1]
assert not wrong, wrong
for no, want in {"CL-26-0004802": 35970, "CL-26-0001231": 12800, "CL-26-0002389": 274000, "CL-26-0004501": 31210,
                 "CL-26-0002263": 31590, "CL-26-0001847": 19940, "CL-26-0003895": 109200}.items():
    assert C.payable(C.claim(no))["value"] == want, no
assert C.approver(C.claim("CL-26-0003895"))["role"] == "Claims Manager" and C.approver(C.claim("CL-26-0002235"))["role"] == "Claims Executive"
assert C.approver(C.claim("CL-26-0002389"))["role"] == "Head of Claims" and C.timely(C.claim("CL-26-0002255"))["ok"]
for bad in ("DELETE FROM claims", "SELECT phone FROM customers", "SELECT 1; DROP TABLE claims", "PRAGMA table_info(claims)"):
    try:
        C.run_select(bad, "claims_executive")
        raise SystemExit("ran: " + bad)
    except Exception:
        pass
assert C.run_select("SELECT count(*) n FROM claims WHERE status='referred'", "claims_executive") == [{"n": 70}]
print(f"rules and calculator: all checks passed, {len(rows)} stored payouts recomputed exactly")
