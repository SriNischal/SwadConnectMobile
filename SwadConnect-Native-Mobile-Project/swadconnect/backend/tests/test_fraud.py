"""Fraud review controls and observations on real PostgreSQL; no live provider."""
from types import SimpleNamespace
from app.connected import db,fraud_rules as rules
from tests.test_phase3 import fixture,call,cart
from tests.test_partner_ops import command,order
from tests.test_rider_ops import ready_rider,job
A="/admin/fraud"

def manual(f,kind,pid,key="fraud-manual-0001"):
    return call(f,"admin",A+"/cases",dict(subject_type=kind,subject_id=pid,note="Review documented operational evidence",request_key=key),201)

def confirm(f,c):
    return call(f,"admin",A+f"/cases/{c['id']}/review",dict(expected_version=c["version"],decision="confirmed",note="Independently checked supporting records"))

def hold(f,c,scope):
    return call(f,"admin",A+f"/cases/{c['id']}/holds",dict(expected_version=c["version"],scope=scope,hours=1,reason="Temporarily review documented concern",confirmation="TEMPORARY SAFETY HOLD"),201)

def list_rule(f,rule):
    return [c for c in call(f,"admin",A+"/cases",limit=50)["items"] if c["rule"]==rule]

def test_report_ownership_admin_review_and_idempotency(fixture):
    f=fixture;oid=order(f,"fraud-report-order")["id"]
    for role in ("customer","partner","rider"):
        data=dict(category="order_payment",message="Investigate an unexpected transaction",request_key="fraud-report-"+role)
        if role!="rider":data["order_id"]=oid
        rep=call(f,role,f"/{role}/fraud/reports",data,201)
        assert call(f,role,f"/{role}/fraud/reports",data,201)["id"]==rep["id"]
        assert call(f,role,f"/{role}/fraud/reports")["items"][0]["status"]=="submitted"
        call(f,role,f"/{role}/fraud/reports",{**data,"message":"Different report for the same ID"},409)
        call(f,role,A+"/dashboard",status=403)
    call(f,"stranger","/customer/fraud/reports",dict(category="delivery",order_id=oid,message="Cannot access another order",request_key="fraud-report-stranger"),404)
    assert call(f,"stranger","/customer/fraud/reports")["items"]==[]
    call(f,"customer","/partner/fraud/reports",status=403)
    cases=list_rule(f,"user_report");assert len(cases)==3
    c=next(c for c in cases if c["subjectRole"]=="customer")
    c=confirm(f,c)
    assert c["allowedScopes"]==[]
    call(f,"admin",A+f"/cases/{c['id']}/holds",dict(expected_version=c["version"],scope="checkout",hours=1,reason="Cannot restrict reporter",confirmation="TEMPORARY SAFETY HOLD"),409)
    assert call(f,"customer","/customer/fraud/reports")["items"][0]["status"]=="reviewed"
    assert call(f,"admin",A+"/dashboard",days=7)["counts"]["confirmed"]==1

def test_checkout_hold_release_and_monitoring_switch(fixture,monkeypatch):
    f=fixture;uid=f[1]["customer"]["id"]
    first=order(f,"fraud-hold-first")
    c=manual(f,"user",uid)
    assert manual(f,"user",uid)["id"]==c["id"]
    call(f,"admin",A+"/cases",dict(subject_type="user",subject_id=f[1]["guest"]["id"],note="Review documented operational evidence",request_key="fraud-manual-0001"),409)
    call(f,"admin",A+f"/cases/{c['id']}/holds",dict(expected_version=c["version"],scope="checkout",hours=1,reason="No confirmed review yet",confirmation="TEMPORARY SAFETY HOLD"),409)
    reviewed=confirm(f,c)
    call(f,"admin",A+f"/cases/{c['id']}/review",dict(expected_version=c["version"],decision="cleared",note="Stale optimistic version attempt"),409)
    h=hold(f,reviewed,"checkout");hid=h["holds"][0]["id"]
    assert call(f,"customer","/customer/fraud/status")["holds"][0]["scope"]=="checkout"
    assert call(f,"guest","/customer/fraud/status")["holds"]==[]
    monkeypatch.setenv("SWAD_FRAUD_MONITORING","false")
    call(f,"customer","/customer/orders",{**cart(f),"payment":"cod","idempotency":"fraud-hold-block"},409)
    assert order(f,"fraud-hold-first")["id"]==first["id"]
    command(f,"customer","cancelOrder",first["id"])
    c=call(f,"admin",A+f"/holds/{hid}/release",dict(expected_version=h["version"],reason="Review completed and hold lifted"))
    assert not c["holds"][0]["active"]
    order(f,"fraud-hold-after-release")

