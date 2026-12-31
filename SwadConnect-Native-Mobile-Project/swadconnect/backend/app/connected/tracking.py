"""Consent-driven foreground and native background location sharing, scoped to an active assigned delivery."""
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .domain import *
from .security import actor, token_hash
from .api import throttle
from . import providers
from threading import Lock
import time, secrets
from .scale_config import enabled

router=APIRouter(tags=["Live delivery tracking"])
auth=[Depends(HTTPBearer(auto_error=False))]
FRESH_MS=120000
SESSION_MS=12*60*60*1000
ACTIVE=("toRest","atRest","picked","atCust")
class Location(BaseModel):
    order_id:int=Field(gt=0)
    lat:float=Field(ge=-90,le=90,allow_inf_nan=False)
    lng:float=Field(ge=-180,le=180,allow_inf_nan=False)
    accuracy:float=Field(ge=0,le=5000,allow_inf_nan=False)
    share_id:str|None=Field(default=None,max_length=100)
    observed_at:int|None=Field(default=None,ge=0)

class Start(BaseModel):
    background:bool=False

class Stop(BaseModel):
    share_id:str|None=Field(default=None,max_length=100)

def authorized_order(db,u,oid):
    if u["role"] not in ("customer","rider","admin"):fail("Tracking is limited to the customer, assigned rider and operations",403)
    o=order_by_id(db,oid,u,u["role"])
    if u["role"]=="rider" and o["rider_stage"] in ("","req"):fail("Accept the delivery before viewing customer tracking details",409)
    return o

def require_active(o):
    if o["status"] in CLOSED or o["rider_stage"] not in ACTIVE:fail("Location is permitted only during an active accepted delivery",409)

@router.post("/rider/location/{order_id}/start",dependencies=auth)
def start(order_id:int,request:Request,body:Start|None=None):
    throttle(request,"tracking-start",12)
    with transaction(True) as db:
        u=actor(db,request,"rider");o=authorized_order(db,u,order_id);require_active(o)
        share=secrets.token_urlsafe(32);t=now()
        credential=secrets.token_urlsafe(40) if body and body.background else None
        login=token_hash(request.headers["Authorization"][7:])
        expires=min(t+SESSION_MS,one(db,"SELECT expires FROM sessions WHERE digest=?",(login,))["expires"])
        db.execute("DELETE FROM rider_locations WHERE order_id=?",(order_id,))
        db.execute("""INSERT INTO rider_tracking_sessions(order_id,rider_id,share_id,active,started_at,expires_at,native_digest,session_digest)
            VALUES(?,?,?,TRUE,?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET rider_id=excluded.rider_id,share_id=excluded.share_id,
            active=TRUE,started_at=excluded.started_at,expires_at=excluded.expires_at,
            native_digest=excluded.native_digest,session_digest=excluded.session_digest""",
            (order_id,u["id"],share,t,expires,token_hash(credential) if credential else None,login))
        return {"shareId":share,"expiresAt":expires,**({"credential":credential} if credential else {})}

def write_location(db,body,o,rider_id,sharing,t):
    require_active(o)
    if sharing:
        if not sharing["active"] or sharing["expires_at"]<=t or sharing["rider_id"]!=rider_id or body.share_id!=sharing["share_id"]:fail("Start a new location sharing session",409)
        if body.observed_at is None or not t-FRESH_MS<=body.observed_at<=t+15000:fail("GPS sample is stale or device clock is incorrect",422)
    elif body.share_id or enabled("SWAD_TRACKING_REQUIRE_SESSION") or providers.env("SWAD_ENVIRONMENT")=="production":
        fail("Start a location sharing session first",409)
    observed=body.observed_at or t
    last=one(db,"SELECT rider_id,lat,lng,accuracy,recorded_at,observed_at FROM rider_locations WHERE order_id=?",(o["id"],))
    if last and (t-last["recorded_at"]<2000 or observed<=last["observed_at"]):return {"accepted":False,"message":"Location update throttled or out of order"}
    if sharing:
        from .fraud_rules import location_sample
        location_sample(db,body,o,last,t,observed)
    db.execute("""INSERT INTO rider_locations(order_id,rider_id,lat,lng,accuracy,recorded_at,observed_at) VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(order_id) DO UPDATE SET rider_id=excluded.rider_id,lat=excluded.lat,lng=excluded.lng,
        accuracy=excluded.accuracy,recorded_at=excluded.recorded_at,observed_at=excluded.observed_at""",
               (o["id"],rider_id,body.lat,body.lng,body.accuracy,t,observed))
    return {"accepted":True,"recordedAt":t}

@router.post("/rider/location",dependencies=auth)
def location(body:Location,request:Request):
    with transaction(True) as db:
        u=actor(db,request,"rider");o=authorized_order(db,u,body.order_id)
        sharing=one(db,"SELECT * FROM rider_tracking_sessions WHERE order_id=? FOR UPDATE",(o["id"],))
        if sharing and sharing["native_digest"]:fail("Use the native tracking session or start a foreground session",409)
        return write_location(db,body,o,u["id"],sharing,now())

