"""Growth release: real isolated PostgreSQL; external payments simulated, no real money."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
from app.connected import db,growth,providers
from app.connected.domain import IST,event
from tests.test_phase3 import fixture,call,cart
from tests.test_payment_production import gateway,create
from tests.test_partner_ops import command

A="/admin/growth/campaigns"
P="/partner/growth/campaigns"
Q="/customer/cart/quote"
R="/customer/rewards"

def campaign(code="GROWTH20",**kw):
    today=datetime.now(IST).date()
    return dict(code=code,label="Growth test",kind="Percentage",value=20,minimum=0,redemption_limit=10,per_customer_limit=2,
                starts=today.isoformat(),ends=(today+timedelta(days=3)).isoformat(),audience="All",city="",area="",cap=50,budget=100,**kw) if not kw else {**campaign(code),**kw}
def data(f,role="customer",**kw):
    return {**cart(f,role),**kw}
def order(f,body,role="customer",idem="growth-order-1",status=201):
    q=call(f,role,Q,body)
    return call(f,role,"/customer/orders",{**body,"expected_total":q["bill"]["total"],"payment":"cod","idempotency":idem},status)
def payload(oid):
    with db.transaction() as tx:return db.load(db.one(tx,"SELECT payload FROM orders WHERE id=?",(oid,))["payload"])
def finish(f,oid,status="delivered"):
    # Exercise real event handler on a synthetic order fixture.
    with db.transaction(True) as tx:
        o=db.one(tx,"SELECT * FROM orders WHERE id=?",(oid,))
        event(tx,o,status,f[1]["rider"])
        if status=="delivered":tx.execute("UPDATE orders SET delivered_at=? WHERE id=?",(db.now(),oid))
def config(f,**fields):
    p=call(f,"admin","/admin/growth/reward-policy")
    return call(f,"admin","/admin/growth/reward-policy",{**p,**fields})
def verify(f,*roles):
    with db.transaction(True) as tx:
        for role in roles:
            uid=f[1][role]["id"]
            tx.execute("INSERT INTO verified_phones VALUES(?,?,?) ON CONFLICT(user_id) DO NOTHING",(uid,"+919000"+str(uid).zfill(6),db.now()))

def test_scoped_campaign_discovery_and_snapshot(fixture):
    f=fixture;rid=f[3]["id"]
    body=campaign("KITCHEN20",restaurant_id=rid,city=" Vijayawada ",area="Benz Circle")
    call(f,"customer",P,body,403)
    call(f,"otherpartner",P,body,404)
    call(f,"admin",A,body,403)
    c=call(f,"partner",P,body,201);assert c["restaurantId"]==rid
    assert not call(f,"otherpartner",P)["items"]
    call(f,"otherpartner",P+"/KITCHEN20/status",{"enabled":False},404)
    a=call(f,"customer","/customer/growth/coupons",data(f))
    assert {"code":"KITCHEN20","label":"Growth test","saving":50} in a["items"]
    o=order(f,data(f,coupon="KITCHEN20"));p=payload(o["id"])
    assert p["merchantDiscount"]==50 and p["campaignCode"]=="KITCHEN20"
    assert p["bill"]["discount"]==50
    c=call(f,"partner",P)["items"][0];assert c["orders"]==1 and c["committed"]==50
    call(f,"partner",P+"/KITCHEN20/status",{"enabled":False})
    call(f,"customer",Q,data(f,coupon="KITCHEN20"),409)
    assert payload(o["id"])==p
    c=call(f,"admin",A)["items"][0];assert not c["enabled"]

def test_budget_limits_cancellation_and_first_purchase(fixture):
    f=fixture
    call(f,"admin",A,campaign("LIMIT50",kind="Fixed rupee amount",value=50,budget=50,per_customer_limit=1),201)
    d=data(f,coupon="LIMIT50")
    o=order(f,d)
    assert payload(o["id"])["merchantDiscount"]==0
    call(f,"customer",Q,d,409);call(f,"guest",Q,data(f,"guest",coupon="LIMIT50"),409)
    finish(f,o["id"],"cancelled")
    assert call(f,"customer",Q,d)["bill"]["discount"]==50
    call(f,"admin",A,campaign("FIRSTONLY",audience="New customers"),201)
    o=order(f,data(f,coupon="FIRSTONLY"),idem="first-new")
    call(f,"customer",Q,data(f,coupon="FIRSTONLY"),409)
    assert call(f,"admin",A,limit=1)["next"]
    call(f,"admin",A,campaign("BADFREE",kind="Free delivery",value=20),422)
    call(f,"admin",A,campaign("OTHERAREA",city="Hyderabad"),201)
    call(f,"guest",Q,data(f,"guest",coupon="OTHERAREA"),409)
    call(f,"admin",A,campaign("FREEDELIVERY",kind="Free delivery",value=0,cap=35,budget=35),201)
    q=call(f,"guest",Q,{**cart(f,"guest",qty=1),"coupon":"FREEDELIVERY"})
    assert q["bill"]["deliveryWaived"] and q["bill"]["campaignCost"]==35

def test_concurrent_budget_redemption(fixture):
    f=fixture
    call(f,"admin",A,campaign("RACE",budget=50,redemption_limit=1,per_customer_limit=1),201)
    bodies=[]
    for role in ("customer","guest"):
        d=data(f,role,coupon="RACE");q=call(f,role,Q,d)
        bodies.append((role,{**d,"expected_total":q["bill"]["total"],"payment":"cod","idempotency":"race-order"}))
    def submit(x):
        role,b=x
        return f[0].post("/api/v1/customer/orders",headers=f[2][role],json=b).status_code
    with ThreadPoolExecutor(2) as pool:statuses=list(pool.map(submit,bodies))
    assert sorted(statuses)==[201,409]
    assert call(f,"admin",A)["items"][0]["committed"]==50

def test_rewards_redeem_restore_expire_and_referral(fixture):
    f=fixture
    # Backwards compatibility: earn while redemption is off.
    code=call(f,"guest",R+"/invite",{})["code"]
    call(f,"customer",R+"/referral",{"code":code})
    o=order(f,data(f));finish(f,o["id"])
    assert call(f,"customer",R)["points"]==35
    assert not call(f,"customer",R)["redemptionEnabled"]
    call(f,"customer",Q,data(f,reward_points=10),409)
    config(f,redemption_enabled=True)
    call(f,"customer",Q,data(f,reward_points=10),409)
    verify(f,"customer","guest","stranger")
    call(f,"customer",Q,data(f,reward_points=10,coupon="FEAST60"),409)
    b=data(f,reward_points=20)
    q=call(f,"customer",Q,b)
    assert q["bill"]["rewardDiscount"]==20
    r=order(f,b,idem="reward-spend")
    assert payload(r["id"])["merchantDiscount"]==0
    assert call(f,"customer",R)["points"]==15
    # Same idempotency key must not spend points twice.
    assert call(f,"customer","/customer/orders",{**b,"expected_total":q["bill"]["total"],"payment":"cod","idempotency":"reward-spend"},201)["id"]==r["id"]
    finish(f,r["id"],"cancelled");finish(f,r["id"],"cancelled")
    assert call(f,"customer",R)["points"]==35
    with db.transaction(True) as tx:tx.execute("UPDATE reward_ledger SET expires_at=? WHERE user_id=?",(db.now()-1,f[1]["customer"]["id"]))
    v=call(f,"customer",R);assert v["points"]==0 and v["expiredPoints"]==35
    call(f,"customer",Q,b,409)
    assert call(f,"admin","/admin/growth/reward-performance")["restored"]==20

def test_reward_referral_caps_cycles_and_minimum(fixture):
    f=fixture;verify(f,"customer","guest","stranger");config(f,redemption_enabled=True,referral_cap=1,referral_min_paise=50000)
    a=call(f,"customer",R+"/invite",{})["code"];b=call(f,"guest",R+"/invite",{})["code"]
    call(f,"guest",R+"/referral",{"code":a})
    call(f,"customer",R+"/referral",{"code":b},409)
    call(f,"stranger",R+"/referral",{"code":a},409)
    o=order(f,data(f,"guest"),role="guest");finish(f,o["id"])
    assert call(f,"guest",R)["points"]==10
    assert call(f,"customer",R)["points"]==0

def test_concurrent_points_and_confirmed_refund_debt(fixture):
    f=fixture;verify(f,"customer");config(f,redemption_enabled=True)
    o=order(f,data(f));finish(f,o["id"])
    b=data(f,reward_points=10);q=call(f,"customer",Q,b)
    def submit(i):
        return f[0].post("/api/v1/customer/orders",headers=f[2]["customer"],json={**b,"expected_total":q["bill"]["total"],"payment":"cod","idempotency":"reward-race-"+str(i)}).status_code
    with ThreadPoolExecutor(2) as pool:res=list(pool.map(submit,range(2)))
    assert sorted(res)==[201,409]
    with db.transaction(True) as tx:growth.reverse_rewards(tx,o["id"],"Confirmed partial refund")
    assert call(f,"customer",R)["reversedSpentPoints"]==10
    assert call(f,"customer",R)["points"]==0
    call(f,"customer",Q,b,409)

def test_online_points_capture_and_partial_refund_reversal(fixture,gateway,monkeypatch):
    f=fixture;verify(f,"customer");config(f,redemption_enabled=True)
    o=order(f,data(f));finish(f,o["id"])
    body=data(f,reward_points=10);q=call(f,"customer",Q,body)
    p=create(f,{**body,"expected_total":q["bill"]["total"],"payment":"online","idempotency":"growth-online"})
    gateway.set_payment(amount_refunded=0)
    oid=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})["orderId"]
    assert oid and payload(oid)["bill"]["rewardPoints"]==10
    assert call(f,"customer",R)["points"]==0
    finish(f,oid)
    assert call(f,"customer",R)["points"]==10
    claim=call(f,"customer",f"/customer/operations/orders/{oid}/cases",dict(kind="missing_item",reason="One ordered item missing",line_index=0,quantity=1,request_key="growth-missing-item"),201)
    base=f"/admin/order-resolution/cases/{claim['id']}"
    call(f,"admin",base+"/review",dict(decision="approve_partial",note="Verified item claim",amount_paise=100))
    def mock(path,data=None):
        if path=="/payments/pay_fixture/refund":
            ref=dict(id="rfnd_growth",payment_id="pay_fixture",amount=data["amount"],currency="INR",status="processed",receipt=data["receipt"])
            gateway.refunds=[ref];gateway.payment["amount_refunded"]=data["amount"];return ref
        return gateway(path,data)
    monkeypatch.setattr(providers,"razorpay",mock)
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"})
    v=call(f,"customer",R);assert v["points"]==0 and any(x["reversedAt"] and x["kind"]=="delivery" for x in v["recent"])
    assert v["spends"][0]["released_at"] is None
