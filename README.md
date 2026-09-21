# What Solana token creators actually did: 9,170 launches, labelled by outcome

Most token scanners judge a launch by its contract. On pump.fun-style launches the contract
looks the same for honest tokens and for rugs, so that tells you little. This study asks a
different question: **what did the creator do with their own tokens afterwards?** The answer
is read from chain, not from anyone's opinion, including ours.

## Headline

Among traded tokens where the creator held at least 1% of supply (n = 2,785):

| what the creator did with their allocation | tokens | share |
|---|---|---|
| sold 95% or more **within the first hour** | 2,477 | 88.9% |
| sold 95% or more within 30 days | 243 | 8.7% |
| still holding | 54 | 1.9% |
| sold after 30 days | 11 | 0.4% |

The allocation is bought **in the transaction that creates the token** (96% within 5 seconds
of creation, where the creation time is known), so it is visible before anyone else can buy.

By size of the allocation: 1–5% of supply, 97.6% sold within 30 days; 5–15%, 98.6%; 15% or
more, 95.8%.

The rules RugBuster used at the time called 1,346 of those 2,785 tokens GOOD. Since
2026-09-18 the [RugBuster Solana API](https://rugbuster-solana-api-production.up.railway.app/score?address=CqNJeUKi2feUBCbG2rARBQxh9BwUynoK5WrH6d8Bpump)
reads the creator's position on every live scan and says what it found, with this base rate.

## How it was built

1. **Sample** (`make_sample.py`, runs against RugBuster's scan database; the output is
   published as `data/sample_10k.json`): tokens our collector scanned between 29 May and
   31 August 2026, at least 30 days old, **one token per creator** so that wallets launching
   hundreds of tokens cannot dominate, stratified by month and by the label our rules gave.
2. **Outcomes** (`label_outcomes.py`, read-only RPC): for each token, the creator's own
   associated token account (legacy SPL and Token-2022; 98% were Token-2022), the creator's
   balance over time, when it peaked and when it fell below 5% of the peak; plus how much
   on-chain activity the token had.
3. **Classes** (`classify_outcomes.py`, all thresholds in one place):
   - **A instant exit**: creator sold >= 95% of their peak within 1 hour
   - **B delayed dump**: the same within 30 days
   - **E exit with no victims**: the creator sold, but the token had fewer than 30
     transactions, so there was nobody to sell to
   - **E dust exit**: the creator sold, but never held 1% of supply
   - **C died alone**, **D survived**, **U unresolved**
   A creator exit counts as a rug (A or B) only if there were buyers and the creator held
   at least 1% of supply.

Result over all 9,170 tokens, by the label our rules gave (per-label rates, because the sample
is stratified; not a population rate):

| our label | tokens | rug (A+B) | of which creator held >= 5% |
|---|---|---|---|
| DANGER | 3,015 | 773 (26%) | 396 |
| WARN | 2,766 | 621 (22%) | 304 |
| GOOD | 3,389 | 1,326 (39%) | 664 |

Our DANGER label mostly caught tokens that died with no buyers. The harm sat in tokens that
attracted buyers.

## A model was tried, and is not the headline

`build_training.py` and `train.py` train a small gradient-boosting classifier on the same
labels and compare it with the rules on a temporal split (train May–July, test August) and
5-fold cross-validation, with a shuffled-label check.

The first run scored AUC 0.94. That number was leakage: its top feature was a collector
sentinel meaning "the token already had 100+ transactions when scanned", which is part of the
definition of a rug here (there had to be buyers). Restricted to traded tokens with an observed
creator, launch-time features reach AUC about 0.8, and the strongest features are stand-ins for
the creator's own position. The position is a fact you can read directly; a model predicting it
adds little. It is published so the claim can be checked, not as a product.

## Limits

- Only the creator's own wallet is traced. 1,155 traded tokens whose creator wallet never held
  the token may hide allocations in side wallets; they are counted as unresolved, not as clean.
- "Buyers" is approximated by transaction count (30 or more).
- pump.fun's API blocked this client after about 1,600 requests, so graduation status is missing
  for most rows. No rug class depends on it.
- The sample comes from tokens our collector chose to scan, which is not all launches.

## Reproduce

```bash
pip install solders lightgbm scikit-learn pandas
export SOLANA_RPC_URL=<your RPC endpoint>   # optional; falls back to the public RPC, which is slow
python label_outcomes.py data/sample_10k.json my_outcomes.jsonl
python classify_outcomes.py my_outcomes.jsonl my_labelled.jsonl
```

The full run took 62,809 RPC calls (about 7 per token) and 3.5 hours at 5 requests per second.
Balances can change after our run, so a re-run months later will differ at the margins.

## Files

| file | content |
|---|---|
| `data/sample_10k.json` | the 9,060 sampled mints with creator, our label, scan time, supply |
| `data/outcomes_raw_10k.jsonl` | raw on-chain facts for 9,170 mints (sample + 204-token pilot) |
| `data/outcomes_labelled_10k.jsonl` | the same with outcome class, creator share and harm tier |
| `data/training.csv` | features known at scan time, joined to the outcome |
| `data/*_200.*` | the 204-token pilot |
| `data/run_10k.log` | progress log of the full run |

Everything in `data/` is public on-chain information: token mints and creator wallet addresses.

Related: [RugBuster vs GoPlus Solana benchmark](https://github.com/rugbusteraipatrol/rugbuster-solana-goplus-benchmark).

## Side wallets: what we looked for and what we found (2026-09-18, 300 tokens)

Question: when the creator's own wallet never held the token but the token was traded (1,155
such tokens), is the creator's allocation hidden in side wallets? Probe (`probe_side_wallets.py`):
the first buyers of 300 such tokens, their wallet age, who funded them, and whether they sold.

- 1,226 early buyers: 670 busy bot wallets (1,000+ transactions), 516 ordinary wallets, 40 fresh
  wallets (30 or fewer transactions). Fresh wallets appear on 36 of 300 tokens, never more than two.
- A buyer funded directly by the creator, or by the creator's own funder: 3 of 300 tokens.
- 163 of 300 launches had three or more buyers within 5 seconds of creation, the pool account excluded: professional snipers. (An earlier count of 181 included the pool account.)
- Fresh wallets that did buy at launch sold within the hour in 27 of 40 cases. They behave like snipers.

Conclusion: hidden creator allocations, as far as a funding trace can see them, are rare in this
population. The launches with no creator position are mostly bot-sniped launches. Our rules had
called 183 of these 300 GOOD. Side-wallet tracing is not the next big signal; sniper detection and
the creator position together cover most of what happens in the first minute.
