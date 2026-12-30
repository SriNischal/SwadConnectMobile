"""Isolated PostgreSQL, simulated Twilio and Razorpay only."""
from fastapi import HTTPException
from app.connected import db,providers
from tests.test_phase3 import fixture,call,cart
from tests.test_auth_recovery import auth,API,PHONE,CODE
from tests.test_payment_production import gateway,create
from tests.test_partner_ops import command
from tests.test_rider_ops import ready_rider,job

def test_guest_preferences_and_privacy(fixture):
    f=fixture;c=f[0]
    res=c.get(API+"/public/catalogue",params={"city":"Vijayawada","q":"Kitchen","limit":1})
    assert res.status_code==200,res.text
    r=res.json()["items"][0]
    assert r["name"]=="Kitchen" and r["menu"][0]["name"]=="Paneer bowl"
    assert "owner" not in r and "phone" not in r
    assert not c.get(API+"/public/catalogue",params={"city":"Other city"}).json()["items"]
    assert c.get(API+"/customer/account/preferences").status_code==401
    assert call(f,"customer","/customer/account/preferences")["orders"]
    v=call(f,"customer","/customer/account/preferences",{"orders":False,"promotions":True,"security":True})
    assert v["promotions"] and not v["orders"]
    with db.transaction(True) as tx:
        uid=f[1]["customer"]["id"]
        db.notify(tx,uid,"Order test","Order preference test",preference=("notifications","orders"))
        assert db.one(tx,"SELECT count(*) n FROM notifications WHERE user_id=?",(uid,))["n"]>0
    assert "blockers" in call(f,"customer","/customer/account/privacy-status")

def test_mobile_only_registration_refresh_and_reuse(auth):
    c,_=auth
    headers={"X-Swad-Session":"rotate-v1"}
    a=c.post(API+"/auth/customer-registration/start",json={"phone":PHONE})
    assert a.status_code==200,a.text
    b=c.post(API+"/auth/customer-registration/verify",headers=headers,json={"challenge_id":a.json()["challenge_id"],"code":CODE,"name":"Mobile guest"})
    assert b.status_code==201,b.text
    v=b.json();assert v["user"]["phoneOnly"] and v["user"]["email"]==""
    old={"Authorization":"Bearer "+v["access_token"]}
    assert c.get(API+"/auth/me",headers=old).status_code==200
    old_refresh=v["refresh_token"]
    r=c.post(API+"/auth/customer-session/refresh",json={"refresh_token":old_refresh})
    assert r.status_code==200,r.text
    n=r.json()
    assert c.get(API+"/auth/me",headers=old).status_code==401
    new={"Authorization":"Bearer "+n["access_token"]}
    assert c.get(API+"/auth/me",headers=new).status_code==200
    assert c.post(API+"/auth/customer-session/refresh",json={"refresh_token":old_refresh}).status_code==401
    assert c.get(API+"/auth/me",headers=new).status_code==401
    assert c.post(API+"/auth/customer-session/refresh",json={"refresh_token":n["refresh_token"]}).status_code==401
    with db.transaction(True) as tx:
        tx.execute("UPDATE otp_challenges SET created_at=created_at-61000")
    a=c.post(API+"/auth/otp/start",json={"role":"customer","purpose":"login","phone":PHONE})
    assert a.status_code==200,a.text
    b=c.post(API+"/auth/otp/verify",headers=headers,json={"challenge_id":a.json()["challenge_id"],"code":CODE})
    assert b.status_code==200,b.text
    assert b.json()["user"]["phoneOnly"]
    assert c.post(API+"/auth/customer-session/revoke",json={"refresh_token":b.json()["refresh_token"]}).status_code==200
    assert c.get(API+"/auth/me",headers={"Authorization":"Bearer "+b.json()["access_token"]}).status_code==401

