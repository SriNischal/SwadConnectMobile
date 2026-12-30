"""Campaign and non-cash loyalty controls, shared by authoritative checkout and order events.

Amounts are paise. Transaction SERIALIZABLE plus immutable per-order attribution protects
campaign budgets, usage counts and point spending across concurrent checkouts.
"""
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
import re
from fastapi import APIRouter, Depends, Request, Query
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction, one, rows, now, load, audit
from .validation import fail, money, rupees, integer
from .security import actor
from .domain import IST, own_restaurant, same, restaurant, owned_address, quote_dishes

router=APIRouter(tags=["Advanced campaigns and rewards"],dependencies=[Depends(HTTPBearer(auto_error=False))])
DAY=86400000
RESERVED={"SWAD50","FEAST60","UPI25"}

def key(s):
    s=s.strip().casefold()
    return "delhi ncr" if s in ("delhi","new delhi","delhi ncr") else s

def first_order(db,uid):
    return not one(db,"SELECT 1 FROM orders WHERE customer_id=? AND status NOT IN ('cancelled','rejected') LIMIT 1",(uid,))

def usage(db,code,uid=None):
    return one(db,"""SELECT count(*) FILTER(WHERE o.status NOT IN ('cancelled','rejected')) n,
        coalesce(sum(cr.discount_paise) FILTER(WHERE o.status NOT IN ('cancelled','rejected')),0) spend,
        count(*) FILTER(WHERE o.status='delivered') delivered,
        count(*) FILTER(WHERE o.status IN ('cancelled','rejected')) cancelled,
        count(*) FILTER(WHERE o.status NOT IN ('cancelled','rejected') AND o.customer_id=?) own
        FROM coupon_redemptions cr JOIN orders o ON o.id=cr.order_id WHERE cr.code=?""",(uid,code))

def evaluate_coupon(db,c,user,r,addr,items,first,delivery,*,lock=False):
    if not c or not c["enabled"]:fail("Coupon unavailable",409)
    today=datetime.now(IST).date().isoformat()
    if not c["starts"]<=today<=c["ends"] or items<c["minimum"]:fail("Coupon unavailable or minimum order not met",409)
    if c["restaurant_id"] is not None and c["restaurant_id"]!=r["id"]:fail("Coupon is not valid at this restaurant",409)
    if c["city_key"] and c["city_key"]!=key(addr["city"]) or c["area_key"] and c["area_key"]!=key(addr["area"]):
        fail("Coupon is not valid at this delivery location",409)
    if c["audience"]=="New customers" and not first or c["audience"]=="Returning customers" and first:fail("Coupon eligibility or redemption limit not met",409)
    u=usage(db,c["code"],user["id"])
    if u["n"]>=c["redemption_limit"] or c["per_customer_limit"] is not None and u["own"]>=c["per_customer_limit"]:
        fail("Coupon eligibility or redemption limit not met",409)
    free=False
    if c["kind"]=="Percentage":discount=min(items,int((Decimal(items)*Decimal(str(c["value"]))/100).quantize(Decimal("1"),rounding=ROUND_HALF_UP)))
    elif c["kind"]=="Fixed rupee amount":discount=min(items,money(c["value"]))
    elif c["kind"]=="Free delivery":
        discount=0;free=True
    else:fail("Coupon configuration invalid",409)
    if c["cap_paise"] is not None:discount=min(discount,c["cap_paise"])
    cost=discount if not free else (delivery if items<29900 else 0)
    if free and c["cap_paise"] is not None and cost>c["cap_paise"]:fail("Delivery fee exceeds the coupon cap",409)
    if c["budget_paise"] is not None and (cost<=0 or u["spend"]+cost>c["budget_paise"]):fail("Campaign budget or discount availability exhausted",409)
    return discount,free,cost

