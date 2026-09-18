"""Draw a stratified sample of scanned Solana mints for outcome labelling.

Read-only against the scans database. One token per creator (so factories
cannot flood the sample), equal cells per month x label, and only tokens
old enough (>= 30 days) for a delayed dump to be observable.

Usage:
    DATABASE_URL=... python make_sample.py <per_cell> <out.json> [seed]
"""
import json
import os
import sys

import psycopg2

per_cell, out = int(sys.argv[1]), sys.argv[2]
seed = float(sys.argv[3]) if len(sys.argv) > 3 else 0.2026

conn = psycopg2.connect(os.environ["DATABASE_URL"])
conn.set_session(readonly=True)
cur = conn.cursor()
cur.execute("select setseed(%s)", (seed,))
cur.execute(
    r"""
    with one_per_creator as (
        select distinct on (full_record->>'creator')
               contract_address as mint, full_record->>'creator' as creator,
               label, created_at,
               (substring(full_record->>'input' from 'Supply:\s*(\d+)'))::numeric
                 / power(10, coalesce((substring(full_record->>'input' from 'Decimals:\s*(\d+)'))::int, 6)) as supply_ui
        from solana_scans
        where coalesce(full_record->>'creator','') <> ''
          and length(full_record->>'creator') between 32 and 44
          and created_at < now() - interval '30 days'
        order by full_record->>'creator', random()
    ), ranked as (
        select *, row_number() over (partition by date_trunc('month', created_at), label order by random()) rn
        from one_per_creator
    )
    select mint, creator, label, created_at, supply_ui from ranked where rn <= %s order by created_at
    """,
    (per_cell,),
)
rows = [{"mint": m, "creator": c, "rb_label": l, "scanned_at": t.isoformat(), "supply_ui": float(s) if s else None}
        for m, c, l, t, s in cur.fetchall()]
json.dump(rows, open(out, "w", encoding="utf-8"), indent=1)
cells = {}
for r in rows:
    k = (r["scanned_at"][:7], r["rb_label"])
    cells[k] = cells.get(k, 0) + 1
print(len(rows), "rows;", sorted(cells.items()))
