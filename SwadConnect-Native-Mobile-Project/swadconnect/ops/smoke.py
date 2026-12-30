"""Read-only deployed-service gate; never sends credentials or creates orders."""
import argparse
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def fetch(url, headers=None):
    try:
        with urlopen(Request(url,headers=headers or {}),timeout=15) as r:
            return r.status,r.headers,r.read(2_000_000)
    except HTTPError as e:
        return e.code,e.headers,e.read(2_000_000)


def smoke(o,release,quiet=False):
    api=o["ApiUrl"].rstrip("/")
    status,_,body=fetch(api+"/version")
    assert status==200 and json.loads(body)["release"]==release,"Release differs"
    status,_,body=fetch(api+"/ready")
    assert status==200 and json.loads(body)["status"]=="ready","Dependency readiness failed"
    assert fetch(api+"/live")[0]==200
    assert fetch(api+"/api/v1/admin/dashboard")[0]==401,"Anonymous admin access must fail"
    assert fetch(api+"/docs")[0]==404,"API debug docs must be disabled"
    for role in ("Customer","Partner","Rider","Admin"):
        url=o[role+"Url"].rstrip("/")
        status,_,body=fetch(url+"/")
        assert status==200 and b"swad-runtime.js" in body and b'<div id="root">' in body, f"{role} shell"
        assert fetch(url+"/swad-runtime.js")[0]==200
        assert fetch(url+"/api/v1/admin/dashboard")[0]==401,f"{role} same-origin routing"
        # Refresh a non-root route (real BrowserRouter fallback).
        status,_,body=fetch(url+"/account")
        assert status==200 and b'<div id="root">' in body,f"{role} deep link"
    cdn="https://"+o["CdnDomain"]
    assert fetch(cdn+"/api/v1/food/dish-photo-placeholder.webp")[0]==200
    assert fetch(cdn+"/api/v1/admin/dashboard")[0]==403,"CDN must deny private API"
    if not quiet:print("HTTPS version, readiness, role access, SPA routing and CDN smoke passed")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("outputs_json");p.add_argument("release")
    a=p.parse_args();smoke(json.load(open(a.outputs_json)),a.release)
