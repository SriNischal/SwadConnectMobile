"""Small read-only discovery probe for a local development or staging tunnel.
Use synthetic customer token only; does not generate test data or write to DB.
"""
import argparse
import asyncio
import json
import os
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode
import httpx

async def run(a):
    token=os.environ.get("SWAD_LOAD_TOKEN")
    if not token:raise SystemExit("Set SWAD_LOAD_TOKEN for a disposable customer account.")
    params={"city":a.city,"area":a.area,"lat":a.lat,"lng":a.lng,"limit":12}
    def path(**kw):return "/api/v1/customer/discovery/page?"+urlencode({**params,**kw})
    paths=[path(kind="restaurants",preview="true"),path(kind="dishes",search_mode="keywords",q=a.q),
           path(min_price=99,max_price=199),"/api/v1/customer/view?"+urlencode({"path":"/","city":a.city,"bounded_catalogue":"true"}),
           "/api/v1/customer/favourites/page?"+urlencode({**params,"kind":"dishes"}),"/ready"]
    latencies={p:[] for p in paths};codes=Counter()
    async with httpx.AsyncClient(base_url="http://127.0.0.1:"+str(a.port),headers={"Authorization":"Bearer "+token},
                                 timeout=15,trust_env=False,follow_redirects=False) as c:
        async def worker():
            for _ in range(a.repeat):
                for p in paths:
                    start=time.monotonic()
                    try:
                        r=await c.get(p);status=str(r.status_code)
                    except httpx.HTTPError:status="transport_error"
                    latencies[p].append((time.monotonic()-start)*1000);codes[status]+=1
                    await asyncio.sleep(.05)
        start=time.monotonic();await asyncio.gather(*(worker() for _ in range(a.users)))
    def p95(v):
        import math
        return round(sorted(v)[max(0,math.ceil(len(v)*.95)-1)],2)
    report={"users":a.users,"elapsedSeconds":round(time.monotonic()-start,2),"statusCounts":dict(codes),
            "results":[{"path":p,"requests":len(v),"p95Ms":p95(v)} for p,v in latencies.items()]}
    print(json.dumps(report,indent=2))
    if a.output:Path(a.output).write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    if set(codes)!={"200"}:raise SystemExit(1)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,default=8000);p.add_argument("--city",required=True);p.add_argument("--area",required=True)
    p.add_argument("--lat",type=float,required=True);p.add_argument("--lng",type=float,required=True);p.add_argument("--q",default="paneer")
    p.add_argument("--users",type=int,default=3);p.add_argument("--repeat",type=int,default=2);p.add_argument("--output")
    a=p.parse_args()
    if not (1<=a.port<=65535 and 1<=a.users<=10 and 1<=a.repeat<=10 and -90<=a.lat<=90 and -180<=a.lng<=180):p.error("Invalid bounded test parameters")
    asyncio.run(run(a))
