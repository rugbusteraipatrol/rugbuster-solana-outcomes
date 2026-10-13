import psycopg2,sys,json,re
from solders.pubkey import Pubkey
con=psycopg2.connect(open(sys.argv[1]).read().strip()); cur=con.cursor()
cur.execute("""select full_record->>'creator', contract_address, created_at, label, full_record->>'output', full_record->>'input'
 from solana_scans where chain ilike 'sol%' and full_record->>'creator' in (
   select full_record->>'creator' from solana_scans where chain ilike 'sol%' and coalesce(full_record->>'creator','')<>''
   group by 1 having count(distinct contract_address)>=5)
 order by created_at""")
by={}
for c,mint,t,label,out,inp in cur.fetchall():
    d=by.setdefault(c,{})
    if mint in d: continue
    m=re.search(r"Token: (.*?) \(([^)]*)\)", inp or "")
    d[mint]={"mint":mint,"t":t.isoformat(),"label":label,"name":m.group(1)[:40] if m else "","sym":m.group(2)[:16] if m else ""}
res=[]
for c,d in by.items():
    try: oncurve=Pubkey.from_string(c).is_on_curve()
    except Exception: oncurve=False
    toks=sorted(d.values(),key=lambda x:x["t"])
    res.append({"creator":c,"on_curve":oncurve,"n":len(toks),"first":toks[0]["t"],"last":toks[-1]["t"],"tokens":toks})
res.sort(key=lambda r:-r["n"])
json.dump(res,open(sys.argv[2],"w"))
print(len(res),"creators;", sum(1 for r in res if not r["on_curve"]),"off-curve (PDA/program)")
pump=sum(1 for r in res for t in r["tokens"] if t["mint"].endswith("pump")); tot=sum(r["n"] for r in res); print("pump share",pump,tot)
for r in res[:8]: print(r["creator"][:8], r["n"], r["on_curve"], r["tokens"][-1]["sym"], r["tokens"][-1]["mint"][-6:])
