"""Turn raw outcome facts into outcome classes. Thresholds live here, in one place.

A creator selling is only a rug if someone else was there to sell to, and only
matters if the creator held a meaningful share. So exits are split by harm:

Classes (rug = A + B):
  A_instant_exit   creator sold >=95% of peak holding within 1 hour; peak share >=1% of supply;
                   the mint had real activity (>= DEAD_MAX_SIGS signatures)
  B_delayed_dump   same, but within 30 days
  E_exit_no_victims  creator exited a token nobody traded (no counterparty, not a rug)
  E_dust_exit        creator exited with <1% of supply (no meaningful harm)
Every row also carries creator_share_pct and harm tier (major >=5%, minor 1-5%).
  C_died_alone     creator never held or still holds, and the mint saw almost no activity
  D_survived       graduated, or still active, with the creator not having exited
  U_unresolved     anything we could not establish (errors, exit after 30 days, mixed evidence)

Usage:
    python classify_outcomes.py data/outcomes_raw.jsonl [data/outcomes_labelled.jsonl]
"""
import json
import sys
from collections import Counter

INSTANT_S = 3600
DELAYED_S = 30 * 86400
DEFAULT_SUPPLY = 1_000_000_000   # pump.fun default; rows carry their recorded supply_ui
MIN_SHARE_PCT = 1.0
MAJOR_SHARE_PCT = 5.0
DEAD_MAX_SIGS = 30          # fewer mint signatures than this = nobody really traded it
ACTIVE_WINDOW_S = 14 * 86400


def classify(r: dict) -> tuple[str, str]:
    co = r.get("creator_outcome") or {}
    pf = r.get("pumpfun") or {}
    ma = r.get("mint_activity") or {}
    status = co.get("status")
    n_sigs = ma.get("n_sigs_capped_1000")
    if status == "error" or n_sigs is None:
        return "U_unresolved", "lookup error"
    if status == "dumped":
        ex = co.get("exit_seconds")
        share = 100.0 * (co.get("max_hold") or 0) / (r.get("supply_ui") or DEFAULT_SUPPLY)
        if ex is None:
            return "U_unresolved", "dumped, exit time unknown"
        if ex <= DELAYED_S and n_sigs < DEAD_MAX_SIGS:
            return "E_exit_no_victims", "creator out in %ds, only %d mint signatures" % (ex, n_sigs)
        if ex <= DELAYED_S and share < MIN_SHARE_PCT:
            return "E_dust_exit", "creator held %.2f%% of supply" % share
        if ex <= INSTANT_S:
            return "A_instant_exit", "creator out in %ds" % ex
        if ex <= DELAYED_S:
            return "B_delayed_dump", "creator out in %.1f days" % (ex / 86400)
        return "U_unresolved", "creator out after %.0f days (profit-taking?)" % (ex / 86400)
    graduated = bool(pf.get("complete"))
    last = ma.get("last_activity")
    recently_active = bool(last and r.get("labelled_at") and r["labelled_at"] - last <= ACTIVE_WINDOW_S)
    if graduated or (recently_active and n_sigs >= 1000):
        return "D_survived", "graduated" if graduated else "still traded"
    if n_sigs < DEAD_MAX_SIGS:
        return "C_died_alone", "%d mint signatures, creator %s" % (n_sigs, status)
    return "U_unresolved", "creator %s, %d signatures, not graduated" % (status, n_sigs)


def main():
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else None
    rows = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
    table, tiers = Counter(), Counter()
    out = []
    for r in rows:
        cls, why = classify(r)
        r["outcome_class"], r["outcome_reason"] = cls, why
        share = 100.0 * ((r.get("creator_outcome") or {}).get("max_hold") or 0) / (r.get("supply_ui") or DEFAULT_SUPPLY)
        r["creator_share_pct"] = round(share, 3)
        r["harm_tier"] = ("major" if share >= MAJOR_SHARE_PCT else "minor") if cls[0] in "AB" else None
        if r["harm_tier"]:
            tiers[(r.get("rb_label"), r["harm_tier"])] += 1
        table[(r.get("rb_label"), cls)] += 1
        out.append(r)
    classes = ["A_instant_exit", "B_delayed_dump", "E_exit_no_victims", "E_dust_exit", "C_died_alone", "D_survived", "U_unresolved"]
    print("rows:", len(rows))
    print("%-8s" % "rb_label" + "".join("%19s" % c for c in classes))
    for lab in ("DANGER", "WARN", "GOOD"):
        print("%-8s" % lab + "".join("%19d" % table[(lab, c)] for c in classes))
    print("%-8s" % "total" + "".join("%19d" % sum(table[(l, c)] for l in ("DANGER", "WARN", "GOOD")) for c in classes))
    print("rug (A+B) harm tier by rb_label:", {l: {t: tiers[(l, t)] for t in ("major", "minor")} for l in ("DANGER", "WARN", "GOOD")})
    if dst:
        with open(dst, "w", encoding="utf-8") as f:
            for r in out:
                f.write(json.dumps(r, default=str) + "\n")


if __name__ == "__main__":
    main()
