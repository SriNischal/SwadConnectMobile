"""Razorpay Standard Checkout, captured-payment verification, reconciliation and full refunds.
No order is created from browser claims. Gateway verification is mandatory.
"""
import hashlib, json, re, uuid
from starlette.concurrency import run_in_threadpool
from fastapi import APIRouter, HTTPException, Request, Depends, Header
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .domain import *
from .security import actor
from .api import throttle
from . import providers

router=APIRouter(tags=["Payments"])
auth=[Depends(HTTPBearer(auto_error=False))]
VALID_IDS={"order":r"order_[A-Za-z0-9]{1,80}","pay":r"pay_[A-Za-z0-9]{1,80}","rfnd":r"rfnd_[A-Za-z0-9]{1,80}"}

def provider_id(value,kind):
    if not isinstance(value,str) or not re.fullmatch(VALID_IDS[kind],value):fail("Invalid payment provider reference")
    return value

def public_payment(p):
    return dict(id=p["id"],status=p["status"],amount=p["amount"],currency=p["currency"],
                gatewayOrderId=p["gateway_order_id"],orderId=p["order_id"],detail=p["detail"],
                createdAt=p["created_at"],refundId=p["refund_id"],refundStatus=p["refund_status"],providerMode=p["provider_mode"])

def intent(db,i,uid=None,lock=False):
    p=one(db,"SELECT * FROM payment_intents WHERE id=?"+(" FOR UPDATE" if lock else ""),(i,))
    if not p or uid is not None and p["customer_id"]!=uid:fail("Payment not found",404)
    return p

def require_mode(p):
    if not providers.payment_mode_matches(p["provider_mode"]):
        fail("Payment belongs to a different or unconfigured gateway environment. Contact support.",409)

def checkout_response(p):
    require_mode(p)
    return {**public_payment(p),"keyId":providers.env("RAZORPAY_KEY_ID")}

def provider_amount(entity,amount,currency="INR"):
    return type(entity.get("amount")) is int and entity["amount"]==amount and entity.get("currency")==currency

def provider_items(result):
    items=result.get("items")
    if not isinstance(items,list) or any(not isinstance(x,dict) for x in items) or result.get("count",len(items))!=len(items):
        fail("Incomplete payment provider response. Recheck later.",502)
    # Default Razorpay listing is limited. Refuse potentially truncated evidence.
    if len(items)>=100:fail("Too many provider records. Manual review required.",409)
    return items