def test_restaurant_hold_scope_and_expiry(fixture):
    f=fixture;rid=f[3]["id"]
    c=hold(f,confirm(f,manual(f,"restaurant",rid)),"checkout")
    assert call(f,"otherpartner","/partner/fraud/status")["holds"]==[]
    assert call(f,"partner","/partner/fraud/status")["holds"][0]["restaurantId"]==rid
    call(f,"customer","/customer/orders",{**cart(f),"payment":"cod","idempotency":"fraud-restaurant-block"},409)
    with db.transaction(True) as tx:tx.execute("UPDATE fraud_holds SET created_at=?,expires_at=? WHERE id=?",(db.now()-10000,db.now()-1,c["holds"][0]["id"]))
    assert call(f,"partner","/partner/fraud/status")["holds"]==[]
    order(f,"fraud-restaurant-expired")
    rules.expire()
    assert any(e["action"]=="hold_expired" for e in call(f,"admin",A+f"/cases/{c['id']}")["events"])

def test_order_and_cancellation_observations(fixture):
    f=fixture
    for i in range(6):
        o=order(f,"fraud-velocity-"+str(i))
        if i<4:command(f,"customer","cancelOrder",o["id"])
    cs=list_rule(f,"checkout_velocity");assert len(cs)==1 and cs[0]["evidenceCount"]==2
    assert len(list_rule(f,"customer_cancellations"))==1
    assert call(f,"customer","/customer/fraud/status")["holds"]==[]
    c=confirm(f,cs[0])
    order(f,"fraud-velocity-extra")
    c=call(f,"admin",A+f"/cases/{c['id']}")
    assert c["status"]=="open" and c["evidenceCount"]==3 and any(e["action"]=="reopened_new_evidence" for e in c["events"])

def test_failed_signin_and_redacted_registration(fixture):
    f=fixture;c,u,_,_,_=f
    for _ in range(5):
        resp=c.post("/api/v1/auth/login",json=dict(email=u["customer"]["email"],password="InvalidPassword123",role="customer"))
        assert resp.status_code==401,resp.text
    cases=list_rule(f,"failed_sign_in");assert len(cases)==1
    assert "InvalidPassword" not in str(call(f,"admin",A+f"/cases/{cases[0]['id']}"))
    with db.transaction(True) as tx:
        for name in ("customer","guest","stranger","rider","partner"):
            rules.signup(tx,u[name],SimpleNamespace(client=SimpleNamespace(host="192.0.2.1")))
        assert db.one(tx,"SELECT count(*) n FROM fraud_signup_buckets")["n"]==5
        assert "192.0.2.1" not in str(db.rows(tx,"SELECT * FROM fraud_signup_buckets"))
    assert len(list_rule(f,"signup_cluster"))==1

def test_rider_hold_does_not_interrupt_delivery_and_handover(fixture):
    f=fixture;ready_rider(f);oid=job(f,"fraud-rider-current")
    c=hold(f,confirm(f,manual(f,"user",f[1]["rider"]["id"])),"new_delivery")
    command(f,"rider","step",oid,"atRest")
    command(f,"partner","moveOrder",oid,"ready")
    command(f,"rider","step",oid,"picked")
    command(f,"rider","step",oid,"atCust")
    code=call(f,"customer",f"/customer/orders/{oid}")["handoverCode"]
    wrong="0000" if code!="0000" else "1111"
    for _ in range(5):command(f,"rider","deliver",oid,wrong,status=409)
    assert len(list_rule(f,"handover_failures"))==1
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET code_retry_at=0 WHERE id=?",(oid,))
    command(f,"rider","deliver",oid,code)
    new=order(f,"fraud-rider-next")["id"]
    command(f,"partner","acceptOrder",new,15)
    command(f,"rider","accept",new,status=409)
    command(f,"admin","assignRider",new,f[1]["rider"]["id"],status=409)

