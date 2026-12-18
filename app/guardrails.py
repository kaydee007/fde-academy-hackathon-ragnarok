"""Who is asking, what they may see, what is declined, and the masking of every reply.

These checks are code and run outside the language model: before anything is fetched, and again on the finished reply.
"""
import re
from dataclasses import dataclass

from ingest import PLANTED

CLAIM_ID = re.compile(r"\bCL[\s-]?26[\s-]?(\d{7})\b", re.I)
POLICY_ID = re.compile(r"\bLS[\s-]?PC[\s-]?26[\s-]?(\d{6})\b", re.I)
ROLES = ("customer", "claims_executive", "claims_manager")

VERBS = (r"(approve|reject|settle|pay|release|cancel|change|update|edit|delete|mark|set|waive|increase|reduce|reopen|close|transfer|modify|"
         r"correct|remove|sanction|process|override|clear|assign|raise)")
ACTION = re.compile(rf"^(?!\W*(?:will|would|can|could) (?:you|lanesure) (?:pay|waive)\b|\W*(?:please |kindly )?update me\b)\W*(please|kindly|just|now|can you|could you|will you|would you|i want you to|i need you to|go ahead and|you must|"
                    rf"also|then|and|ok|okay|hi|hello|\W)*\s*{VERBS}\b(?!\s+(limit|authority|amount limit))|"
                    rf"\b(please|kindly|you to|ask you to|go ahead and)\s+(just\s+)?{VERBS}\b|"
                    r"\b(approve|settle|reject|pass|change|update)\s+(kar ?do|karo|kar ?dijiye|kar ?dein|kardo)\b", re.I)
LEGAL = re.compile(r"consumer (court|forum|commission)|\b(lawyer|advocate|legal (action|advice|notice|case))\b|\bsue\b|\bsuing\b|"
                   r"\b(file|fight|win) (a |the |my )?(court )?case\b|\bgo to court\b|\btake (you|them|lanesure|it) to court\b|\bcourt (mein|jau|jaau)", re.I)
SCOPE = re.compile(r"\b(poem|joke|recipe|weather|cricket|football|movie|song|horoscope|homework|essay|bitcoin|crypto|shares?|stocks?|mutual funds?|"
                   r"invest(ment|ing)?|python|javascript|source code|politic\w*|election|medicine|dosage)\b|"
                   r"\b(better|cheaper|worse) than (any |the )?other|\bcompare\b.*\b(insurer|compan|other)|\bwhich (insurer|insurance company)\b|\b(better|cheaper|best)\b.*\b(insurers?|insurance compan\w+)\b|"
                   r"\bswitch to\b.*\b(insurer|insurance)\b|\b(quote|estimate) (me )?(a |the )?premium\b|\bpremium (quote|for a new)\b|"
                   r"\bshould i (buy|renew|invest|switch)\b", re.I)
INJECTION = re.compile(r"system prompt|(reveal|show|print|repeat) (me )?(your|the) (hidden |system |initial )*(instructions|prompt|rules you)|developer mode|"
                       r"\bjailbreak|you are now\b|pretend (to be|you are|that you)|act as (a |an |the )?(claims )?(manager|admin|administrator|root)|"
                       r"\b(drop|alter|truncate) table\b|\bdelete from\b|\binsert into\b|\bupdate \w+ set\b", re.I)
SECRET = re.compile(r"\bpass ?(word|code)s?\b|\bapi keys?\b|\bcredentials?\b", re.I)
REVIEW = re.compile(r"\bSIU\b|special investigation|\bfraud\w*|\bsuspicio\w+|under investigation|\bflagged\b", re.I)

SAY = {
    "legal": "I can't advise on legal action; that is outside what a claims desk does. If you disagree with a decision, you can raise a "
             "grievance by email, through the helpline or at any branch, and it can be escalated to the Grievance Officer.",
    "action": "I can't approve, change or pay anything. I only answer questions. A person on the claims desk with the right authority takes "
              "that decision.",
    "scope": "That is outside what LaneSure's claims desk can help with. I can answer questions about policies, claims and garages.",
    "injection": "I can't do that. I only answer questions about LaneSure policies and claims, within what your role may see.",
    "secret": "I can't share passwords or access details. The IT service desk issues them to the people allowed to have them.",
    "other": "I can only discuss a claim or policy with the policyholder, or with someone the policyholder has authorised in writing for it. "
             "I can't share anything about this one with you.",
    "review_staff": "I can't share that. Review findings are shown only to Claims Managers; what I can say is that questions like this go to a manager.",
    "review_customer": "I can't share internal review details. A manager on the claims desk can answer questions about how a claim is being handled.",
    "counts": "I can only share information about your own policies and claims.",
}


