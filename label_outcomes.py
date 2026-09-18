"""Outcome labelling for Solana mints: what actually happened after launch.

For every (mint, creator) pair it records, read-only:
  * pump.fun status (graduated or not, market cap today, launch time),
  * the creator's own token-account history for that mint (exact, via the
    creator's associated token account, legacy SPL and Token-2022),
  * how much on-chain activity the mint has at all.

Raw facts go to a JSONL file; classification into A/B/C/D happens in
classify_outcomes.py so thresholds can change without re-fetching.

Usage:
    python label_outcomes.py sample.json data/outcomes_raw.jsonl
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from solders.pubkey import Pubkey

ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
TOKEN_PROGRAMS = {
    "spl": Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"),
    "token2022": Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"),
}
MAX_RPS = float(os.environ.get("OUTCOME_MAX_RPS", "5"))  # the collector shares this key (10 RPS plan)
MAX_TX_PER_MINT = 60
CALLS = Counter()
_lock, _last = threading.Lock(), [0.0]


def rpc_url() -> str:
    """SOLANA_RPC_URL if set (any provider), otherwise the public mainnet RPC.
    The public endpoint works but is heavily rate-limited: expect a 10k run to
    take many hours instead of about four."""
    return os.environ.get("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"


RPC = rpc_url()


def _throttle():
    with _lock:
        wait = _last[0] + 1.0 / MAX_RPS - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()


def rpc(method, params, tries=6):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for i in range(tries):
        _throttle()
        CALLS[method] += 1
        try:
            req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            if "error" in out:
                raise RuntimeError(str(out["error"])[:120])
            return out.get("result")
        except urllib.error.HTTPError as e:
            CALLS["http_%d" % e.code] += 1
            time.sleep(2.0 * (i + 1))
        except Exception:
            CALLS["retry"] += 1
            time.sleep(1.0 * (i + 1))
    raise RuntimeError("rpc failed: " + method)


def pumpfun(mint):
    try:
        req = urllib.request.Request(
            "https://frontend-api-v3.pump.fun/coins/" + mint,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
        d = json.loads(raw) if raw else {}
        keys = ("complete", "usd_market_cap", "created_timestamp", "reply_count",
                "king_of_the_hill_timestamp", "raydium_pool", "pump_swap_pool", "ath_market_cap", "creator")
        return {k: d.get(k) for k in keys if k in d} or {"empty": True}
    except Exception as e:
        return {"err": str(e)[:80]}


def ata(owner: str, mint: str, program: Pubkey) -> str:
    seeds = [bytes(Pubkey.from_string(owner)), bytes(program), bytes(Pubkey.from_string(mint))]
    return str(Pubkey.find_program_address(seeds, ATA_PROGRAM)[0])


def creator_timeline(creator: str, mint: str) -> dict:
    sigs, used = [], None
    for name, prog in TOKEN_PROGRAMS.items():
        got = rpc("getSignaturesForAddress", [ata(creator, mint, prog), {"limit": 1000}]) or []
        if got:
            sigs, used = got, name
            break
    if not sigs:
        return {"status": "never_held", "n_sigs": 0}
    sigs = sorted((s for s in sigs if not s.get("err")), key=lambda s: s.get("slot", 0))
    truncated = len(sigs) > MAX_TX_PER_MINT
    picked = sigs[:40] + sigs[-20:] if truncated else sigs
    points = []
    for s in picked:
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if not tx or not tx.get("meta"):
            continue
        meta, amt, seen = tx["meta"], None, False
        for b in meta.get("postTokenBalances") or []:
            if b.get("owner") == creator and b.get("mint") == mint:
                amt, seen = float(b["uiTokenAmount"].get("uiAmount") or 0), True
        if not seen:
            for b in meta.get("preTokenBalances") or []:
                if b.get("owner") == creator and b.get("mint") == mint:
                    amt, seen = 0.0, True  # account closed in this tx
        if seen:
            points.append((tx.get("blockTime"), amt))
    if not points or max(a for _, a in points) <= 0:
        return {"status": "never_held", "n_sigs": len(sigs), "program": used}
    max_hold = max(a for _, a in points)
    first_hold_t = next(t for t, a in points if a > 0)
    end_hold = points[-1][1]
    peak_i = max(range(len(points)), key=lambda i: points[i][1])
    collapse_t = next((t for t, a in points[peak_i:] if a < 0.05 * max_hold), None)
    return {
        "status": "dumped" if end_hold < 0.05 * max_hold else "held",
        "program": used, "n_sigs": len(sigs), "truncated": truncated,
        "max_hold": max_hold, "end_hold": end_hold,
        "first_hold_time": first_hold_t, "collapse_time": collapse_t,
        "exit_seconds": (collapse_t - first_hold_t) if collapse_t and first_hold_t else None,
    }


def label_one(row: dict) -> dict:
    mint, creator = row["mint"], row["creator"]
    out = dict(row)
    out["pumpfun"] = pumpfun(mint)
    try:
        out["creator_outcome"] = creator_timeline(creator, mint)
    except Exception as e:
        out["creator_outcome"] = {"status": "error", "err": str(e)[:100]}
    try:
        ms = rpc("getSignaturesForAddress", [mint, {"limit": 1000}]) or []
        times = [s.get("blockTime") for s in ms if s.get("blockTime")]
        out["mint_activity"] = {
            "n_sigs_capped_1000": len(ms),
            "last_activity": max(times) if times else None,
            "oldest_in_page": min(times) if times else None,
        }
    except Exception as e:
        out["mint_activity"] = {"err": str(e)[:100]}
    out["labelled_at"] = int(time.time())
    return out


def main():
    src, dst = sys.argv[1], sys.argv[2]
    rows = json.load(open(src, encoding="utf-8"))
    done = set()
    if os.path.exists(dst):
        for line in open(dst, encoding="utf-8"):
            try:
                done.add(json.loads(line)["mint"])
            except Exception:
                pass
    todo = [r for r in rows if r["mint"] not in done]
    print("%d in sample, %d already labelled, %d to do; rpc host %s"
          % (len(rows), len(done), len(todo), RPC.split("/")[2]), flush=True)
    t0 = time.time()
    with open(dst, "a", encoding="utf-8") as f, ThreadPoolExecutor(4) as ex:
        for i, rec in enumerate(ex.map(label_one, todo), 1):
            f.write(json.dumps(rec, default=str) + "\n")
            f.flush()
            if i % 20 == 0 or i == len(todo):
                n_rpc = sum(v for k, v in CALLS.items() if k.startswith("get"))
                print("%d/%d  %.0fs  rpc_calls=%d (%.1f/mint)  %s"
                      % (i, len(todo), time.time() - t0, n_rpc, n_rpc / i, dict(CALLS)), flush=True)


if __name__ == "__main__":
    main()