@router.post("/customer/payments/intents",dependencies=auth,status_code=201)
def create_intent(body:dict,request:Request):
    throttle(request,"payment-intent",15)
    mode=providers.razorpay_mode()
    if not mode:fail("Online payments are not configured",503)
    if mode=="live":
        channel=body.get("checkoutChannel")
        if channel not in ("web","native-browser"):fail("Update SwadConnect before making a live payment",409)
        if channel=="native-browser" and not providers.payment_public_origin():fail("Secure mobile checkout is not configured",503)
        # Previous Capacitor builds send no channel. Do not let them open live WebView checkout.
        if request.headers.get("origin") in ("https://localhost","http://localhost","capacitor://localhost") and channel!="native-browser":
            fail("Use the secure mobile browser checkout",409)
    with transaction(True) as db:
        u=actor(db,request,"customer")
        idem=text(body.get("idempotency"),100,True)
        if body.get("payment")!="online":fail("Select online payment")
        if body.get("scheduledFor"):fail("Scheduled online checkout is not available",409)
        previous=one(db,"SELECT * FROM payment_intents WHERE customer_id=? AND idempotency=?",(u["id"],idem))
        if not previous:
            previous=one(db,"SELECT p.* FROM payment_checkout_aliases a JOIN payment_intents p ON p.id=a.payment_id WHERE a.customer_id=? AND a.idempotency=?",(u["id"],idem))
        # An already captured checkout remains recoverable even if its menu subsequently changes.
        if previous:
            require_mode(previous)
            if previous["gateway_payment_id"]:return checkout_response(previous)
        if one(db,"SELECT 1 FROM orders WHERE customer_id=? AND idempotency=?",(u["id"],idem)):fail("This checkout already has an order",409)
        r,a,lines,bill,km=price_quote(db,u,body)
        if money(body.get("expected_total"))!=money(bill["total"]):fail("Cart price changed. Refresh the quote.",409)
        # Persist only the allowed validated checkout fields; never card/bank/PIN data.
        data=dict(restaurant_id=r["public_id"],address_id=a["id"],lines=lines,
                  coupon=text(body.get("coupon") or "",30),tip=bill["tip"],donate=False,payment="online",
                  expected_total=bill["total"],idempotency=idem,note=text(body.get("note",""),500),
                  instructions=[text(x,100) for x in array(body.get("instructions",[]),10)])
        if bill.get("rewardPoints"):data["reward_points"]=bill["rewardPoints"]
        existing=previous
        if existing:
            if {k:v for k,v in load(existing["checkout_data"]).items() if k!="idempotency"}!={k:v for k,v in data.items() if k!="idempotency"}:fail("Checkout has changed. Start a new checkout.",409)
            if existing["gateway_order_id"]:return checkout_response(existing)
            fail("Order creation is awaiting reconciliation. Do not retry this payment.",409)
        fingerprint=hashlib.sha256(dump({k:v for k,v in data.items() if k!="idempotency"}).encode()).hexdigest()
        # Retry the same unpaid basket in any tab/device, even if the local nonce was lost.
        # A captured review must be resolved by support. A completed order is not blocked.
        active=one(db,"""SELECT * FROM payment_intents WHERE customer_id=? AND provider_mode=? AND fingerprint=?
            AND status IN ('creating','creation_review','pending','captured_review')
            ORDER BY created_at DESC LIMIT 1""",(u["id"],mode,fingerprint))
        if active:
            if active["gateway_order_id"] and active["status"]=="pending":
                db.execute("INSERT INTO payment_checkout_aliases(customer_id,idempotency,payment_id) VALUES(?,?,?)",(u["id"],idem,active["id"]))
                return checkout_response(active)
            fail("An identical payment needs review. Check online payment history.",409)
        from .fraud_rules import checkout_guard,payment_created
        checkout_guard(db,u["id"],r["id"],body)
        pid=uuid.uuid4().hex
        db.execute("INSERT INTO payment_intents(id,customer_id,idempotency,amount,checkout_data,status,created_at,updated_at,provider_mode,fingerprint) VALUES(?,?,?,?,?,'creating',?,?,?,?)",
                   (pid,u["id"],idem,money(bill["total"]),dump(data),now(),now(),mode,fingerprint))
        payment_created(db,u["id"],pid)
    # Do not hold a database transaction during external calls. A network timeout leaves a reviewable creation record.
    try:
        gateway=providers.razorpay("/orders",{"amount":money(bill["total"]),"currency":"INR","receipt":pid,"partial_payment":False,"notes":{"swad_intent":pid}})
        gid=provider_id(gateway.get("id"),"order")
        if not provider_amount(gateway,money(bill["total"])) or gateway.get("receipt",None if mode=="live" else pid)!=pid:fail("Provider order mismatch",502)
    except HTTPException:
        with transaction(True) as db:
            if db.execute("UPDATE payment_intents SET status='creation_review',detail='Provider order creation uncertain; reconcile dashboard before retry.',updated_at=? WHERE id=? AND status='creating'",(now(),pid)).rowcount:
                from .fraud_rules import payment_issue
                payment_issue(db,u["id"],pid,"creation_review")
        raise
    with transaction(True) as db:
        p=intent(db,pid,lock=True)
        if p["gateway_order_id"] and p["gateway_order_id"]!=gid:fail("Gateway order conflict. Contact support.",409)
        if not p["gateway_order_id"]:
            db.execute("UPDATE payment_intents SET gateway_order_id=?,status='pending',updated_at=?,next_reconcile_at=? WHERE id=?",(gid,now(),now()+60_000,pid))
        return checkout_response(intent(db,pid))

