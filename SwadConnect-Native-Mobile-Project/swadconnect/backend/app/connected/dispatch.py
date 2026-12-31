"""Opt-in proximity dispatch, never automatic pickup or payment. Manual dispatch stays available."""
from typing import Annotated
from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction, one, rows, now, load, notify, audit
from .domain import money, rupees, distance
from .security import actor
from .api import throttle
from .validation import fail, text
from .pagination import decode, page_result, MAX_BIGINT

router=APIRouter(tags=["Automatic dispatch"],dependencies=[Depends(HTTPBearer(auto_error=False))])
FRESH_MS=5*60_000
MAX_BATCH=20
class Position(BaseModel):
    lat:float=Field(ge=-90,le=90,allow_inf_nan=False)
    lng:float=Field(ge=-180,le=180,allow_inf_nan=False)
    accuracy:float=Field(ge=0,le=1000,allow_inf_nan=False)
    consent:bool
class Policy(BaseModel):
    city:str=Field(min_length=1,max_length=100)
    enabled:bool
    radius_km:float=Field(ge=.5,le=20,allow_inf_nan=False)
    offer_seconds:int=Field(ge=60,le=300)
    max_offers:int=Field(ge=1,le=5)
    cash_limit_rupees:float=Field(ge=0,le=100000,allow_inf_nan=False)
    confirmed:bool
def policy_view(p):
    return dict(city=p["city"],enabled=p["enabled"],radiusKm=p["radius_km"],offerSeconds=p["offer_seconds"],
                maxOffers=p["max_offers"],cashLimitRupees=rupees(p["cash_limit"]),updatedAt=p["updated_at"])

@router.get("/admin/dispatch/policies")
def policies(request:Request):
    with transaction() as db:
        actor(db,request,"admin")
        return {"items":[policy_view(p) for p in rows(db,"SELECT * FROM dispatch_policies ORDER BY city_key LIMIT 500")]}
