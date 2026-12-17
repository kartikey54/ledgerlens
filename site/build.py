"""Build the static demo site (GitHub Pages serves docs/): docs/index.html and docs/inbox.html,
from the committed live reports. No dependencies.

    python3 site/build.py
"""
import html
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
LANGS = {"en-IN": "English", "hi-IN": "Hindi", "ta-IN": "Tamil", "te-IN": "Telugu", "kn-IN": "Kannada",
         "bn-IN": "Bengali", "gu-IN": "Gujarati", "mr-IN": "Marathi"}


def load(rel):
    p = os.path.join(DOCS, rel)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def inbox(rep):
    keep = ("file", "invoice_no", "supplier", "supplier_gstin", "total", "tier", "action", "reason", "issues",
            "vendor_note", "ai_inr", "msme_pay_by")
    rows = []
    for r in rep["rows"]:
        if r["action"] not in ("needs_approval", "hold", "human_review"):
            continue
        x = {k: r.get(k) for k in keep}
        x["lang"] = LANGS.get(r.get("language"), r.get("language"))
        f = r.get("finding") or {}
        x["finding"] = {k: f.get(k) for k in ("summary", "cause", "suggested_action", "verified", "tools_used", "inr",
                                              "extraction_error", "corrected_recheck")} if f else None
        rows.append(x)
    order = {"hold": 0, "human_review": 1, "needs_approval": 2}
    rows.sort(key=lambda r: (order[r["action"]], r["file"]))
    with open(os.path.join(ROOT, "site", "inbox_template.html"), encoding="utf-8") as f:
        tpl = f.read()
    data = json.dumps({"head": rep["audit_head"], "rows": rows}, ensure_ascii=False).replace("</", "<\\/")
    with open(os.path.join(DOCS, "inbox.html"), "w", encoding="utf-8") as f:
        f.write(tpl.replace("__DATA__", data))
    return len(rows)


def g(n):
    s = str(int(round(abs(n))))
    if len(s) > 3:
        head, tail, parts = s[:-3], s[-3:], []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + parts + [tail])
    return s


CSS = """
:root{--ink:#14202b;--mute:#5d6873;--line:#e4e0d6;--bg:#f7f5f0;--teal:#0f6b5c;--deep:#0f3d36}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 -apple-system,"Segoe UI",Helvetica,Arial,"Kohinoor Devanagari","Tamil Sangam MN",sans-serif;color:var(--ink);background:var(--bg)}
.w{max-width:1120px;margin:0 auto;padding:0 28px}
header{padding:56px 0 26px}h1{font-size:44px;line-height:1.1;margin:0 0 12px;letter-spacing:-.01em;max-width:820px}
.lede{font-size:19px;color:#33424f;max-width:760px;margin:0}
.links{display:flex;gap:10px;flex-wrap:wrap;margin:22px 0 0}.links a{background:var(--ink);color:#fff;text-decoration:none;border-radius:8px;padding:9px 15px;font-weight:600;font-size:14.5px}
.links a.s{background:#fff;color:var(--ink);border:1px solid var(--line)}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--teal);margin:46px 0 12px}
.hero{display:grid;grid-template-columns:330px 1fr;gap:28px;align-items:start}
.hero img{width:100%;border-radius:10px;border:1px solid var(--line);box-shadow:0 8px 30px rgba(20,32,43,.12)}
ol.steps{list-style:none;margin:0;padding:0;counter-reset:s}ol.steps li{counter-increment:s;display:grid;grid-template-columns:34px 1fr auto;gap:10px;padding:11px 0;border-bottom:1px solid var(--line)}
ol.steps li:before{content:counter(s);width:26px;height:26px;border-radius:50%;background:var(--deep);color:#fff;font-size:13px;display:grid;place-items:center;font-weight:700}
ol.steps em{font-style:normal;color:var(--mute);font-size:13.5px;white-space:nowrap;font-variant-numeric:tabular-nums}
.ks{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.k{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.k b{display:block;font-size:25px;color:var(--deep);font-variant-numeric:tabular-nums}.k span{color:var(--mute);font-size:13.5px;line-height:1.35;display:block;margin-top:2px}
table{border-collapse:collapse;width:100%;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}
td,th{padding:9px 12px;border-bottom:1px solid #eeebe4;text-align:left;font-size:14.5px;vertical-align:top}th{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);background:#fbfaf7}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}tr.us td{background:#eef6f3;font-weight:600}
.note{color:var(--mute);font-size:13.5px;margin-top:8px}.two{display:grid;grid-template-columns:1fr 1fr;gap:22px}
audio{width:100%;margin-top:6px}.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.yes{color:#0a6a33;font-weight:700}.no{color:#a1281c}
a{color:var(--teal)}footer{margin:56px 0 40px;color:var(--mute);font-size:13.5px}
@media(max-width:860px){.hero,.two{grid-template-columns:1fr}.ks{grid-template-columns:1fr 1fr}h1{font-size:32px}}
"""


