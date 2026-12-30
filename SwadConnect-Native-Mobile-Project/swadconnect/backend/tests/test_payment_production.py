"""Real PostgreSQL, simulated Razorpay; no live network or money movement."""
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from app.connected import db, providers, payment_worker
from tests.test_phase3 import fixture, cart, call

SECRET="fixture-api-secret"
HOOK="fixture-webhook-secret"

@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv("SWAD_PAYMENT_MODE","test")
    monkeypatch.setenv("SWAD_ENVIRONMENT","local")
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_test_fixture")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET",SECRET)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET",HOOK)
    monkeypatch.setenv("SWAD_PAYMENT_PUBLIC_ORIGIN","https://pay.example.test")
    class Gateway:
        def __init__(self):
            self.order=None;self.payment=None;self.refunds=[];self.posts=[];self.create_timeout=False;self.refund_timeout=False
        def __call__(self,path,data=None):
            if path=="/orders":
                self.posts.append(path)
                assert data["partial_payment"] is False
                self.order={"id":"order_fixture","receipt":data["receipt"],"amount":data["amount"],"currency":"INR","status":"created"}
                if self.create_timeout:raise HTTPException(502,"Test network timeout")
                return self.order
            if path=="/orders/order_fixture":return self.order
            if path=="/orders/order_fixture/payments":return {"items":[self.payment] if self.payment else []}
            if path=="/payments/pay_fixture":return self.payment
            if path=="/payments/pay_fixture/refunds?count=100":return {"items":self.refunds}
            if path=="/payments/pay_fixture/refunds/rfnd_fixture":return self.refunds[0]
            if path=="/payments/pay_fixture/refund":
                self.posts.append(path)
                self.refunds=[dict(id="rfnd_fixture",payment_id="pay_fixture",amount=data["amount"],currency="INR",status="pending")]
                if self.refund_timeout:raise HTTPException(502,"Test network timeout")
                return self.refunds[0]
            raise AssertionError(path)
        def set_payment(self,state="captured",**override):
            self.payment={"id":"pay_fixture","order_id":"order_fixture","amount":self.order["amount"],"currency":"INR","status":state,**override}
            self.order["status"]="paid" if state=="captured" else "attempted"
    g=Gateway()
    monkeypatch.setattr(providers,"razorpay",g)
    return g

def create(f,body=None,status=201):
    body=body or {**cart(f),"payment":"online","idempotency":"payment-fixture"}
    return call(f,"customer","/customer/payments/intents",body,status)

def status(f,p):
    return call(f,"customer","/customer/payments/"+p["id"])

def signature():
    return {"razorpay_order_id":"order_fixture","razorpay_payment_id":"pay_fixture",
            "razorpay_signature":hmac.new(SECRET.encode(),b"order_fixture|pay_fixture",hashlib.sha256).hexdigest()}

def webhook(f,kind,entity,bad=False):
    key="refund" if kind.startswith("refund.") else "payment"
    raw=json.dumps({"event":kind,"payload":{key:{"entity":entity}}},sort_keys=True).encode()
    digest=hmac.new(HOOK.encode(),raw,hashlib.sha256).hexdigest()
    return f[0].post("/api/v1/payments/webhook",content=raw,headers={"x-razorpay-signature":"0"*64 if bad else digest})

def test_modes_fail_closed(monkeypatch):
    monkeypatch.setenv("SWAD_ENVIRONMENT","local")
    monkeypatch.setenv("SWAD_PAYMENT_MODE","test")
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_test_fixture")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET",SECRET)
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET",raising=False)
    assert not providers.razorpay_enabled()
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET",SECRET)
    assert not providers.razorpay_enabled()
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET",HOOK)
    assert providers.razorpay_mode()=="test"
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_live_fixture")
    assert not providers.razorpay_enabled()
    monkeypatch.setenv("SWAD_PAYMENT_MODE","live")
    monkeypatch.setenv("SWAD_ALLOW_LIVE_PAYMENTS","true")
    assert not providers.razorpay_enabled()
    monkeypatch.setenv("SWAD_ENVIRONMENT","production")
    assert providers.razorpay_mode()=="live"
    assert not providers.payment_mode_matches("test")
    assert not providers.payment_mode_matches("legacy")
    monkeypatch.setenv("SWAD_ALLOW_LIVE_PAYMENTS","false")
    assert not providers.razorpay_enabled()

