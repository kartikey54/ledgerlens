"""Thin Sarvam AI client with a cost meter.

Live mode: set SARVAM_API_KEY. Without it the client runs offline: it returns
results from a local stand-in and reports the cost the live call *would* have
had, marked "estimated". Prices are Sarvam's published pay-as-you-go rates
(docs.sarvam.ai/api/getting-started/pricing, read 2026-12-16), in INR.

Sarvam capabilities used:
  Sarvam 105B  /v2/chat/completions  structured output (JSON schema) for extraction,
                                     tool calling for exception investigation
  Translate    /translate            sarvam-translate:v1, IDs masked before translation
  Document AI  /doc-ai/v1/job/parse  scanned and photographed invoices
  Bulbul       /text-to-speech       voice note to a supplier (bulbul:v3)
  Saaras       /speech-to-text       approve or reject an invoice by voice (saaras:v3)
"""
import base64
import io
import json
import os
import re
import time
import urllib.request
import uuid
import zipfile

BASE = "https://api.sarvam.ai"
MODEL = "sarvam-105b"

PRICES_INR = {
    # per 1M tokens: input, cached input, output
    "sarvam-105b": {"in": 10.00, "cached": 0.25, "out": 25.00},
    # per 1,000 characters
    "translate": 2.00,
    # per page
    "doc-parse": 0.50,
    # per 1,000 characters (bulbul:v3)
    "tts": 3.00,
    # per minute of audio
    "stt": 0.49,
}


def estimate_tokens(text):
    # Rough: ~4 chars per token for Latin text, ~2 for Indic scripts.
    indic = len(re.findall(r"[\u0900-\u0DFF]", text))
    return max(1, int((len(text) - indic) / 4 + indic / 2))


def llm_cost(prompt_tokens, completion_tokens, cached_tokens=0, model=MODEL):
    p = PRICES_INR[model]
    fresh = max(0, prompt_tokens - cached_tokens)
    return (fresh * p["in"] + cached_tokens * p["cached"] + completion_tokens * p["out"]) / 1e6


# Identifiers and amounts must survive translation unchanged. They are swapped for
# <<n>> placeholders before Sarvam Translate and put back after. This also makes the
# masked note the same for every invoice with the same kind of problem, so a
# translation can be reused (cache) instead of paid for again.
ID_RE = re.compile(
    r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]"      # GSTIN
    r"|\bPO-[0-9A-Z-]+"                                    # PO number
    r"|\bSKU-[A-Z0-9]+"                                    # SKU
    r"|[+-]?₹?\d(?:[\d,]*\d)?(?:\.\d+)?%?")                       # amounts, quantities, percentages


def mask(text, extra=()):
    """Return (masked text, placeholder values). extra: literal strings to mask first."""
    vals = []

    def keep(v):
        vals.append(v)
        return "<<%d>>" % len(vals)
    for lit in extra:
        if lit and lit in text:
            text = text.replace(lit, keep(lit))
    out, pos = [], 0
    for m in ID_RE.finditer(text):
        # do not re-mask the digits inside placeholders we already inserted
        if text[max(0, m.start() - 2):m.start()] == "<<":
            continue
        out.append(text[pos:m.start()])
        out.append(keep(m.group(0)))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), vals


def unmask(text, vals):
    for i, v in enumerate(vals, 1):
        text = text.replace("<<%d>>" % i, v)
    return text


