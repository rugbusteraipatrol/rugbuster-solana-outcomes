# Serial launchers list (rugbuster.io/creators)

How the public list of Solana wallets that launch, sell and repeat was built on 12 Oct 2026.

1. `pull.py <db-url-file> creators_raw.json`: every creator wallet with 5 or more distinct tokens in RugBuster's `solana_scans` table (May 29 to Oct 12, 2026), on-curve wallets only (program-derived addresses are dropped).
2. `check.py creators_raw.json outcomes.json <path-to-this-repo> 0:200`: for the 200 wallets with the most tokens, reads the three latest tokens on chain with `label_outcomes.creator_timeline` (the creator's own token account). "Sold" means the balance fell below 5% of its peak. Needs `SOLANA_RPC_URL`-style access; the script reads a Helius key from the local Live Desk data folder, never from the repo.
3. `build.py <site-folder>`: lists a wallet when at least 2 of its 3 checked tokens were sold within one hour. Writes `creators/index.html` (from `template.html`) and `creators/tokens.json` (token to wallet, for the search box). Token symbols with slurs or sexual words are shown as `***`.

Result on 12 Oct 2026: 173 wallets, 14,643 tokens; 500 of 519 checked tokens sold within an hour; median time to sell 10 s.

The list is a snapshot, not updated automatically. It states on-chain facts only and does not call anyone a scammer. Re-check requests: fedja@rugbuster.io.
