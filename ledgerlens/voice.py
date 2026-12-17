"""Voice, with Sarvam Bulbul and Saaras.

voice_note: the supplier note for a held invoice, spoken in the supplier's language
(for suppliers who prefer a voice message on their phone to a written query).

approve_by_voice: a finance approver says "approve invoice 2211" (in Hindi or English).
Saaras transcribes it; plain rules, not a model, decide what was said: exactly one
approve or reject word, and digits that match exactly one invoice waiting for a person.
Anything unclear is refused. The transcript, the audio's SHA-256 and the cost go on
the audit chain with the decision.
"""
import hashlib
import json
import os
import re

from .pipeline import PENDING, record_human_decision

APPROVE = ("approve", "approved", "मंजूर", "मंज़ूर", "स्वीकृत", "स्वीकार", "अनुमोदित", "ஒப்புதல்", "ஒப்புக்கொள்")
REJECT = ("reject", "rejected", "अस्वीकार", "नामंजूर", "नामंज़ूर", "रद्द", "நிராகரி")
_DIG = {z + d: ord("0") + d for z in (0x0966, 0x09E6, 0x0AE6, 0x0BE6, 0x0C66, 0x0CE6) for d in range(10)}


def voice_note(sarvam, text, language, out_path):
    audio = sarvam.tts(text, language)
    if audio:
        with open(out_path, "wb") as f:
            f.write(audio)
    return bool(audio)


def _waiting(audit_path):
    """{(gstin, invoice_no): state} for invoices still waiting for a person."""
    state = {}
    with open(audit_path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            k = (r.get("supplier_gstin") or (r.get("extracted") or {}).get("supplier_gstin"), r.get("invoice_no"))
            if r.get("event") == "invoice_decided":
                state[k] = r.get("action")
            elif r.get("event") == "human_decision":
                state[k] = "decided"
    return {k: v for k, v in state.items() if v in PENDING and k[1]}


DIGIT_WORDS = {"शून्य": "0", "एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पाँच": "5", "पांच": "5", "छह": "6",
               "छः": "6", "छे": "6", "सात": "7", "आठ": "8", "नौ": "9", "zero": "0", "one": "1", "two": "2",
               "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}


def spoken_digits(text):
    """'इनवॉइस दो दो एक एक' -> 'इनवॉइस 2211': digits read out one by one become one number."""
    out = []
    for w in re.sub(r"([,.।])", r" \1 ", text).split():
        d = DIGIT_WORDS.get(w.lower())
        if d is not None and out and out[-1].isdigit():
            out[-1] += d
        else:
            out.append(d if d is not None else w)
    return " ".join(out)


def intent(transcript, audit_path):
    """(decision, (gstin, invoice_no)) or raises ValueError saying why it is unclear."""
    t = spoken_digits(transcript.translate(_DIG)).lower()
    a = any(w in t for w in APPROVE)
    r = any(w in t for w in REJECT)
    if a == r:
        raise ValueError("could not tell approve from reject in: %r" % transcript)
    nums = set(re.findall(r"\d{3,}", t.replace(",", "")))
    if not nums:
        raise ValueError("no invoice number heard in: %r" % transcript)
    hits = [k for k in _waiting(audit_path) if set(re.findall(r"\d{3,}", k[1])) & nums]
    if len(hits) != 1:
        raise ValueError("%d waiting invoices match the numbers %s; say the full number"
                         % (len(hits), ", ".join(sorted(nums))))
    return ("approve" if a else "reject"), hits[0]


def approve_by_voice(sarvam, audit_path, audio_path, by, language="unknown", transcript=None, stt_inr=None):
    """transcript/stt_inr: a transcript Saaras already returned for this audio (to replay a
    recorded live call without paying again); otherwise Saaras is called now."""
    n0 = len(sarvam.calls)
    if transcript is None:
        transcript = sarvam.stt(audio_path, language)
    if not transcript:
        raise ValueError("speech to text failed; nothing recorded")
    decision, (gstin, inv_no) = intent(transcript, audit_path)
    with open(audio_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    cost = stt_inr if stt_inr is not None else sum(c["inr"] for c in sarvam.calls[n0:])
    head = record_human_decision(audit_path, inv_no, decision, by, "by voice", supplier_gstin=gstin, evidence={
        "channel": "voice", "transcript": transcript, "audio_sha256": sha,
        "audio_file": os.path.basename(audio_path), "stt_inr": round(cost, 5), "stt_model": "saaras:v3"})
    return {"decision": decision, "invoice_no": inv_no, "supplier_gstin": gstin, "transcript": transcript,
            "audio_sha256": sha, "inr": round(cost, 5), "head": head}
