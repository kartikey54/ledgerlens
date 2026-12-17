"""HTML cost and decision dashboard for one run (no dependencies)."""
import html

LABEL = {"auto_approve": "Auto-approved", "needs_approval": "Needs approval", "hold": "Held",
         "reject": "Rejected", "human_review": "Human review"}
STEP = {"doc-parse": "Document AI (scans)", "extract": "105B read, reasoning off",
        "extract-retry": "105B re-read, reasoning on", "investigate": "105B investigator (tools)",
        "translate": "Translate (vendor notes)", "reread": "105B self-check re-read",
        "tts": "Bulbul voice note", "stt": "Saaras speech to text"}
LANGS = {"en-IN": "English", "hi-IN": "Hindi", "ta-IN": "Tamil", "te-IN": "Telugu", "kn-IN": "Kannada",
         "bn-IN": "Bengali", "gu-IN": "Gujarati", "mr-IN": "Marathi"}
ASSUME = [("invoices_per_month", "Invoices a month", "{:,.0f}"),
          ("manual_minutes_per_invoice", "Manual minutes per invoice", "{:g}"),
          ("clerk_cost_inr_per_month", "AP executive, fully loaded, per month", "inr"),
          ("exception_rate", "Invoices held or reviewed", "pct"),
          ("exception_minutes", "Minutes on a held invoice (findings and note ready)", "{:g}"),
          ("approval_rate", "High-value approvals", "pct"),
          ("approval_minutes", "Minutes per approval", "{:g}"),
          ("scanned_share", "Invoices that arrive as scans", "pct"),
          ("price_inr_per_invoice", "Our price per invoice", "inr")]