def index(video_url=None):
    e = html.escape
    month, demo = load("month-live/report.json"), load("live-run/report.json")
    ho, sc, ab, vo = load("heldout/report.json"), load("scans/report.json"), load("ablation.json"), load("voice/voice.json")
    acc, r, c = month["accuracy"], month["roi"], month.get("controls") or {}
    replay = load("month-live/guard-replay.json") or []
    n = acc["decisions_total"]
    hero = next(x for x in demo["rows"] if x["file"].startswith("15-"))
    f = hero.get("finding") or {}
    steps = [
        ("Sarvam Document AI reads the Tamil phone photo", "%.1f s, ₹%.2f" % (hero.get("doc_ms", 0) / 1000.0, (hero.get("ai_by_api") or {}).get("doc-parse", 0))),
        ("A supplier template learned earlier reads the fields, no LLM call", "under 5 ms, ₹0"),
        ("Three-way match: cumin billed at ₹455, the PO says ₹420", "rules, ₹0"),
        ("Sarvam 105B investigator checks the PO and goods receipt with %d tool calls" % len(f.get("tools_used") or []),
         "%.1f s, ₹%.2f" % (hero.get("agent_ms", 0) / 1000.0, f.get("inr", 0))),
        ("A note to the supplier in Tamil, IDs and amounts masked during translation", "₹%.2f" % (hero.get("ai_by_api") or {}).get("translate", 0)),
        ("The approver sees findings and the note; every step is on a signed hash chain", "total ₹%.2f, %.0f s" % (hero["ai_inr"], hero["ms"] / 1000.0)),
    ]
    st = "".join("<li><span>%s</span><em>%s</em></li>" % (e(a), e(b)) for a, b in steps)
    lc = month.get("learning_curve") or []
    kpis = [("%s of %s" % (acc["decisions_correct"], n), "decisions match ground truth in a synthetic month of %d invoices, 8 languages; "
             "every miss went to a person, none was paid" % n),
            ("₹%.3f" % (month["measured_run_ai_inr"] / n), "average AI cost per invoice in that month (₹%.2f in all)" % month["measured_run_ai_inr"]),
            ("%d%% → %d%%" % (round(lc[0]["llm_share"] * 100), round(lc[-1]["llm_share"] * 100)) if lc else "",
             "invoices that needed an LLM read, first 50 vs last 50: suppliers get learned"),
            ("₹%s lakh" % ("%.2f" % (r["monthly_saving_inr"] / 1e5)), "saved a month at 5,000 invoices (assumptions sourced below)")]
    ks = "".join("<div class=k><b>%s</b><span>%s</span></div>" % (e(a), e(b)) for a, b in kpis)
    ctl = [("%d" % c.get("rebilling_held", 0), "POs billed a second time under a new invoice number, held (₹%s)" % g(c.get("rebilling_inr", 0))),
           ("₹%s" % g(c.get("itc_at_risk_inr", 0)), "GST credit at risk: %d invoices missing from the supplier's GSTR-2B, held" % c.get("gstr2b_flagged", 0)),
           ("%d" % c.get("msme_waiting", 0), "MSME invoices waiting for a person, each with its 45-day pay-by date (s.43B(h))"),
           ("%d + %d" % (sum(x["accepted_by_guard"] for x in replay), sum(not x["accepted_by_guard"] for x in replay)),
            "our own misread caught by the investigator's re-read, + bad re-reads now refused by the arithmetic check")]
    ctls = "".join("<div class=k><b>%s</b><span>%s</span></div>" % (e(a), e(b)) for a, b in ctl)
    abl = ""
    if ab:
        trs = "".join("<tr%s><td>%s<div class=note>%s</div></td><td class=n>₹%.4f</td><td class=n>₹%s</td><td class=n>%s / %s ms</td><td class=n>%.2f%%</td></tr>" % (
            " class=us" if "LedgerLens" in x["setup"] else "", e(x["setup"]), e(x["how"]), x["inr_per_invoice"],
            g(x["inr_per_month_5000"]), g(x["avg_ms"]), g(x["p95_ms"]), x["field_accuracy"] * 100) for x in ab["rows"])
        abl = ("<h2>Cost-aware, measured: reading tiers vs a model on every invoice</h2><table><tr><th>Reading setup</th>"
               "<th>AI per invoice</th><th>a month at 5,000</th><th>avg / p95 latency</th><th>fields correct</th></tr>%s</table>"
               "<p class=note>Reading is cheap on Sarvam either way; the tiers make it about 13 times cheaper and 10 times faster, "
               "and the real saving is not sending text invoices through Document AI. Most of the money goes on exceptions "
               "(investigation and translated notes), which is why those run only on the invoices that need them (114 of 500 in the month). "
               "Sarvam 105B is the only chat model on the Sarvam API today (sarvam-m and sarvam-30b are deprecated), so the "
               "routing is between free tiers and 105B, and between reasoning off and on.</p>" % trs)
    gen = []
    for label, rep, how in (("Held-out set: 24 invoices written by a different model, 8 languages, unseen layouts", ho, "heldout/report.html"),
                            ("Scan benchmark: 16 phone photos, hard scans and stamped pages, all 8 languages", sc, "scans/report.html")):
        if rep:
            a = rep["accuracy"]
            unsafe = [w for w in a["wrong"] if w["got"] == "auto_approve"]
            gen.append("<tr><td><a href='%s'>%s</a></td><td class=n>%d of %d</td><td class=n>%d of %d</td><td class=n>%s</td><td class=n>₹%.3f</td></tr>" % (
                how, e(label), a["decisions_correct"], a["decisions_total"], a.get("fields_correct", 0), a.get("fields_total", 0),
                "<span class=yes>0</span>" if not unsafe else "<span class=no>%d</span>" % len(unsafe),
                rep["measured_run_ai_inr"] / a["decisions_total"]))
    gens = ("<h2>Beyond our own generator</h2><table><tr><th>Set</th><th>decisions</th><th>fields</th><th>wrongly auto-approved</th>"
            "<th>AI per invoice</th></tr>%s</table><p class=note>Every miss on these sets went to a person (review or hold), "
            "never to an automatic payment. The first live run of the held-out set scored 23 of 24: the investigator's own re-read "
            "misread a column and sent a correct hold to review. That is why a re-read now overrides a reading only when the "
            "arithmetic backs it (<a href='heldout/first-run/report.json'>first run</a>).</p>" % "".join(gen)) if gen else ""
    voice = ""
    if vo:
        m = vo["measured_live_2026_12_17"]
        voice = ("<h2>Approve by voice (live Sarvam calls)</h2><div class=two><div class=card><b>The approver says, in Hindi:</b>"
                 "<audio controls src='%s'></audio><div class=note>Clip made with Bulbul (%d characters, ₹%.3f, %.1f s).</div></div>"
                 "<div class=card><b>Saaras hears:</b> “%s”<div class=note>₹%.3f, %.1f s. Plain rules, not a model, turn that into "
                 "<b>%s %s</b>: one approve or reject word, and spoken digits that match exactly one invoice waiting for a person. "
                 "The decision goes on the audit chain with the transcript and the audio's SHA-256.</div></div></div>") % (
            e(vo["approve"]["file"]), m["tts"]["chars"], m["tts"]["inr"], m["tts"]["ms"] / 1000.0, e(m["stt"]["transcript"]),
            m["stt"]["inr"], m["stt"]["ms"] / 1000.0, e(vo["approve"]["decision"]), e(vo["approve"]["invoice_no"]))
    vid = ("<a href='%s'>Watch the 90-second demo</a>" % e(video_url)) if video_url else ""
    comp = [("Cost per invoice", "per page or per seat", "every invoice pays for an LLM call", "₹0 for a known clean invoice; capped per invoice; measured"),
            ("Gets cheaper as suppliers repeat", "no", "no", "yes: learned templates (LLM reads %d%% → %d%%)" % ((round(lc[0]["llm_share"] * 100), round(lc[-1]["llm_share"] * 100)) if lc else (0, 0))),
            ("Re-billing, GSTR-2B, MSME 45 days", "rarely", "only if prompted, unchecked", "deterministic rules, every invoice"),
            ("Checks its own reading before blaming a supplier", "no", "no", "yes: re-read tool, corrected invoice re-checked"),
            ("Replies to suppliers in their language", "no", "sometimes, IDs can get mangled", "Sarvam Translate with IDs masked, cached"),
            ("Can it pay?", "n/a", "depends on the tools given", "no: it can only recommend; a person or the rules decide"),
            ("Audit", "logs", "chat history", "hash chain, HMAC-signed run anchors")]
    comps = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td><b>%s</b></td></tr>" % tuple(e(x) for x in row) for row in comp)
    doc = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>LedgerLens: invoice checks that get cheaper every month</title><style>%s</style><div class=w>
