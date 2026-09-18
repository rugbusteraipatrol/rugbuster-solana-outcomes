"""Probe: when the creator's own wallet never held the token, who bought first,
and were those buyers funded by the creator (or by the creator's funder)?

Read-only. For each sampled mint:
  1. the first N transactions on the mint (oldest first) -> first buyers
     (owners whose token balance goes from nothing to something);
  2. for each first buyer, the oldest SOL transfer into that wallet -> its funder;
  3. compare funders with the creator and with the creator's own funder.

Output: one JSON line per mint with the early buyers, their funders and a
summary of how many buyers trace back to the creator's money.

Usage:
    SOLANA_RPC_URL=... python probe_side_wallets.py data/outcomes_labelled_10k.jsonl out.jsonl [n_mints]
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from collections import Counter

RPC = os.environ.get("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"
FIRST_TXS = 25          # how many of the mint's earliest transactions to read
MAX_BUYERS = 8          # how many early buyers to trace back
CALLS = Counter()


def rpc(method, params, tries=5):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for i in range(tries):
        CALLS[method] += 1
        try:
            req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            if "error" in out:
                raise RuntimeError(str(out["error"])[:100])
            return out.get("result")
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def all_signatures_oldest_first(address, cap=1000):
    sigs = rpc("getSignaturesForAddress", [address, {"limit": cap}]) or []
    return sorted((s for s in sigs if not s.get("err")), key=lambda s: s.get("slot", 0))


def token_owners_after(tx, mint):
    """owner -> balance after the transaction, for this mint."""
    meta = (tx or {}).get("meta") or {}
    post = {b["owner"]: float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0)
            for b in meta.get("postTokenBalances") or [] if b.get("mint") == mint and b.get("owner")}
    pre = {b["owner"]: float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0)
           for b in meta.get("preTokenBalances") or [] if b.get("mint") == mint and b.get("owner")}
    return pre, post


def funder_of(wallet):
    """The wallet that sent the oldest SOL transfer into `wallet`, and when.
    Returns (funder, time, n_sigs). With 1000+ signatures the oldest page is
    not the wallet's birth, so the funder is not looked up: it is a busy wallet."""
    sigs = all_signatures_oldest_first(wallet, cap=1000)
    if not sigs:
        return None, None, 0
    if len(sigs) >= 1000:
        return None, None, len(sigs)
    for s in sigs[:3]:
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if not tx:
            continue
        msg = tx.get("transaction", {}).get("message", {})
        for ins in msg.get("instructions", []):
            p = ins.get("parsed") if isinstance(ins, dict) else None
            if isinstance(p, dict) and p.get("type") == "transfer" and ins.get("program") == "system":
                info = p.get("info", {})
                if info.get("destination") == wallet:
                    return info.get("source"), s.get("blockTime"), len(sigs)
        # inner instructions (e.g. via a router or a CEX hot wallet program)
        for group in (tx.get("meta") or {}).get("innerInstructions") or []:
            for ins in group.get("instructions", []):
                p = ins.get("parsed") if isinstance(ins, dict) else None
                if isinstance(p, dict) and p.get("type") == "transfer" and ins.get("program") == "system":
                    info = p.get("info", {})
                    if info.get("destination") == wallet:
                        return info.get("source"), s.get("blockTime"), len(sigs)
    return None, sigs[0].get("blockTime"), len(sigs)


from solders.pubkey import Pubkey
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
TOKEN_PROGRAMS = [Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"), Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")]


