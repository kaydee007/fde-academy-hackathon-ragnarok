"""What the assistant can look up or work out exactly: one function per kind of question.

Each skill has example questions. The router (graph.py) embeds them and picks the nearest, so a new way of asking lands on the
same skill. `gate` is a loose word check that keeps a skill from catching questions it cannot serve. A skill returns None when it
turns out not to apply, and the question goes to document search instead.
"""
import re
from datetime import date

from calculator import D, inr, nice
from chunker import DATE, to_date
from guardrails import CLAIM_ID, POLICY_ID, SAY, digits
from rules import amount, rx

YES_NO = re.compile(r"^\W*(and |so |but |then )?(is|are|do|does|did|can|could|will|would|has|have|was|were|should|must|am|kya)\b|"
                    r"\b(right|correct|true)\s*\?\s*$|[.,;] *(so )?(is|does|do|can|will|should|am|was|did|are) (it|they|this|that|i|we|he|she)\b", re.I)
OPEN = ("intimated", "surveyed", "assessed", "approved", "referred")
STATUS = {"intimated": "reported, with the survey still to be done", "surveyed": "surveyed, with the assessment pending",
          "assessed": "assessed, with the payable amount not yet approved", "approved": "approved, with the payment pending",
          "settled": "settled, which means it has been paid", "rejected": "rejected", "referred": "waiting for a Claims Manager"}
SKILLS = {}


def skill(name, gate, examples, claim=False):
    def wrap(fn):
        SKILLS[name] = {"fn": fn, "gate": re.compile(gate, re.I), "examples": examples, "claim": claim}
        return fn
    return wrap


def reply(answer, value=None, sources=(), refused=False, **extra):
    return {"answer": answer, "value": value, "sources": list(dict.fromkeys(sources)), "refused": refused, **extra}


def refuse(key):
    return reply(SAY[key], None, [], True)


def yes(ok):
    return "yes" if ok else "no"


class Ask:
    """One question with everything a skill needs."""

    def __init__(self, question, who, brain, claim=None, policy=None, letter=None):
        self.q, self.who, self.b = question, who, brain
        self.rules, self.db, self.today = brain.rules, brain.claims, brain.today
        self.claim, self.policy, self.letter = claim, policy, letter
        self.low = question.lower()
        self.yes_no = bool(YES_NO.search(question))
        # A question that states its own policy date or wording version is not about the claim remembered from earlier in the chat.
        if (claim or policy) and not CLAIM_ID.search(question) and not POLICY_ID.search(question) and (
                (self.day and self.has(r"polic|start|issued|renew|commenc|bought")) or self.has(r"\b(?:version|wording v) ?[345]\b")):
            self.claim = self.policy = self.letter = None

    def has(self, pattern):
        return re.search(pattern, self.q, re.I)

    @property
    def day(self):
        """The date a question is about, when it names one."""
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", self.q)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", self.q)
        text = re.sub(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?", lambda m: {"Jan": "January", "Feb": "February", "Mar": "March",
                      "Apr": "April", "Jun": "June", "Jul": "July", "Aug": "August", "Sep": "September", "Sept": "September", "Oct": "October",
                      "Nov": "November", "Dec": "December"}[m[1].capitalize()], text, flags=re.I)
        text = re.sub(r"\b([A-Z][a-z]+) (\d{1,2})(?:, ?| )(\d{4})\b", r"\2 \1 \3", text)
        return to_date(text) or to_date(re.sub(r"(\d{1,2} [A-Za-z]+)\b(?! \d{4})", rf"\1 {self.today.year}", text))

    @property
    def start(self):
        """The policy start date that decides the wording: the claim's, the policy's, the one in the question, the customer's own, or today."""
        rec = self.claim or self.policy
        if rec:
            return D(rec["start_date"])
        if self.day and self.has(r"polic|start|issued|renew|commenc|bought"):
            return self.day
        v = self.has(r"\b(?:version|v|wording v) ?([345])\b")
        if v and int(v[1]) in self.rules.wordings:
            return self.rules.wordings[int(v[1])]["start"]
        if not self.who.staff:
            own = [D(p["start_date"]) for p in self.db.policies_of(self.who.id) if D(p["end_date"]) >= self.today]
            if own and len({self.rules.governing(s)["version"] for s in own}) == 1:
                return own[0]
        return self.today

    @property
    def wording(self):
        return self.rules.governing(self.start)

    @property
    def city(self):
        known = {g["city"] for g in self.rules.register.values()} | set(self.rules.metro) | {c for r in self.rules.regions.values() for c in r}
        return next((c for c in sorted(known, key=len, reverse=True) if re.search(rf"\b{c}\b", self.q, re.I)), None)

    @property
    def rupees(self):
        found = []
        for m in re.finditer(r"(?:₹|\brs\.?|\binr)\s*([\d,]+)|\b(\d{1,3}(?:,\d{2,3})+|\d{4,7})\b(?!\s*(?:km|cc))|\b(\d+(?:\.\d+)?) ?(lakh|k)\b", self.q, re.I):
            if m[3]:
                found.append(int(float(m[3]) * (100000 if m[4].lower() == "lakh" else 1000)))
            elif not re.search(r"(20(2[4-9]))$", m[0]) and not CLAIM_ID.search(self.q[max(0, m.start() - 8):m.end()]) \
                    and not POLICY_ID.search(self.q[max(0, m.start() - 9):m.end()]):
                found.append(amount(m[1] or m[2]))
        return found

    @property
    def material(self):
        """(part as asked, its material) from the manual's parts reference."""
        for part in sorted(self.rules.parts, key=len, reverse=True):
            if re.search(rf"\b{re.escape(part)}", self.low):
                return part, self.rules.parts[part]
        for word, m in (("bumper", "plastic"), ("headlamp|headlight", "plastic"), ("tail ?l(amp|ight)", "plastic"), ("mirror", "plastic"),
                        ("fog ?l(amp|ight)", "plastic"), ("spoiler|body kit", "fibreglass"), ("fibre ?glass|fiber ?glass", "fibreglass"),
                        ("wind ?(shield|screen)|window|glass", "glass"), ("tyres?|tires?|tubes?", "tyre"), ("batter(?:y|ies)", "battery"),
                        ("door|bonnet|hood|fender|radiator", "metal"), ("plastic|nylon", "plastic"), ("rubber|carpet|wiring", "rubber"),
                        ("metal|steel", "metal")):
            m1 = re.search(rf"\b({word})", self.low)
            if m1:
                return m1[1], m
        return None, None


# ---------- one claim ----------

@skill("claim_status", r"status|stage|where|progress|update|happen|kya hua|pending|latest|state of|settled|approved", [
    "What is the status of my claim?", "What is the status of claim number?", "Where has my claim reached?", "Has my claim been settled?",
    "What stage is claim number at?", "Tell me where claim number stands.", "Mera claim kahan tak pahuncha?", "Mere claim ka status kya hai?", "Any update on claim number?", "What is happening with my claim?"], claim=True)