def indian_group(n):
    s = str(int(round(abs(n))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + s


def inr(x):
    return "₹" + indian_group(x)


def _fmt(v, how):
    if how == "inr":
        return inr(v)
    if how == "pct":
        return "%d%%" % round(v * 100)
    return how.format(v)


def curve_svg(curve):
    """Bars: share of invoices read by the LLM per block of 50, in arrival order."""
    if not curve:
        return ""
    w, h, pad = 560, 190, 30
    bw = (w - pad) / len(curve)
    bars = []
    for i, c in enumerate(curve):
        bh = (h - 50) * c["llm_share"]
        x = pad + i * bw + 4
        bars.append("<rect x='%.1f' y='%.1f' width='%.1f' height='%.1f' fill='#0f6b5c' rx='2'/>"
                    "<text x='%.1f' y='%.1f' font-size='11' text-anchor='middle' fill='#16212b'>%d%%</text>"
                    "<text x='%.1f' y='%d' font-size='10' text-anchor='middle' fill='#5b6570'>%d</text>"
                    % (x, h - 25 - bh, bw - 8, bh, x + (bw - 8) / 2, h - 30 - bh, round(c["llm_share"] * 100),
                       x + (bw - 8) / 2, h - 10, c["to"]))
    return ("<svg viewBox='0 0 %d %d' width='100%%' style='max-width:680px;display:block' role='img' aria-label='LLM read share falls as suppliers are learned'>"
            "<line x1='%d' y1='%d' x2='%d' y2='%d' stroke='#ccc'/>%s</svg>"
            "<small>Share of invoices that needed a Sarvam 105B read, per 50 invoices in arrival order "
            "(x axis: invoice number). The rest were read by rules or by a learned supplier template at ₹0.</small>"
            % (w, h, pad, h - 25, w, h - 25, "".join(bars)))


def controls(rows):
    """India-specific money controls, counted over one run."""
    def has(r, s):
        return any(s in i for i in r.get("issues") or [])
    itc = [r for r in rows if has(r, "GSTR-2B")]
    itc_inr = 0.0
    for r in itc:
        for i in r["issues"]:
            if "credit of" in i:
                try:
                    itc_inr += float(i.split("credit of ")[1].split()[0])
                except (IndexError, ValueError):
                    pass
    msme_open = [r for r in rows if r.get("msme_pay_by") and r["action"] in ("hold", "human_review", "needs_approval")]
    misreads = [r for r in rows if (r.get("finding") or {}).get("extraction_error")]
    return {"rebilling_held": sum(has(r, "already billed") for r in rows),
            "rebilling_inr": round(sum(r.get("total") or 0 for r in rows if has(r, "already billed")), 2),
            "gstr2b_flagged": len(itc), "itc_at_risk_inr": round(itc_inr, 2),
            "msme_invoices": sum(bool(r.get("msme_pay_by")) for r in rows),
            "msme_waiting": len(msme_open), "msme_waiting_inr": round(sum(r.get("total") or 0 for r in msme_open), 2),
            "msme_earliest_pay_by": min([r["msme_pay_by"] for r in msme_open] or [None], key=lambda d: d or "9"),
            "misreads_caught": len(misreads),
            "rereads": sum((r.get("finding") or {}).get("tools_used", []).count("reread_source") for r in rows)}


def write_html(path, rep, chain_ok=True):
    e = html.escape
    rows, r, acc, lat = rep["rows"], rep["roi"], rep.get("accuracy"), rep["latency_by_tier"]
    n = len(rows)
    steps = rep.get("cost_by_step") or {}
    top = max(list(steps.values()) + [1e-9])
    bars = "".join(
        "<div class=bar><span class=bl>{}</span><span class=bt><i style='width:{:.1f}%'></i></span>"
        "<span class=bv>₹{:.3f}</span></div>".format(e(STEP.get(k, k)), 100 * v / top, v)
        for k, v in sorted(steps.items(), key=lambda kv: -kv[1]))
    lat_rows = "".join("<tr><td>{}</td><td>{}</td><td>{:,} ms</td><td>{:,} ms</td></tr>".format(
        e(k.replace("step:", "step: ")), v["n"], v["avg_ms"], v.get("p95_ms", v["max_ms"]))
        for k, v in sorted(lat.items()))

    def detail(x):
        parts = ["<br>".join(e(i) for i in x["issues"]) or "clean"]
        f = x.get("finding")
        if f:
            parts.append("<div class=ag><b>Investigator</b> ({} tool calls{}): {}{}{}</div>".format(
                len(f.get("tools_used") or []), ", ₹%.3f" % f["inr"] if f.get("inr") else "", e(f["summary"]),
                ("<br><b>Re-checked by rules:</b> " + e(f["verified"])) if f.get("verified") else "",
                ("<br><b>Self-check, our misread:</b> " + e(f["corrected_recheck"])) if f.get("extraction_error") else ""))
        if x.get("msme_pay_by") and x["action"] != "auto_approve":
            parts.append("<div class=ag>MSME supplier: pay by {} to keep the deduction (s.43B(h))</div>".format(
                e(x["msme_pay_by"])))
        if x.get("vendor_note"):
            parts.append("<div class=vn><b>Note to supplier ({})</b>: {}</div>".format(
                e(LANGS.get(x["language"], x["language"])), e(x["vendor_note"])))
        if x.get("budget_skipped"):
            parts.append("<div class=ag>Budget gate skipped: {}</div>".format(e(", ".join(x["budget_skipped"]))))
        return "".join(parts)

    tr = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}{}</td><td>₹{:.3f}</td><td><span class='pill {}'>{}</span></td>"
        "<td>{}</td></tr>".format(
            e(x["file"]), e(LANGS.get(x["language"], x["language"])), "scan" if x["source"] == "scan" else "text",
            e(x["tier"]), " (re-read)" if x.get("escalated") else "", x["ai_inr"], x["action"], LABEL[x["action"]],
            detail(x)) for x in rows)
    kpi = []
    if acc:
        kpi.append(("%d of %d" % (acc["decisions_correct"], acc["decisions_total"]), "decisions match ground truth"))
        if acc.get("fields_total"):
            kpi.append(("%d of %d" % (acc["fields_correct"], acc["fields_total"]), "extracted fields correct"))
    kpi += [("₹%.2f" % rep["measured_run_ai_inr"], "AI spend, this run (%s)" % ("measured" if rep["mode"] == "live" else "estimated")),
            ("₹%.3f" % (rep["measured_run_ai_inr"] / max(n, 1)), "average AI per invoice in this run's mix"),
            ("₹%.2f" % r["ai_inr_per_invoice"], "projected per invoice if 30% arrive as scans" if
             abs(r["assumptions"].get("scanned_share", 0) - 0.3) < 1e-9 else "projected per invoice at production mix"),
            (inr(r["monthly_saving_inr"]), "saved a month at %s invoices" % indian_group(r["assumptions"]["invoices_per_month"])),
            (indian_group(r["hours_freed_per_month"]), "staff hours freed a month")]
    k = "".join("<div class=k><b>{}</b><span>{}</span></div>".format(e(v), e(t)) for v, t in kpi)
    c = rep.get("controls") or controls(rows)
    ctl = "".join("<div class=k><b>{}</b><span>{}</span></div>".format(e(v), e(t)) for v, t in [
        ("%d" % c["rebilling_held"], "re-billed POs held (%s), the PO was already billed" % inr(c["rebilling_inr"])),
        (inr(c["itc_at_risk_inr"]), "GST credit at risk: %d invoices not in the supplier's GSTR-2B" % c["gstr2b_flagged"]),
        ("%d" % c["msme_waiting"], "MSME invoices waiting for a person (%s); earliest pay-by %s" % (
            inr(c["msme_waiting_inr"]), c["msme_earliest_pay_by"] or "none")),
        ("%d of %d" % (c["misreads_caught"], c["rereads"]), "self-check re-reads that found our own misread")])
    a = r["assumptions"]
    assume = "".join("<tr><td>{}</td><td>{}</td></tr>".format(e(lbl), e(_fmt(a[key], how)))
                     for key, lbl, how in ASSUME if key in a)
    result = "".join("<tr><td>{}</td><td>{}</td></tr>".format(e(lbl), e(v)) for lbl, v in [
        ("Manual cost per invoice", "₹%.2f" % r["manual_inr_per_invoice"]),
        ("With LedgerLens: AI + human time on exceptions", "₹%.2f" % r["cost_with_agent_inr_per_invoice"]),
        ("Monthly cost, manual", inr(r["monthly_manual_inr"])),
        ("Monthly cost with LedgerLens, incl. our fee", inr(r["monthly_with_agent_inr"])),
        ("Saving a month", inr(r["monthly_saving_inr"])),
        ("Exception rate at which the saving reaches zero", "%d%%" % round(r["break_even_exception_rate"] * 100))])
    doc = """<!doctype html><meta charset=utf-8><title>LedgerLens run report</title>
<style>
body{{font:15px/1.45 -apple-system,"Segoe UI",Helvetica,Arial,"Kohinoor Devanagari","Tamil Sangam MN",sans-serif;margin:0;color:#16212b;background:#f6f4ef}}
main{{max-width:1240px;margin:0 auto;padding:30px 34px}}
h1{{font-size:24px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 10px;text-transform:uppercase;letter-spacing:.06em;color:#0f6b5c}}
small{{color:#5b6570}}
.ks{{display:grid;grid-template-columns:repeat(7,1fr);gap:10px;margin-top:18px}}
.k{{background:#fff;border:1px solid #e1ddd3;border-radius:10px;padding:12px 14px}}
.k b{{display:block;font-size:21px;color:#0f3d36}} .k span{{color:#5b6570;font-size:12.5px;line-height:1.3;display:block;margin-top:3px}}
.two{{display:grid;grid-template-columns:1.25fr 1fr;gap:22px}}
.card{{background:#fff;border:1px solid #e1ddd3;border-radius:10px;padding:14px 16px}}
.bar{{display:grid;grid-template-columns:210px 1fr 74px;align-items:center;gap:10px;margin:7px 0;font-size:13.5px}}
.bt{{background:#eef0ec;border-radius:4px;height:14px;overflow:hidden}} .bt i{{display:block;height:100%;background:#0f6b5c}}
.bv{{text-align:right;font-variant-numeric:tabular-nums}}
table{{border-collapse:collapse;width:100%}} td,th{{border-bottom:1px solid #ebe8e1;padding:7px 8px;text-align:left;font-size:13px;vertical-align:top}}
th{{font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;color:#5b6570}}
.pill{{display:inline-block;border-radius:99px;padding:2px 9px;font-weight:600;font-size:12px;white-space:nowrap}}
.auto_approve{{background:#e3f3e9;color:#0a6a33}} .hold,.reject{{background:#fbe6e4;color:#a1281c}}
.needs_approval,.human_review{{background:#fbf0d9;color:#7f5700}}
.ag{{margin-top:6px;color:#33424f}} .vn{{margin-top:6px;background:#f3f6f4;border-left:3px solid #0f6b5c;padding:6px 8px}}
</style><main>
<h1>LedgerLens: accounts-payable run</h1>
<small>Sarvam mode: {mode}. Audit chain: {chain}, head {head}. {n} invoices. Synthetic data.</small>
<div class=ks>{k}</div>
<h2>Money controls (India)</h2><div class=ks style="grid-template-columns:repeat(4,1fr);margin-top:0">{ctl}</div>
<div class=two><div><h2>Where the AI money went, this run</h2><div class=card>{bars}</div></div>
<div><h2>Read latency by tier</h2><div class=card><table><tr><th>Tier or step</th><th>n</th><th>avg</th><th>p95</th></tr>{lat}</table></div></div></div>
{curve}<h2>Every invoice</h2><div class=card><table><tr><th>Invoice</th><th>Supplier language</th><th>Input</th><th>Read by</th><th>AI cost</th><th>Decision</th><th>Findings</th></tr>{tr}</table></div>
<div class=two><div><h2>ROI assumptions (edit data/roi.json)</h2><div class=card><table>{assume}</table></div></div>
<div><h2>ROI result</h2><div class=card><table>{result}</table></div></div></div>
</main>""".format(mode=e(rep["mode"]), chain="intact" if chain_ok else "BROKEN", head=e(rep["audit_head"][:16]),
                  curve=("<h2>Learning: LLM reads fall as supplier layouts are learned</h2><div class=card>%s</div>"
                         % curve_svg(rep.get("learning_curve"))) if rep.get("learning_curve") else "",
                  n=n, k=k, ctl=ctl, bars=bars or "<small>no paid calls</small>", lat=lat_rows, tr=tr, assume=assume,
                  result=result)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
