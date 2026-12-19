"""Hybrid retrieval: filter on metadata, search by keyword (BM25) and by meaning (Chroma), fuse the two, follow the links.

The filter runs first because versions 3, 4 and 5 of the wording are nearly the same text: no ranking can tell them apart,
but the policy start date can. Following links matters because the clause that matches a question is often not the one that
decides it: a later endorsement or circular may have changed the figure.
"""
import os
import re

import chromadb
import numpy as np
from rank_bm25 import BM25Okapi

MODEL = "BAAI/bge-small-en-v1.5"
NOT_SEARCHED = {"email", "claim_paper", "siu", "unreadable", "it_ticket"}   # found by claim number, not by similarity
STOP = set("a an the is are was were be been do does did to of in on at for from by with and or it its this that i my me you your we our he she they "
           "what which who whom when where how much many will would can could should must may under any there if as has have had not no so than "
           "then after before about into per mera meri mere main mein hai ka ki ke ko pe par se aur agar kya toh ho hoga".split())
SYNONYMS = [(r"\brc( book)?\b|\bregistration (book|papers?|card)\b", "registration certificate"), (r"\bncb\b", "no claim bonus"), (r"\bbonus\b", "no claim bonus"),
            (r"\b(nil|zero)[ -]?dep\b|\bzero depreciation\b|\bbumper to bumper\b", "nil depreciation"), (r"\bdl\b", "driving licence"),
            (r"\b(flatbed|hauled|tow truck|recovery van|crane)\b", "towing tow"), (r"\bidv\b", "insured declared value"),
            (r"\b(report|inform|notify|tell)\b", "intimate intimation"), (r"\b(total loss|written off|write-off)\b", "constructive total loss"),
            (r"\bexcess\b", "deductible"), (r"\bcrash\w*\b", "accident collision loss"), (r"\bflagged\b", "fraud flag"), (r"\b(stolen|chori)\b", "theft"), (r"\bone step\b", "one slab"), (r"\bceiling\b|\bmaximum\b", "limit cap"), (r"\btaxi\b|\bcab\b|\buber\b|\bola\b", "hire or reward"), (r"\bdrunk\b|\bdrinking\b", "under the influence of alcohol"), (r"\bkitna katega\b|\bkatega\b|\bkat[ae]?ta\b", "deducted depreciation"),
            (r"\bkitne din\b", "how many days"), (r"\bkitna\b", "how much"), (r"\bmilega\b", "be paid"), (r"\bpaani\b|\bpani\b", "water flood"),
            (r"\bgaadi\b|\bgadi\b", "car"), (r"\bshikayat\b", "complaint grievance"), (r"\b(photos?|pictures?)\b", "photographs photo assessment")]

# Spoken Hindi arrives in Devanagari; add the English desk terms so keyword and vector search can match.
DEVANAGARI = {"चोरी": "theft stolen", "गाड़ी": "car vehicle", "गाडी": "car vehicle", "कार": "car",
              "दस्तावेज़": "documents", "दस्तावेज": "documents", "कागज़": "documents papers", "कागजात": "documents papers",
              "डॉक्यूमेंट": "documents", "क्लेम": "claim", "दावा": "claim", "पॉलिसी": "policy", "बीमा": "insurance policy",
              "एक्सीडेंट": "accident collision", "दुर्घटना": "accident collision", "टक्कर": "collision accident",
              "पानी": "water flood", "बाढ़": "flood water", "इंजन": "engine", "टायर": "tyre", "शीशा": "glass windscreen",
              "शिकायत": "complaint grievance", "कितना": "how much", "कितने दिन": "how many days", "दिन": "days",
              "रिपोर्ट": "report intimation", "सूचना": "intimation", "गैराज": "garage", "कैशलेस": "cashless",
              "मरम्मत": "repair", "पैसा": "amount payable", "भुगतान": "payment", "मंजूरी": "approval", "टो ": "towing"}


def normalise(q):
    """Add the desk's own words next to the customer's, including common Hinglish and Hindi in Devanagari."""
    extra = [new for old, new in SYNONYMS if re.search(old, q, re.I)]
    extra += [new for word, new in DEVANAGARI.items() if word in q]
    return q + (" (" + "; ".join(extra) + ")" if extra else "")


def tokens(text):
    out = []
    for w in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", re.sub(r"(?<=\d),(?=\d)", "", text.lower())):
        if w not in STOP:
            out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


_embedder = None


def embed(texts, query=False):
    global _embedder
    if _embedder is None:
        from fastembed import TextEmbedding
        _embedder = TextEmbedding(MODEL, cache_dir=os.environ.get("FASTEMBED_CACHE_PATH"))
    return np.array(list(_embedder.query_embed(texts) if query else _embedder.embed(texts)))


