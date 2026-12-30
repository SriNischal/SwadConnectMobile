"""Payout accounting, no real money transfer; real isolated Postgres and simulated payment provider."""
from app.connected import db
from app.connected.validation import money
from tests.test_phase3 import fixture,call,cart
from tests.test_rider_ops import ready_rider,job
from tests.test_partner_ops import command
from tests.test_payment_production import gateway,create
from fastapi import HTTPException
from app.connected import providers
import uuid
A="/admin/finance"

def age(oid,rider=None):
    with db.transaction(True) as tx:
        tx.execute("UPDATE orders SET status='delivered',delivered_at=?,rider_id=coalesce(?,rider_id) WHERE id=?",(db.now()-49*3600000,rider,oid))
        return db.load(db.one(tx,"SELECT payload FROM orders WHERE id=?",(oid,))["payload"])

def preview(f,kind,pid):
    return call(f,"admin",A+"/preview",payee_type=kind,payee_id=pid)

def body(x):
    return dict(payee_type=x["payeeType"],payee_id=x["payeeId"],cutoff_at=x["cutoffAt"],expected_paise=x["amountPaise"],fingerprint=x["fingerprint"],request_key=uuid.uuid4().hex)

def approve(f,b):
    return call(f,"admin",A+f"/batches/{b['id']}/review",{"decision":"approve","note":"Reviewed statement and payee"})

def pay(f,b,ref="BANK-QA-10001"):
    return call(f,"admin",A+f"/batches/{b['id']}/record-transfer",{"amount_paise":b["amountPaise"],"transfer_reference":ref,"confirmation":"VERIFIED EXTERNAL TRANSFER"})