def test_retry_and_alias(fixture,gateway):
    f=fixture;p=create(f)
    assert p["providerMode"]=="test"
    assert create(f)["id"]==p["id"]
    new={**cart(f),"payment":"online","idempotency":"different-nonce"}
    assert create(f,new)["id"]==p["id"]
    assert gateway.posts==["/orders"]
    call(f,"customer","/customer/orders",{**new,"payment":"cod"},409)
    gateway.set_payment("authorized")
    r=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})
    assert r["status"]=="pending" and not r["canCheckout"]
    gateway.set_payment()
    result=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})
    assert result["status"]=="completed"
    assert create(f,new)["orderId"]==result["orderId"]
    call(f,"guest","/customer/payments/"+p["id"],status=404)

def test_bad_signature_wrong_amount_and_mode(fixture,gateway,monkeypatch):
    f=fixture;p=create(f);pid=p["id"]
    gateway.set_payment(amount=gateway.order["amount"]+100)
    call(f,"customer",f"/customer/payments/{pid}/verify",{**signature(),"razorpay_signature":"0"*64},400)
    call(f,"customer",f"/customer/payments/{pid}/verify",signature(),409)
    assert status(f,p)["status"]=="pending"
    monkeypatch.setenv("SWAD_ENVIRONMENT","production")
    monkeypatch.setenv("SWAD_PAYMENT_MODE","live")
    monkeypatch.setenv("SWAD_ALLOW_LIVE_PAYMENTS","true")
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_live_fixture")
    gateway.set_payment()
    call(f,"customer",f"/customer/payments/{pid}/verify",signature(),409)
    assert status(f,p)["status"]=="pending"