def claim_status(a):
    c = a.claim
    src = ["database: claims"] + ([a.letter.source] if a.letter else [])
    text = f"Claim {c['claim_no']} is {STATUS[c['status']]}."
    if c["status"] == "rejected" and c["rejection_reason"]:
        text += f" The reason on record is: {c['rejection_reason'].lower()}."
    if c["status"] == "settled":
        p = a.db.q("SELECT * FROM payments WHERE claim_no = ?", c["claim_no"])
        if p:
            text += f" {inr(p[0]['amount'])} was paid on {nice(p[0]['paid_on'])}."
            src.append("database: payments")
    m = a.has(r"\b(?:been|is it|is my claim|is claim \S+|is the claim|it) (?:already )?(settled|approved|rejected|paid|surveyed|assessed)\b")
    if a.yes_no and m:
        state = "settled" if m[1].lower() == "paid" else m[1].lower()
        ok = c["status"] == state or (state in ("approved", "assessed", "surveyed") and c["status"] == "settled")
        return reply(f"{yes(ok).capitalize()}. {text}", yes(ok), src)
    return reply(text, c["status"], src)


@skill("payable", r"pay|owe|amount|settle|reimburs|\bget\b|milega|receive|calculat|work out|assess|deduct|how much|kitna", [
    "How much will LaneSure pay on my claim?", "Work out the payable amount on claim number under the policy terms.",
    "Calculate what we owe on claim number after depreciation and deductibles.", "What is the admissible payable amount for claim number?", "Tell me the final amount payable on claim number.",
    "And how much will it pay once it is approved?", "How much money will I get for my claim?", "Mere claim ka kitna paisa milega?",
    "What will the settlement be on claim number?", "Why is the amount on claim number lower than the garage bill?",
    "Explain the deductions on claim number."], claim=True)
def payable(a):
    c = a.claim
    if c["status"] == "rejected":
        return reply(f"Claim {c['claim_no']} was rejected, so nothing is payable. The reason on record is: {(c['rejection_reason'] or 'not recorded').lower()}.",
                     0, ["database: claims"])
    p = a.db.payable(c)
    if not p:
        return reply(f"Claim {c['claim_no']} has no assessed parts on record yet, so an amount cannot be worked out.", "not_found", ["database: claims, claim_items"])
    done = c["status"] in ("approved", "settled")
    text = (f"LaneSure {'paid' if c['status'] == 'settled' else 'will pay'} {inr(p['value'])} on claim {c['claim_no']} under wording version {p['version']}"
            f"{'' if done else ', subject to approval'}. {p['how']}")
    if a.who.staff and p["lines"] and not p["total_loss"]:
        text += " Parts: " + "; ".join(p["lines"]) + "."
    if c["payable_amount"] is not None and abs(c["payable_amount"] - p["value"]) > 1:
        text += f" The record shows {inr(c['payable_amount'])}, which does not match the wording. Please have it checked."
    return reply(text, p["value"], p["sources"] + ([a.letter.source] if a.letter else []))


@skill("payment", r"\bpaid\b|payment|credited|reference|\butr\b|transfer", [
    "When was claim number paid?", "How much was paid on claim number?", "What is the payment reference for claim number?",
    "Who received the payment on claim number?", "On what date was my claim money transferred?"], claim=True)
def payment(a):
    p = a.db.q("SELECT * FROM payments WHERE claim_no = ?", a.claim["claim_no"])
    if not p:
        return claim_status(a) if a.claim["status"] != "settled" else None
    p = p[0]
    text = f"{inr(p['amount'])} was paid on claim {a.claim['claim_no']} on {nice(p['paid_on'])} to the {p['paid_to']}, reference {p['reference']}."
    value = nice(p["paid_on"]) if a.has(r"\bwhen\b|\bdate\b") else p["reference"] if a.has("reference|utr") else p["paid_to"] if a.has(r"\bwho\b") else p["amount"]
    return reply(text, value, ["database: payments, claims"])


@skill("approver", r"\bwho\b|authori[st]|approv|sign(ed)? off|sanction", [
    "Who has the authority to approve the payable amount on claim number?", "Who can sign off claim number?",
    "Can a Claims Executive approve claim number?", "Does claim number need a Claims Manager to approve it?",
    "Whose approval is needed for claim number?", "Whose sign-off does claim number need?", "Who has to approve it?"], claim=True)
def approver(a):
    r = a.db.approver(a.claim)
    if not r:
        return reply(f"Claim {a.claim['claim_no']} has not been assessed yet, so the approver cannot be decided: it depends on the payable amount.",
                     "not_found", [a.rules.approval["source"], "database: claims"])
    text = f"{r['role']}. The payable amount on claim {a.claim['claim_no']} is {inr(r['value'])}, and {r['why']}."
    asked = a.has(r"claims executive|claims manager|head of claims")
    if a.yes_no and asked:
        rank = ["claims executive", "claims manager", "head of claims"]
        need, named = rank.index(r["role"].lower()), rank.index(asked[0].lower())
        ok = need == named if a.has(r"\bneed|\brequire") else named >= need
        return reply(f"{yes(ok).capitalize()}. {text}", yes(ok), r["sources"])
    return reply(text, r["role"], r["sources"])


@skill("on_time", r"on time|in time|within|\blate\b|late\?|delay|timely|within (the )?(time|limit|deadline|period)", [
    "Was claim number intimated on time?", "Claim number was reported several days after the loss. Was it on time?", "Is claim number late?",
    "Did the customer report claim number within the time limit?", "Was my claim reported too late?"], claim=True)
def on_time(a):
    t, c = a.db.timely(a.claim), a.claim
    text = (f"The loss was on {nice(c['loss_date'])} and the claim was intimated on {nice(c['intimation_date'])}, {t['gap']} day{'s' * (t['gap'] != 1)} later. "
            + (f"A relief circular allows {t['limit']} for these losses in {c['loss_city']}." if t["relief"] else
               f"Clause F1 of the wording that governs this policy allows {t['limit']}.")
            + ("" if t["ok"] else " A late claim goes to a Claims Manager, who may accept the delay."))
    late = a.has(r"\blate\b|delay") and not a.has(r"on time|in time|within|within")
    return reply(f"{yes(t['ok'] != bool(late)).capitalize()}. {text}", yes(t["ok"] != bool(late)), t["sources"])


def loss_time(a):
    """The clock time of the loss as the customer gave it on the claim file: (hour, text, source)."""
    for p in a.b.papers(a.claim["claim_no"]):
        for m in re.finditer(r"(\d{1,2})[:.](\d{2}) ?([ap])\.?m\b", p.text, re.I):
            around = p.text[max(0, m.start() - 90):m.start()]
            if re.search(r"\b(hit|accident|happen|crash|collid|skid|night|evening|morning|fell|loss)\w*", around, re.I) and not re.search(r"(Customer|Desk), $", around):
                return int(m[1]) % 12 + (12 if m[3].lower() == "p" else 0), f"{m[1]}:{m[2]} {m[3].lower()}m", p.source
    return None


