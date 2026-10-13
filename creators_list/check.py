import json,os,sys
key=open(os.environ["LOCALAPPDATA"]+"/RugBuster/Live Desk/helius.key").read().strip()
os.environ["SOLANA_RPC_URL"]="https://mainnet.helius-rpc.com/?api-key="+key
os.environ["OUTCOME_MAX_RPS"]="8"
sys.path.insert(0, sys.argv[3])
import label_outcomes as L
from concurrent.futures import ThreadPoolExecutor
rows=json.load(open(sys.argv[1]))[int(sys.argv[4].split(":")[0]):int(sys.argv[4].split(":")[1])]
jobs=[(r["creator"],t) for r in rows for t in r["tokens"][-3:]]
def one(j):
    c,t=j
    try: o=L.creator_timeline(c,t["mint"])
    except Exception as e: o={"status":"error","err":str(e)[:80]}
    return c,t["mint"],o
out={}
with ThreadPoolExecutor(6) as ex:
    for c,m,o in ex.map(one,jobs): out.setdefault(c,{})[m]=o
json.dump(out,open(sys.argv[2],"w"))
print("done",len(jobs),dict(L.CALLS))
