"""Read-only, bounded HTTP traffic generator. Synthetic staging accounts ONLY.

Requires httpx (backend dev dependencies). Defaults intentionally tiny; see Phase 6 guide.
No order, payment, delivery, or auth mutations. Does not store credentials.
"""
import argparse
import asyncio
from collections import Counter
import json
import math
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
import httpx

# (duration seconds, VUs). Stage boundaries change load without restarting the server.
PROFILES={
    "smoke":[(10,2)],"load":[(30,10)],"stress":[(20,5),(20,15),(20,30)],
    "spike":[(15,3),(10,25),(15,3)],"endurance":[(3600,10)]
}
PATHS=("/health","/api/v1/customer/catalogue/page?limit=20","/api/v1/customer/orders/page?limit=20")

def percentile(values,p):
    return round(values[max(0,math.ceil(len(values)*p)-1)],2) if values else None

async def stage(client,duration,users,rate,paths):
    start=time.monotonic();end=start+duration
    times=[];codes=Counter();requests=0
    async def worker(i):
        nonlocal requests
        index=i
        while time.monotonic()<end:
            t=time.monotonic()
            try:
                r=await client.get(paths[index%len(paths)])
                status=str(r.status_code)
            except httpx.HTTPError:status="transport_error"
            codes[status]+=1;requests+=1
            if len(times)<250000:times.append((time.monotonic()-t)*1000)
            index+=1
            # Fixed upper rate per worker; no infinite queues/overload.
            await asyncio.sleep(max(0,1/rate-(time.monotonic()-t)))
    await asyncio.gather(*(worker(i) for i in range(users)))
    times.sort();elapsed=time.monotonic()-start
    failures=sum(n for code,n in codes.items() if not code.startswith("2"))
    return dict(duration_s=round(elapsed,2),virtual_users=users,requests=requests,
                requests_per_second=round(requests/elapsed,2),status_counts=dict(codes),error_rate=round(failures/max(requests,1),4),
                p50_ms=percentile(times,.50),p95_ms=percentile(times,.95),p99_ms=percentile(times,.99),latency_samples=len(times))

async def run(args):
    paths=PATHS if os.getenv("SWAD_LOAD_TOKEN") else PATHS[:1]
    if args.require_customer and len(paths)==1:raise SystemExit("Set SWAD_LOAD_TOKEN for a synthetic customer.")
    token=os.getenv("SWAD_LOAD_TOKEN","")
    headers={"Authorization":"Bearer "+token} if token else {}
    stages=PROFILES[args.profile]
    if args.short:stages=[(3,min(4,n)) for _,n in stages]
    async with httpx.AsyncClient(base_url=args.base,headers=headers,timeout=5,follow_redirects=False,trust_env=False,
                                 limits=httpx.Limits(max_connections=50,max_keepalive_connections=50)) as client:
        report={"profile":args.profile,"short_local_profile":args.short,"paths":paths,"stages":[]}
        for duration,n in stages:report["stages"].append(await stage(client,duration,n,args.rate,paths))
    print(json.dumps(report,indent=2))
    if args.output:Path(args.output).write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    # Explicit check, not a production SLO claim.
    if any(s["error_rate"]>args.max_error or (s["p95_ms"] or 0)>args.max_p95 for s in report["stages"]):raise SystemExit(1)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--base",default="http://127.0.0.1:8000")
    p.add_argument("--profile",choices=PROFILES,default="smoke");p.add_argument("--short",action="store_true")
    p.add_argument("--rate",type=float,default=1,help="Maximum requests per second per virtual user")
    p.add_argument("--max-error",type=float,default=.01);p.add_argument("--max-p95",type=float,default=1000)
    p.add_argument("--require-customer",action="store_true");p.add_argument("--allow-staging",action="store_true");p.add_argument("--output")
    a=p.parse_args();u=urlsplit(a.base)
    if u.scheme not in ("http","https") or u.username or u.password or u.path not in ("","/") or u.query or u.fragment: p.error("Use an origin URL")
    if u.hostname not in ("127.0.0.1","localhost","::1") and (not a.allow_staging or u.scheme!="https"):p.error("Non-loopback requires authorized HTTPS staging and --allow-staging")
    if not 0<a.rate<=5 or not 0<=a.max_error<=1 or a.max_p95<=0:p.error("Invalid bounded test parameters")
    asyncio.run(run(a))
if __name__=="__main__":main()