def test_reviewed_cancellation(fixture):
    f=fixture;ready_rider(f);oid=job(f)
    root=f"/customer/operations/orders/{oid}/cases"
    claim={"kind":"cancellation","reason":"Changed my delivery plans","request_key":"cancellation-review-001"}
    v=call(f,"customer",root,claim,201)
    assert call(f,"customer",root,claim,201)["id"]==v["id"]
    call(f,"stranger",root,claim,404)
    path=f"/admin/order-resolution/cases/{v['id']}/review"
    call(f,"customer",path,{"decision":"cancel","note":"Checked restaurant"},403)
    call(f,"admin",path,{"decision":"cancel","note":"Checked restaurant"},409)
    assert call(f,"admin",path,{"decision":"cancel","note":"Confirmed no pickup","no_pickup_confirmed":True})["status"]=="cancelled"
    assert call(f,"customer",f"/customer/operations/orders/{oid}")["status"]=="cancelled"

def test_partial_refund_submit_and_reconcile(fixture,gateway,monkeypatch):
    f=fixture;p=create(f);gateway.set_payment(amount_refunded=0)
    result=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})
    assert result["status"]=="completed";oid=result["orderId"]
    # Synthetic delivered-order state in this disposable test schema.
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET status='delivered',delivered_at=? WHERE id=?",(db.now(),oid))
    root=f"/customer/operations/orders/{oid}/cases"
    claim={"kind":"missing_item","reason":"One ordered item missing","line_index":0,"quantity":1,"request_key":"missing-item-test-0001"}
    v=call(f,"customer",root,claim,201)
    assert v["maximumPaise"]>0
    call(f,"stranger",f"/customer/operations/cases/{v['id']}",status=404)
    call(f,"customer",root,{**claim,"request_key":"missing-item-test-0002","quantity":2},409)
    base=f"/admin/order-resolution/cases/{v['id']}"
    amount=min(1000,v["maximumPaise"])
    call(f,"admin",base+"/review",{"decision":"approve_partial","note":"Verified claim","amount_paise":v["maximumPaise"]+1},409)
    approved=call(f,"admin",base+"/review",{"decision":"approve_partial","note":"Verified claim","amount_paise":amount})
    assert approved["refund"]["status"]=="approved" and len(gateway.posts)==1
    posts=[]
    def mock(path,data=None):
        if path=="/payments/pay_fixture/refund":
            posts.append(data);gateway.refunds=[dict(id="rfnd_partial",payment_id="pay_fixture",amount=data["amount"],currency="INR",status="processed",receipt=data["receipt"])]
            gateway.payment["amount_refunded"]=amount
            raise HTTPException(502,"Synthetic timeout after provider accepted")
        return gateway(path,data)
    monkeypatch.setattr(providers,"razorpay",mock)
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"},502)
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"},409)
    assert len(posts)==1
    outcome=call(f,"admin",base+"/refund/reconcile",{})
    assert outcome["refund"]["status"]=="processed"
    assert len(posts)==1
    assert call(f,"customer",f"/customer/operations/cases/{v['id']}")["refund"]["status"]=="processed"
    assert [e["state"] for e in outcome["timeline"]]==["request_received","approved","refund_submitting","refund_review","refund_processed"]
    assert call(f,"customer",f"/customer/operations/orders/{oid}")["partialRefunds"]["processedPaise"]==amount
    call(f,"admin",base+"/refund/withdraw",{"note":"Cannot withdraw sent payment"},409)


def test_withdraw_approved_only_and_privacy(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment(amount_refunded=0)
    oid=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})["orderId"]
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET status='delivered',delivered_at=? WHERE id=?",(db.now(),oid))
    claim={"kind":"wrong_item","reason":"Wrong dish in delivery","line_index":0,"quantity":1,"request_key":"withdraw-item-test-001"}
    v=call(f,"customer",f"/customer/operations/orders/{oid}/cases",claim,201)
    base=f"/admin/order-resolution/cases/{v['id']}"
    call(f,"admin",base+"/review",{"decision":"approve_partial","note":"Reviewed initially","amount_paise":100})
    assert "Unresolved item claims/refunds" in call(f,"customer","/customer/account/privacy-status")["blockers"]
    x=call(f,"admin",base+"/refund/withdraw",{"note":"Resolved by replacement before refund"})
    assert x["refund"]["status"]=="withdrawn" and x["status"]=="closed_no_refund"
    assert len(gateway.posts)==1
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"},409)
    assert "Unresolved item claims/refunds" not in call(f,"customer","/customer/account/privacy-status")["blockers"]