<header><h1>LedgerLens: invoice checks that get cheaper every month</h1>
<p class=lede>An accounts-payable agent for Indian companies, built on Sarvam AI. It reads supplier invoices in English and seven Indian languages, matches them to the purchase order and goods receipt, checks the GST, and spends money on AI only where the free steps cannot do the job. Every decision carries its rupee cost.</p>
<div class=links>%s<a href="month-live/report.html">Month dashboard (live run)</a><a class=s href="inbox.html">Approval inbox demo</a><a class=s href="https://github.com/kartikey54/ledgerlens">Code on GitHub</a><a class=s href="deck/LedgerLens-FORGE2027-deck.pdf">Deck (PDF)</a></div></header>
<h2>One invoice, end to end (live Sarvam run)</h2><div class=hero><img src="assets/tamil-photo.jpg" alt="Phone photo of a Tamil invoice"><ol class=steps>%s</ol></div>
<h2>A synthetic month, run live on the Sarvam API</h2><div class=ks>%s</div>
<h2>Money controls an Indian finance team asks for</h2><div class=ks>%s</div>
%s%s%s
<h2>Why not OCR plus an LLM on every invoice?</h2><table><tr><th></th><th>OCR tool</th><th>LLM on everything</th><th>LedgerLens</th></tr>%s</table>
<h2>The baseline we compare against</h2><p>Manual handling is set at 12 minutes an invoice. APQC's benchmark of 4,448 organisations puts the median at 11,667 invoices a year per accounts-payable employee (about 11 minutes each over a 2,112-hour year) and the lower quartile at 6,938 (about 18 minutes) (<a href="https://www.cfo.com/news/how-to-build-ap-capacity-metric-of-the-month/876619/">CFO.com, Dec 2026</a>). Smaller Indian companies keying in paper and WhatsApp invoices sit nearer the lower quartile, so 12 minutes is a modest figure. Staff cost and the price are assumptions, kept in one file and shown on the dashboard.</p>
<footer>All data is synthetic: company names, GSTINs and amounts are made up. Built for FORGE 2027 (Great Lakes Institute of Management, powered by Sarvam AI), Track 5: Cost-aware Back-office AI Agents.</footer>
</div></html>""" % (CSS, vid, st, ks, ctls, abl, gens, voice, comps)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(doc)


def main():
    month = load("month-live/report.json")
    n_inbox = inbox(month)
    print("inbox: %d invoices waiting for a person" % n_inbox)
    index(os.environ.get("VIDEO_URL"))
    print("wrote docs/index.html")


if __name__ == "__main__":
    main()