def native_session(db,request):
    header=request.headers.get("Authorization","")
    if not header.startswith("Bearer ") or not 32<=len(header[7:])<=100:fail("Tracking session ended",401)
    sharing=one(db,"""SELECT t.* FROM rider_tracking_sessions t JOIN sessions s ON s.digest=t.session_digest
        JOIN users u ON u.id=s.user_id WHERE t.native_digest=? AND t.active AND t.expires_at>?
        AND s.expires>? AND s.user_id=t.rider_id AND u.blocked=0 AND u.role='rider' FOR UPDATE OF t""",
        (token_hash(header[7:]),now(),now()))
    if not sharing:fail("Tracking session ended",401)
    return sharing

@router.post("/tracking/native/sample",dependencies=auth)
def native_location(body:Location,request:Request):
    with transaction(True) as db:
        sharing=native_session(db,request)
        if body.order_id!=sharing["order_id"] or body.share_id!=sharing["share_id"]:fail("Tracking session does not match delivery",403)
        from .rate_limit import check_user
        if not check_user(request,sharing["rider_id"]):raise HTTPException(429,"Too many requests",headers={"Retry-After":"60"})
        o=one(db,"SELECT * FROM orders WHERE id=? AND rider_id=?",(sharing["order_id"],sharing["rider_id"]))
        if not o:fail("Delivery assignment ended",409)
        return write_location(db,body,o,sharing["rider_id"],sharing,now())

@router.post("/tracking/native/stop",dependencies=auth)
def native_stop(request:Request):
    with transaction(True) as db:
        sharing=native_session(db,request)
        db.execute("UPDATE rider_tracking_sessions SET active=FALSE,native_digest=NULL WHERE order_id=?",(sharing["order_id"],))
        db.execute("DELETE FROM rider_locations WHERE order_id=?",(sharing["order_id"],))
        return {"ok":True}

@router.post("/rider/location/{order_id}/stop",dependencies=auth)
def stop(order_id:int,request:Request,body:Stop|None=None):
    with transaction(True) as db:
        u=actor(db,request,"rider");authorized_order(db,u,order_id)
        sharing=one(db,"SELECT * FROM rider_tracking_sessions WHERE order_id=? FOR UPDATE",(order_id,))
        if sharing:
            if not body or sharing["share_id"]!=body.share_id or sharing["rider_id"]!=u["id"]:return {"ok":True,"stale":True}
            db.execute("UPDATE rider_tracking_sessions SET active=FALSE,native_digest=NULL WHERE order_id=?",(order_id,))
        db.execute("DELETE FROM rider_locations WHERE order_id=? AND rider_id=?",(order_id,u["id"]))
        return {"ok":True}

def tracking_data(db,u,o):
    if o["status"] in CLOSED:
        return {"orderId":o["id"],"status":o["status"],"location":None,"pickup":None,"dropoff":None,"stage":o["rider_stage"]}
    p=load(o["payload"])
    pickup=p.get("restaurantCoordinates")
    if not pickup:pickup=load(restaurant(db,o["restaurant_id"])["profile"]).get("coordinates")
    # Never expose the rider/customer position to unrelated accounts or before assignment.
    t=now()
    l=one(db,"""SELECT l.* FROM rider_locations l LEFT JOIN rider_tracking_sessions s ON s.order_id=l.order_id
        WHERE l.order_id=? AND l.rider_id=? AND l.recorded_at>? AND (l.observed_at=0 OR l.observed_at>?)
        AND (s.order_id IS NULL OR (s.active AND s.expires_at>? AND s.rider_id=l.rider_id
         AND (s.session_digest IS NULL OR EXISTS (SELECT 1 FROM sessions a JOIN users u ON u.id=a.user_id WHERE a.digest=s.session_digest AND a.expires>? AND a.user_id=s.rider_id AND u.blocked=0))))""",(o["id"],o["rider_id"],t-FRESH_MS,t-FRESH_MS,t,t))
    return {"orderId":o["id"],"status":o["status"],"stage":o["rider_stage"],
            "location":dict(lat=l["lat"],lng=l["lng"],accuracy=l["accuracy"],recordedAt=l["recorded_at"]) if l else None,
            "pickup":pickup,"dropoff":p["address"].get("coordinates"),"routeEnabled":providers.maps_enabled()}

@router.get("/tracking/{order_id}",dependencies=auth)
def tracking(order_id:int,request:Request):
    with transaction() as db:
        u=actor(db,request);o=authorized_order(db,u,order_id)
        return tracking_data(db,u,o)

_cache={};_lock=Lock()
@router.get("/tracking/{order_id}/route",dependencies=auth)
def tracking_route(order_id:int,request:Request):
    throttle(request,"routes",12)
    with transaction() as db:
        u=actor(db,request);o=authorized_order(db,u,order_id)
        data=tracking_data(db,u,o)
    location=data["location"];target=data["dropoff"] if data["stage"] in ("picked","atCust") else data["pickup"]
    if not location or not target or location["accuracy"]>200:fail("Fresh accurate rider coordinates and a mapped destination are required",409)
    key=(order_id,data["stage"],round(location["lat"],3),round(location["lng"],3),target["lat"],target["lng"])
    with _lock:
        t=time.monotonic()
        for k,v in list(_cache.items()):
            if t-v[0]>60:del _cache[k]
        if key in _cache:return _cache[key][1]
    route=providers.route(location,target)
    with _lock:
        if len(_cache)<1000:_cache[key]=(time.monotonic(),route)
    return route