class Campaign(BaseModel):
    code:str=Field(min_length=3,max_length=30)
    label:str=Field(min_length=1,max_length=100)
    kind:Literal["Percentage","Fixed rupee amount","Free delivery"]
    value:float=Field(ge=0,le=100000,allow_inf_nan=False)
    minimum:float=Field(ge=0,le=100000,allow_inf_nan=False)
    redemption_limit:int=Field(ge=1,le=1000000,strict=True)
    per_customer_limit:int=Field(ge=1,le=10000,strict=True)
    starts:date
    ends:date
    audience:Literal["All","New customers","Returning customers"]="All"
    city:str=Field("",max_length=100)
    area:str=Field("",max_length=100)
    cap:float=Field(gt=0,le=100000,allow_inf_nan=False)
    budget:float=Field(gt=0,le=100000000,allow_inf_nan=False)
    restaurant_id:int|None=Field(None,gt=0)

def scope(db,u,rid):
    if u["role"]=="partner":return own_restaurant(db,u,rid)["id"]
    if rid is not None:restaurant(db,rid)
    return rid

def public_campaign(c,u):
    return dict(code=c["code"],label=c["label"],kind=c["kind"],value=c["value"],minimum=rupees(c["minimum"]),
        limit=c["redemption_limit"],perCustomerLimit=c["per_customer_limit"],starts=c["starts"],ends=c["ends"],
        audience=c["audience"],enabled=bool(c["enabled"]),city=c["city_key"],area=c["area_key"],
        restaurantId=c["restaurant_id"],cap=rupees(c["cap_paise"]) if c["cap_paise"] is not None else None,
        budget=rupees(c["budget_paise"]) if c["budget_paise"] is not None else None,
        committed=rupees(u["spend"]),orders=u["n"],delivered=u["delivered"],cancelled=u["cancelled"],
        legacy=c["budget_paise"] is None)