def test_cod_batch_lifecycle(fixture):
    f=fixture;rid=f[1]["rider"]["id"];rest=f[3]["id"]
    ready_rider(f);oid=job(f)
    p=age(oid,rid);total=money(p["bill"]["total"])
    assert preview(f,"restaurant",rest)["amountPaise"]==0
    assert preview(f,"rider",rid)["amountPaise"]==0
    call(f,"customer",A+"/preview",status=403,payee_type="restaurant",payee_id=rest)
    assert call(f,"admin",A+"/payees",payee_type="restaurant")["items"]
    assert call(f,"admin",A+"/cod-orders",rider_id=rid)["items"][0]["remainingPaise"]==total
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET cash=? WHERE user_id=?",(total,rid))
    d=call(f,"rider","/rider/cash-deposits",dict(amount=total/100,reference="FINANCE-QA-RECEIPT",request_key="finance-cash-1234"),201)
    a=dict(order_id=oid,deposit_id=d["id"],amount_paise=total)
    call(f,"admin",A+"/cod-allocations",a,409)
    call(f,"admin",f"/admin/cash-deposits/{d['id']}/review",dict(decision="confirmed",note="Verified cash receipt",verified=True))
    call(f,"admin",A+"/cod-allocations",{**a,"amount_paise":total+1},409)
    call(f,"rider",A+"/cod-allocations",a,403)
    call(f,"admin",A+"/cod-allocations",a)
    call(f,"admin",A+"/cod-allocations",a)
    assert call(f,"admin",A+"/cod-deposits",rider_id=rid)["items"][0]["remainingPaise"]==0
    x=preview(f,"restaurant",rest);assert x["amountPaise"]>0
    data=body(x);call(f,"admin",A+"/batches",{**data,"fingerprint":"0"*64},409)
    b=call(f,"admin",A+"/batches",data,201)
    assert call(f,"admin",A+"/batches",data,201)["id"]==b["id"]
    call(f,"admin",A+"/batches",{**data,"fingerprint":"0"*64},409)
    assert preview(f,"restaurant",rest)["amountPaise"]==0
    command(f,"admin","markPaid",f"r:{oid}","LEGACY-REF",status=409)
    command(f,"admin","markPaid",f"r:00{oid}","LEGACY-REF",status=409)
    call(f,"otherpartner",f"/partner/finance/{rest}/batches/{b['id']}",status=404)
    call(f,"rider",f"/rider/finance/batches/{b['id']}",status=404)
    assert call(f,"partner",f"/partner/finance/{rest}/batches")["items"][0]["status"]=="draft"
    call(f,"admin",A+f"/batches/{b['id']}/review",{"decision":"cancel","note":"Cancel draft"},409)
    call(f,"admin",A+f"/batches/{b['id']}/review",{"decision":"cancel","note":"Cancel draft","no_transfer_sent":True})
    assert preview(f,"restaurant",rest)["amountPaise"]==x["amountPaise"]
    b=call(f,"admin",A+"/batches",body(preview(f,"restaurant",rest)),201)
    call(f,"admin",A+f"/batches/{b['id']}/record-transfer",{"amount_paise":b["amountPaise"],"transfer_reference":"BANK-QA-10001","confirmation":"VERIFIED EXTERNAL TRANSFER"},409)
    approve(f,b)
    call(f,"admin",A+f"/batches/{b['id']}/record-transfer",{"amount_paise":b["amountPaise"]+1,"transfer_reference":"BANK-QA-10001","confirmation":"VERIFIED EXTERNAL TRANSFER"},409)
    assert pay(f,b)["status"]=="paid"
    assert pay(f,b)["status"]=="paid"
    assert call(f,"partner",f"/partner/finance/{rest}/summary")["paidBatchPaise"]==b["amountPaise"]
    inc=dict(rider_id=rid,reference="BONUS-QA-0001",amount_paise=1000,note="Approved test incentive")
    i=call(f,"admin",A+"/incentives",inc,201)
    assert call(f,"admin",A+"/incentives",inc,201)["id"]==i["id"]
    call(f,"admin",A+"/incentives",{**inc,"amount_paise":1001},409)
    x=preview(f,"rider",rid);assert x["amountPaise"]==money(p["riderPay"]["t"])+1000
    d=call(f,"admin",A+"/batches",body(x),201);approve(f,d)
    call(f,"admin",A+f"/batches/{d['id']}/record-transfer",{"amount_paise":d["amountPaise"],"transfer_reference":"bank-qa-10001","confirmation":"VERIFIED EXTERNAL TRANSFER"},409)
    pay(f,d,"BANK-QA-10002")
    assert call(f,"rider","/rider/finance/incentives")["items"][0]["status"]=="paid"
    with db.transaction() as tx:
        assert db.one(tx,"SELECT count(*) n FROM settlements")["n"]==2
        assert db.one(tx,"SELECT cash FROM rider_profiles WHERE user_id=?",(rid,))["cash"]==0
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET cash=? WHERE user_id=?",(total,rid))
    duplicate=call(f,"rider","/rider/cash-deposits",dict(amount=total/100,reference="finance-qa-receipt",request_key="finance-cash-duplicate"),201)
    call(f,"admin",f"/admin/cash-deposits/{duplicate['id']}/review",dict(decision="confirmed",note="Duplicate receipt attempt",verified=True),409)
    with db.transaction() as tx:
        assert db.one(tx,"SELECT cash FROM rider_profiles WHERE user_id=?",(rid,))["cash"]==total

def test_processed_refund_hold_and_allocation(fixture,gateway,monkeypatch):
    f=fixture;rest=f[3]["id"];p=create(f);gateway.set_payment(amount_refunded=0)
    oid=call(f,"customer","/customer/payments/"+p["id"]+"/reconcile",{})["orderId"]
    # Open claim within the eligible claim window, then age the delivery.
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET status='delivered',delivered_at=? WHERE id=?",(db.now(),oid))
    claim={"kind":"missing_item","reason":"One item missing","line_index":0,"quantity":1,"request_key":"finance-claim-0001"}
    v=call(f,"customer",f"/customer/operations/orders/{oid}/cases",claim,201)
    age(oid)
    assert preview(f,"restaurant",rest)["amountPaise"]==0
    base=f"/admin/order-resolution/cases/{v['id']}"
    amount=min(1000,v["maximumPaise"])
    call(f,"admin",base+"/review",{"decision":"approve_partial","note":"Verified missing item","amount_paise":amount})
    def mock(path,data=None):
        if path=="/payments/pay_fixture/refund":
            gateway.refunds=[dict(id="rfnd_partial",payment_id="pay_fixture",amount=data["amount"],currency="INR",status="processed",receipt=data["receipt"])]
            gateway.payment["amount_refunded"]=amount
            raise HTTPException(502,"Synthetic timeout after acceptance")
        return gateway(path,data)
    monkeypatch.setattr(providers,"razorpay",mock)
    call(f,"admin",base+"/refund/submit",{"confirmation":"SUBMIT PARTIAL REFUND"},502)
    call(f,"admin",base+"/refund/reconcile",{})
    assert preview(f,"restaurant",rest)["amountPaise"]==0
    refund=call(f,"admin",A+"/refunds")["items"][0]
    path=A+"/refunds/"+refund["refundId"]+"/allocate"
    call(f,"admin",path,{"merchant_paise":amount+1,"note":"Invalid allocation amount"},409)
    call(f,"admin",path,{"merchant_paise":amount,"note":"Verified merchant liability"})
    call(f,"admin",path,{"merchant_paise":amount,"note":"Verified merchant liability"})
    call(f,"admin",path,{"merchant_paise":0,"note":"Attempt to change liability"},409)
    x=preview(f,"restaurant",rest);assert len(x["lines"])==2 and any(l["amountPaise"]==-amount for l in x["lines"])
    b=call(f,"admin",A+"/batches",body(x),201);approve(f,b);pay(f,b)
    assert not call(f,"admin",A+"/refunds")["items"]
    assert call(f,"admin",A+"/refunds",allocation="allocated")["items"][0]["merchantPaise"]==amount
    assert preview(f,"restaurant",rest)["amountPaise"]==0

