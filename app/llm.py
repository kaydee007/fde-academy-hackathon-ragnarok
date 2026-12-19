"""The language models, through LangChain. LLM_CHAIN lists them as base_url|model|KEY_NAME, tried in order.

Every call returns None when no model answers, and the caller has a path that works without one.
Replies to a repeated prompt are cached, because free daily quotas are small.
"""
import hashlib
import json
import os
import re
import time

from langchain_openai import ChatOpenAI

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "llm.json")
BUDGET = 40          # seconds for one question, all models together


class LLM:
    def __init__(self):
        self.models = []
        for entry in os.environ.get("LLM_CHAIN", "").split(","):
            if entry.count("|") != 2:
                continue
            url, model, key_env = (x.strip() for x in entry.split("|"))
            key = "none" if key_env == "NONE" else os.environ.get(key_env, "").strip()
            if not key or (key_env == "NONE" and not os.environ.get("USE_LOCAL_LLM")):
                continue
            extra = {"reasoning_effort": "low"} if "gpt-oss" in model or "gemini" in model else {}
            self.models.append((model, ChatOpenAI(base_url=url, api_key=key, model=model, temperature=0, timeout=15, max_retries=0,
                                                  max_tokens=1500, **extra)))
        self.rest = {}                          # model -> time until which it is left alone after a failure
        try:
            self.cache = json.load(open(CACHE, encoding="utf-8"))
        except (OSError, ValueError):
            self.cache = {}

    @property
    def ready(self):
        return bool(self.models)

    def text(self, prompt):
        key = hashlib.sha256(prompt.encode()).hexdigest()
        if key in self.cache:
            return self.cache[key]
        end = time.time() + BUDGET
        for model, client in self.models:
            if time.time() > end - 5 or self.rest.get(model, 0) > time.time():
                continue
            try:
                out = client.invoke(prompt).content
                if isinstance(out, str) and out.strip():
                    self.cache[key] = out
                    self._save()
                    return out
            except Exception as e:
                out = str(e)
                # no credit or no quota left: leave it alone for an hour; a slow model for a minute; anything else briefly
                self.rest[model] = time.time() + (3600 if re.search(r"\b(402|403)\b|quota|exhausted|per-day", out, re.I)
                                                  else 60 if "Timeout" in type(e).__name__ else 10)
                print(f"model {model} failed: {type(e).__name__}")
        return None

    def json(self, prompt):
        out = self.text(prompt)
        m = re.search(r"\{.*\}", out or "", re.S)
        try:
            return json.loads(m[0]) if m else None
        except ValueError:
            return None

    def _save(self):
        try:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            json.dump(self.cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        except OSError:
            pass