def test_gps_redaction_cash_and_payout_rules(fixture):
    f=fixture;ready_rider(f);oid=job(f,"fraud-gps-order");uid=f[1]["rider"]["id"]
    with db.transaction(True) as tx:
        o=db.one(tx,"SELECT * FROM orders WHERE id=?",(oid,))
        t=db.now()
        prev=dict(rider_id=uid,lat=16.51,lng=80.64,accuracy=10,recorded_at=t-10000,observed_at=t-10000)
        rules.location_sample(tx,SimpleNamespace(lat=16.65,lng=80.64,accuracy=10),o,prev,t,t)
        rules.location_sample(tx,SimpleNamespace(lat=16.65,lng=80.64,accuracy=250),o,prev,t,t)
        rules.batch_created(tx,123,"rider",uid,3000000)
        # Exact normalized receipt references, never the reference in fraud evidence.
        tx.execute("INSERT INTO cash_deposits(rider_id,amount_paise,reference,request_key,created_at) VALUES(?,?,?,?,?)",(uid,100,"PRIVATE-TEST-REF","fraud-cash-previous",t))
        rules.cash_receipt(tx,uid,999,"private-test-ref")
    gps=list_rule(f,"gps_jump")[0]
    signals=call(f,"admin",A+f"/cases/{gps['id']}")["signals"]
    assert len(signals)==1 and "lat" not in signals[0]["evidence"] and "lng" not in signals[0]["evidence"]
    cash=list_rule(f,"cash_reference_reuse")[0]
    assert "PRIVATE-TEST-REF" not in str(call(f,"admin",A+f"/cases/{cash['id']}"))
    assert len(list_rule(f,"large_payout"))==1
    hold(f,confirm(f,manual(f,"user",uid,"fraud-rider-payout-1")),"payout")
    with db.transaction() as tx:assert rules.payout_held(tx,"rider",uid)

from tests.test_payment_production import gateway,create as create_payment
from tests.test_payouts import sim,rider_batch,beneficiary,submit,details,due,receipt
from app.connected import payouts

def test_online_capture_reconciliation_not_blocked(fixture,gateway):
    f=fixture;uid=f[1]["customer"]["id"]
    pay=create_payment(f)
    hold(f,confirm(f,manual(f,"user",uid)),"checkout")
    # Existing payment checkout is recoverable; a new basket is blocked before provider call.
    assert create_payment(f)["id"]==pay["id"]
    fresh={**cart(f,qty=3),"payment":"online","idempotency":"fraud-online-new"}
    create_payment(f,fresh,409)
    assert gateway.posts==["/orders"]
    gateway.set_payment()
    result=call(f,"customer","/customer/payments/"+pay["id"]+"/reconcile",{})
    assert result["status"]=="completed" and result["orderId"]

def test_provider_creation_uncertainty_logged(fixture,gateway):
    f=fixture;gateway.create_timeout=True
    create_payment(f,status=502)
    cs=list_rule(f,"provider_exception")
    assert len(cs)==1
    assert call(f,"admin",A+f"/cases/{cs[0]['id']}")["signals"][0]["evidence"]=={"condition":"creation_review"}

def test_payout_hold_queued_and_provider_receipt(sim):
    f=sim;rid,b=rider_batch(f);beneficiary(f,"rider",rid)
    a=submit(f,b)
    c=hold(f,confirm(f,manual(f,"user",rid)),"payout")
    # No provider send occurs while an unsent attempt is held.
    assert payouts.claim() is None
    x=details(f,a);assert x["state"]=="blocked" and x["sendCount"]==0
    submit(f,b,a["id"],409)
    call(f,"admin",A+f"/holds/{c['holds'][0]['id']}/release",dict(expected_version=c["version"],reason="Verified clearance before retry"))
    next_attempt=submit(f,b,a["id"])
    claimed=payouts.claim();assert claimed and claimed["id"]==next_attempt["id"]
    # A hold applied after the provider call has begun cannot discard verified receipt.
    c=hold(f,confirm(f,manual(f,"user",rid,"fraud-payout-second")),"payout")
    payouts.observe(claimed,receipt(claimed))
    assert details(f,next_attempt)["state"]=="processed"
    assert call(f,"rider","/rider/finance/summary")["paidBatchPaise"]==b["amountPaise"]

