"""Thin Sarvam AI client with a cost meter.

Live mode: set SARVAM_API_KEY. Without it the client runs offline: it returns
results from a local stand-in and reports the cost the live call *would* have
had, marked "estimated". Prices are Sarvam's published pay-as-you-go rates
(sarvam.ai/api-pricing, read 2026-12-16), in INR.
"""
import json
import os
import re
import urllib.request

BASE = "https://api.sarvam.ai"

PRICES_INR = {
    # per 1M tokens: input, cached input, output
    "sarvam-105b": {"in": 10.00, "cached": 0.25, "out": 25.00},
    # per 1,000 characters
    "translate": 2.00,
    # per page
    "doc-parse": 0.50,
}


def estimate_tokens(text):
    # Rough: ~4 chars per token for Latin text, ~2 for Indic scripts.
    indic = len(re.findall(r"[\u0900-\u0DFF]", text))
    return max(1, int((len(text) - indic) / 4 + indic / 2))


def llm_cost(prompt_tokens, completion_tokens, cached_tokens=0, model="sarvam-105b"):
    p = PRICES_INR[model]
    fresh = max(0, prompt_tokens - cached_tokens)
    return (fresh * p["in"] + cached_tokens * p["cached"] + completion_tokens * p["out"]) / 1e6


class Sarvam:
    def __init__(self, api_key=None, offline=None):
        self.key = api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")
        self.offline = (not self.key) if offline is None else offline
        self.calls = []  # every call with its cost, for the meter

    @property
    def mode(self):
        return "offline (costs estimated)" if self.offline else "live"

    def _post(self, path, body):
        req = urllib.request.Request(
            BASE + path, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "api-subscription-key": self.key})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())

    def chat_json(self, system, user, offline_fn, max_tokens=400):
        """Ask Sarvam 105B for a JSON object. offline_fn(user) stands in when offline."""
        if self.offline:
            out = offline_fn(user)
            pt = estimate_tokens(system + user)
            ct = estimate_tokens(json.dumps(out, ensure_ascii=False))
            cost = llm_cost(pt, ct)
            self.calls.append({"api": "chat", "model": "sarvam-105b", "prompt_tokens": pt,
                               "completion_tokens": ct, "inr": cost, "estimated": True})
            return out
        body = {"model": "sarvam-105b", "temperature": 0, "max_tokens": max_tokens,
                "reasoning_effort": None,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        try:
            res = self._post("/v1/chat/completions", body)
        except Exception as e:  # network, quota, 5xx: the invoice goes to a human
            self.calls.append({"api": "chat", "model": "sarvam-105b", "error": type(e).__name__,
                               "inr": 0.0, "estimated": False})
            return {}
        u = res.get("usage") or {}
        cached = ((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
        cost = llm_cost(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), cached)
        self.calls.append({"api": "chat", "model": "sarvam-105b",
                           "prompt_tokens": u.get("prompt_tokens", 0),
                           "completion_tokens": u.get("completion_tokens", 0),
                           "cached_tokens": cached, "inr": cost, "estimated": False})
        try:
            text = res["choices"][0]["message"]["content"] or ""
            m = re.search(r"\{.*\}", text, re.S)
            return json.loads(m.group(0)) if m else {}
        except (KeyError, IndexError, ValueError):
            return {}

    def translate(self, text, target="hi-IN", source="en-IN"):
        cost = len(text) / 1000.0 * PRICES_INR["translate"]
        if self.offline:
            self.calls.append({"api": "translate", "chars": len(text), "inr": cost, "estimated": True})
            return "[%s translation runs in live mode] %s" % (target, text)
        try:
            res = self._post("/translate", {"input": text, "source_language_code": source,
                                            "target_language_code": target, "mode": "formal"})
        except Exception as e:  # send the English note rather than nothing
            self.calls.append({"api": "translate", "error": type(e).__name__, "inr": 0.0, "estimated": False})
            return text
        self.calls.append({"api": "translate", "chars": len(text), "inr": cost, "estimated": False})
        return res.get("translated_text") or text

    def total_inr(self):
        return sum(c["inr"] for c in self.calls)