class Index:
    def __init__(self, chunks):
        self.all = chunks
        self.chunks = [c for c in chunks if c.type not in NOT_SEARCHED]
        self.bm25 = BM25Okapi([tokens(c.indexed) for c in self.chunks])
        self.db = chromadb.EphemeralClient(settings=chromadb.Settings(anonymized_telemetry=False)).get_or_create_collection(
            "lanesure", metadata={"hnsw:space": "cosine"})
        vectors = embed([c.indexed for c in self.chunks])
        self.db.upsert(ids=[str(i) for i in range(len(self.chunks))], embeddings=vectors.tolist(),
                       metadatas=[{"status": c.status, "version": c.version, "region": c.region, "access": c.access, "type": c.type}
                                  for c in self.chunks])
        # Words that only another insurer's papers use: a question about them is not a LaneSure question.
        ours = {t for c in self.chunks if c.status != "other_insurer" for t in tokens(c.indexed)}
        theirs = {t for c in self.chunks if c.status == "other_insurer" for t in tokens(c.indexed)}
        self.vocabulary = ours | {t[:6] for t in ours if len(t) > 6}
        self.foreign_words = {t for t in theirs - ours if len(t) > 4}

    def foreign(self, question):
        return sorted(set(tokens(question)) & self.foreign_words)

    def unknown(self, question):
        """Plain words of the question that LaneSure's papers never use. Used only when no model is there to judge."""
        names = {w.lower() for w in re.findall(r"(?<!^)\b[A-Z][a-z]+", question)}
        usual = set("courier someone anything something maximum minimum pictures accept happen".split())
        return [w for w in dict.fromkeys(tokens(question)) if w.isalpha() and len(w) > 5 and w not in names | usual
                and w not in self.vocabulary and w[:6] not in self.vocabulary and normalise(w) == w]

    def allowed(self, c, version, staff, region):
        return (c.status == "in_force" and c.version in (0, version or c.version) and c.region in ("", region or "")
                and (c.access == "all" or (staff and c.access == "staff")))

    def search(self, question, version=None, staff=True, region=None, k=6, mode="hybrid", filtered=True):
        q = normalise(question)
        ok = [i for i, c in enumerate(self.chunks) if not filtered or self.allowed(c, version, staff, region)]
        okset = set(ok)
        ranks = []
        if mode in ("bm25", "hybrid"):
            s = self.bm25.get_scores(tokens(q))
            ranks.append(sorted((i for i in ok if s[i] > 0), key=lambda i: -s[i])[:40])
        if mode in ("vector", "hybrid"):
            where = None
            if filtered:
                where = {"$and": [{"status": "in_force"}, {"region": {"$in": ["", region or ""]}},
                                  {"access": {"$in": ["all", "staff"] if staff else ["all"]}}]}
                if version:
                    where["$and"].append({"version": {"$in": [0, version]}})
            hits = self.db.query(query_embeddings=embed([q], query=True).tolist(), n_results=min(40, len(self.chunks)), where=where)
            ranks.append([int(i) for i in hits["ids"][0] if int(i) in okset])
        score = {}
        for r in ranks:                         # reciprocal rank fusion
            for pos, i in enumerate(r):
                score[i] = score.get(i, 0) + 1 / (60 + pos)
        if filtered:                            # between near-equals, the document with more authority comes first
            for i in score:
                score[i] += 0.001 * self.chunks[i].authority
        return [self.chunks[i] for i in sorted(score, key=lambda i: -score[i])[:k]]

    def follow(self, hits, version=None, staff=True, limit=5):
        """Add what the hits point to, and what points back at them: endorsements, circulars, schedules, sections."""
        have, out = {c.id for c in hits}, []

        def add(c):
            if c.id not in have and self.allowed(c, version, staff, None):
                have.add(c.id)
                out.append(c)

        for h in hits[:4]:
            n = re.match(r"section (\d+(?:\.\d+)?)$", h.locator)
            for c in self.chunks:               # back-links: a rule that amends or replaces this one
                if n and h.type == "manual" and c.type == "endorsement" and f"amends section {n[1]}:" in c.text:
                    add(c)
                if n and h.type == "sop" and c.type == "circular" and f"SOP {n[1]}" in c.links:
                    add(c)
            for link in h.links:                # forward links, read in the document that makes them
                for c in self.chunks:
                    if link.startswith("LS/CL") and c.type == "circular" and link + ":" in c.title:
                        add(c)
                    elif link.startswith("SOP ") and c.type == "sop" and c.locator == "section " + link[4:]:
                        add(c)
                    elif re.match(r"\d", link) and c.type == "manual" and c.locator == "section " + link:
                        add(c)
                    elif link.startswith(("clause ", "Schedule")) and c.type == "wording" and c.locator == link and h.locator != link:
                        if c.version == (h.version or version or c.version):
                            add(c)
        return hits + out[:limit]
