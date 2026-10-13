"""Build rugbuster.io/creators/ from the DB pull (creators_raw.json) and on-chain checks (outcomes*.json)."""
import json, os, statistics, sys, html, datetime

S = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1]  # site folder, e.g. rugbuster-io-live
raw = {r["creator"]: r for r in json.load(open(S + "/creators_raw.json"))}
outs = {}
for f in ("outcomes.json", "outcomes2.json"):
    if os.path.exists(S + "/" + f):
        outs.update(json.load(open(S + "/" + f)))

HOUR = 3600
BAD = ("nigg", "nigga", "fag", "retard", "kike", "chink", "spic", "coon", "tranny", "hitler", "nazi", "rape",
       "sperm", "cum", "foreskin", "penis", "dick", "cock", "pussy", "vagina", "anal", "porn", "sex", "fuck", "shit",
       "cunt", "bitch", "whore", "slut", "tits", "boob", "jew", "isis", "kkk", "molest", "pedo",
       "nig", "neeg", "homo", "cuck", "tit", "ass", "s3x", "fxck", "fu*", "tard", "shekel", "chud", "killme", "butt")
def clean(sym):
    low = sym.lower().replace(" ", "")
    return "***" if any(b in low for b in BAD) else sym
listed = []
for c, checks in outs.items():
    r = raw[c]
    if r["n"] < 5 or not r["on_curve"]:
        continue
    toks = {t["mint"]: t for t in r["tokens"]}
    proofs = []
    for mint, o in checks.items():
        t = toks[mint]
        sold = o.get("status") == "dumped" and o.get("exit_seconds") is not None
        proofs.append({"mint": mint, "sym": clean(t["sym"] or "?"), "name": t["name"], "date": t["t"][:10],
                       "sold": sold, "secs": o.get("exit_seconds") if sold else None, "status": o.get("status")})
    fast = [p for p in proofs if p["sold"] and p["secs"] <= HOUR]
    if len(fast) < 2:
        continue
    secs = [p["secs"] for p in proofs if p["sold"]]
    listed.append({"w": c, "n": r["n"], "first": r["first"][:10], "last": r["last"][:10],
                   "checked": len(proofs), "sold1h": len(fast), "med": statistics.median(secs),
                   "proofs": sorted(proofs, key=lambda p: p["date"], reverse=True)})
listed.sort(key=lambda x: (-x["n"], x["med"]))

total_tokens = sum(x["n"] for x in listed)
all_secs = [p["secs"] for x in listed for p in x["proofs"] if p["sold"]]
checked = sum(x["checked"] for x in listed)
sold1h = sum(x["sold1h"] for x in listed)
med_all = statistics.median(all_secs)
today = datetime.date.today()
stamp = today.strftime("%d %b %Y").lstrip("0")

# token -> wallet index for the search box
mints = {}
for i, x in enumerate(listed):
    for t in raw[x["w"]]["tokens"]:
        mints[t["mint"]] = i
os.makedirs(OUT + "/creators", exist_ok=True)
json.dump(mints, open(OUT + "/creators/tokens.json", "w"), separators=(",", ":"))

data = [{"w": x["w"], "n": x["n"], "first": x["first"], "last": x["last"], "c": x["checked"], "s": x["sold1h"],
         "m": x["med"], "p": [[p["mint"], p["sym"], p["date"], p["secs"]] for p in x["proofs"]]} for x in listed]

page = open(S + "/template.html", encoding="utf-8").read()
for k, v in {
    "{{N_WALLETS}}": f"{len(listed):,}", "{{N_TOKENS}}": f"{total_tokens:,}",
    "{{CHECKED}}": str(checked), "{{SOLD1H}}": str(sold1h), "{{MED}}": f"{med_all:.0f}",
    "{{STAMP}}": stamp, "{{DATA}}": json.dumps(data, separators=(",", ":")),
}.items():
    page = page.replace(k, v)
open(OUT + "/creators/index.html", "w", encoding="utf-8", newline="\n").write(page)
print(f"listed {len(listed)} wallets, {total_tokens} tokens, checked {checked}, sold<1h {sold1h}, median {med_all:.0f}s, mints {len(mints)}")