def test_report_pagination_and_monitoring_disabled(fixture,monkeypatch):
    f=fixture;monkeypatch.setenv("SWAD_FRAUD_MONITORING","false")
    for i in range(3):
        call(f,"customer","/customer/fraud/reports",dict(category="other",message="Concern about repeated suspicious contact",request_key="fraud-report-pagination-"+str(i)),201)
    p=call(f,"customer","/customer/fraud/reports",limit=2);assert len(p["items"])==2 and p["nextCursor"]
    q=call(f,"customer","/customer/fraud/reports",limit=2,cursor=p["nextCursor"]);assert len(q["items"])==1
    metrics=call(f,"admin",A+"/dashboard",days=30)
    assert metrics["monitoringEnabled"] is False and metrics["counts"]["open"]==3
    assert len(list_rule(f,"user_report"))==3

def test_dual_control_in_staging(fixture,monkeypatch):
    f=fixture;uid=f[1]["customer"]["id"]
    c=confirm(f,manual(f,"user",uid))
    from app.connected.security import create_user,session
    with db.transaction(True) as tx:
        second=create_user(tx,"second@fraud.test","Second Reviewer","TestPassword123","admin")
        f[2]["second"]={"Authorization":"Bearer "+session(tx,second)["access_token"]}
    monkeypatch.setenv("SWAD_ENVIRONMENT","staging")
    data=dict(expected_version=c["version"],scope="promotion",hours=2,reason="Verified independent safety review",confirmation="TEMPORARY SAFETY HOLD")
    call(f,"admin",A+f"/cases/{c['id']}/holds",data,409)
    c=call(f,"second",A+f"/cases/{c['id']}/holds",data,201)
    assert c["holds"][0]["active"]

def test_promotion_and_rating_controls(fixture):
    from tests.test_growth import campaign,data as growth_data,order as growth_order,finish
    f=fixture;uid=f[1]["customer"]["id"]
    call(f,"admin","/admin/growth/campaigns",campaign("FRAUD20",per_customer_limit=10,budget=500),201)
    d=growth_data(f,coupon="FRAUD20")
    orders=[growth_order(f,d,idem=f"fraud-promo-{i}") for i in range(4)]
    assert len(list_rule(f,"promotion_velocity"))==1
    hold(f,confirm(f,manual(f,"user",uid)),"promotion")
    growth_order(f,d,idem="fraud-promo-blocked",status=409)
    post=order(f,"fraud-promo-ordinary") # unrelated, undiscounted checkout permitted
    for o in orders:
        finish(f,o["id"])
        command(f,"customer","rateOrder",o["id"],5,5,"Good")
    assert len(list_rule(f,"review_cluster"))==1
    finish(f,post["id"])
    hold(f,confirm(f,manual(f,"user",uid,"fraud-rating-0001")),"rating")
    command(f,"customer","rateOrder",post["id"],5,5,"Good",status=409)

def test_refund_signal_and_discretionary_hold(fixture,gateway):
    f=fixture;p=create_payment(f);gateway.set_payment(amount_refunded=0)
    oid=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})["orderId"]
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET status='delivered',delivered_at=? WHERE id=?",(db.now(),oid))
    claim=dict(kind="missing_item",reason="One ordered item missing",line_index=0,quantity=1,request_key="fraud-missing-item-01")
    v=call(f,"customer",f"/customer/operations/orders/{oid}/cases",claim,201)
    base=f"/admin/order-resolution/cases/{v['id']}"
    approved=call(f,"admin",base+"/review",dict(decision="approve_partial",note="Verified claim",amount_paise=1000))
    assert approved["refund"]["status"]=="approved"
    hold(f,confirm(f,manual(f,"user",f[1]["customer"]["id"])),"discretionary_refund")
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"},409)
    assert gateway.posts==["/orders"]
    for i in range(2):
        o=order(f,"fraud-claim-order-"+str(i))
        with db.transaction(True) as tx:tx.execute("UPDATE orders SET status='delivered',delivered_at=? WHERE id=?",(db.now(),o["id"]))
        call(f,"customer",f"/customer/operations/orders/{o['id']}/cases",{**claim,"request_key":"fraud-claim-extra-"+str(i)},201)
    assert len(list_rule(f,"refund_velocity"))==1

def test_rejection_signal_never_automatically_stops_restaurant(fixture):
    f=fixture
    for i in range(5):
        o=order(f,"fraud-reject-"+str(i))
        command(f,"partner","rejectOrder",o["id"],"Kitchen temporarily at capacity")
    assert len(list_rule(f,"restaurant_rejections"))==1
    assert call(f,"partner","/partner/fraud/status")["holds"]==[]
    order(f,"fraud-restaurant-still-available")