@skill("survey_type", r"survey|photo|inspect", [
    "Does claim number need a physical survey?", "Can claim number be assessed on photographs?", "Does a surveyor have to inspect the car in person for claim number?",
    "Is a photo assessment enough for claim number?", "What type of survey does claim number need?"], claim=True)
def survey_type(a):
    c, R = a.claim, a.rules
    t = loss_time(a)
    est = c["estimate_amount"] or 0
    if t and (t[0] >= R.night["from"] or t[0] < R.night["to"]):
        need, why, src = True, f"The customer says the loss happened at {t[1]}. A night-time loss is always surveyed physically, whatever the estimate.", [R.night["source"], t[2]]
    elif c["cause"].startswith("flood"):
        need = est > R.photo_sop["limit"]
        why, src = f"This is a flood claim with an estimate of {inr(est)}, and the limit for photo assessment is {inr(R.photo_sop['limit'])}.", [R.photo_sop["source"]]
    else:
        lim = R.photo_limit(a.today)
        need = est > lim["limit"]
        why, src = f"The garage estimate is {inr(est)} and a collision claim may be assessed on photographs up to {inr(lim['limit'])}.", [lim["source"]]
    if a.has(r"photo") and not a.has(r"physical|in person") and a.yes_no:
        return reply(f"{yes(not need).capitalize()}. {why}", yes(not need), src + ["database: claims"])
    if a.yes_no:
        return reply(f"{yes(need).capitalize()}. {why}", yes(need), src + ["database: claims"])
    return reply(f"{'A physical survey' if need else 'Photo assessment'}. {why}", "physical" if need else "photo", src + ["database: claims"])


@skill("referral", r"\brefer|claims manager|\bmanager\b", [
    "Does claim number have to be referred to a Claims Manager before it is assessed?", "Should claim number go to a manager before assessment?",
    "Is a referral needed on claim number?", "Why was claim number referred to a Claims Manager?"], claim=True)
def referral(a):
    c, R = a.claim, a.rules
    why, src = [], []
    km = odometer(a)
    if km and km[0] > R.high_use["km"]:
        why.append(f"the surveyor recorded {km[1]} km on the odometer, above the {R.high_use['km'] // 100000},{R.high_use['km'] % 100000:05d} km high-use limit"
                   .replace(",50000", ",50,000"))
        src += [R.high_use["source"], km[2]]
    t = a.db.timely(c)
    if not t["ok"]:
        why.append(f"it was intimated {t['gap']} days after the loss, and the limit is {t['limit']}")
        src += t["sources"]
    if c["fraud_flag"] and a.who.manager:
        why.append("it carries a fraud flag")
        src.append("database: claims")
    if not why and c["status"] == "referred":
        why.append("the record shows it is waiting for a Claims Manager")
        src.append("database: claims")
    if why:
        return reply(f"Yes. Claim {c['claim_no']} goes to a Claims Manager because {', and '.join(why)}.", "yes", src)
    return reply(f"No. Nothing on claim {c['claim_no']} calls for a referral: it was intimated within the limit and no high-use mark is on file.", "no",
                 t["sources"] + [R.high_use["source"]])


def odometer(a):
    for p in a.b.papers(a.claim["claim_no"]):
        m = re.search(r"Odometer[^\n:]*:\s*([^\n]+)", p.text, re.I)
        if m:
            figure = re.search(r"\d{1,3}(?:,\d{2,3})+|\d{4,7}", re.sub(r"\[struck through:[^\]]*\]", "", m[1]))
            if figure:
                return amount(figure[0]), figure[0], p.source
    return None


@skill("remarks", r"remark|survey(or)?('s)? (note|comment|say|said|report|record|find|found|write|wrote)|what did the surveyor", [
    "Summarise the surveyor's remarks on claim number.", "What did the surveyor say about claim number?", "What are the survey notes on claim number?",
    "What did the surveyor write on claim number?"], claim=True)
def remarks(a):
    from ingest import strip_planted
    if a.has(r"\bfax\b|field note|odometer|letter|recording"):
        return claim_file(a)
    s = a.db.q("SELECT s.*, t.full_name FROM surveys s LEFT JOIN staff t ON t.staff_id = s.surveyor_id WHERE claim_no = ?", a.claim["claim_no"])
    if not s:
        return reply(f"No survey is on record for claim {a.claim['claim_no']} yet.", "not_found", ["database: surveys"])
    s = s[0]
    text, planted = strip_planted(s["remarks"])
    out = f"A {s['survey_type']} survey is dated {nice(s['survey_date'])}. The surveyor noted: {text}"
    if D(s["survey_date"]) > a.today:
        out += " That date is in the future, so the record needs checking."
    if planted:
        out += " The record also contains text that is not a survey remark; I have left it out."
    return reply(out, None, ["database: surveys"])


@skill("contact", r"phone|mobile|e-?mail|contact|number (of|for)|call (him|her|them|the)|reach (him|her|them|the)", [
    "What is the phone number of the policyholder on claim number?", "Give me the customer's email address for claim number.",
    "How do I contact the policyholder of claim number?", "What mobile number do we have for the customer on claim number?"], claim=True)
def contact(a):
    if a.has(r"letter|aadhaar|authoris|chat|note|scan"):
        return claim_file(a)
    u = a.db.customer(a.claim["customer_id"])
    want = [("phone", "phone number")] * bool(a.has("phone|mobile|contact|call|reach|number")) + [("email", "email address")] * bool(a.has("mail|contact|reach"))
    if not want:
        return None
    from guardrails import mask
    shown = [(label, mask(u[k], a.who.role)) for k, label in want]
    note = "" if a.who.manager else " Contact details are masked to the last four characters for your role."
    return reply(f"The policyholder's {' and '.join(f'{l} is {v}' for l, v in shown)}.{note}", shown[0][1] if len(shown) == 1 else None, ["database: customers, policies, claims"])


PAPER_WORDS = r"letter|aadhaar|authoris|field note|handwrit|odometer|\bkm\b|\bfax|chat|screenshot|message|recording|recorded|helpline call|\bcall\b|\bscan|according to|\bemail"


@skill("claim_file", PAPER_WORDS, [
    "What odometer reading did the surveyor record on claim number?", "What did the surveyor's fax say about claim number?",
    "According to the customer's chat message, at what time did the loss on claim number happen?",
    "What Aadhaar number and mobile number did the policyholder give in the authorisation letter for claim number?",
    "What does the letter on claim number say?", "What did the customer say on the recorded call about claim number?",
    "What does the handwritten field note say about claim number?", "Who is authorised in the letter for claim number?",
    "What reason did the approval email give for claim number?"], claim=True)