@router.post("/admin/dispatch/policies")
def save_policy(body:Policy,request:Request):
    city=text(body.city,100,True)
    if not body.confirmed:fail("Confirm dispatch policy changes")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        key=one(db,"SELECT swad_city(?) k",(city,))["k"]
        db.execute("""INSERT INTO dispatch_policies VALUES(?,?,?,?,?,?,?, ?,?)
          ON CONFLICT(city_key) DO UPDATE SET city=excluded.city,enabled=excluded.enabled,
          radius_km=excluded.radius_km,offer_seconds=excluded.offer_seconds,max_offers=excluded.max_offers,
          cash_limit=excluded.cash_limit,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
          (key,city,body.enabled,body.radius_km,body.offer_seconds,body.max_offers,money(body.cash_limit_rupees),now(),u["id"]))
        audit(db,u["id"],f"Automatic dispatch policy changed for {city}")
        return policy_view(one(db,"SELECT * FROM dispatch_policies WHERE city_key=?",(key,)))

@router.get("/admin/dispatch/offers")
def offers(request:Request,limit:Annotated[int,Query(ge=1,le=100)]=25,cursor:Annotated[str|None,Query(max_length=19)]=None):
    with transaction() as db:
        actor(db,request,"admin")
        data=rows(db,"""SELECT d.*,p.city FROM dispatch_offers d JOIN dispatch_policies p USING(city_key)
          WHERE d.id<? ORDER BY d.id DESC LIMIT ?""",(decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(data,limit,lambda rs:[dict(id=r["id"],orderId=r["order_id"],riderId=r["rider_id"],
            city=r["city"],status=r["status"],pickupKm=r["pickup_km"],createdAt=r["created_at"],
            expiresAt=r["expires_at"],resolvedAt=r["resolved_at"]) for r in rs],lambda r:str(r["id"]))

def rider_availability(db,uid):
    r=one(db,"SELECT * FROM rider_profiles WHERE user_id=?",(uid,))
    p=one(db,"SELECT enabled FROM dispatch_policies WHERE city_key=swad_city(?)",(load(r["profile"])["city"],))
    l=one(db,"SELECT recorded_at FROM dispatch_positions WHERE rider_id=?",(uid,))
    t=now()
    return dict(policyEnabled=bool(p and p["enabled"]),eligible=bool(r["online"] and r["kyc"]=="verified"),
                expiresAt=l["recorded_at"]+FRESH_MS if l and l["recorded_at"]+FRESH_MS>t else None)

@router.get("/rider/dispatch/availability")
def availability(request:Request):
    with transaction() as db:
        u=actor(db,request,"rider")
        return rider_availability(db,u["id"])

@router.post("/rider/dispatch/availability")
def set_availability(body:Position,request:Request):
    throttle(request,"dispatch-position",20)
    if not body.consent:fail("Location sharing consent is required")
    with transaction(True) as db:
        u=actor(db,request,"rider");uid=u["id"]
        state=rider_availability(db,uid)
        if not state["eligible"] or not state["policyEnabled"]:fail("Go online as a verified rider in an enabled city",409)
        if body.accuracy>250:fail("Location accuracy is too low. Move to an open area and retry.",409)
        db.execute("""INSERT INTO dispatch_positions VALUES(?,?,?,?,?) ON CONFLICT(rider_id) DO UPDATE
          SET lat=excluded.lat,lng=excluded.lng,accuracy=excluded.accuracy,recorded_at=excluded.recorded_at""",
          (uid,body.lat,body.lng,body.accuracy,now()))
        return rider_availability(db,uid)

@router.post("/rider/dispatch/stop")
def stop(request:Request):
    with transaction(True) as db:
        u=actor(db,request,"rider")
        db.execute("DELETE FROM dispatch_positions WHERE rider_id=?",(u["id"],))
        return rider_availability(db,u["id"])

def resolve_offer(db,o,status,t=None):
    """Called in the same transaction as every assignment/terminal transition."""
    if o.get("dispatch_expires_at") is None:return
    t=now() if t is None else t
    db.execute("UPDATE dispatch_offers SET status=?,resolved_at=? WHERE order_id=? AND status='offered'",(status,t,o["id"]))
    db.execute("UPDATE orders SET dispatch_expires_at=NULL,dispatch_pickup_km=NULL WHERE id=?",(o["id"],))

def expire_offers(db,t):
    expired=rows(db,"""SELECT o.* FROM orders o JOIN dispatch_offers d ON d.order_id=o.id AND d.status='offered'
       JOIN dispatch_policies p ON p.city_key=d.city_key
       WHERE o.dispatch_expires_at IS NOT NULL AND (o.dispatch_expires_at<=? OR NOT p.enabled)
       ORDER BY o.dispatch_expires_at,o.id LIMIT 100 FOR UPDATE OF o SKIP LOCKED""",(t,))
    for o in expired:
        if o["status"] in ("accepted","ready") and o["rider_stage"]=="req":
            resolve_offer(db,o,"expired" if o["dispatch_expires_at"]<=t else "superseded",t)
            db.execute("UPDATE orders SET rider_id=NULL,rider_stage='',dispatch_next_at=? WHERE id=?",(t,o["id"]))
        else:resolve_offer(db,o,"closed",t)
    return len(expired)

def tick(t=None):
    """Bounded, serialized worker tick across replicas. PostgreSQL is authoritative.
    A missing fix, capacity or retry budget never prevents existing manual assignment."""
    t=now() if t is None else t
    with transaction(True) as db:
        if not one(db,"SELECT pg_try_advisory_xact_lock(732161201314) acquired")["acquired"]:return {"offered":0,"expired":0}
        expired=expire_offers(db,t)
        db.execute("""DELETE FROM dispatch_positions WHERE rider_id IN
           (SELECT rider_id FROM dispatch_positions WHERE recorded_at<=? ORDER BY recorded_at LIMIT 500)""",(t-FRESH_MS,))
        orders=rows(db,"""SELECT o.*,p.city_key,p.radius_km,p.offer_seconds,p.max_offers,p.cash_limit
          FROM orders o JOIN dispatch_policies p ON p.city_key=swad_city(o.payload::jsonb->>'restaurantCity')
          WHERE p.enabled AND o.rider_id IS NULL AND o.status IN ('accepted','ready') AND o.dispatch_next_at<=?
            AND (SELECT count(*) FROM dispatch_offers d WHERE d.order_id=o.id)<p.max_offers
          ORDER BY o.dispatch_next_at,o.id LIMIT ? FOR UPDATE OF o SKIP LOCKED""",(t,MAX_BATCH))
        count=0
        for o in orders:
            # Backoff lets subsequent orders progress when this one has no eligible rider.
            db.execute("UPDATE orders SET dispatch_next_at=? WHERE id=?",(t+60_000,o["id"]))
            payload=load(o["payload"]);pickup=payload.get("restaurantCoordinates")
            if not pickup:continue
            cash=money(payload["bill"]["total"]) if payload["payment"]=="cod" else 0
            # Exact great-circle ordering in SQL, with city/freshness/active-order indexes.
            # Exclude riders already offered this order, rejected it or were released.
            from .kyc import required
            candidates=rows(db,"""SELECT r.user_id,l.lat,l.lng FROM rider_profiles r JOIN users u ON u.id=r.user_id
              JOIN dispatch_positions l ON l.rider_id=r.user_id
              WHERE r.online=1 AND r.kyc='verified' AND u.blocked=0 AND u.deactivated_at IS NULL
                AND (NOT ? OR EXISTS(SELECT 1 FROM rider_verification_requests v WHERE v.rider_id=r.user_id AND v.review_mode='document' AND v.status='approved'))
                AND swad_city(r.profile::jsonb->>'city')=? AND l.recorded_at>? AND l.accuracy<=250
                AND (?=0 OR r.cash+?<=?)
                AND NOT EXISTS(SELECT 1 FROM fraud_holds h WHERE h.subject_type='user' AND h.subject_id=r.user_id AND h.scope='new_delivery' AND h.released_at IS NULL AND h.expires_at>?)
                AND NOT EXISTS(SELECT 1 FROM orders a WHERE a.rider_id=r.user_id AND a.status NOT IN ('delivered','cancelled','rejected'))
                AND NOT EXISTS(SELECT 1 FROM delivery_rejections d WHERE d.order_id=? AND d.rider_id=r.user_id)
                AND NOT EXISTS(SELECT 1 FROM dispatch_offers d WHERE d.order_id=? AND d.rider_id=r.user_id)
              ORDER BY (sin(radians(?))*sin(radians(l.lat))+cos(radians(?))*cos(radians(l.lat))*cos(radians(l.lng-?))) DESC,
                  r.since,r.user_id LIMIT 1""",
              (required(),o["city_key"],t-FRESH_MS,cash,cash,o["cash_limit"],t,o["id"],o["id"],pickup["lat"],pickup["lat"],pickup["lng"]))
            if not candidates:continue
            r=candidates[0];km=distance(pickup,r)
            if km>o["radius_km"]:continue
            uid=r["user_id"];expiry=t+o["offer_seconds"]*1000
            db.execute("""UPDATE orders SET rider_id=?,rider_stage='req',dispatch_expires_at=?,dispatch_pickup_km=? WHERE id=?""",
                       (uid,expiry,km,o["id"]))
            db.execute("""INSERT INTO dispatch_offers(order_id,rider_id,city_key,pickup_km,created_at,expires_at,status)
                       VALUES(?,?,?,?,?,?,'offered')""",(o["id"],uid,o["city_key"],km,t,expiry))
            notify(db,uid,"New delivery offer",f"Order #{o['id']} is available for a limited time. Open the rider app.",preference=("alerts","requests"))
            audit(db,None,f"Automatic dispatch offered order #{o['id']} to rider #{uid}")
            count+=1
        return {"offered":count,"expired":expired}