def finalize_capture(pid, payment):
    """Gateway payment object must have come from an authenticated server-to-server request."""
    payid=provider_id(payment.get("id"),"pay")
    if payment.get("status")!="captured":fail("Payment is not captured yet. Recheck payment status.",409)
    # Verify Razorpay order paid as well as capture in live mode.
    # The provider request occurs outside the order creation transaction.
    if providers.razorpay_mode()=="live":
        order=providers.razorpay("/orders/"+provider_id(payment.get("order_id"),"order"))
        if order.get("id")!=payment.get("order_id") or order.get("status")!="paid" or not provider_amount(order,payment.get("amount")):
            fail("Provider order is not confirmed paid",409)
    with transaction(True) as db:
        p=intent(db,pid,lock=True)
        require_mode(p)
        if payment.get("order_id")!=p["gateway_order_id"] or not provider_amount(payment,p["amount"],p["currency"]):fail("Payment does not match checkout",409)
        if p["gateway_payment_id"]:
            if p["gateway_payment_id"]!=payid:fail("Another payment is already associated; reconcile with provider",409)
            return public_payment(p)
        if p["status"] not in ("pending","creation_review"):fail("Checkout cannot accept a payment in its current state",409)
        if one(db,"SELECT id FROM payment_intents WHERE gateway_payment_id=?",(payid,)):fail("Payment already associated",409)
        db.execute("UPDATE payment_intents SET gateway_payment_id=?,status='captured_review',updated_at=? WHERE id=?",(payid,now(),pid))
        user=one(db,"SELECT * FROM users WHERE id=? AND blocked=0",(p["customer_id"],))
        db.execute("SAVEPOINT paid_order")
        try:
            if payment.get("amount_refunded",0)!=0:fail("Provider reports refunded funds",409)
            if not user:fail("Customer account unavailable",409)
            data=load(p["checkout_data"])
            oid=place(db,user,data,captured_intent=pid)
        except HTTPException:
            db.execute("ROLLBACK TO paid_order");db.execute("RELEASE paid_order")
            db.execute("UPDATE payment_intents SET detail='Payment captured but checkout is no longer valid. Admin must review or refund.',updated_at=? WHERE id=?",(now(),pid))
            from .fraud_rules import payment_issue
            payment_issue(db,p["customer_id"],pid,"captured_review")
            notify(db,p["customer_id"],"Payment needs review","Your payment was captured but an order could not be created. Contact support; do not pay again.")
        else:
            db.execute("RELEASE paid_order")
            db.execute("UPDATE payment_intents SET status='completed',order_id=?,updated_at=? WHERE id=?",(oid,now(),pid))
        return public_payment(intent(db,pid))

class VerifyPayment(BaseModel):
    razorpay_order_id:str=Field(max_length=100)
    razorpay_payment_id:str=Field(max_length=100)
    razorpay_signature:str=Field(max_length=100)

@router.post("/customer/payments/{payment_id}/verify",dependencies=auth)
def verify_payment(payment_id:str,body:VerifyPayment,request:Request):
    throttle(request,"payment-verify",30)
    with transaction() as db:
        u=actor(db,request,"customer");p=intent(db,payment_id,u["id"])
        require_mode(p)
        gid=p["gateway_order_id"]
    if not gid or body.razorpay_order_id!=gid or not providers.sign_valid((gid+"|"+body.razorpay_payment_id).encode(),body.razorpay_signature,providers.env("RAZORPAY_KEY_SECRET")):fail("Payment signature verification failed",400)
    pay=providers.razorpay("/payments/"+provider_id(body.razorpay_payment_id,"pay"))
    if pay.get("id")!=body.razorpay_payment_id:fail("Provider payment reference mismatch",502)
    return finalize_capture(payment_id,pay)

def reconcile_capture(p):
    require_mode(p)
    if p["gateway_payment_id"] or not p["gateway_order_id"]:return public_payment(p)
    gid=provider_id(p["gateway_order_id"],"order")
    # Query the same provider order. Do not open checkout while a payment is authorised
    # but not yet captured. A failure event alone never makes an order terminal.
    items=provider_items(providers.razorpay("/orders/"+gid+"/payments"))
    for item in items:
        provider_id(item.get("id"),"pay")
        if item.get("order_id")!=gid or not provider_amount(item,p["amount"],p["currency"]):
            fail("Provider payment mismatch. Manual review required.",409)
    captures=[v for v in items if v.get("status")=="captured"]
    if len(captures)>1:fail("Multiple captured payments require manual reconciliation",409)
    if captures:
        # Fetch the canonical payment rather than relying on a collection snapshot.
        x=providers.razorpay("/payments/"+captures[0]["id"])
        if x.get("id")!=captures[0]["id"]:fail("Payment reference mismatch",502)
        return finalize_capture(p["id"],x)
    can_checkout=all(v.get("status")=="failed" for v in items)
    if providers.razorpay_mode()=="live" and can_checkout:
        order=providers.razorpay("/orders/"+gid)
        can_checkout=(order.get("id")==gid and provider_amount(order,p["amount"],p["currency"])
                      and order.get("status") in ("created","attempted") and order.get("amount_paid")==0)
    return {**public_payment(p),"canCheckout":can_checkout}

