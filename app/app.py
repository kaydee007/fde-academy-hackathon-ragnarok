"""LaneSure claims assistant: the web service. POST /ask follows hackathon/API.md; GET / is the voice chat page.

Run from the repository folder:
    pip install -r app/requirements.txt
    cp app/.env.example app/.env        then paste a free key into app/.env
    python app/app.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Read app/.env if it exists. A variable already set in the environment wins.
_ENV = os.path.join(HERE, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from graph import Brain  # noqa: E402

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(HERE, "..", "data")
brain = Brain(DATA_DIR)
app = FastAPI(title="LaneSure claims assistant")


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


@app.get("/", include_in_schema=False)
def chat_page():
    """The voice chat page. It uses the same POST /ask as every other client."""
    return FileResponse(os.path.join(HERE, "static", "index.html"))


@app.get("/health")
def health():
    return {"ok": True, "chunks": len(brain.chunks), "language_models": len(brain.llm.models), "rule_book_problems": brain.rules.notes}


@app.post("/ask")
def ask(req: Ask):
    try:
        return brain.ask(req.question[:2000], req.user.id, req.user.role, req.conversation_id)
    except Exception as e:                      # say so plainly; never show a stack trace or record to the caller
        print(f"error while answering: {type(e).__name__}: {e}")
        return {"answer": "Something went wrong while looking that up. Please try again or rephrase the question.", "value": None, "sources": [], "refused": False}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
