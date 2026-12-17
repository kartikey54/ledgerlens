"""Replay the self-check guard over the re-reads recorded in a live audit log.

The live month run started before the arithmetic guard existed. This takes every
reread_source result the live model produced (from audit.jsonl), and asks the current
guard whether it would accept it. No API calls: same model outputs, current rules.

    python3 bench/replay_guard.py docs/month-live
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ledgerlens.agent import _arith_backs  # noqa: E402


def main():
    d = sys.argv[1]
    out = []
    with open(os.path.join(d, "audit.jsonl"), encoding="utf-8") as f:
        pending = []
        for line in f:
            r = json.loads(line)
            if r.get("event") == "agent_tool_call" and r.get("tool") == "reread_source":
                pending.append(r)
            elif r.get("event") == "invoice_decided":
                for x in pending:
                    res = x.get("result") or {}
                    if not res.get("differences"):
                        continue
                    key = x["args"]["sku_or_field"]
                    inv = r.get("extracted") or {}
                    why = _arith_backs(inv, key, res["differences"], res.get("document_lines") or [])
                    out.append({"file": r["file"], "key": key, "differences": res["differences"],
                                "accepted_live": True, "accepted_by_guard": bool(why), "why": why})
                pending = []
    with open(os.path.join(d, "guard-replay.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    for o in out:
        print("%-28s %-10s %-5s %s %s" % (o["file"], o["key"], "keep" if o["accepted_by_guard"] else "drop",
                                         json.dumps(o["differences"]), o["why"] or ""))


if __name__ == "__main__":
    main()