def exit_of(wallet, mint):
    """Did this wallet sell >=95% of its peak, and how long after it first held."""
    for prog in TOKEN_PROGRAMS:
        ata = str(Pubkey.find_program_address([bytes(Pubkey.from_string(wallet)), bytes(prog), bytes(Pubkey.from_string(mint))], ATA_PROGRAM)[0])
        sigs = all_signatures_oldest_first(ata)
        if sigs:
            break
    if not sigs:
        return {"status": "no_account"}
    picked = sigs if len(sigs) <= 4 else sigs[:2] + sigs[-2:]
    pts = []
    for sg in picked:
        tx = rpc("getTransaction", [sg["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        pre, post = token_owners_after(tx, mint)
        if wallet in post:
            pts.append((sg.get("blockTime"), post[wallet]))
        elif wallet in pre:
            pts.append((sg.get("blockTime"), 0.0))
    if not pts:
        return {"status": "unreadable"}
    peak = max(v for _, v in pts); last_t, last = pts[-1]
    if peak <= 0:
        return {"status": "never_held"}
    if last <= 0.05 * peak:
        t0 = next(t for t, v in pts if v > 0)
        return {"status": "sold", "after_s": (last_t - t0) if t0 and last_t else None, "peak": peak}
    return {"status": "holding", "peak": peak}


def probe(mint, creator):
    sigs = all_signatures_oldest_first(mint)
    launch_time = sigs[0].get("blockTime") if sigs else None
    buyers, seen = [], set()
    for s in sigs[:FIRST_TXS]:
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        pre, post = token_owners_after(tx, mint)
        for owner, bal in post.items():
            if bal > 0 and pre.get(owner, 0) == 0 and owner != creator and owner not in seen:
                seen.add(owner)
                buyers.append({"wallet": owner, "at": s.get("blockTime"),
                               "seconds_after_launch": (s.get("blockTime") - launch_time) if launch_time and s.get("blockTime") else None,
                               "balance": bal})
        if len(buyers) >= MAX_BUYERS:
            break
    creator_funder, _, _ = funder_of(creator)
    for b in buyers:
        b["funder"], b["funded_at"], b["n_sigs"] = funder_of(b["wallet"])
        b["kind"] = "busy_bot" if b["n_sigs"] >= 1000 else "fresh" if b["n_sigs"] <= 30 else "regular"
        b["exit"] = exit_of(b["wallet"], mint) if b["kind"] != "busy_bot" else None
    linked = [b for b in buyers if b["funder"] and (b["funder"] == creator or (creator_funder and b["funder"] == creator_funder))]
    shared = Counter(b["funder"] for b in buyers if b["funder"])
    fresh = [b for b in buyers if b["kind"] == "fresh"]
    return {
        "n_fresh": len(fresh), "n_busy_bots": sum(1 for b in buyers if b["kind"] == "busy_bot"),
        "fresh_sold_within_1h": sum(1 for b in fresh if (b.get("exit") or {}).get("status") == "sold" and ((b["exit"].get("after_s") or 1e9) <= 3600)),
        "fresh_peak_total": sum((b.get("exit") or {}).get("peak") or 0 for b in fresh),
        "mint": mint, "creator": creator, "creator_funder": creator_funder, "launch_time": launch_time,
        "early_buyers": buyers, "n_early_buyers": len(buyers),
        "buyers_funded_by_creator_or_his_funder": len(linked),
        "largest_shared_funder_count": max(shared.values()) if shared else 0,
        "buyers_within_5s": sum(1 for b in buyers if b["seconds_after_launch"] is not None and b["seconds_after_launch"] <= 5),
    }


def main():
    src, dst = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 30
    rows = [json.loads(l) for l in open(src, encoding="utf-8")]
    picked = [r for r in rows if r["creator_outcome"].get("status") == "never_held"
              and (r.get("mint_activity") or {}).get("n_sigs_capped_1000", 0) >= 30][:n]
    print("probing", len(picked), "never-held traded mints via", RPC.split("/")[2], flush=True)
    with open(dst, "w", encoding="utf-8") as f:
        for i, r in enumerate(picked, 1):
            out = probe(r["mint"], r["creator"])
            out["rb_label"] = r["rb_label"]
            f.write(json.dumps(out) + "\n"); f.flush()
            print("%2d %s buyers=%d fresh=%d bots=%d fresh_sold_1h=%d fresh_peak=%.0f linked=%d" % (
                i, r["mint"][:8], out["n_early_buyers"], out["n_fresh"], out["n_busy_bots"],
                out["fresh_sold_within_1h"], out["fresh_peak_total"], out["buyers_funded_by_creator_or_his_funder"]), flush=True)
    print("rpc calls:", dict(CALLS))


if __name__ == "__main__":
    main()
