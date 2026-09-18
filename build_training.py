"""Build the training table: scan-time features + outcome label, no look-ahead.

Rows: every labelled mint from classify_outcomes.py output.
Features:
  * everything the collector recorded at scan time (full_record), including
    numbers parsed from the text block (RugCheck score, dev sold timing, etc.);
  * creator features computed ONLY from scans that happened before this launch
    (how many earlier tokens by this creator we saw, how many we labelled DANGER,
    hours since the previous launch, creator age in our data).
  * the rule verdict and risk_percent are kept in separate columns so the model
    can be trained with or without them.
Targets:
  * y_rug   = 1 for A_instant_exit / B_delayed_dump, 0 for E/C/D, None for U (dropped)
  * y_major = 1 for rug with creator share >= 5%
Usage:
    DATABASE_URL=... python build_training.py data/outcomes_labelled_10k.jsonl data/training.csv
"""
import csv
import json
import os
import re
import sys

import psycopg2

BOOLS = ["cia_sniped", "cia_bot_farm", "cia_bot_pattern", "cia_wash_detected", "cia_fake_lp_lock",
         "cia_all_fresh_wallets", "v5_jito_bundle", "v5_sweep_to_cex", "v5_name_similar_to_previous",
         "v6_is_concentrated", "v6_is_fast_rug", "v6_is_serial_rugger"]
NUMS = ["cia_funding_hops", "cia_entropy_score", "cia_avg_holder_age_days", "cia_deployment_latency_ms",
        "v5_buys_first_slot", "v5_name_scam_score", "v6_top5_holder_pct", "v6_velocity_score",
        "v6_serial_rug_count", "creator_rug_rate", "v5_lifecycle_rug_minutes", "v5_lifecycle_confidence",
        "v6_peak_to_rug_minutes"]
RULE_COLS = ["risk_percent"]

TEXT_PATTERNS = {
    "rugcheck_score": r"RugCheck Score:\s*(-?\d+)",
    "top_holder_pct_text": r"Top Holder %:\s*([\d.]+)",
    "dev_sold_seconds": r"Dev sold in\s*(-?\d+)s",
    "dominant_amount_pct": r"\((\d+(?:\.\d+)?)% of txs\)",
    "new_wallets_num": r"New wallets:\s*(\d+)/",
    "new_wallets_den": r"New wallets:\s*\d+/(\d+)",
    "supply_raw": r"Supply:\s*(\d+)",
}
TEXT_FLAGS = {
    "lp_real_lock": r"LP Lock Status:\s*REAL LOCK",
    "lp_no_lock": r"LP Lock Status:\s*(NO|NONE|UNLOCKED)",
    "linked_wallets": r"Linked wallets:\s*True",
    "creator_history_new": r"Creator History:\s*NEW",
    "flag_single_holder": r"Single holder ownership",
    "flag_creator_history": r"Creator history of rugged tokens",
    "flag_high_concentration": r"High holder concentration",
    "flag_copycat": r"Copycat token",
    "flag_low_liquidity": r"Low Liquidity",
    "flag_low_lp_providers": r"Low amount of LP Providers",
}


def main():
    src, dst = sys.argv[1], sys.argv[2]
    rows = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
    mints = [r["mint"] for r in rows]
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.set_session(readonly=True)
    cur = conn.cursor()
    # scan-time record
    cur.execute("select contract_address, full_record, created_at from solana_scans where contract_address = any(%s)", (mints,))
    rec = {m: (fr, ts) for m, fr, ts in cur.fetchall()}
    # creator history strictly before each launch (window over the whole table)
    cur.execute(
        """
        with s as (
            select contract_address as mint, full_record->>'creator' as creator, label, created_at
            from solana_scans where coalesce(full_record->>'creator','') <> ''
        ), w as (
            select mint,
                   count(*) over (partition by creator order by created_at
                                  rows between unbounded preceding and 1 preceding) as prior_tokens,
                   sum(case when label='DANGER' then 1 else 0 end) over (partition by creator order by created_at
                                  rows between unbounded preceding and 1 preceding) as prior_danger,
                   sum(case when label='GOOD' then 1 else 0 end) over (partition by creator order by created_at
                                  rows between unbounded preceding and 1 preceding) as prior_good,
                   extract(epoch from created_at - lag(created_at) over (partition by creator order by created_at))/3600.0 as hours_since_prev,
                   extract(epoch from created_at - first_value(created_at) over (partition by creator order by created_at))/86400.0 as creator_age_days
            from s
        )
        select mint, prior_tokens, prior_danger, prior_good, hours_since_prev, creator_age_days from w where mint = any(%s)
        """,
        (mints,),
    )
    hist = {m: (a, b, c, d, e) for m, a, b, c, d, e in cur.fetchall()}

    cols = (["mint", "creator", "scanned_at", "month", "outcome_class", "harm_tier", "creator_share_pct",
             "y_rug", "y_major", "rb_label", "n_mint_sigs", "creator_status"] + RULE_COLS + BOOLS + NUMS + list(TEXT_PATTERNS) + list(TEXT_FLAGS)
            + ["prior_tokens", "prior_danger", "prior_good", "hours_since_prev", "creator_age_days"])
    n_written = 0
    with open(dst, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            fr, ts = rec.get(r["mint"], (None, None))
            if fr is None:
                continue
            cls = r["outcome_class"]
            y = 1 if cls[0] in "AB" else (0 if cls[0] in "ECD" else "")
            out = {
                "mint": r["mint"], "creator": r["creator"], "scanned_at": str(ts)[:19], "month": str(ts)[:7],
                "outcome_class": cls, "harm_tier": r.get("harm_tier") or "", "creator_share_pct": r.get("creator_share_pct"),
                "y_rug": y, "y_major": 1 if (y == 1 and r.get("harm_tier") == "major") else 0, "rb_label": r["rb_label"],
                "n_mint_sigs": (r.get("mint_activity") or {}).get("n_sigs_capped_1000", ""),
                "creator_status": (r.get("creator_outcome") or {}).get("status", ""),
            }
            for c in RULE_COLS + NUMS:
                v = fr.get(c)
                out[c] = v if isinstance(v, (int, float)) else ""
            for c in BOOLS:
                v = fr.get(c)
                out[c] = "" if v is None else int(bool(v))
            text = fr.get("input") or ""
            for c, pat in TEXT_PATTERNS.items():
                m = re.search(pat, text)
                out[c] = m.group(1) if m else ""
            for c, pat in TEXT_FLAGS.items():
                out[c] = int(bool(re.search(pat, text)))
            h = hist.get(r["mint"])
            out.update({"prior_tokens": h[0] if h else "", "prior_danger": h[1] if h else "", "prior_good": h[2] if h else "",
                        "hours_since_prev": round(float(h[3]), 3) if h and h[3] is not None else "",
                        "creator_age_days": round(float(h[4]), 3) if h and h[4] is not None else ""})
            w.writerow(out)
            n_written += 1
    print("written", n_written, "rows to", dst)


if __name__ == "__main__":
    main()