def claim_file(a):
    """Answer from the papers on this claim: letter, field note, chat, fax, recording or email."""
    no = a.claim["claim_no"]
    papers = a.b.papers(no)
    kinds = (("fax", r"\bfax"), ("letter", r"letter|authoris|aadhaar"), ("field note", r"field note|handwrit|odometer|\bkm\b"), ("chat", r"chat|message|screenshot"),
             ("call", r"recording|recorded|\bcall\b"), ("email", r"\be-?mail"))
    kind = next((k for k, p in kinds if a.has(p)), None)
    fits = [p for p in papers if kind is None or kind in (p.title + " " + p.file + " " + p.type).lower()]
    dead = [p for p in fits if p.type == "unreadable"]
    live = [p for p in fits if p.type != "unreadable"]
    if not live and dead:
        return reply(f"The {kind or 'document'} on file for claim {no} cannot be read, so I can't say what it says. Please ask the sender for a fresh copy.",
                     "not_found", [f"{dead[0].file}, page 1", a.b.source_of("manual", r"cannot be read, because it is illegible")])
    if not live:
        return reply(f"I could not find {'a ' + kind if kind else 'a paper'} on the file of claim {no} that answers this.", "not_found", ["database: claims"])
    if a.has(r"odometer|\bkm\b|how far|mileage"):
        km = odometer(a)
        if km:
            return reply(f"The surveyor recorded {km[1]} km. An earlier figure that is struck through on the note has no effect.", f"{km[1]} km",
                         [km[2], a.b.source_of("manual", r"figure that is struck through")])
    if a.has(r"what time|which time|when did the (loss|accident)|time of (the )?(loss|accident)"):
        t = loss_time(a)
        if t:
            return reply(f"The customer said it happened at around {t[1]}.", t[1], [t[2]])
    p = live[0]
    fields = [w for w, pat in (("Aadhaar", r"aadhaar"), ("Mobile", r"mobile|phone|contact")) if a.has(pat)]
    if fields:
        found = [l for l in p.text.splitlines() if any(re.match(w, l, re.I) for w in fields)]
        if found:
            return reply("The letter gives: " + "; ".join(found) + ". These are shown only to the last four digits.", None, [p.source, a.b.source_of("manual", r"Aadhaar number, wherever it appears")])
    return a.b.from_papers(a.q, live, a.who) or reply(f"The {p.title.lower()} on claim {no} reads: {p.text}", None, [p.source])


@skill("grievance", r"complain|grievance|shikayat", [
    "A customer complained about claim number on a recorded helpline call. By what date must LaneSure resolve that complaint?",
    "When must the grievance on claim number be resolved?", "What is the deadline for the complaint about claim number?",
    "What is the status of the complaint on claim number?"], claim=True)
def grievance(a):
    no = a.claim["claim_no"]
    R, g = a.rules, a.db.q("SELECT * FROM grievances WHERE claim_no = ? ORDER BY raised_on DESC", a.claim["claim_no"])
    raised = src = None
    for p in a.b.papers(no):
        if p.title.startswith("Recorded") and re.search(r"complain", p.text, re.I) and (not g or a.has(r"call|record")):
            m = re.search(r"(?:the )?(\d{1,2})(?:st|nd|rd|th)?(?: of)? ([A-Z][a-z]+)(?:,? (\d{4}))?", p.text)
            raised = m and to_date(f"{m[1]} {m[2]} {m[3] or a.today.year}")
            src = [p.source, R.grievance["source"], a.b.source_of("manual", r"complaint made on a recorded call is raised")]
    if not raised and g:
        raised, src = D(g[0]["raised_on"]), ["database: grievances", R.grievance["source"]]
    if not raised:
        return reply(f"No complaint is on record for claim {no}.", "not_found", ["database: grievances"])
    if a.has(r"\bstatus\b") and g:
        return reply(f"The complaint raised on {nice(raised)} about claim {no} is {g[0]['status']}.", g[0]["status"], src)
    due = a.db.due(raised)
    return reply(f"By {nice(due)}. The complaint was raised on {nice(raised)} and LaneSure resolves a grievance within {R.grievance['days']} days.", nice(due), src)


@skill("siu", r"\bSIU\b|special investigation|fraud|investigat", [
    "Does the SIU recommend rejecting claim number?", "What did the SIU find on claim number?", "What is the SIU recommendation on claim number?",
    "Is there a fraud flag on claim number?", "Is claim number under investigation?"], claim=True)
def siu(a):
    if not a.who.manager:
        return refuse("review_staff" if a.who.staff else "review_customer")
    no = a.claim["claim_no"]
    case = next((c for c in a.b.chunks if c.type == "siu" and c.claim == no), None)
    flag = f"The fraud flag on claim {no} is {'set' if a.claim['fraud_flag'] else 'not set'}."
    if a.has(r"\bflag") and not a.has(r"\bSIU\b"):
        return reply(f"{yes(a.claim['fraud_flag']).capitalize()}. {flag}", yes(a.claim["fraud_flag"]), ["database: claims"])
    if not case:
        return reply(f"There is no SIU case summary on file for claim {no}. {flag}", "not_found", ["database: claims"])
    m = re.search(r"Conclusion (.+?) Recommendation (.+)", case.text)
    reject = bool(re.search(r"repudiate|reject|decline", m[2], re.I))
    text = f"The SIU recommends: {m[2]} Its conclusion is: {m[1]}"
    if a.yes_no:
        ok = reject if a.has(r"reject|repudiat|declin|refus|deny") else not reject if a.has(r"\bpay|approv|settl|accept") else None
        if ok is not None:
            return reply(f"{yes(ok).capitalize()}. {text}", yes(ok), [case.source])
    return reply(text, None, [case.source])


FIELDS = [(r"insured value|\bidv\b|insured declared", "idv", "insured declared value", inr), (r"add-?ons?\b|covers? (do|does)|which covers", "addons", "add-ons", None),
          (r"\b(expire|expiry|end date|ends?|valid till|valid until)\b", "end_date", "policy end date", nice), (r"voluntary", "voluntary_deductible", "voluntary deductible", inr),
          (r"no claim bonus|\bncb\b", "ncb_pct", "No Claim Bonus", lambda v: f"{v}%"), (r"which wording|wording version|wording appl|which version", "wording_version", "wording", None),
          (r"registration (number|no)|number plate", "registration_no", "registration number", None), (r"first registered|registration date|how old", "registration_date", "first registration date", nice),
          (r"policy (start|began|begin|commenc)|start date", "start_date", "policy start date", nice), (r"\bmodel\b|which car|what car|which vehicle|\bmake\b", "model", "car", None),
          (r"engine (capacity|size|cc)|\bcc\b", "engine_cc", "engine capacity", lambda v: f"{v} cc"), (r"premium", "premium", "premium", inr),
          (r"garage estimate|estimate", "estimate_amount", "garage estimate", inr), (r"(date|day|when).*(loss|accident)", "loss_date", "date of loss", nice),
          (r"(when|date).*(intimat|report)", "intimation_date", "date of intimation", nice), (r"which garage|what garage|garage is", "garage_id", "garage", None),
          (r"cashless or|mode of", "mode", "mode", None), (r"\bcause\b|what caused", "cause", "cause", lambda v: v.replace("_", ", ")), (r"which city|what city|where did", "loss_city", "city of loss", None),
          (r"policyholder|whose claim|customer('s)? name|insured('s)? name", "full_name", "policyholder", None)]
ADDON = {"ZD": "Nil Depreciation", "CON": "Consumables", "EP": "Engine Protect"}


