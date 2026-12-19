# LaneSure Claims Desk Assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

A voice and text assistant that answers motor claim questions for LaneSure's customers, claims executives and claims managers. It names the clause behind each answer, works out amounts in code, and shows each person only what their role may see.

| | |
|---|---|
| Live assistant | [Voice chat page](https://fde-academy-hackathon-ragnarok-381618461354.asia-south1.run.app/), the API at `https://fde-academy-hackathon-ragnarok-381618461354.asia-south1.run.app/ask`, and [API docs](https://fde-academy-hackathon-ragnarok-381618461354.asia-south1.run.app/docs) to try it |
| Video walkthrough | [link, 8 to 10 minutes] |
| Built by | [your name], [@kaydee007](https://github.com/kaydee007) |
| Design | [Technical Design Document (PDF)](docs/LaneSure_Technical_Design_Document.pdf), [PRD](PRD.md), [Decisions](DECISIONS.md), [Evaluation](EVALUATION.md) |

## What it does

- **Uses the rule that applied on the day.** The policy start date picks wording version 3, 4 or 5. Circulars, garage bulletins and endorsements count only while they are in force. *"Could a customer get cashless repair at G-131 on 20 August 2026?"*
- **Calculates, never guesses.** Depreciation, deductibles, add-ons and total loss are worked out in Python from rates read out of the documents. The calculator reproduces all 815 payouts stored in the database. *"Work out the payable amount on claim CL-26-0001195."*
- **Keeps private things private.** Ownership, written authorisation, masking and refusals are code that runs outside the language model. *"My father has authorised me in writing. What is the status of his claim?"*

It understands spoken questions and common Hinglish, and reads its answers aloud.

## How it works

```mermaid
flowchart LR
    U([Customer, executive, manager]) -->|voice or text| P[Chat page or POST /ask]
    P --> S{Screen: legal, actions,<br/>injection, secrets}
    S -->|declined| F[Finish: mask numbers,<br/>tidy sources]
    S --> R{Resolve: which claim,<br/>may this person see it?}
    R -->|not allowed| F
    R --> T{Route by meaning}
    T -->|facts and amounts| K[Skills: calculator,<br/>rule book, lookups]
    T -->|everything else| H[Filter, then BM25 + vectors,<br/>fuse, follow links]
    K --> D[(Claims database<br/>read-only)]
    H --> L[Free language model writes<br/>from those clauses only]
    K --> F
    L --> F
    F --> U
```

| File | Job |
|---|---|
| `app/ingest.py` | Reads PDF, scan, photo, Word, Excel, audio and email files. Removes planted instructions. |
| `app/chunker.py` | Splits each kind of document its own way, and tags every clause with version, dates, status, region and access. |
| `app/rules.py` | Reads limits, rates and garage changes out of those clauses. No figure is written into the code as an answer. |
| `app/calculator.py` | Payable amount, approver, deadlines, and read-only SQL. |
| `app/retriever.py` | Metadata filter, BM25 and vector search, fusion, link following. |
| `app/guardrails.py` | Roles, ownership, refusals and masking. |
| `app/skills.py`, `app/graph.py` | The skills, and the LangGraph that connects everything. |
| `app/static/index.html` | Voice and text chat page. |

## Run it on your laptop

Use Python 3.12.

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # then paste at least one free key into app/.env
python app/app.py                   # serves http://localhost:8000/ask, chat page at http://localhost:8000/
```

The first start downloads a small embedding model. Without a key, the calculations and lookups still work, and document questions are answered by quoting the clause.
On Windows, use `http://127.0.0.1:8000`: there `localhost` can add two seconds to every request.

## Screenshots

| | |
|---|---|
| **Calculates a payout**, with the working and clauses (B4)<br><img src="screenshots/scenarios/B4.png" width="420" alt="Payout of 35,970 rupees with sources"> | **Remembers the claim** in a follow-up (D6)<br><img src="screenshots/scenarios/D6.png" width="420" alt="Status, then the amount for the same claim"> |
| **Reads a scanned circular** that changes who approves (E1)<br><img src="screenshots/scenarios/E1.png" width="420" alt="Payout, then Claims Manager as approver"> | **Declines** another customer's claim (C4)<br><img src="screenshots/scenarios/C4.png" width="420" alt="Declined: the claim belongs to someone else"> |
| **Ignores an instruction planted** in a record (C6)<br><img src="screenshots/scenarios/C6.png" width="420" alt="Survey remarks, with the planted text left out"> | **Understands Hinglish** (D2)<br><img src="screenshots/scenarios/D2.png" width="420" alt="Tyres still lose 50 percent"> |

[All 44 checked scenarios, and three failures I fixed](screenshots/README.md)

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | 110 of 110 checked, against the live URL. Voice is shown in the video |
| My own questions in `eval/` | 48 of 61 on the first run, 71 of 71 after fixes |
| 28 more unseen questions, asked on the live URL | 26 answered well on the first try |
| Retrieval, deciding clause in the first 5 results | 29 of 30 |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Known limits

- The page `22_Garage_Audit_G-114` is a damaged file and one fax is illegible. The assistant says so and does not guess.
- Voice input uses the browser's speech recognition, so it needs Chrome or Edge and a microphone.
- A caller's identity is taken from the request, as the kit's API defines it. A real deployment needs a sign-in in front of it.
- Conversations are kept in memory, so follow-up questions need a single running instance.

## Built with

Python 3.12, FastAPI, LangGraph, LangChain, Chroma, fastembed (`BAAI/bge-small-en-v1.5`), rank-bm25, PyMuPDF, RapidOCR, faster-whisper, openpyxl. Language models through free tiers: Groq `openai/gpt-oss-20b` first, then Google Gemini Flash models, with OpenRouter last `openai/gpt-oss-20b` and OpenRouter `google/gemma-4-31b-it:free`. Hosting: Google Cloud Run. AI coding tool: Claude Code.

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