class Sarvam:
    def __init__(self, api_key=None, offline=None):
        self.key = api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")
        self.offline = (not self.key) if offline is None else offline
        self.calls = []        # every call with its cost and latency, for the meter
        self.translations = {} # (target, masked text) -> translated masked text
        self.session = uuid.uuid4().hex[:12]

    @property
    def mode(self):
        return "offline (costs estimated)" if self.offline else "live"

    def _post(self, path, body):
        req = urllib.request.Request(
            BASE + path, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "api-subscription-key": self.key,
                     # same session id on every call lets Sarvam reuse the cached system prompt
                     "x-session-affinity": self.session})
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode())

    def _get(self, url, raw=False, auth=True):
        headers = {"api-subscription-key": self.key} if auth else {}
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as r:
            data = r.read()
        return data if raw else json.loads(data.decode())

    def _meter_chat(self, res, purpose, effort, ms):
        u = res.get("usage") or {}
        cached = ((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
        cost = llm_cost(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), cached)
        self.calls.append({"api": "chat", "model": MODEL, "purpose": purpose, "effort": effort,
                           "prompt_tokens": u.get("prompt_tokens", 0),
                           "completion_tokens": u.get("completion_tokens", 0),
                           "cached_tokens": cached, "inr": cost, "ms": ms, "estimated": False})
        return cost

    # ---- Sarvam 105B: structured extraction ------------------------------------------
    def chat_json(self, system, user, offline_fn, schema=None, effort="none", max_tokens=900,
                  purpose="extract"):
        """Ask Sarvam 105B for a JSON object that follows `schema`.

        effort: reasoning effort. "none" is the cheap, fast first try; the extractor
        escalates to "medium" only when its validators reject the first answer.
        offline_fn(user) stands in when offline.
        """
        if self.offline:
            out = offline_fn(user)
            pt = estimate_tokens(system + user)
            ct = estimate_tokens(json.dumps(out, ensure_ascii=False))
            self.calls.append({"api": "chat", "model": MODEL, "purpose": purpose, "effort": effort,
                               "prompt_tokens": pt, "completion_tokens": ct, "inr": llm_cost(pt, ct),
                               "ms": 0, "estimated": True})
            return out
        body = {"model": MODEL, "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": effort,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "invoice", "strict": True, "schema": schema}}
        t0 = time.time()
        try:
            res = self._post("/v2/chat/completions", body)
        except Exception as e:  # network, quota, 5xx: the invoice goes to a human
            self.calls.append({"api": "chat", "model": MODEL, "purpose": purpose, "effort": effort,
                               "error": type(e).__name__, "inr": 0.0, "ms": int((time.time() - t0) * 1000),
                               "estimated": False})
            return {}
        self._meter_chat(res, purpose, effort, int((time.time() - t0) * 1000))
        try:
            text = res["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            return {}
        return parse_json_object(text)

    # ---- Sarvam 105B: tool calling ---------------------------------------------------
    def chat_tools(self, messages, tools, effort="medium", max_tokens=3000, purpose="investigate"):
        """One tool-calling turn. Returns the assistant message dict ({} on failure)."""
        body = {"model": MODEL, "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": effort,
                "messages": messages, "tools": tools, "tool_choice": "auto"}
        t0 = time.time()
        try:
            res = self._post("/v2/chat/completions", body)
        except Exception as e:
            self.calls.append({"api": "chat", "model": MODEL, "purpose": purpose, "effort": effort,
                               "error": type(e).__name__, "inr": 0.0, "ms": int((time.time() - t0) * 1000),
                               "estimated": False})
            return {}
        cost = self._meter_chat(res, purpose, effort, int((time.time() - t0) * 1000))
        try:
            msg = dict(res["choices"][0]["message"])
        except (KeyError, IndexError, TypeError):
            return {}
        msg["_inr"] = cost
        return msg

    def meter_offline_chat(self, prompt_text, reply_text, purpose):
        pt, ct = estimate_tokens(prompt_text), estimate_tokens(reply_text)
        cost = llm_cost(pt, ct)
        self.calls.append({"api": "chat", "model": MODEL, "purpose": purpose, "effort": "low",
                           "prompt_tokens": pt, "completion_tokens": ct, "inr": cost, "ms": 0,
                           "estimated": True})
        return cost

    # ---- Translate -------------------------------------------------------------------
    def translate(self, text, target="hi-IN", source="en-IN", keep=()):
        """Translate with identifiers masked. Reuses an earlier translation of the same
        masked text at no cost. keep: extra literal strings (names) to leave untouched."""
        masked, vals = mask(text, keep)
        hit = self.translations.get((target, masked))
        if hit is not None:
            self.calls.append({"api": "translate", "chars": 0, "inr": 0.0, "ms": 0, "cache_hit": True,
                               "target": target, "estimated": self.offline})
            return unmask(hit, vals)
        cost = len(masked) / 1000.0 * PRICES_INR["translate"]
        if self.offline:
            self.calls.append({"api": "translate", "chars": len(masked), "inr": cost, "ms": 0,
                               "target": target, "estimated": True})
            out = "[%s translation runs in live mode] %s" % (target, masked)
            self.translations[(target, masked)] = out
            return unmask(out, vals)
        t0 = time.time()
        try:
            res = self._post("/translate", {"input": masked, "source_language_code": source,
                                            "target_language_code": target, "mode": "formal",
                                            "model": "sarvam-translate:v1"})
        except Exception as e:  # send the English note rather than nothing
            self.calls.append({"api": "translate", "error": type(e).__name__, "inr": 0.0,
                               "ms": int((time.time() - t0) * 1000), "target": target, "estimated": False})
            return text
        out = res.get("translated_text") or ""
        self.calls.append({"api": "translate", "chars": len(masked), "inr": cost,
                           "ms": int((time.time() - t0) * 1000), "target": target, "estimated": False})
        if not out or any("<<%d>>" % i not in out for i in range(1, len(vals) + 1)):
            return text  # a placeholder got lost: the English note is safer than a wrong number
        self.translations[(target, masked)] = out
        return unmask(out, vals)

    # ---- Document AI -----------------------------------------------------------------
    def doc_parse(self, path, language, offline_text=None, poll_s=2.0, timeout_s=240):
        """Read a scanned or photographed invoice with Sarvam Document AI (Parse).
        Returns (markdown text, pages). Offline: returns offline_text, cost estimated."""
        if self.offline:
            self.calls.append({"api": "doc-parse", "pages": 1, "inr": PRICES_INR["doc-parse"], "ms": 0,
                               "estimated": True})
            return offline_text or "", 1
        t0 = time.time()
        try:
            job = self._multipart("/doc-ai/v1/job/parse", path,
                                  {"language": language, "output_format": "md"})
            jid = job["job_id"]
            while True:
                st = self._get("%s/doc-ai/v1/job/%s/status" % (BASE, jid))
                if st.get("status") in ("completed", "partially_completed", "failed", "rejected"):
                    break
                if time.time() - t0 > timeout_s:
                    raise TimeoutError("doc-ai job %s" % jid)
                time.sleep(poll_s)
            pages = int((st.get("usage") or {}).get("pages_processed") or 1)
            if st["status"] not in ("completed", "partially_completed"):
                raise RuntimeError("doc-ai job %s" % st["status"])
            dl = self._get("%s/doc-ai/v1/job/%s/download-url" % (BASE, jid))
            z = zipfile.ZipFile(io.BytesIO(self._get(dl["url"], raw=True, auth=False)))
            md = "\n".join(z.read(n).decode("utf-8", "replace") for n in sorted(z.namelist())
                           if n.endswith(".md"))
        except Exception as e:
            self.calls.append({"api": "doc-parse", "error": "%s: %s" % (type(e).__name__, str(e)[:120]),
                               "inr": 0.0, "ms": int((time.time() - t0) * 1000), "estimated": False})
            return "", 0
        self.calls.append({"api": "doc-parse", "pages": pages, "inr": pages * PRICES_INR["doc-parse"],
                           "ms": int((time.time() - t0) * 1000), "job_id": jid, "estimated": False})
        return md, pages

    # ---- Speech: Bulbul (text to speech) and Saaras (speech to text) ---------------
    def tts(self, text, language, speaker=None):
        """Returns WAV bytes (b"" on failure). Billed per character."""
        cost = len(text) / 1000.0 * PRICES_INR["tts"]
        if self.offline:
            self.calls.append({"api": "tts", "chars": len(text), "inr": cost, "ms": 0, "estimated": True})
            return b""
        body = {"text": text, "language_code": language, "model": "bulbul:v3"}
        if speaker:
            body["speaker"] = speaker
        t0 = time.time()
        try:
            res = self._post("/text-to-speech", body)
            audio = base64.b64decode((res.get("audios") or [""])[0])
        except Exception as e:
            self.calls.append({"api": "tts", "error": type(e).__name__, "inr": 0.0,
                               "ms": int((time.time() - t0) * 1000), "estimated": False})
            return b""
        self.calls.append({"api": "tts", "chars": len(text), "inr": cost, "ms": int((time.time() - t0) * 1000),
                           "estimated": False})
        return audio

    def stt(self, audio_path, language="unknown", seconds=None):
        """Transcribe audio with Saaras. Returns the transcript ("" on failure)."""
        secs = seconds if seconds is not None else wav_seconds(audio_path)
        cost = max(secs, 1.0) / 60.0 * PRICES_INR["stt"]
        if self.offline:
            self.calls.append({"api": "stt", "seconds": secs, "inr": cost, "ms": 0, "estimated": True})
            return ""
        t0 = time.time()
        try:
            res = self._multipart("/speech-to-text", audio_path,
                                  {"model": "saaras:v3", "mode": "transcribe", "language_code": language})
        except Exception as e:
            self.calls.append({"api": "stt", "error": type(e).__name__, "inr": 0.0,
                               "ms": int((time.time() - t0) * 1000), "estimated": False})
            return ""
        self.calls.append({"api": "stt", "seconds": round(secs, 2), "inr": cost,
                           "ms": int((time.time() - t0) * 1000), "estimated": False})
        return res.get("transcript") or ""

    def _multipart(self, path, file_path, fields):
        boundary = "----ledgerlens" + uuid.uuid4().hex
        ext = os.path.splitext(file_path)[1].lower()
        ctype = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".wav": "audio/wav"}.get(ext, "application/octet-stream")
        parts = []
        for k, v in fields.items():
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, k, v)).encode())
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                      "Content-Type: %s\r\n\r\n" % (boundary, os.path.basename(file_path), ctype)).encode())
        with open(file_path, "rb") as f:
            parts.append(f.read())
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        req = urllib.request.Request(BASE + path, data=b"".join(parts), method="POST", headers={
            "Content-Type": "multipart/form-data; boundary=" + boundary, "api-subscription-key": self.key})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())

    def total_inr(self):
        return sum(c["inr"] for c in self.calls)


def wav_seconds(path):
    import wave
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return 0.0


def parse_json_object(text):
    """Structured output should already be pure JSON. Tool-calling turns cannot use a
    schema, so also accept a JSON object inside code fences or followed by text."""
    text = (text or "").strip()
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except ValueError:
        pass
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            v, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(v, dict):
            return v
    return {}