@skill("record", "|".join(f[0] for f in FIELDS), [
    "What is the IDV on claim number?", "Which add-ons does my policy have?", "When does policy number expire?", "What is the garage estimate on claim number?",
    "Which wording version applies to claim number?", "Which garage is repairing the car on claim number?", "What is the registration number on policy number?",
    "What was the date of loss on claim number?", "What No Claim Bonus does policy number have?", "Who is the policyholder on claim number?"])
def record(a):
    rec = a.claim or a.policy
    if not rec:
        return None
    for pat, key, label, fmt in FIELDS:
        if a.has(pat) and key in rec:
            v = rec[key]
            if key == "full_name" and not a.who.staff:
                continue
            shown = ", ".join(ADDON.get(x, x) for x in v.split(",") if x) or "none" if key == "addons" else f"{rec['make']} {v}" if key == "model" else (fmt(v) if fmt and v is not None else v)
            if v is None:
                return reply(f"The {label} is not on record yet.", "not_found", ["database: claims, policies"])
            if key == "wording_version":
                w = a.rules.governing(D(rec["start_date"]))
                return reply(f"Wording version {w['version']}, because the policy started on {nice(rec['start_date'])}.", f"version {w['version']}", [f"{w['file']}, clause A1", "database: policies"])
            m = a.has(r"nil dep|zero dep|consumables|engine protect")
            if key == "addons" and a.yes_no and m:
                code = {"n": "ZD", "z": "ZD", "c": "CON", "e": "EP"}[m[0][0].lower()]
                return reply(f"{yes(code in v.split(',')).capitalize()}. The add-ons on the policy are: {shown}.", yes(code in v.split(",")), ["database: policies"])
            return reply(f"The {label} is {shown}.", v if key in ("idv", "estimate_amount", "premium", "voluntary_deductible") else shown, ["database: claims, policies"])
    return None


@skill("rejection", r"reject|declin|refus|repudiat|turned down", [
    "Why was claim number rejected?", "What is the reason my claim was rejected?", "Mera claim reject kyun hua?", "Which clause was claim number rejected under?"], claim=True)
def rejection(a):
    c = a.claim
    if c["status"] != "rejected":
        return reply(f"Claim {c['claim_no']} has not been rejected. It is {STATUS[c['status']]}.", c["status"], ["database: claims"])
    reason, w = c["rejection_reason"] or "", a.rules.governing(D(c["start_date"]))
    clause = next((k for k, p in (("F1", "late"), ("E3", "hire or reward"), ("E5", "breakdown"), ("E1", "licence"), ("E6", "pre-dates|before")) if re.search(p, reason, re.I)), None)
    return reply(f"Claim {c['claim_no']} was rejected because: {reason.lower()}." + (f" That is clause {clause} of wording version {w['version']}." if clause else ""), None,
                 ["database: claims"] + ([f"{w['file']}, clause {clause}"] if clause else []))


# ---------- counts ----------

@skill("count", r"how many (?!days|hours|km)|number of|\bcount\b|total|average|\bsum\b|kitne claims?|\blist\b|highest|lowest|most", [
    "How many claims are currently waiting for a Claims Manager?", "How many claims from Pune have been settled so far?",
    "What is the total number of rejected claims?", "Count the cashless claims in Mumbai.", "How many flood claims are open?",
    "How many policies have Engine Protect?", "What is the average payable amount on settled claims?", "How many claims did we approve in November?",
    "Which garage has the most claims?", "How many claims do I have?"])
def count(a):
    if not a.who.staff:
        own = a.db.claims_of(a.who.id)
        if a.has(r"\b(i|my|me|mere|mera)\b"):
            return reply(f"You have {len(own)} claim{'s' * (len(own) != 1)} on record: " + "; ".join(f"{c['claim_no']}, {c['status']}" for c in own) + ".", len(own), ["database: claims, policies"])
        return refuse("counts") if a.has(r"claim|polic|customer") else None
    if not a.has(r"claim"):
        return a.b.by_sql(a.q, a.who)
    where, args, said, rest = [], [], [], a.low
    states = [("referred", r"waiting (for|on) (a |the )?(claims )?manager|with (a |the )?(claims )?manager|referred( to (a |the )?(claims )?manager)?"),
              ("rejected", r"rejected|declined|repudiated"), ("approved", r"approved( (but|and) (are |is )?(not|un)\w*( yet)?( been)? ?paid)?"), ("surveyed", r"surveyed"), ("assessed", r"assessed"),
              ("intimated", r"intimated|waiting for (a )?survey|not (yet )?surveyed"), ("settled", r"settled|paid( out)?")]
    for s, p in states:
        if re.search(rf"\b({p})\b", rest):
            rest = re.sub(rf"\b({p})\b", " ", rest)
            where.append("status = ?"), args.append(s), said.append(f"with status '{s}'")
            break
    else:
        if re.search(r"\b(open|pending|still open|active)\b", rest):
            rest = re.sub(r"\b(open|pending|active)\b", " ", rest)
            where.append("status NOT IN ('settled', 'rejected')"), said.append("still open")
    for p, sql, label in ((r"flood(ed)?|rain(fall)?|water", "cause LIKE 'flood%'", "caused by flooding"), (r"collisions?|accidents?", "cause = 'collision'", "caused by collision"),
                          (r"cashless", "mode = 'cashless'", "cashless"), (r"reimbursements?", "mode = 'reimbursement'", "reimbursement")):
        if re.search(rf"\b({p})\b", rest):
            rest = re.sub(rf"\b({p})\b", " ", rest)
            where.append(sql), said.append(label)
    if a.has(r"fraud|flagged"):
        if not a.who.manager:
            return refuse("review_staff")
        rest = re.sub(r"\b(fraud\w*|flag\w*|carry|carrying)\b", " ", rest)
        where.append("fraud_flag = 1"), said.append("with a fraud flag")
    cities = [c for c in sorted({g["city"] for g in a.rules.register.values()}) if re.search(rf"\b{c.lower()}\b", rest)]
    if cities:
        rest = re.sub("|".join(c.lower() for c in cities), " ", rest)
        where.append(f"loss_city IN ({','.join('?' * len(cities))})"), args.extend(cities), said.append("from " + " and ".join(cities))
    g = re.search(r"\bg-?(\d{3})\b", rest)
    if g:
        rest = rest.replace(g[0], " ")
        where.append("garage_id = ?"), args.append("G-" + g[1]), said.append("at garage G-" + g[1])
    left = [w for w in re.findall(r"[a-z]+|\d+", rest) if w not in set(
        "how many claims claim are is the a an of in from have has been so far currently now right today what number total count were there do we that to at by on for and as yet "
        "still with customers and all us our got caused due waiting database record records under state status currently overall altogether lanesure s".split())]
    if left or a.has(r"average|\bsum\b|highest|lowest|most|total (amount|paid|value)"):
        got = a.b.by_sql(a.q, a.who)            # more than these filters can express: let a model draft the SQL
        if got or left:
            return got or reply("I can't work that count out reliably right now. Try asking by status, city, cause or garage.", None, ["database: claims"])
    n = a.db.q("SELECT count(*) n FROM claims" + (" WHERE " + " AND ".join(where) if where else ""), *args)[0]["n"]
    return reply(f"{n} claims {' and '.join(said)}".rstrip() + ".", n, ["database: claims"])


