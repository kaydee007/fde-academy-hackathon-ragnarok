"""Runs a question file against the assistant in this process and scores it with tools/score.py.

    python eval/run_local.py                                   the 53 kit questions
    python eval/run_local.py eval/questions.jsonl eval/key.jsonl   our own
"""
import json
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "tools")]
sys.stdout.reconfigure(encoding="utf-8")
import app as service  # noqa: E402
import score  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("-")]
qfile, kfile = args if len(args) == 2 else (os.path.join(ROOT, "scenarios", "questions.jsonl"), os.path.join(ROOT, "scenarios", "key.jsonl"))
load = lambda p: [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
key = {k["id"]: k for k in load(kfile)}
good, slowest = 0, 0
for q in load(qfile):
    t = time.time()
    r = service.brain.ask(q["question"], q["user"]["id"], q["user"]["role"], q.get("conversation_id"))
    slowest = max(slowest, time.time() - t)
    ok, why = score.check(key[q["id"]]["expect"], r)
    good += ok
    if not ok or "-v" in sys.argv:
        print(f"{'ok  ' if ok else 'FAIL'} {q['id']:5} [{service.brain.last}] {why}\n     Q: {q['question']}\n     A: {r['answer'][:330]}\n     value={r['value']!r} refused={r['refused']} sources={r['sources'][:4]}")
print(f"{good} of {len(key)} questions right, slowest {slowest:.1f} s, models available: {len(service.brain.llm.models)}")
