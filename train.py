"""Train a small gradient-boosting model on outcome labels and compare it with the rules.

Two honest tests:
  1. temporal: train on May-Jul launches, test on August (the future);
  2. 5-fold cross-validation (one token per creator, so folds never share a creator).
Two feature sets: without the rule engine's outputs (pure) and with them (rules as input).
Comparison with the rules at equal recall and at equal precision, so nobody has to trust an AUC.

Usage:
    python train.py data/training.csv [y_rug|y_major]
"""
import sys
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score
from sklearn.model_selection import StratifiedKFold

warnings.filterwarnings("ignore")

META = ["mint", "creator", "scanned_at", "month", "outcome_class", "harm_tier", "creator_share_pct",
        "y_rug", "y_major", "rb_label", "n_mint_sigs", "creator_status"]
# Known before anyone trades: who the creator is, how the wallet was funded, the launch itself.
LAUNCH_FEATS = ["cia_funding_hops", "cia_all_fresh_wallets", "cia_bot_farm", "cia_avg_holder_age_days",
                "v5_jito_bundle", "v5_buys_first_slot", "v5_name_scam_score", "v5_name_similar_to_previous",
                "v6_is_serial_rugger", "v6_serial_rug_count", "creator_rug_rate", "supply_raw",
                "rugcheck_score", "lp_real_lock", "lp_no_lock", "creator_history_new",
                "prior_tokens", "prior_danger", "prior_good", "hours_since_prev", "creator_age_days"]
# Observed from trading after launch (may already contain the exit itself).
TRADING_FEATS = ["cia_sniped", "cia_deployment_latency_ms", "cia_entropy_score", "cia_bot_pattern",
                 "cia_wash_detected", "cia_fake_lp_lock", "v5_sweep_to_cex", "v6_is_concentrated",
                 "v6_top5_holder_pct", "top_holder_pct_text", "v6_velocity_score", "v6_is_fast_rug",
                 "v6_peak_to_rug_minutes", "dev_sold_seconds", "dominant_amount_pct", "new_wallets_num",
                 "new_wallets_den", "linked_wallets", "v5_lifecycle_rug_minutes", "v5_lifecycle_confidence"]
RULE_COLS = ["risk_percent", "flag_single_holder", "flag_creator_history", "flag_high_concentration",
             "flag_copycat", "flag_low_liquidity", "flag_low_lp_providers"]
PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=15, min_data_in_leaf=40,
              feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=2026)


def fit(Xtr, ytr, Xte, rounds=400):
    m = lgb.train(PARAMS, lgb.Dataset(Xtr, ytr), num_boost_round=rounds)
    return m, m.predict(Xte)


def rule_stats(df_te, y):
    out = {}
    for name, pos in (("DANGER", ["DANGER"]), ("DANGER+WARN", ["DANGER", "WARN"])):
        pred = df_te["rb_label"].isin(pos).astype(int).values
        tp = int(((pred == 1) & (y == 1)).sum())
        out[name] = (tp / max(1, pred.sum()), tp / max(1, y.sum()), int(pred.sum()))
    return out


def at_recall(y, p, target):
    prec, rec, thr = precision_recall_curve(y, p)
    ok = np.where(rec[:-1] >= target)[0]
    i = ok[-1] if len(ok) else 0
    return prec[i], rec[i], thr[i]


def at_precision(y, p, target):
    prec, rec, thr = precision_recall_curve(y, p)
    ok = np.where(prec[:-1] >= target)[0]
    i = ok[0] if len(ok) else len(prec) - 2
    return prec[i], rec[i], thr[i]


def report(tag, y, p, df_te):
    print("  %-22s AUC %.3f  AP %.3f  (base rate %.3f, n=%d, positives=%d)"
          % (tag, roc_auc_score(y, p), average_precision_score(y, p), y.mean(), len(y), int(y.sum())))
    for name, (rp, rr, n) in rule_stats(df_te, y).items():
        mp, mr, _ = at_recall(y, p, rr)
        mp2, mr2, _ = at_precision(y, p, rp)
        print("     vs rule %-12s rule: precision %.3f recall %.3f (flags %d) | model at same recall: precision %.3f | model at same precision: recall %.3f"
              % (name, rp, rr, n, mp, mr2))


def main():
    path = sys.argv[1]
    target = sys.argv[2] if len(sys.argv) > 2 else "y_rug"
    df = pd.read_csv(path)
    # The question a buyer asks: among tokens that people actually trade, will the creator dump?
    # Keep traded tokens only, drop creators we could not observe at all.
    df = df[(df["n_mint_sigs"] >= 30) & (df["creator_status"] != "never_held") & (df["y_rug"].notna())].copy()
    df["y_rug"] = df["y_rug"].astype(int)
    feats_all = [c for c in df.columns if c not in META]
    feats_pure = [c for c in feats_all if c not in RULE_COLS]
    print("rows (traded, creator observed)", len(df), "| target", target, "| positives", int(df[target].sum()),
          "| negatives by class:", df[df[target] == 0]["outcome_class"].value_counts().to_dict())
    y_all = df[target].values
    SETS = (("launch-time only", LAUNCH_FEATS), ("launch + trading", feats_pure), ("+ rule outputs", feats_all))

    print("\n[1] TEMPORAL: train May-Jul, test August")
    tr, te = df["month"] < "2026-08", df["month"] == "2026-08"
    for label, feats in SETS:
        m, p = fit(df.loc[tr, feats], y_all[tr], df.loc[te, feats])
        report(label, y_all[te], p, df.loc[te])
        if True:
            imp = sorted(zip(m.feature_importance("gain"), feats), reverse=True)[:12]
            tot = sum(g for g, _ in imp) or 1
            print("     top features:", ", ".join("%s %.0f%%" % (f, 100 * g / tot) for g, f in imp))

    print("\n[2] 5-FOLD CV (all months, one token per creator)")
    for label, feats in SETS:
        p = np.zeros(len(df))
        for tri, tei in StratifiedKFold(5, shuffle=True, random_state=2026).split(df, y_all):
            _, p[tei] = fit(df.iloc[tri][feats], y_all[tri], df.iloc[tei][feats])
        report(label, y_all, p, df)

    print("\n[3] sanity: shuffled labels (should be ~0.5 AUC)")
    rng = np.random.default_rng(1)
    ys = rng.permutation(y_all)
    _, p = fit(df.loc[tr, LAUNCH_FEATS], ys[tr], df.loc[te, LAUNCH_FEATS])
    print("  shuffled AUC %.3f" % roc_auc_score(ys[te], p))


if __name__ == "__main__":
    main()