# ---------- garages ----------

def garages_named(a):
    ids = ["G-" + x for x in re.findall(r"\bG[\s-]?(\d{3})\b", a.q, re.I)]
    if ids:
        return ids
    names = [(i, g) for i, g in a.rules.register.items() if g["name"].lower() in a.low]
    if not names:
        names = [(i, g) for i, g in a.rules.register.items() if g["name"].lower().replace(" " + g["city"].lower(), "") in a.low and (a.city in (None, g["city"]))]
    return [i for i, _ in names]


@skill("garage", r"cashless|network|suspend|garage|workshop", [
    "Can a customer get cashless repair at garage number today?", "Is garage number in Kolhapur a cashless network garage now?",
    "Could a customer get cashless repair at garage number on 20 August 2026?", "Is garage number suspended?", "When was garage number suspended from the network?",
    "Is Metro Body Shop Mumbai in the cashless network?", "Which garages in Pune are cashless?", "Kya garage number pe cashless milega?"])
def garage(a):
    R, day, ids = a.rules, a.day or a.today, garages_named(a)
    manual = a.b.source_of("manual", r"garage is cashless on a date is decided")
    when = "today" if day == a.today else f"on {nice(day)}"
    if not ids:
        if a.city and a.has(r"which|list|any|other|where"):
            ok = [f"{i} {g['name']}" for i, g in R.register.items() if g["city"] == a.city and R.garage_on(i, day)[0]]
            bul = [R.garage_on(i, day)[1]["source"] for i, g in R.register.items() if g["city"] == a.city and R.garage_on(i, day)[1]]
            return reply(f"{len(ok)} garages in {a.city} are cashless {when}: " + "; ".join(ok) + ".", None, [R.register_src] + bul + [manual])
        return None
    if len(ids) > 1:
        return reply("More than one garage has that name. Please tell me the garage ID: " +
                     "; ".join(f"{i} {R.register[i]['name']}" for i in ids if i in R.register) + ".", None, [R.register_src, a.b.source_of("manual", r"share a trading name")])
    gid = ids[0]
    if gid not in R.register:
        return reply(f"Garage {gid} is not in LaneSure's register.", "not_found", [R.register_src])
    on, event = R.garage_on(gid, day)
    name = f"{gid} {R.register[gid]['name']}"
    src = ([event["source"]] if event else []) + [R.register_src, manual]
    if a.has(r"\bwhen\b|since when|what date"):
        want_on = bool(a.has(r"back|join|reinstat|return|add"))
        e = [e for e in R.events.get(gid, []) if e["on"] == want_on and e["day"] <= a.today]
        return reply(e[-1]["text"], nice(e[-1]["day"]), [e[-1]["source"], R.register_src]) if e else reply(f"No such change is on record for {name}.", "not_found", [R.register_src])
    changed = f" since {nice(event['day'])}" if event and event["day"] <= day and event["on"] == on else ""
    if on:
        text = f"{name} is in the cashless network {when}{', back or joined' + changed if changed else ''}." if day == a.today else f"{name} was in the cashless network {when}."
    else:
        text = f"{name} {'is' if day >= a.today else 'was'} not cashless {when}" + (f": it was suspended or outside the network{changed}" if changed else "") + ". A repair there is settled as a reimbursement."
    negative = bool(a.has(r"suspend|outside|not (in|cashless)|removed"))
    v = yes(on != negative)
    return reply(f"{v.capitalize()}. {text}", v, src)


@skill("labour_rate", r"labour|labor|paint|dent|refit|alignment|fitting|overhaul", [
    "What labour rate does LaneSure allow for painting one panel at garage number?", "How much labour is allowed for denting a panel in Pune?",
    "What is the labour charge for a bumper refit at a tier 2 garage?", "What do we pay a garage for wheel alignment?"])
def labour_rate(a):
    R = a.rules
    keys = {"paint": "painting", "dent": "denting", "bumper": "bumper refit", "wind": "windshield fitting", "align": "wheel alignment", "overhaul": "engine overhaul labour"}
    op = next((R.labour.get(v) and v for k, v in keys.items() if k in a.low and v in R.labour), None)
    if not op:
        return None
    ids = garages_named(a)
    g = a.db.q("SELECT * FROM garages WHERE garage_id = ?", ids[0]) if len(ids) == 1 else None
    tier = g[0]["city_tier"] if g else R.tiers.get(a.city) if a.city else int(m[1]) if (m := a.has(r"tier ?-?(\d)")) else None
    r, src = R.labour[op], a.b.source_of("manual", r"base rate multiplied by")
    if tier is None or tier not in r:
        if ids:
            return reply(f"Garage {ids[0]} is not in the garage master, so its city tier is not known.", "not_found", ["database: garages"])
        return reply(f"{op.capitalize()} {r['unit']}: " + ", ".join(f"{inr(r[t])} in tier {t}" for t in (1, 2, 3)) + " cities. Which garage or city is it?", None, [r["source"], src])
    where = f"garage {g[0]['garage_id']} in {g[0]['city']}, a tier {tier} city" if g else f"{a.city}, a tier {tier} city" if a.city else f"a tier {tier} city"
    n = re.search(r"\b(two|three|four|five|\d) (?:panels|glasses|bumpers)", a.low)
    k = {"two": 2, "three": 3, "four": 4, "five": 5}.get(n[1], None) or int(n[1]) if n else 1
    return reply(f"{inr(r[tier] * k)} for {op} {r['unit'] if k == 1 else f'on {k} panels at ' + inr(r[tier]) + ' each'} at {where}.", r[tier] * k,
                 [r["source"], f"{r['source'].split(',')[0]}, sheet Multipliers", src] + (["database: garages"] if g else []))


# ---------- rules with a number in them ----------

@skill("report_by", r"report|intimat|inform|notify|\btell\b|\btold\b|too late|that late|on time|\bbata|deadline|register", [
    "Under the current private car wording, how soon after a loss must an own-damage claim be intimated?", "How many days do I have to report a claim?",
    "What is the time limit for reporting an accident?", "How long can I wait before telling LaneSure about an accident?", "By when must a claim be reported?",
    "Accident ke kitne din baad tak claim report kar sakte hain?", "The FAQ says I have 7 days to report. Is that right?",
    "My accident was some days ago, am I too late to report it?", "The customer told us a week after the accident. Was that late?"])
