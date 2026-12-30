"""Phase 3 completion regression tests against isolated real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from app.connected import db,dispatch
from app.connected.api import provision
from app.connected.security import create_user,session
from tests.test_phase3 import fixture,call,cart
from tests.test_partner_ops import order
from tests.test_rider_ops import ready_rider

POLICY="/admin/dispatch/policies"
AVAIL="/rider/dispatch/availability"
HISTORY="/admin/dispatch/offers"
PERFORMANCE="/partner/promotions/performance"

def command(f,role,action,*args,status=200):
    path=role if role in ("customer","partner","admin") else "rider"
    return call(f,role,f"/{path}/actions/{action}",{"args":list(args),"return_state":False},status)

def policy(f,**overrides):
    defaults=dict(city="Vijayawada",enabled=True,radius_km=5,offer_seconds=90,max_offers=3,cash_limit_rupees=2000,confirmed=True)
    return call(f,"admin",POLICY,{**defaults,**overrides})
def rider(f,name,city="Vijayawada",cash=0,verified=True,online=True,blocked=False):
    _,u,h,_,_=f
    with db.transaction(True) as tx:
        a=create_user(tx,name+"@dispatch.test",name,"TestPassword123","rider");provision(tx,a,"")
        u[name]=a;h[name]={"Authorization":"Bearer "+session(tx,a)["access_token"]}
        p=db.load(db.one(tx,"SELECT profile FROM rider_profiles WHERE user_id=?",(a["id"],))["profile"])
        tx.execute("UPDATE rider_profiles SET profile=?,kyc=?,online=?,cash=? WHERE user_id=?",
                   (db.dump({**p,"city":city}),"verified" if verified else "pending",int(online),cash,a["id"]))
        if blocked:tx.execute("UPDATE users SET blocked=1 WHERE id=?",(a["id"],))
    return a["id"]
def fix(f,who,lat=16.5101,lng=80.645,**extra):
    return call(f,who,AVAIL,{**dict(lat=lat,lng=lng,accuracy=12,consent=True),**extra})
def accepted(f,key):
    o=order(f,key);command(f,"partner","acceptOrder",o["id"],15);return o["id"]
def assignment(oid):
    with db.transaction() as tx:return db.one(tx,"SELECT * FROM orders WHERE id=?",(oid,))
def history(f):
    return call(f,"admin",HISTORY)["items"]

def test_policy_authorization_position_and_no_default_matching(fixture):
    f=fixture;ready_rider(f)
    oid=accepted(f,"dispatch-disabled-one")
    assert dispatch.tick()["offered"]==0 and assignment(oid)["rider_id"] is None
    call(f,"rider",POLICY,status=403);call(f,"customer",HISTORY,status=403)
    body=dict(city="Vijayawada",enabled=True,radius_km=5,offer_seconds=90,max_offers=2,cash_limit_rupees=2000,confirmed=True)
    call(f,"partner",POLICY,body,403)
    call(f,"admin",POLICY,{**body,"confirmed":False},422)
    call(f,"rider",AVAIL,dict(lat=16.51,lng=80.645,accuracy=12,consent=True),409)
    policy(f)
    call(f,"customer",AVAIL,status=403)
    call(f,"rider",AVAIL,dict(lat=16.51,lng=80.645,accuracy=12,consent=False),422)
    call(f,"rider",AVAIL,dict(lat=16.51,lng=80.645,accuracy=500,consent=True),409)
    assert fix(f,"rider")["expiresAt"]
    assert call(f,"rider","/rider/dispatch/stop",{})["expiresAt"] is None
    assert dispatch.tick()["offered"]==0
    command(f,"rider","accept",oid)
    assert assignment(oid)["rider_stage"]=="toRest"

def test_nearest_verified_rider_acceptance_and_privacy(fixture):
    f=fixture;_,u,_,r,_=f;policy(f)
    ready_rider(f);fix(f,"rider",16.53)
    nearest=rider(f,"near");fix(f,"near")
    rider(f,"far");fix(f,"far",16.61)
    rider(f,"stale");fix(f,"stale",16.51)
    rider(f,"cash",cash=200000);fix(f,"cash",16.51)
    rider(f,"othercity",city="Hyderabad")
    rider(f,"unverified",verified=False)
    with db.transaction(True) as tx:
        tx.execute("UPDATE dispatch_positions SET recorded_at=? WHERE rider_id=?",(db.now()-dispatch.FRESH_MS-1000,u["stale"]["id"]))
    oid=accepted(f,"dispatch-nearest-one")
    assert dispatch.tick()["offered"]==1
    assert dispatch.tick()["offered"]==0
    assert assignment(oid)["rider_id"]==nearest
    offers=history(f);assert offers[0]["status"]=="offered" and offers[0]["riderId"]==nearest
    v=call(f,"near","/rider/requests")[0]
    assert v["dispatchExpiresAt"] and v["cust"]=="Customer" and "Mock address" not in v["ca"]
    assert call(f,"rider","/rider/requests")==[]
    call(f,"near",f"/tracking/{oid}",status=409)
    assert call(f,"customer",f"/customer/orders/{oid}")["rider"]["name"]=="Not assigned"
    command(f,"rider","accept",oid,status=409)
    command(f,"near","accept",oid)
    assert history(f)[0]["status"]=="accepted"
    assert call(f,"near","/rider/dispatch/availability")["expiresAt"] is None
    assert call(f,"customer",f"/customer/orders/{oid}")["rider"]["name"]=="near"
    command(f,"partner","moveOrder",oid,"ready")
    command(f,"near","step",oid,"atRest");command(f,"near","step",oid,"picked")
    command(f,"near","step",oid,"atCust")
    code=call(f,"customer",f"/customer/orders/{oid}")["handoverCode"]
    command(f,"near","deliver",oid,code)
    assert call(f,"customer",f"/customer/orders/{oid}")["serverStatus"]=="delivered"

def test_expiry_decline_retry_limit_manual_fallback(fixture):
    f=fixture;_,u,_,_,_=f;policy(f,max_offers=2);ready_rider(f);fix(f,"rider",16.51)
    second=rider(f,"next");fix(f,"next",16.52)
    oid=accepted(f,"dispatch-expiry-one")
    assert dispatch.tick()["offered"]==1
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET dispatch_expires_at=? WHERE id=?",(db.now()-1,oid))
    command(f,"rider","accept",oid,status=409)
    assert dispatch.tick()=={"offered":1,"expired":1}
    assert assignment(oid)["rider_id"]==second
    command(f,"next","reject",oid)
    assert {h["status"] for h in history(f)}=={"expired","declined"}
    assert dispatch.tick()["offered"]==0 and assignment(oid)["rider_id"] is None
    command(f,"rider","accept",oid,status=409)
    assert call(f,"rider","/rider/requests")==[]
    command(f,"admin","assignRider",oid,u["rider"]["id"])
    command(f,"rider","accept",oid)
    assert assignment(oid)["rider_stage"]=="toRest"

def test_disable_cancel_and_manual_override(fixture):
    f=fixture;_,u,_,_,_=f;policy(f);ready_rider(f);fix(f,"rider")
    next_id=rider(f,"other");fix(f,"other",16.53)
    oid=accepted(f,"dispatch-override-one");assert dispatch.tick()["offered"]==1
    command(f,"admin","assignRider",oid,next_id)
    assert history(f)[0]["status"]=="superseded"
    command(f,"admin","cancelOrder",oid,"Customer requested cancellation")
    oid=accepted(f,"dispatch-disable-two");assert dispatch.tick()["offered"]==1
    policy(f,enabled=False);command(f,"rider","accept",oid,status=409)
    assert dispatch.tick()["expired"]==1 and assignment(oid)["rider_id"] is None
    policy(f);fix(f,"rider");fix(f,"other")
    oid2=accepted(f,"dispatch-cancel-three");dispatch.tick()
    # Ensure a genuinely pending automatic offer is closed in the order event.
    auto=next(h for h in history(f) if h["status"]=="offered")
    command(f,"admin","cancelOrder",auto["orderId"],"Cancelled before pickup")
    assert next(h for h in history(f) if h["id"]==auto["id"])["status"]=="closed"

def test_concurrent_worker_offers_at_most_one_job_per_rider(fixture):
    f=fixture;policy(f);ready_rider(f);fix(f,"rider")
    ids=[accepted(f,"dispatch-worker-"+str(i)) for i in range(2)]
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes=list(workers.map(lambda _:dispatch.tick(),range(2)))
    assert sum(x["offered"] for x in outcomes)==1
    assert sum(bool(assignment(i)["rider_id"]) for i in ids)==1

def test_offer_performance_uses_actual_selected_offer_and_owner_scope(fixture):
    f=fixture;_,u,_,r,_=f
    command(f,"partner","addOffer",dict(t="Small offer",pct=10,min=0))
    command(f,"partner","addOffer",dict(t="Best offer",pct=20,min=0))
    command(f,"partner","addOffer",dict(t="Same discount",pct=20,min=0))
    oid=accepted(f,"promotion-attribution-one")
    payload=db.load(assignment(oid)["payload"])
    assert payload["merchantOffer"]["title"]=="Best offer"
    assert payload["merchantDiscount"]==payload["bill"]["discount"]>0
    record=call(f,"partner",PERFORMANCE)["items"][0]
    assert record["active"]==1 and record["delivered"]==0 and record["discount"]==0
    ready_rider(f);command(f,"rider","accept",oid)
    command(f,"partner","moveOrder",oid,"ready");command(f,"rider","step",oid,"atRest");command(f,"rider","step",oid,"picked");command(f,"rider","step",oid,"atCust")
    command(f,"rider","deliver",oid,call(f,"customer",f"/customer/orders/{oid}")["handoverCode"])
    command(f,"partner","deleteOffer",payload["merchantOffer"]["id"])
    record=call(f,"partner",PERFORMANCE)["items"][0]
    assert record["title"]=="Best offer" and record["delivered"]==1 and record["discount"]==payload["bill"]["discount"]
    assert record["netFoodSales"]==round(payload["bill"]["items"]-payload["bill"]["discount"],2)
    call(f,"otherpartner",PERFORMANCE,status=404,restaurant_id=r["id"])
    call(f,"rider",PERFORMANCE,status=403)

def test_support_triage_routes_existing_and_new_tickets_without_resolving(fixture):
    f=fixture;_,u,_,_,_=f
    # Use the existing support intake; exact subject determines default routing.
    payment=call(f,"customer","/customer/operations/tickets",dict(topic="Payment or refund",message="Payment concern for human review",request_key="phase3-triage-payment"),201)
    delay=call(f,"customer","/customer/operations/tickets",dict(topic="Order delayed",message="Please check the order",request_key="phase3-triage-delay-1"),201)
    with db.transaction(True) as tx:
        tx.execute("UPDATE tickets SET at=? WHERE id=?",(db.now()-31*60000,delay["id"]))
    a=call(f,"admin","/admin/tickets/page?status=open",queue="finance")["items"]
    assert [x["id"] for x in a]==[payment["id"]] and a[0]["responseStatus"]=="waiting"
    b=call(f,"admin","/admin/tickets/page",queue="operations",sla="overdue")["items"]
    assert [x["id"] for x in b]==[delay["id"]]
    path=f"/admin/support/{delay['id']}/route"
    body=dict(queue="customer_support",target_minutes=60,note="General support follow-up required",confirmed=True)
    call(f,"customer",path,body,403)
    call(f,"admin",path,{**body,"confirmed":False},422)
    call(f,"admin",path,body)
    c=call(f,"admin","/admin/tickets/page",queue="customer_support",sla="waiting")["items"][0]
    assert c["id"]==delay["id"] and c["triageNote"]==body["note"] and c["st"]=="open"
    command(f,"admin","replyTicket",delay["id"],"Support has reviewed your issue")
    assert call(f,"admin","/admin/tickets/page",sla="responded")["items"][0]["id"]==delay["id"]
    assert call(f,"customer",f"/customer/operations/tickets/{delay['id']}")["status"]=="open"
    command(f,"admin","resolveTicket",delay["id"])
    assert call(f,"admin","/admin/tickets/page",sla="resolved")["items"][0]["id"]==delay["id"]
    call(f,"admin",path,body,409)