def create_campaign(db,u,b):
    rid=scope(db,u,b.restaurant_id)
    # Admin-selected restaurant is targeting only? All restaurant-scoped coupons are merchant
    # funded, so only that restaurant's owner can create one. Admin can pause it.
    if u["role"]=="admin" and rid is not None:fail("Restaurant-funded campaigns must be created by the restaurant owner",403)
    code=b.code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,30}",code) or code in RESERVED:fail("Choose a unique coupon code")
    if not b.label.strip() or b.ends<b.starts or b.ends<datetime.now(IST).date():fail("Enter a campaign name and valid dates")
    if b.area.strip() and not b.city.strip():fail("Select a city for locality targeting")
    if b.per_customer_limit>b.redemption_limit:fail("Per-customer limit must not exceed campaign limit")
    if b.kind=="Percentage" and not 0<b.value<=100 or b.kind=="Fixed rupee amount" and money(b.value)<=0:
        fail("Enter a valid positive discount")
    if b.kind=="Free delivery" and (rid is not None or b.value!=0):fail("Free delivery is platform-funded only; use value 0")
    if money(b.cap)<=0 or money(b.budget,100000000)<=0 or money(b.cap)>money(b.budget,100000000):fail("Set a positive budget at least equal to the discount cap")
    db.execute("""INSERT INTO platform_coupons(code,label,kind,value,minimum,redemption_limit,starts,ends,audience,
       restaurant_id,city_key,area_key,per_customer_limit,cap_paise,budget_paise,created_by)
       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(code,b.label.strip(),b.kind,b.value,money(b.minimum),b.redemption_limit,
       b.starts.isoformat(),b.ends.isoformat(),b.audience,rid,key(b.city),key(b.area),b.per_customer_limit,
       money(b.cap),money(b.budget,100000000),u["id"]))
    audit(db,u["id"],"Campaign created: "+code)
    return public_campaign(one(db,"SELECT * FROM platform_coupons WHERE code=?",(code,)),usage(db,code))

Role=Literal["admin","partner"]
@router.post("/{role}/growth/campaigns",status_code=201)
def campaign_create(role:Role,b:Campaign,request:Request):
    with transaction(True) as db:return create_campaign(db,actor(db,request,role),b)

@router.get("/{role}/growth/campaigns")
def campaign_list(role:Role,request:Request,restaurant_id:int|None=None,after:str=Query("",max_length=30),limit:int=Query(30,ge=1,le=100)):
    with transaction() as db:
        u=actor(db,request,role);rid=scope(db,u,restaurant_id)
        sql="SELECT * FROM platform_coupons WHERE code>?"
        args=[after]
        if rid is not None:sql+=" AND restaurant_id=?";args.append(rid)
        found=rows(db,sql+" ORDER BY code LIMIT ?",(*args,limit+1))
        return dict(items=[public_campaign(c,usage(db,c["code"])) for c in found[:limit]],next=found[limit-1]["code"] if len(found)>limit else None)

class Toggle(BaseModel):
    enabled:bool
    restaurant_id:int|None=None
@router.post("/{role}/growth/campaigns/{code}/status")
def campaign_toggle(role:Role,code:str,b:Toggle,request:Request):
    with transaction(True) as db:
        u=actor(db,request,role);rid=scope(db,u,b.restaurant_id)
        c=one(db,"SELECT * FROM platform_coupons WHERE code=? FOR UPDATE",(code.upper(),))
        if not c or role=="partner" and c["restaurant_id"]!=rid:fail("Campaign not found",404)
        db.execute("UPDATE platform_coupons SET enabled=? WHERE code=?",(int(b.enabled),c["code"]))
        audit(db,u["id"],"Campaign status changed: "+c["code"])
        return {"enabled":b.enabled}

class Discovery(BaseModel):
    restaurant_id:str=Field(min_length=1,max_length=100)
    address_id:str=Field(min_length=1,max_length=100)
    lines:list[dict]=Field(min_length=1,max_length=100)
@router.post("/customer/growth/coupons")
def available_coupons(b:Discovery,request:Request):
    from fastapi import HTTPException
    with transaction() as db:
        u=actor(db,request,"customer");r=restaurant(db,b.restaurant_id,public=True);a=owned_address(db,u["id"],b.address_id)
        _,items=quote_dishes(db,r,b.lines); first=first_order(db,u["id"]);delivery=money(load(r["profile"])["fee"])
        out=[]
        if first and items>=19900:out.append(dict(code="SWAD50",label="First order offer",saving=rupees(min(10000,items//2))))
        if items>=39900:out.append(dict(code="FEAST60",label="Feast offer",saving=60))
        today=datetime.now(IST).date().isoformat()
        for c in rows(db,"""SELECT * FROM platform_coupons WHERE enabled=1 AND starts<=? AND ends>=? AND minimum<=?
            AND (restaurant_id IS NULL OR restaurant_id=?) AND city_key IN ('',?) AND area_key IN ('',?) ORDER BY code LIMIT 100""",
            (today,today,items,r["id"],key(a["city"]),key(a["area"]))):
            try:d,free,cost=evaluate_coupon(db,c,u,r,a,items,first,delivery)
            except HTTPException:continue
            if cost:out.append(dict(code=c["code"],label=c["label"],saving=rupees(cost)))
        return dict(items=out,notice="Eligible on this cart; final price and availability are checked again when ordering.")

# Points are non-transferable, non-cash discounts, not stored-value money.
def policy(db):
    return one(db,"SELECT * FROM growth_reward_policy WHERE id=1")

def lot_rows(db,uid):
    return rows(db,"""SELECT l.*,coalesce(sp.used,0) used FROM reward_ledger l LEFT JOIN LATERAL
        (SELECT sum(a.points) used FROM growth_reward_allocations a JOIN growth_reward_spends s ON s.order_id=a.order_id
         WHERE a.ledger_id=l.id AND s.released_at IS NULL) sp ON true
        WHERE l.user_id=? ORDER BY l.expires_at NULLS LAST,l.id""",(uid,))

def balances(db,uid):
    lots=lot_rows(db,uid);t=now()
    available=sum(x["points"]-x["used"] for x in lots if x["reversed_at"] is None and (x["expires_at"] is None or x["expires_at"]>t))
    debt=sum(x["used"] for x in lots if x["reversed_at"] is not None)
    expired=sum(x["points"]-x["used"] for x in lots if x["reversed_at"] is None and x["expires_at"] is not None and x["expires_at"]<=t)
    return max(0,int(available-debt)),int(debt),int(expired),lots

def verified(db,uid):
    return bool(one(db,"SELECT 1 FROM verified_phones WHERE user_id=?",(uid,)))

def reward_discount(db,uid,points,items):
    p=policy(db)
    if not p["redemption_enabled"]:fail("Reward redemption is not enabled",409)
    if not verified(db,uid):fail("Verify your mobile number before redeeming points",409)
    if not p["min_redeem"]<=points<=p["max_redeem"] or items<p["min_cart_paise"]:
        fail("Cart minimum or reward redemption limit not met",409)
    discount=points*p["paise_per_point"]
    if discount>items*p["max_discount_percent"]//100 or points>balances(db,uid)[0]:
        fail("Not enough eligible points or discount cap exceeded",409)
    return discount

def spend_points(db,uid,order_id,points,discount):
    # Revalidate using the same locked/serializable order transaction; bound allocation
    # by points (not user input for price). A rollback also rolls back the order itself.
    available,debt,_,lots=balances(db,uid)
    if points>available:fail("Reward points changed. Refresh the quote.",409)
    db.execute("INSERT INTO growth_reward_spends(order_id,user_id,points,discount_paise,created_at) VALUES(?,?,?,?,?)",(order_id,uid,points,discount,now()))
    left=points;t=now()
    for x in lots:
        if x["reversed_at"] is not None or x["expires_at"] is not None and x["expires_at"]<=t:continue
        use=min(left,x["points"]-x["used"])
        if use:
            db.execute("INSERT INTO growth_reward_allocations VALUES(?,?,?)",(order_id,x["id"],use))
            left-=use
        if not left:break
    if left:fail("Reward points changed. Refresh the quote.",409)

def reverse_rewards(db,order_id,reason,restore=False):
    t=now()
    db.execute("UPDATE reward_ledger SET reversed_at=?,reversal_reason=? WHERE order_id=? AND reversed_at IS NULL",(t,reason,order_id))
    if restore:db.execute("UPDATE growth_reward_spends SET released_at=? WHERE order_id=? AND released_at IS NULL",(t,order_id))

def record_delivery(db,o):
    uid=o["customer_id"];t=now();p=policy(db)
    def earn(who,kind,points):
        if points:
            db.execute("""INSERT INTO reward_ledger(user_id,order_id,kind,points,created_at,expires_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING""",(who,o["id"],kind,points,t,t+p["expiry_days"]*DAY))
    earn(uid,"delivery",p["delivery_points"])
    ref=one(db,"SELECT * FROM reward_referrals WHERE invitee_id=? AND qualified_order IS NULL FOR UPDATE",(uid,))
    if not ref or not p["referral_points"]:return
    if money(load(o["payload"])["bill"]["items"])<p["referral_min_paise"]:return
    inviter=ref["inviter_id"]
    if not one(db,"SELECT 1 FROM users WHERE id=? AND blocked=0",(inviter,)):return
    if p["redemption_enabled"] and not (verified(db,uid) and verified(db,inviter)):return
    if one(db,"SELECT count(*) n FROM reward_referrals WHERE inviter_id=? AND qualified_order IS NOT NULL",(inviter,))["n"]>=p["referral_cap"]:return
    db.execute("UPDATE reward_referrals SET qualified_order=? WHERE invitee_id=?",(o["id"],uid))
    earn(inviter,"referral_inviter",p["referral_points"]);earn(uid,"referral_invitee",p["referral_points"])

def check_referral(db,uid,inviter):
    p=policy(db)
    if p["redemption_enabled"] and not (verified(db,uid) and verified(db,inviter)):fail("Both accounts must have verified mobile numbers",409)
    if one(db,"SELECT count(*) n FROM reward_referrals WHERE inviter_id=?",(inviter,))["n"]>=p["referral_cap"]:fail("Referral limit reached",409)
    # Reject cycles including reciprocal referral links, with a bounded traversal.
    if one(db,"""WITH RECURSIVE chain(id,depth) AS (SELECT ?::bigint,0 UNION ALL
      SELECT r.inviter_id,depth+1 FROM chain JOIN reward_referrals r ON r.invitee_id=chain.id WHERE depth<100)
      SELECT 1 FROM chain WHERE id=? OR depth=100 LIMIT 1""",(inviter,uid)):fail("Referral relationship is ineligible",409)

def reward_summary(db,uid):
    available,debt,expired,lots=balances(db,uid);p=policy(db)
    return dict(points=available,reversedSpentPoints=debt,expiredPoints=expired,redemptionEnabled=p["redemption_enabled"],
        verified=verified(db,uid),minRedeem=p["min_redeem"],maxRedeem=p["max_redeem"],pointValue=rupees(p["paise_per_point"]),
        minCart=rupees(p["min_cart_paise"]),maximumPercent=p["max_discount_percent"],deliveryPoints=p["delivery_points"],
        referralPoints=p["referral_points"],expiryDays=p["expiry_days"],referralMinimum=rupees(p["referral_min_paise"]),
        referralLimit=p["referral_cap"],recent=[dict(id=x["id"],kind=x["kind"],points=x["points"],created_at=x["created_at"],
        expiresAt=x["expires_at"],reversedAt=x["reversed_at"],used=int(x["used"])) for x in sorted(lots,key=lambda x:x["id"],reverse=True)[:25]],
        spends=rows(db,"SELECT order_id,points,discount_paise,created_at,released_at FROM growth_reward_spends WHERE user_id=? ORDER BY order_id DESC LIMIT 25",(uid,)))

class RewardPolicy(BaseModel):
    redemption_enabled:bool
    delivery_points:int=Field(ge=0,le=1000,strict=True)
    referral_points:int=Field(ge=0,le=1000,strict=True)
    expiry_days:int=Field(ge=1,le=3650,strict=True)
    referral_min_paise:int=Field(ge=0,le=10000000,strict=True)
    referral_cap:int=Field(ge=1,le=1000,strict=True)
    min_redeem:int=Field(ge=1,le=10000,strict=True)
    max_redeem:int=Field(ge=1,le=10000,strict=True)
    paise_per_point:int=Field(ge=1,le=1000,strict=True)
    min_cart_paise:int=Field(ge=0,le=10000000,strict=True)
    max_discount_percent:int=Field(ge=1,le=100,strict=True)
@router.get("/admin/growth/reward-policy")
def policy_get(request:Request):
    with transaction() as db:
        actor(db,request,"admin");return policy(db)
@router.post("/admin/growth/reward-policy")
def policy_set(b:RewardPolicy,request:Request):
    if b.min_redeem>b.max_redeem:fail("Minimum redemption must not exceed maximum")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        fields=b.model_dump()
        # Names are fixed by this validated schema, not arbitrary input.
        db.execute("UPDATE growth_reward_policy SET "+",".join(k+"=?" for k in fields)+",updated_at=?,updated_by=? WHERE id=1",
                   (*fields.values(),now(),u["id"]))
        audit(db,u["id"],"Reward program policy updated");return policy(db)

@router.get("/admin/growth/reward-performance")
def reward_performance(request:Request,days:int=Query(30,ge=1,le=90)):
    with transaction() as db:
        actor(db,request,"admin");start=now()-days*DAY
        earns=one(db,"""SELECT coalesce(sum(points),0) earned,
          coalesce(sum(points) FILTER(WHERE reversed_at IS NOT NULL),0) reversed,
          count(*) FILTER(WHERE kind='referral_invitee' AND reversed_at IS NULL) qualified
          FROM reward_ledger WHERE created_at>=?""",(start,))
        spends=one(db,"""SELECT coalesce(sum(points) FILTER(WHERE released_at IS NULL),0) spent,
           coalesce(sum(discount_paise) FILTER(WHERE released_at IS NULL),0) discount,
           coalesce(sum(points) FILTER(WHERE released_at IS NOT NULL),0) restored
           FROM growth_reward_spends WHERE created_at>=?""",(start,))
        referrals=one(db,"SELECT count(*) linked FROM reward_referrals WHERE created_at>=?",(start,))
        return dict(days=days,**earns,**spends,**referrals)