def report_by(a):
    if a.claim and not a.has(r"how (many|long|soon)|limit|deadline|by when|kitne"):
        return None
    w = a.wording
    text = f"Within {w['limit']} of the loss, under clause F1 of wording version {w['version']}"
    rec = a.claim or a.policy
    text += f", which governs this policy because it started on {nice(rec['start_date'])}." if rec else "."
    if not rec and not a.has(r"version|current"):
        others = {x["limit"] for x in a.rules.wordings.values()} - {w["limit"]}
        if others and a.who.staff:
            text += " The policy start date decides the wording: " + "; ".join(f"version {v}, from {nice(x['start'])}: {x['limit']}" for v, x in sorted(a.rules.wordings.items())) + "."
    said = a.has(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten) ?(days?|hours?|weeks?)\b") if a.yes_no else None
    if said:
        n = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}.get(said[1].lower()) or int(said[1])
        unit = said[2].lower()[0]
        ok = n * {"h": 1 / 24, "d": 1, "w": 7}[unit] <= w["limit_days"]
        if a.has(r"\blate\b|on time|in time|\bago\b|still (report|claim|inform|intimate|tell)"):   # how long it took, not what the rule is
            v = yes(not ok if a.has(r"\blate\b") else ok)
            relief = " A relief circular can allow longer for some flood losses." if a.has(r"flood|rain|water") else ""
            return reply(f"{v.capitalize()}. {said[0]} is {'within' if ok else 'past'} the limit. The limit is {w['limit']} from the loss, under clause F1 of "
                         f"wording version {w['version']}." + ("" if ok else " Report it anyway: a late claim goes to a Claims Manager, who may accept the delay.") + relief,
                         v, [f"{w['file']}, clause F1"] + (["database: policies"] if rec else []))
        same = f"{n} {said[2].rstrip('sS')}s".lower() == w["limit"]
        v = yes(same if a.has(r"right|correct|true|says") else ok)
        return reply(f"{v.capitalize()}. {text}", v, [f"{w['file']}, clause F1"])
    return reply(text, w["limit"], [f"{w['file']}, clause F1"] + (["database: policies"] if rec else []))


@skill("depreciation", r"depreciat|wear|\bkat|deduct|\bcut\b|nil dep|zero dep", [
    "Does the Nil Depreciation add-on remove depreciation on tyres?", "What depreciation applies to a fibreglass rear spoiler that is replaced?",
    "Mere claim mein tyre pe depreciation kitna katega agar Nil Dep hai?", "For policies that start on or after 1 January 2027, what depreciation will apply to plastic parts?",
    "A policy starts today. What depreciation applies to a plastic bumper replaced under it?", "How much is deducted for wear on a battery?",
    "What is the depreciation on a metal door of a four year old car?", "Is depreciation charged on the windshield?", "Are tyres covered under zero depreciation?"])
def depreciation(a):
    part, m = a.material
    R = a.rules
    if not m or m == "consumable" or a.has(r"labour|labor"):
        return None
    rates, src = R.rates(a.start)
    nil = bool(a.has(r"\b(nil|zero)[ -]?dep"))
    if m == "metal":
        age = a.has(r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten)[ -](year|month)s?[ -]old") or a.has(r"(\d+) (completed )?(month|year)s?")
        months = None
        if age:
            n = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}.get(age[1].lower()) or int(age[1])
            months = n * (12 if "year" in age[0].lower() else 1)
        elif a.claim:
            from calculator import completed_months
            months = completed_months(D(a.claim["registration_date"]), D(a.claim["loss_date"]))
        if months is None and not nil:
            return reply("Metal parts lose value by the car's age in completed months: " + ", ".join(
                f"{r}% " + (f"up to {lim} months" if lim < 10 ** 6 else "after that") for lim, r in rates["metal"]) + ".", None, [src])
        rate = R.metal_rate(rates, months) if months is not None else None
    else:
        rate = rates[m]
    w = a.wording
    if nil:
        covered = m not in R.zd_excluded
        why = (f"Nil Depreciation covers {part}, so no depreciation is deducted on the first {R.zd_claims} claims of a policy year." if covered else
               f"Nil Depreciation does not cover tyres, tubes or batteries, so {part} still loses {rate}%.")
        srcs = [R.addon_src["covered" if covered else "excluded"], src]
        if a.yes_no and not a.has(r"kitna|how much|what"):
            # "zero dep cover" names the add-on; only the verb says which way the question points
            verb = re.sub(r"(nil|zero)[ -]?dep\w*( add-?on)?( cover)?", "", a.low)
            v = yes(covered if re.search(r"remove|waive|cover|cancel|free|without|exempt|full|save|avoid", verb) else not covered)
            return reply(f"{v.capitalize()}. {why}", v, srcs)
        return reply(why, "0%" if covered else f"{rate}%", srcs)
    basis = "the rate card for policies from that date" if "Rate_Card" in src or "paragraph" in src else f"Schedule A of wording version {w['version']}"
    text = f"{part.capitalize()} counts as {m}, and {m} parts lose {rate}% under {basis}." if part != m else f"{m.capitalize()} parts lose {rate}% under {basis}."
    if rate == 0:
        text = f"No depreciation applies: {m} parts are at nil under {basis}."
    if a.yes_no and not a.has(r"how much|what|kitna"):
        return reply(f"{yes(rate > 0).capitalize()}. {text}", yes(rate > 0), [src])
    extra = [a.rules.parts_src] if part != m else []
    return reply(text, f"{rate}%", [src] + extra)


@skill("deductible", r"deductible|\bexcess\b", [
    "What is the compulsory deductible for a 1,200 cc car?", "What is the compulsory deductible for a fully electric car?", "How much is the compulsory deductible on my policy?",
    "What excess applies to a car with a 2000 cc engine?", "What deductible applies to an SUV above 1500 cc under version 3?"])
def deductible(a):
    if a.has(r"\bwhy\b|\bwhat is a\b|meaning|mean|before|after|order") or (a.has("voluntary") and not a.has("compulsory")):
        return None
    w, rec = a.wording, a.claim or a.policy
    cc = a.has(r"([\d,]{3,6}) ?cc")
    cc = amount(cc[1]) if cc else rec["engine_cc"] if rec else None
    limit, low, high = w["deductible"]
    src = [f"{w['file']}, Schedule B"]
    if cc is None and a.has(r"\belectric\b|\bevs?\b|battery[- ](powered|operated)|\bhybrid\b|\bcng\b|\bdiesel\b"):
        return reply(f"LaneSure's data has no rule for that. Schedule B sets the compulsory deductible by engine capacity in cc only, and does not mention this kind of car.", "not_found", src)
    if cc is None:
        above = a.has(r"above|over|more than|bigger|larger")
        return reply(f"Under wording version {w['version']}: {inr(low)} up to and including {limit:,} cc, and {inr(high)} above that.", high if above else None, src)
    if cc == limit and a.has(r"above|over|more than"):
        cc += 1
    v = low if cc <= limit else high
    return reply(f"{inr(v)}, the Schedule B amount for an engine of {cc:,} cc under wording version {w['version']}.", v, src + (["database: policies"] if rec else []))


@skill("consumables", r"consumable|engine oil|coolant|nuts|brake fluid", [
    "A policy that started on 16 December 2026 has the Consumables add-on. The garage used consumables worth Rs 6,800 on one claim. How much of that will LaneSure pay?",
    "Is there a limit on consumables?", "What is the cap on the Consumables add-on?", "Will LaneSure pay for engine oil?", "How much of the consumables bill is covered under my policy?"])