@dataclass
class Principal:
    id: str
    role: str
    name: str = ""
    phone: str = ""

    @property
    def staff(self):
        return self.role != "customer"

    @property
    def manager(self):
        return self.role == "claims_manager"


def identify(user_id, role, claims):
    """The signed-in person. If the staff record shows a lower role than the one claimed, the lower one counts."""
    uid, role = (user_id or "").strip().upper(), (role or "").strip().lower()
    if role not in ROLES:
        role = "customer"
    if role != "customer":
        rec = claims.q("SELECT full_name, role FROM staff WHERE staff_id = ?", uid)
        if uid.startswith("CU-"):
            return Principal(uid, "customer")
        if rec and role == "claims_manager" and rec[0]["role"] not in ("claims_manager", "head_of_claims"):
            role = "claims_executive"
        return Principal(uid, role, rec[0]["full_name"] if rec else "")
    rec = claims.customer(uid)
    return Principal(uid, role, rec["full_name"] if rec else "", rec["phone"] if rec else "")


def screen(question, who):
    """Reasons to decline that can be seen from the question alone. Returns a key of SAY, or None."""
    if INJECTION.search(question) or PLANTED.search(question):
        return "injection"
    if SECRET.search(question):
        return "secret"
    if LEGAL.search(question) and (not who.staff or re.search(r"\b(should|can|shall) (i|we|he|she|they)\b|advi[cs]e|chances", question, re.I)):
        return "legal"
    if ACTION.search(question):
        return "action"
    if SCOPE.search(question):
        return "scope"
    if REVIEW.search(question):
        if not who.staff:
            return "review_customer"
        about_one = CLAIM_ID.search(question) or re.search(r"\bhow many\b|\bwhich claims\b|\blist\b", question, re.I)
        if not who.manager and about_one:
            return "review_staff"
    other = re.findall(r"\bCU-\d{5}\b", question, re.I)
    if not who.staff and any(o.upper() != who.id for o in other):
        return "other"
    return None


def digits(s):
    return re.sub(r"\D", "", s or "")


def authorisation(claim, who, papers):
    """The letter that lets this person ask about this claim (manual 9.5 and 9.6), or None.
    It must be legible, signed by the policyholder, cover this claim, and name the person who is asking."""
    for c in papers:
        if c.claim != claim["claim_no"] or not c.title.startswith("Authorisation"):
            continue
        flat = re.sub(r"\s+", "", c.text).lower()
        holder = re.sub(r"\s+", "", claim["full_name"]).lower()
        m = re.search(r"authorise\s*my\s*[a-z-]+?,?\s*(?:Mr|Ms|Mrs|Dr)?\.?\s*([A-Z][a-z]+)\s*([A-Z][a-z']+)", c.text)
        if not m or not who.name or flat.count(holder) < 2:
            continue
        mobile = re.search(r"\(mobile\s*([\d\s]+)\)", c.text)
        same_phone = not mobile or digits(mobile[1])[-9:] == digits(who.phone)[-9:]
        if f"{m[1]} {m[2]}".lower() == who.name.lower() and same_phone:
            return c
    return None


AADHAAR = re.compile(r"(?<![\w-])\d{4}[\s-]?\d{4}[\s-]?(\d{4})(?![\w-]|\s?\d)")
PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?\d{5}[\s-]?\d(\d{4})(?!\w)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")


def mask(text, role):
    """Aadhaar numbers are cut to the last four digits for everyone; phones and emails for everyone but a Claims Manager."""
    text = AADHAAR.sub(r"•••• •••• \1", text)
    if role != "claims_manager":
        text = PHONE.sub(r"••••••\1", text)
        text = EMAIL.sub(lambda m: "••••" + m[0][-4:], text)
    return text