@router.get("/customer/payments/{payment_id}",dependencies=auth)
def payment_status(payment_id:str,request:Request):
    with transaction() as db:
        u=actor(db,request,"customer")
        return public_payment(intent(db,payment_id,u["id"]))

@router.post("/customer/payments/{payment_id}/reconcile",dependencies=auth)
def reconcile_payment(payment_id:str,request:Request):
    throttle(request,"reconcile-payment",20)
    with transaction() as db:
        u=actor(db,request,"customer");p=intent(db,payment_id,u["id"])
    if not p["gateway_order_id"] and not p["gateway_payment_id"]:return public_payment(p)
    if p["status"] in ("refund_pending","refund_review","refund_submitting"):return reconcile_refund(p)
    return reconcile_capture(p)

@router.get("/customer/payments",dependencies=auth)
def customer_payments(request:Request):
    with transaction() as db:
        u=actor(db,request,"customer")
        return [public_payment(p) for p in rows(db,"SELECT * FROM payment_intents WHERE customer_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(u["id"],))]

@router.get("/admin/payments",dependencies=auth)
def admin_payments(request:Request):
    with transaction() as db:
        actor(db,request,"admin")
        return [public_payment(p) for p in rows(db,"SELECT * FROM payment_intents ORDER BY created_at DESC LIMIT 500")]

@router.post("/payments/webhook")
async def payment_webhook(request:Request):
    raw=await request.body()
    if len(raw)>262144:fail("Webhook too large",413)
    return await run_in_threadpool(handle_webhook,raw,request.headers.get("x-razorpay-signature"))

def handle_webhook(raw,signature):
    # Authenticate raw bytes before parsing. Persist only normalized references.
    mode=providers.razorpay_mode()
    if not mode:fail("Payment webhook unavailable",503)
    if not providers.sign_valid(raw,signature,providers.env("RAZORPAY_WEBHOOK_SECRET")):fail("Invalid webhook signature",401)
    try:
        event=json.loads(raw)
        if not isinstance(event,dict) or not isinstance(event.get("payload"),dict):raise ValueError()
        payload=event["payload"];kind=event.get("event")
        if not isinstance(kind,str):raise ValueError()
    except (ValueError,AttributeError,TypeError):fail("Invalid webhook",400)
    gid=payid=rid=None
    if kind in ("payment.captured","payment.authorized","payment.failed","order.paid"):
        entity=payload.get("payment")
        if not isinstance(entity,dict) or not isinstance(entity.get("entity"),dict):fail("Invalid webhook",400)
        entity=entity["entity"]
        # Some unrelated merchant payments have no Razorpay order.
        if not entity.get("order_id"):return {"received":True}
        gid=provider_id(entity.get("order_id"),"order")
        payid=provider_id(entity.get("id"),"pay")
    elif kind in ("refund.created","refund.processed","refund.failed"):
        entity=payload.get("refund")
        if not isinstance(entity,dict) or not isinstance(entity.get("entity"),dict):fail("Invalid webhook",400)
        entity=entity["entity"]
        rid=provider_id(entity.get("id"),"rfnd")
        payid=provider_id(entity.get("payment_id"),"pay")
    else:return {"received":True}
    event_id=hashlib.sha256(raw).hexdigest()
    from .task_worker import job_transaction
    with job_transaction() as db:
        db.execute("""INSERT INTO payment_webhook_inbox(event_id,provider_mode,kind,gateway_order_id,gateway_payment_id,refund_id,received_at,available_at)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING""",(event_id,mode,kind,gid,payid,rid,now(),now()))
    return {"received":True}

def attach_gateway_order(p,gid):
    """Recover an uncertain create using a server-fetched receipt, no new charge."""
    require_mode(p);gid=provider_id(gid,"order")
    gateway=providers.razorpay("/orders/"+gid)
    if gateway.get("id")!=gid or gateway.get("receipt")!=p["id"] or not provider_amount(gateway,p["amount"],p["currency"]):
        fail("Gateway order does not match this checkout receipt and amount",409)
    with transaction(True) as db:
        latest=intent(db,p["id"],lock=True)
        require_mode(latest)
        if latest["gateway_order_id"]==gid:return latest
        if latest["gateway_order_id"] or latest["status"] not in ("creating","creation_review"):
            fail("Gateway order already linked or checkout not recoverable",409)
        db.execute("UPDATE payment_intents SET gateway_order_id=?,status='pending',detail='',updated_at=?,next_reconcile_at=? WHERE id=?",(gid,now(),now(),p["id"]))
        return intent(db,p["id"])

class AttachGatewayOrder(BaseModel):
    gatewayOrderId:str=Field(min_length=7,max_length=100)

@router.post("/admin/payments/{payment_id}/attach-order",dependencies=auth)
def attach_order(payment_id:str,body:AttachGatewayOrder,request:Request):
    throttle(request,"payment-admin-attach",10)
    with transaction() as db:
        u=actor(db,request,"admin");p=intent(db,payment_id)
    attached=attach_gateway_order(p,body.gatewayOrderId)
    with transaction(True) as db:audit(db,u["id"],f"Verified gateway order linked to payment {payment_id}")
    return reconcile_capture(attached)

def update_refund(p,ref):
    require_mode(p)
    rid=provider_id(ref.get("id"),"rfnd")
    if ref.get("payment_id")!=p["gateway_payment_id"] or not provider_amount(ref,p["amount"],p["currency"]):
        fail("Refund reference or amount mismatch; manual review required",409)
    state=ref.get("status")
    if state not in ("processed","pending","failed"):fail("Unknown provider refund state",502)
    with transaction(True) as db:
        latest=intent(db,p["id"],lock=True)
        require_mode(latest)
        if latest["refund_id"] and latest["refund_id"]!=rid:fail("Another refund is already associated",409)
        if latest["status"]=="refunded" or (latest["refund_status"]=="failed" and state=="pending"):return public_payment(latest)
        # Never mark an active or delivered order as refunded automatically.
        if latest["order_id"]:
            o=one(db,"SELECT status FROM orders WHERE id=?",(latest["order_id"],))
            if not o or o["status"] not in ("cancelled","rejected"):
                fail("Refund observed for an active or delivered order; manual investigation required",409)
        new_status={"processed":"refunded","pending":"refund_pending","failed":"refund_review"}[state]
        changed=latest["status"]!=new_status or latest["refund_id"]!=rid
        db.execute("UPDATE payment_intents SET status=?,refund_id=?,refund_status=?,detail=?,updated_at=? WHERE id=?",
                   (new_status,rid,state,"Provider verified refund "+state,now(),p["id"]))
        if state=="processed" and latest["order_id"]:
            from .growth import reverse_rewards
            reverse_rewards(db,latest["order_id"],"Full refund",restore=True)
        if changed:notify(db,p["customer_id"],"Refund update","Your refund was processed by the payment provider." if state=="processed" else "Your refund is "+state+". Check payment history.")
        return public_payment(intent(db,p["id"]))

def reconcile_refund(p):
    require_mode(p)
    if not p["gateway_payment_id"]:return public_payment(p)
    payid=provider_id(p["gateway_payment_id"],"pay")
    if p["refund_id"]:
        ref=providers.razorpay("/payments/"+payid+"/refunds/"+provider_id(p["refund_id"],"rfnd"))
        if ref.get("id")!=p["refund_id"]:fail("Refund reference mismatch",502)
        return update_refund(p,ref)
    # No resend after a timeout. Check existing provider refunds instead.
    items=provider_items(providers.razorpay("/payments/"+payid+"/refunds?count=100"))
    if not items:return public_payment(p)
    if len(items)==1 and items[0].get("amount")==p["amount"]:
        return update_refund(p,items[0])
    fail("Partial or multiple refunds require manual review",409)

@router.post("/admin/payments/{payment_id}/reconcile",dependencies=auth)
def admin_reconcile(payment_id:str,request:Request):
    throttle(request,"payment-admin-reconcile",20)
    with transaction() as db:
        actor(db,request,"admin");p=intent(db,payment_id)
    if p["status"].startswith("refund") or p["status"]=="captured_review":
        return reconcile_refund(p)
    return reconcile_capture(p)

@router.get("/admin/payments/inbox/status",dependencies=auth)
def inbox_status(request:Request):
    with transaction() as db:
        actor(db,request,"admin")
        counts=[]
        for mode in ("live","test"):
            for state in ("dead","done","pending","running"):
                n=one(db,"SELECT count(*) count FROM (SELECT 1 FROM payment_webhook_inbox WHERE provider_mode=? AND status=? LIMIT 10001) q",(mode,state))["count"]
                if n:counts.append({"provider_mode":mode,"status":state,"count":n})
        return {"mode":providers.razorpay_mode(),"counts":counts}

class Refund(BaseModel):
    reason:str=Field(min_length=3,max_length=300)

@router.post("/admin/payments/{payment_id}/refund",dependencies=auth)
def refund_payment(payment_id:str,body:Refund,request:Request):
    """Full refunds only; explicit admin action after cancellation or captured-without-order."""
    throttle(request,"refund",8)
    with transaction(True) as db:
        u=actor(db,request,"admin");p=intent(db,payment_id,lock=True)
        require_mode(p)
        if one(db,"SELECT 1 FROM customer_partial_refunds WHERE payment_id=? AND status<>'withdrawn'",(p["id"],)):fail("Payment has item refund records; manual reconciliation required",409)
        if not p["gateway_payment_id"] or p["refund_id"] or p["status"] not in ("captured_review","refund_required","completed"):fail("Payment is not eligible for a new refund",409)
        if p["order_id"]:
            o=one(db,"SELECT status FROM orders WHERE id=?",(p["order_id"],))
            if o["status"] not in ("cancelled","rejected"):fail("Only cancelled or rejected orders are eligible for full refund",409)
        db.execute("UPDATE payment_intents SET status='refund_submitting',detail=?,updated_at=? WHERE id=?",(text(body.reason,300,True),now(),p["id"]))
        audit(db,u["id"],f"Full refund requested for payment {p['id']}")
    try:
        payid=provider_id(p["gateway_payment_id"],"pay")
        existing=provider_items(providers.razorpay("/payments/"+payid+"/refunds?count=100"))
        if existing:
            if len(existing)==1 and existing[0].get("amount")==p["amount"]:return update_refund(p,existing[0])
            fail("Existing partial or multiple refunds require review; no new refund submitted",409)
        payment=providers.razorpay("/payments/"+payid)
        if payment.get("id")!=payid or payment.get("status")!="captured" or not provider_amount(payment,p["amount"],p["currency"]) or payment.get("amount_refunded",0)!=0:
            fail("Provider payment is not eligible for a full refund",409)
        ref=providers.razorpay("/payments/"+payid+"/refund",{"amount":p["amount"],"notes":{"swad_intent":p["id"]},"receipt":p["id"]})
        rid=provider_id(ref.get("id"),"rfnd")
        if ref.get("amount")!=p["amount"] or ref.get("payment_id")!=p["gateway_payment_id"]:fail("Refund response mismatch",502)
    except HTTPException:
        with transaction(True) as db:db.execute("UPDATE payment_intents SET status='refund_review',detail='Refund submission uncertain. Check provider dashboard before any further action.',updated_at=? WHERE id=? AND status='refund_submitting'",(now(),p["id"]))
        raise
    return update_refund(p,ref)

# Native apps use a short-lived, intent-scoped checkout ticket in the browser URL
# fragment. No application bearer token, card data or user address crosses the bridge.
from fastapi.responses import HTMLResponse
from pathlib import Path
import secrets

class MobileTicket(BaseModel):
    ticket:str=Field(pattern=r"^[A-Za-z0-9_-]{43}$")

class MobileVerify(MobileTicket,VerifyPayment):
    pass

@router.post("/customer/payments/{payment_id}/mobile-session",dependencies=auth)
def mobile_session(payment_id:str,request:Request):
    throttle(request,"mobile-payment-session",12)
    origin=providers.payment_public_origin()
    if not origin:fail("Secure mobile browser checkout is not configured",503)
    with transaction() as db:
        u=actor(db,request,"customer");p=intent(db,payment_id,u["id"])
    checked=reconcile_capture(p)
    if checked.get("status")!="pending" or not checked.get("canCheckout"):
        return checked
    ticket=secrets.token_urlsafe(32)
    with transaction(True) as db:
        latest=intent(db,payment_id,u["id"],lock=True);require_mode(latest)
        if latest["status"]!="pending":return public_payment(latest)
        db.execute("UPDATE payment_intents SET mobile_ticket_digest=?,mobile_ticket_until=? WHERE id=?",
                   (hashlib.sha256(ticket.encode()).hexdigest(),now()+30*60_000,payment_id))
    return {**checked,"checkoutUrl":origin+"/api/v1/payments/mobile-checkout#"+ticket}

def mobile_intent(ticket):
    with transaction() as db:
        p=one(db,"SELECT * FROM payment_intents WHERE mobile_ticket_digest=? AND mobile_ticket_until>?",
              (hashlib.sha256(ticket.encode()).hexdigest(),now()))
        if not p:fail("Checkout session expired. Return to SwadConnect to check payment status.",404)
        require_mode(p)
        return p

@router.get("/payments/mobile-checkout",response_class=HTMLResponse,include_in_schema=False)
def mobile_page():
    if not providers.payment_public_origin() or not providers.razorpay_enabled():fail("Mobile checkout unavailable",503)
    return HTMLResponse(Path(__file__).with_name("mobile_checkout.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})

@router.post("/payments/mobile-config")
def mobile_config(body:MobileTicket,request:Request):
    throttle(request,"mobile-payment-config",20)
    p=mobile_intent(body.ticket)
    result=reconcile_capture(p)
    if result.get("status")!="pending" or not result.get("canCheckout"):return {"status":result["status"],"canCheckout":False}
    return {"status":"pending","canCheckout":True,"keyId":providers.env("RAZORPAY_KEY_ID"),
            "gatewayOrderId":p["gateway_order_id"],"currency":p["currency"],"amount":p["amount"],"providerMode":p["provider_mode"]}

@router.post("/payments/mobile-verify")
def mobile_verify(body:MobileVerify,request:Request):
    throttle(request,"mobile-payment-verify",20)
    p=mobile_intent(body.ticket);gid=p["gateway_order_id"]
    payid=provider_id(body.razorpay_payment_id,"pay")
    if not gid or gid!=body.razorpay_order_id or not providers.sign_valid((gid+"|"+payid).encode(),body.razorpay_signature,providers.env("RAZORPAY_KEY_SECRET")):
        fail("Payment signature verification failed",400)
    payment=providers.razorpay("/payments/"+payid)
    if payment.get("id")!=payid:fail("Payment reference mismatch",502)
    return {"status":finalize_capture(p["id"],payment)["status"]}

@router.get("/admin/payments/provider-check",dependencies=auth)
def provider_check(request:Request):
    throttle(request,"payment-provider-check",5)
    with transaction() as db:actor(db,request,"admin")
    mode=providers.razorpay_mode()
    if not mode:fail("Payment gateway configuration is incomplete or disabled",503)
    # Read-only credential probe. Never display the provider payload or keys.
    provider_items(providers.razorpay("/orders?count=1"))
    return {"mode":mode,"reachable":True,"authenticated":True}

@router.get("/admin/payments/inbox/dead",dependencies=auth)
def dead_events(request:Request):
    with transaction() as db:
        actor(db,request,"admin")
        return rows(db,"""SELECT event_id,provider_mode,kind,gateway_order_id,gateway_payment_id,refund_id,received_at,attempts,last_error
            FROM payment_webhook_inbox WHERE status='dead' ORDER BY received_at DESC,event_id LIMIT 50""")

@router.post("/admin/payments/inbox/{event_id}/retry",dependencies=auth)
def retry_event(event_id:str,request:Request):
    throttle(request,"payment-event-retry",10)
    if not re.fullmatch(r"[a-f0-9]{64}",event_id):fail("Invalid event reference",400)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        event=one(db,"SELECT * FROM payment_webhook_inbox WHERE event_id=? FOR UPDATE",(event_id,))
        if not event:fail("Event not found",404)
        if event["status"]!="dead" or event["provider_mode"]!=providers.razorpay_mode():fail("Only dead events in the active gateway environment can be retried",409)
        db.execute("UPDATE payment_webhook_inbox SET status='pending',attempts=0,lease_until=0,lease_token=NULL,available_at=?,last_error=NULL WHERE event_id=?",(now(),event_id))
        audit(db,u["id"],"Payment event queued for provider verification "+event_id)
    return {"queued":True}
