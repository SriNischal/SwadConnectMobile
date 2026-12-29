"""Deployment-readiness APIs: zone boundaries, route estimates and reconciliation evidence."""
import math
from fastapi import APIRouter, Depends, Request, HTTPException, Query
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction, one, rows, now, audit, load
from .security import actor
from .validation import fail, coords
from .pagination import Limit
from . import providers

router=APIRouter(tags=["Phase 1 operations"],dependencies=[Depends(HTTPBearer(auto_error=False))])

class BoundaryInput(BaseModel):
    # Null explicitly clears the optional polygon; existing radius rules remain.
    points:list[dict]|None=Field(max_length=100)

def polygon_points(raw):
    if raw is None:return None,None
    pts=[coords(p) for p in raw]
    if any(p is None for p in pts):fail("Each boundary vertex requires latitude and longitude")
    if len(pts)>3 and pts[0]==pts[-1]:pts.pop()
    xy=[(p["lng"],p["lat"]) for p in pts]
    if len(xy)<3 or len(set(xy))!=len(xy):fail("Use at least three distinct boundary vertices")
    # Local delivery polygons intentionally reject antimeridian and very large regions.
    if max(x for x,y in xy)-min(x for x,y in xy)>3 or max(y for x,y in xy)-min(y for x,y in xy)>3:
        fail("A delivery boundary must be local (at most 3 degrees per axis)")
    def orient(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def on(a,b,c):return min(a[0],b[0])<=c[0]<=max(a[0],b[0]) and min(a[1],b[1])<=c[1]<=max(a[1],b[1])
    def intersects(a,b,c,d):
        o,p,q,r=orient(a,b,c),orient(a,b,d),orient(c,d,a),orient(c,d,b)
        return ((o>0>p or p>0>o) and (q>0>r or r>0>q)) or (o==0 and on(a,b,c)) or (p==0 and on(a,b,d)) or (q==0 and on(c,d,a)) or (r==0 and on(c,d,b))
    for i,a in enumerate(xy):
        b=xy[(i+1)%len(xy)]
        if orient(xy[i-1],a,b)==0:fail("Remove collinear boundary vertices")
        for j in range(i+2,len(xy)):
            if i==0 and j==len(xy)-1:continue
            if intersects(a,b,xy[j],xy[(j+1)%len(xy)]):fail("Boundary edges must not intersect")
    if abs(sum(x*xy[(i+1)%len(xy)][1]-y*xy[(i+1)%len(xy)][0] for i,(x,y) in enumerate(xy)))<1e-12:
        fail("Boundary must enclose an area")
    return pts,"("+",".join(f"({x},{y})" for x,y in xy)+")"

def boundary_allows(db,zone_id,point):
    if not zone_id:return True
    p=point or {}
    row=one(db,"SELECT CASE WHEN ?::double precision IS NULL OR ?::double precision IS NULL THEN false ELSE boundary @> point(?,?) END allowed FROM delivery_zone_boundaries WHERE zone_id=?",
            (p.get("lng"),p.get("lat"),p.get("lng"),p.get("lat"),zone_id))
    return row is None or row["allowed"]

@router.get("/admin/delivery-zones/{zone_id}/boundary")
def get_boundary(zone_id:int,request:Request):
    with transaction() as db:
        actor(db,request,"admin")
        if not one(db,"SELECT 1 FROM delivery_zones WHERE id=?",(zone_id,)):fail("Zone not found",404)
        row=one(db,"SELECT points,updated_at FROM delivery_zone_boundaries WHERE zone_id=?",(zone_id,))
        return {"points":row["points"] if row else None,"updatedAt":row["updated_at"] if row else None}

@router.post("/admin/delivery-zones/{zone_id}/boundary")
def set_boundary(zone_id:int,body:BoundaryInput,request:Request):
    from psycopg.types.json import Jsonb
    with transaction(True) as db:
        u=actor(db,request,"admin")
        if not one(db,"SELECT id FROM delivery_zones WHERE id=? FOR UPDATE",(zone_id,)):fail("Zone not found",404)
        points,polygon=polygon_points(body.points)
        if points is None:db.execute("DELETE FROM delivery_zone_boundaries WHERE zone_id=?",(zone_id,))
        else:db.execute("""INSERT INTO delivery_zone_boundaries(zone_id,points,boundary,updated_at,updated_by)
          VALUES(?,?,?::polygon,?,?) ON CONFLICT(zone_id) DO UPDATE SET points=excluded.points,boundary=excluded.boundary,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
          (zone_id,Jsonb(points),polygon,now(),u["id"]))
        audit(db,u["id"],f"Delivery zone #{zone_id} boundary "+("cleared" if points is None else "configured"))
        return {"points":points}

@router.get("/customer/serviceability")
def serviceability(request:Request,restaurant_id:str=Query(max_length=100),address_id:str=Query(max_length=100),road:bool=False):
    from .domain import restaurant,owned_address,serviceable,load
    from .api import throttle
    if road:throttle(request,"serviceability-route",10)
    with transaction() as db:
        u=actor(db,request,"customer")
        r=restaurant(db,restaurant_id,public=True);a=owned_address(db,u["id"],address_id)
        km=serviceable(db,r,a);p=load(r["profile"])
    result={"serviceable":True,"straightLineKm":km,"estimatedMinutes":p.get("eta"),"roadDistanceMeters":None,
            "roadDurationSeconds":None,"routeStatus":"not_requested"}
    if road:
        result["routeStatus"]="unavailable"
        if p.get("coordinates") and a.get("coordinates") and providers.maps_enabled():
            try:
                route=providers.route(p["coordinates"],a["coordinates"])
                duration=float(str(route.get("duration","")).removesuffix("s"))
                meters=route.get("distanceMeters")
                if not isinstance(meters,int) or meters<0 or not math.isfinite(duration) or duration<0:raise ValueError()
                result.update(roadDistanceMeters=meters,roadDurationSeconds=duration,routeStatus="provider")
            except (HTTPException,ValueError,TypeError):pass
    return result

@router.get("/admin/reconciliation/page")
def reconciliation_page(request:Request,limit:Limit=25,cursor:str|None=Query(default=None,max_length=100)):
    # Composite timestamp/id keyset prevents ties from dropping observations.
    args=[]
    predicate=""
    if cursor:
        try:
            stamp,pid=cursor.split(":",1)
            if not stamp.isdigit() or len(stamp)>15 or not pid.isalnum() or len(pid)>64:raise ValueError()
        except ValueError:fail("Invalid page cursor",422)
        predicate="WHERE (o.checked_at,o.payment_id)<(?,?)";args=[int(stamp),pid]
    with transaction() as db:
        actor(db,request,"admin")
        records=rows(db,"""SELECT o.*,p.status current_status,p.amount,p.currency,p.order_id
            FROM payment_reconciliation_observations o JOIN payment_intents p ON p.id=o.payment_id """+predicate+" ORDER BY o.checked_at DESC,o.payment_id DESC LIMIT ?",(*args,limit+1))
        kept=records[:limit]
        return {"items":kept,"hasMore":len(records)>limit,"nextCursor":f'{kept[-1]["checked_at"]}:{kept[-1]["payment_id"]}' if len(records)>limit else None}

@router.get("/customer/favourites/page")
def favourites_page(request:Request,kind:str=Query(pattern="^(restaurants|dishes)$"),city:str=Query(max_length=100),
                    area:str=Query(default="",max_length=100),lat:float|None=None,lng:float|None=None,
                    limit:Limit=12,cursor:str|None=Query(default=None,max_length=150)):
    from .domain import restaurant_public_batch, public_dish, serviceable, available_dish
    if (lat is None)!=(lng is None):fail("Latitude and longitude must be provided together")
    point=coords({"lat":lat,"lng":lng}) if lat is not None else None
    args=[]
    predicate=""
    if cursor:
        rid,sep,dish=cursor.partition(":")
        if not sep or not rid.isdigit() or len(rid)>19 or not 0<int(rid)<2**63:fail("Invalid page cursor",422)
        predicate=" AND (f.restaurant_id,f.dish_id)>(?,?)";args=[int(rid),dish]
    with transaction() as db:
        u=actor(db,request,"customer")
        records=rows(db,"""SELECT f.restaurant_id,f.dish_id FROM favourites f JOIN restaurants r ON r.id=f.restaurant_id
            WHERE f.customer_id=? AND r.status='approved' AND (f.dish_id<> '')=?
            AND (f.dish_id='' OR EXISTS(SELECT 1 FROM dishes d WHERE d.restaurant_id=f.restaurant_id AND d.public_id=f.dish_id AND d.deleted=0))"""
            +predicate+" ORDER BY f.restaurant_id,f.dish_id LIMIT ?",(u["id"],kind=="dishes",*args,limit+1))
        kept=records[:limit]
        if not kept:return {"items":[],"hasMore":False,"nextCursor":None}
        restaurants=rows(db,"SELECT * FROM restaurants WHERE id=ANY(?)",(list({x["restaurant_id"] for x in kept}),))
        summaries={r["id"]:p for r,p in zip(restaurants,restaurant_public_batch(db,restaurants,menu_limit=8))}
        restaurant_rows={r["id"]:r for r in restaurants}
        dish_ids=[x["dish_id"] for x in kept if x["dish_id"]]
        dishes={(x["restaurant_id"],x["public_id"]):x for x in rows(db,"""SELECT d.*,i.quantity FROM dishes d LEFT JOIN dish_inventory i ON i.dish_id=d.id
           WHERE d.restaurant_id=ANY(?) AND d.public_id=ANY(?) AND d.deleted=0""",(list(summaries),dish_ids))} if dish_ids else {}
        items=[]
        for x in kept:
            rid=x["restaurant_id"];d=dishes.get((rid,x["dish_id"]))
            try:
                km=serviceable(db,restaurant_rows[rid],{"city":city,"area":area,"coordinates":point})
                available=True
            except HTTPException:
                km=None;available=False
            if d:available=available and available_dish(load(d["data"])) and (d["quantity"] is None or d["quantity"]>0)
            items.append({"restaurant":{**summaries[rid],"distanceKm":km or 0,"distanceKnown":km is not None},
                "dish":public_dish(d) if d else None,"available":available})
        return {"items":items,"hasMore":len(records)>limit,
                "nextCursor":f'{kept[-1]["restaurant_id"]}:{kept[-1]["dish_id"]}' if len(records)>limit else None}