def test_recipient_change_after_approval_and_production_legacy_guard(fixture,monkeypatch):
    f=fixture;rid=f[1]["rider"]["id"];ready_rider(f)
    data=dict(rider_id=rid,reference="BONUS-STALE-001",amount_paise=2000,note="Verified sample bonus")
    call(f,"admin",A+"/incentives",data,201)
    b=call(f,"admin",A+"/batches",body(preview(f,"rider",rid)),201)
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET kyc='pending' WHERE user_id=?",(rid,))
    call(f,"admin",A+f"/batches/{b['id']}/review",{"decision":"approve","note":"Account changed"},409)
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET kyc='verified' WHERE user_id=?",(rid,))
    assert approve(f,b)["reviewRequired"] is False
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET kyc='pending' WHERE user_id=?",(rid,))
    assert call(f,"admin",A+f"/batches/{b['id']}")["reviewRequired"]
    transfer={"amount_paise":b["amountPaise"],"transfer_reference":"BANK-QA-EXCEPTION","confirmation":"VERIFIED EXTERNAL TRANSFER"}
    call(f,"admin",A+f"/batches/{b['id']}/record-transfer",transfer,409)
    assert call(f,"admin",A+f"/batches/{b['id']}/record-transfer",{**transfer,"transferred_despite_change":True})["status"]=="paid"
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET kyc='verified' WHERE user_id=?",(rid,))
    monkeypatch.setenv("SWAD_ENVIRONMENT","production")
    assert call(f,"admin",A+"/batches")["items"]==[]
    assert call(f,"rider","/rider/finance/incentives")["items"]==[]
    assert preview(f,"rider",rid)["amountPaise"]==0
    call(f,"admin",A+"/incentives",{**data,"reference":"BONUS-LIVE-001"},201)
    batch=call(f,"admin",A+"/batches",body(preview(f,"rider",rid)),201)
    call(f,"admin",A+f"/batches/{batch['id']}/review",{"decision":"approve","note":"Production maker checker"},409)
    command(f,"admin","markPaid","r:7001","LEGACY-IN-PRODUCTION",status=409)

def test_parallel_reservation_no_double_credit(fixture):
    from concurrent.futures import ThreadPoolExecutor
    f=fixture;rid=f[1]["rider"]["id"];ready_rider(f)
    call(f,"admin",A+"/incentives",dict(rider_id=rid,reference="BONUS-CONCURRENT",amount_paise=2000,note="Concurrent test credit"),201)
    p=preview(f,"rider",rid)
    a,b=body(p),body(p)
    def create_one(payload):
        return f[0].post("/api/v1"+A+"/batches",json=payload,headers=f[2]["admin"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(create_one,[a,b]))
    assert sorted(r.status_code for r in results)==[201,409],[r.text for r in results]
    with db.transaction() as tx:
        assert db.one(tx,"SELECT count(*) n FROM finance_source_reservations")["n"]==1
        assert db.one(tx,"SELECT count(*) n FROM finance_batches")["n"]==1