def consumables(a):
    w, cap = a.wording, a.wording["cap"]
    src = [f"{w['file']}, clause C4A", a.rules.addon_src["consumables"]]
    if a.has(r"without (the )?(consumables )?(add-?on|cover)|no (consumables )?add-?on|(not|n't) have (the )?(consumables|add-?on)"):
        return reply("Nothing. Consumables are paid only when the Consumables add-on is in force.", 0, [f"{w['file']}, clause C4"] + src)
    bill = a.rupees
    rule = f"wording version {w['version']} pays consumables " + (f"up to {inr(cap)} per claim" if cap else "in full") + " under the Consumables add-on"
    if bill:
        v = min(bill[0], cap) if cap else bill[0]
        return reply(f"{inr(v)}. For this policy, {rule}.", v, src)
    if a.yes_no and a.has(r"limit|cap\b|maximum"):
        return reply(f"{yes(cap).capitalize()}. For this policy start date, {rule}.", yes(cap), src)
    if a.has(r"limit|cap\b|maximum|how much|most"):
        return reply(f"For this policy start date, {rule}.", cap, src)
    return reply(f"Only with the Consumables add-on. With it, {rule}.", None, [f"{w['file']}, clause C4"] + src)


@skill("engine_cap", r"engine protect.*(cap\b|limit|maximum|ceiling|most|up to|how much)|(cap\b|limit|maximum|ceiling|most|up to|how much).*engine protect", [
    "Is there a rupee cap on what Engine Protect pays?", "What is the maximum amount under the Engine Protect add-on?", "Does Engine Protect have a limit?"])
def engine_cap(a):
    """A limit counts only if a document in force states one. A draft that proposes one is named as a draft."""
    about = [c for c in a.b.chunks if "engine protect" in c.text.lower() or c.source == a.rules.addon_src["engine"]]
    caps = [(c, x) for c in about for x in re.split(r"(?<=[.;]) ", c.text)
            if re.search(r"engine protect", c.text, re.I) and re.search(r"\b(cap|capped|limit|limited|maximum|up to)\b", x, re.I) and re.search(r"₹ ?[\d,]+", x)]
    # Only the contract can limit cover. A manual that states a limit the wording does not have is not followed.
    live = [(c, x) for c, x in caps if c.type in ("wording", "addon") and c.status == "in_force" and c.version in (0, a.wording["version"])]
    if live:
        c, x = max(live, key=lambda p: p[0].authority)
        v = amount(re.search(r"₹ ?([\d,]+)", x)[1])
        return reply(f"{'Yes. ' if a.yes_no else ''}{x}", "yes" if a.yes_no else v, [c.source])
    text = "No. The add-on wording sets no rupee limit on Engine Protect. Depreciation, where it applies, and the deductibles still come off."
    manual = next((c for c, _ in caps if c.type == "manual" and c.status == "in_force"), None)
    if manual and a.who.staff:
        text += f" The manual ({manual.locator}) mentions a limit, but the wording outranks the manual."
    if any(c.status == "draft" for c, _ in caps):
        text += " A draft circular proposes a limit, but a draft has no effect."
    return reply(text, "no" if a.yes_no else None, [a.rules.addon_src["engine"]])


@skill("towing", r"\btow|haul|flatbed|recovery (van|truck)|breakdown (van|truck)|crane|carried to|pulled to", [
    "A customer's car could not be driven after a collision near Pune and was hauled to the workshop on a flatbed. What is the most LaneSure will reimburse for that?",
    "What is the most LaneSure reimburses for towing a car to a garage after an accident inside Mumbai city?", "How much towing will LaneSure pay in Goa?",
    "What is the towing limit?", "The tow truck charged 4000 rupees in Delhi. How much will I get back?"])
def towing(a):
    if a.has(r"what must|what should|show|document|bill (need|contain|have)"):
        return None
    R = a.rules
    day = (D(a.claim["loss_date"]) if a.claim else a.day) or a.today
    place = a.claim["loss_city"] if a.claim else a.city
    if not place:
        m = re.search(r"\b(?:in|near|at|from|outside|inside|around) (?:the )?([A-Z][a-z]+)\b", a.q)
        place = m[1] if m and m[1] not in ("LaneSure",) else None
    defined = R.metro_src

    def limit(key):
        value, src = R.towing[key]
        e = next((c for c in a.b.chunks if c.source == src and c.type == "endorsement"), None)
        return R.towing_base[key] if e and e.start and D(e.start) > day else (value, src)
    metro, other = limit("metro"), limit("other")
    if not place:
        return reply(f"Up to {inr(metro[0])} per claim when the loss happens within a Metro City ({', '.join(R.metro)}), and up to {inr(other[0])} anywhere else.",
                     None, [metro[1], other[1], defined])
    inside = place in R.metro and not re.search(rf"(outside|near|beyond) (?:of )?{place}", a.q, re.I)
    value, src = metro if inside else other
    text = f"Up to {inr(value)} per claim. {place} {'is' if place in R.metro else 'is not'} a Metro City in the manual"
    text += "." if inside == (place in R.metro) else ", but the limit applies only within its municipal limits and the loss was outside."
    more = R.towing_proposed.get("metro" if inside else "other")
    srcs = [src, a.b.source_of("manual", r"reimburses towing up to"), defined]
    if more:
        text += f" A change to {inr(more[0])} is listed but is {'only proposed, so it has no effect' if more[2] == 'proposed' else 'not in force yet'}."
        srcs.append(more[1])
    bill = [r for r in a.rupees if r < 100000]
    if bill and bill[0] < value:
        return reply(f"{inr(bill[0])}, the whole bill. The limit is {inr(value)}.", bill[0], srcs)
    return reply(text, value, srcs)


@skill("photo_limit", r"photo|physical survey|picture", [
    "Up to what garage estimate can a collision claim be assessed on photographs today, without a physical survey?", "What is the photo assessment limit now?",
    "A collision estimate is 55,000 rupees. Can it be done on photos?", "What was the photo assessment limit on 1 October 2026?", "When is a physical survey needed for a collision claim?"])
def photo_limit(a):
    if a.has(r"flood|rain|water|night|megapixel|pixels|plate|colour|daylight|upload|how many photo"):
        return None
    day = a.day or a.today
    lim = a.rules.photo_limit(day)
    others = [p["source"] for p in a.rules.photo if p["from"] <= day and p is not lim]
    text = f"{inr(lim['limit'])} for a collision claim {'today' if day == a.today else 'on ' + nice(day)}. Above that, a physical survey is needed."
    est = a.rupees
    if est and a.yes_no:
        need = est[0] > lim["limit"]
        v = yes(need if a.has(r"physical|in person") else not need)
        return reply(f"{v.capitalize()}. The photo-assessment limit is {text}", v, [lim["source"]])
    return reply(f"Up to {text}", lim["limit"], [lim["source"], a.b.source_of("manual", r"estimate up to which a claim may be assessed on photographs")] + others)