def test_durable_webhooks_and_out_of_order(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment("failed")
    assert webhook(f,"payment.failed",gateway.payment,bad=True).status_code==401
    assert webhook(f,"payment.failed",gateway.payment).status_code==200
    assert payment_worker.run_once()
    assert status(f,p)["status"]=="pending"
    gateway.set_payment()
    assert webhook(f,"payment.captured",gateway.payment).status_code==200
    assert webhook(f,"payment.captured",gateway.payment).status_code==200
    assert webhook(f,"order.paid",gateway.payment).status_code==200
    # ACK is durable; provider processing runs independently of webhook delivery.
    assert status(f,p)["status"]=="pending"
    assert payment_worker.run_once() and payment_worker.run_once() and not payment_worker.run_once()
    assert status(f,p)["status"]=="completed"
    assert call(f,"admin","/admin/payments/inbox/status")["counts"]==[{"provider_mode":"test","status":"done","count":3}]
    call(f,"customer","/admin/payments/inbox/status",status=403)
    with db.transaction() as tx:
        assert db.one(tx,"SELECT count(*) n FROM orders")["n"]==1

def test_worker_recovers_missing_callback(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment()
    t=db.now()+120_000
    assert payment_worker.reconcile_due(t)
    assert status(f,p)["status"]=="completed"
    assert not payment_worker.reconcile_due(t)
    assert gateway.posts==["/orders"]

def test_uncertain_create_can_link_verified_receipt(fixture,gateway):
    f=fixture;gateway.create_timeout=True;create(f,status=502)
    p=call(f,"customer","/customer/payments")[0]
    assert p["status"]=="creation_review" and gateway.posts==["/orders"]
    create(f,status=409)
    call(f,"customer","/admin/payments/"+p["id"]+"/attach-order",{"gatewayOrderId":"order_fixture"},403)
    gateway.order["receipt"]="unrelated"
    call(f,"admin","/admin/payments/"+p["id"]+"/attach-order",{"gatewayOrderId":"order_fixture"},409)
    gateway.order["receipt"]=p["id"]
    r=call(f,"admin","/admin/payments/"+p["id"]+"/attach-order",{"gatewayOrderId":"order_fixture"})
    assert r["status"]=="pending" and gateway.posts==["/orders"]

def test_early_webhook_recovers_order_after_create_timeout(fixture,gateway):
    f=fixture;gateway.create_timeout=True;create(f,status=502)
    p=call(f,"customer","/customer/payments")[0]
    gateway.set_payment()
    assert webhook(f,"payment.captured",gateway.payment).status_code==200
    assert payment_worker.run_once()
    assert status(f,p)["status"]=="completed"

def test_refund_timeout_recovers_without_resending(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment()
    pid=p["id"]
    result=call(f,"customer",f"/customer/payments/{pid}/verify",signature())
    call(f,"customer","/customer/actions/cancelOrder",{"args":[result["orderId"]]})
    gateway.refund_timeout=True
    call(f,"admin",f"/admin/payments/{pid}/refund",{"reason":"Cancelled food order"},502)
    assert status(f,p)["status"]=="refund_review"
    call(f,"admin",f"/admin/payments/{pid}/refund",{"reason":"Duplicate refund attempt"},409)
    assert gateway.posts==["/orders","/payments/pay_fixture/refund"]
    # Signed payload claims processed, canonical API still pending.
    assert webhook(f,"refund.processed",{**gateway.refunds[0],"status":"processed"}).status_code==200
    assert payment_worker.run_once()
    assert status(f,p)["status"]=="refund_pending"
    gateway.refunds[0]["status"]="processed"
    assert call(f,"admin",f"/admin/payments/{pid}/reconcile",{})["status"]=="refunded"
    assert gateway.posts==["/orders","/payments/pay_fixture/refund"]
    # Delayed older refund event must not regress terminal state.
    assert webhook(f,"refund.created",{**gateway.refunds[0],"status":"pending"}).status_code==200
    assert payment_worker.run_once()
    assert status(f,p)["status"]=="refunded"

def test_existing_partial_refund_blocks_full(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment()
    oid=call(f,"customer",f"/customer/payments/{p['id']}/verify",signature())["orderId"]
    call(f,"customer","/customer/actions/cancelOrder",{"args":[oid]})
    gateway.refunds=[dict(id="rfnd_partial",payment_id="pay_fixture",amount=100,currency="INR",status="processed")]
    call(f,"admin",f"/admin/payments/{p['id']}/refund",{"reason":"Full refund requested"},409)
    assert gateway.posts==["/orders"]
    assert status(f,p)["status"]=="refund_review"

def test_mobile_ticket_scope_expiry_and_verification(fixture,gateway):
    f=fixture;p=create(f);pid=p["id"]
    assert f[0].get("/api/v1/payments/mobile-checkout").status_code==200
    call(f,"stranger",f"/customer/payments/{pid}/mobile-session",{},404)
    session=call(f,"customer",f"/customer/payments/{pid}/mobile-session",{})
    assert session["checkoutUrl"].startswith("https://pay.example.test/api/v1/payments/mobile-checkout#")
    ticket=session["checkoutUrl"].split("#")[1]
    assert len(ticket)==43
    with db.transaction() as tx:
        row=db.one(tx,"SELECT mobile_ticket_digest FROM payment_intents WHERE id=?",(pid,))
        assert row["mobile_ticket_digest"]==hashlib.sha256(ticket.encode()).hexdigest()
    config=f[0].post("/api/v1/payments/mobile-config",json={"ticket":ticket})
    assert config.status_code==200 and config.json()["canCheckout"]
    assert SECRET not in config.text and HOOK not in config.text and "customer" not in config.text
    gateway.set_payment()
    r=f[0].post("/api/v1/payments/mobile-verify",json={"ticket":ticket,**signature()})
    assert r.status_code==200 and r.json()=={"status":"completed"}
    with db.transaction(True) as tx:tx.execute("UPDATE payment_intents SET mobile_ticket_until=0 WHERE id=?",(pid,))
    assert f[0].post("/api/v1/payments/mobile-config",json={"ticket":ticket}).status_code==404

def test_concurrent_verify_one_order(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment()
    with ThreadPoolExecutor(max_workers=2) as pool:
        def verify(_):
            return f[0].post("/api/v1/customer/payments/"+p["id"]+"/verify",json=signature(),headers=f[2]["customer"]).status_code
        codes=list(pool.map(verify,range(2)))
    assert 200 in codes and set(codes)<={200,409}
    assert call(f,"customer",f"/customer/payments/{p['id']}/verify",signature())["status"]=="completed"
    with db.transaction() as tx:assert db.one(tx,"SELECT count(*) n FROM orders")["n"]==1

def test_live_order_paid_gate(fixture,gateway,monkeypatch):
    f=fixture
    monkeypatch.setenv("SWAD_ENVIRONMENT","production")
    monkeypatch.setenv("SWAD_PAYMENT_MODE","live")
    monkeypatch.setenv("SWAD_ALLOW_LIVE_PAYMENTS","true")
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_live_fixture")
    create(f,status=409)  # old clients must upgrade before live checkout
    p=create(f,{**cart(f),"payment":"online","idempotency":"live-payment","checkoutChannel":"web"});assert p["providerMode"]=="live"
    gateway.set_payment()
    gateway.order["status"]="attempted"
    call(f,"customer",f"/customer/payments/{p['id']}/verify",signature(),409)
    gateway.order["status"]="paid"
    assert call(f,"customer",f"/customer/payments/{p['id']}/verify",signature())["status"]=="completed"

def test_dead_event_retry_and_access(fixture,gateway):
    f=fixture;p=create(f);gateway.set_payment()
    assert webhook(f,"payment.captured",gateway.payment).status_code==200
    with db.transaction(True) as tx:tx.execute("UPDATE payment_webhook_inbox SET status='dead',attempts=12")
    events=call(f,"admin","/admin/payments/inbox/dead")
    assert len(events)==1
    path="/admin/payments/inbox/"+events[0]["event_id"]+"/retry"
    call(f,"customer",path,{},403)
    assert call(f,"admin",path,{})["queued"]
    assert payment_worker.run_once()
    assert status(f,p)["status"]=="completed"

def test_provider_refund_idempotency_header(monkeypatch):
    monkeypatch.setenv("SWAD_ENVIRONMENT","local")
    monkeypatch.setenv("SWAD_PAYMENT_MODE","test")
    monkeypatch.setenv("RAZORPAY_KEY_ID","rzp_test_fixture")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET",SECRET)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET",HOOK)
    headers=[]
    def http(url,method,data,header):
        headers.append(header)
        assert url=="https://api.razorpay.com/v1/payments/pay_fixture/refund" and method=="POST"
        return {"id":"rfnd_fixture"}
    monkeypatch.setattr(providers,"http_json",http)
    for _ in range(2):providers.razorpay("/payments/pay_fixture/refund",{"amount":100,"receipt":"intent-fixture"})
    assert headers[0]["X-Refund-Idempotency"]==headers[1]["X-Refund-Idempotency"]
    assert SECRET not in headers[0]["X-Refund-Idempotency"]

def test_authenticated_provider_probe(fixture,gateway,monkeypatch):
    f=fixture
    def probe(path,data=None):
        assert path=="/orders?count=1" and data is None
        return {"items":[{"id":"order_private"}]}
    monkeypatch.setattr(providers,"razorpay",probe)
    call(f,"customer","/admin/payments/provider-check",status=403)
    assert call(f,"admin","/admin/payments/provider-check")=={"mode":"test","reachable":True,"authenticated":True}
