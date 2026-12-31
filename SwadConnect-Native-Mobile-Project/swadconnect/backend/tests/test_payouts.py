"""End-to-end payout workflow on real isolated PostgreSQL; no external funds move."""
import hashlib,hmac,json
import pytest
from fastapi import HTTPException
from app.connected import db,payouts as p,payout_gateway as g,providers
from tests.test_phase3 import fixture,call
from tests.test_finance import A as FIN,age,preview,body,approve
from tests.test_rider_ops import ready_rider,job
from app.connected.validation import money
A="/admin/payouts"

@pytest.fixture
def sim(monkeypatch,fixture):
    monkeypatch.setenv("SWAD_PAYOUT_MODE","simulator")
    monkeypatch.setenv("SWAD_ENVIRONMENT","local")
    return fixture

def beneficiary(f,kind,pid,fid="fa_SIM1"):
    return call(f,"admin",A+"/beneficiaries",dict(payee_type=kind,payee_id=pid,fund_account_id=fid,evidence_reference="TEST-OWNERSHIP-01",confirmation="VERIFIED PAYEE BANK OWNERSHIP"),201)

def rider_batch(f,amount=2500):
    rid=f[1]["rider"]["id"];ready_rider(f)
    call(f,"admin",FIN+"/incentives",dict(rider_id=rid,reference="SIM-INCENTIVE-"+str(amount),amount_paise=amount,note="Test payout incentive"),201)
    b=call(f,"admin",FIN+"/batches",body(preview(f,"rider",rid)),201);approve(f,b)
    return rid,b

def submit(f,b,previous=0,status=202):
    return call(f,"admin",A+f"/batches/{b['id']}/submit",dict(expected_paise=b["amountPaise"],confirmation="QUEUE TEST PAYOUT",previous_attempt_id=previous),status)

def details(f,a):return call(f,"admin",A+f"/attempts/{a['id']}")

def due(a):
    with db.transaction(True) as tx:tx.execute("UPDATE payout_attempts SET next_at=?,lease_until=0 WHERE id=?",(db.now()-1,a["id"]))

def receipt(a,status="processed",**overrides):
    return dict(id="pout_TEST"+str(a["id"]),entity="payout",fund_account_id=a["fund_account_id"],amount=a["amount_paise"],
        currency="INR",reference_id=a["reference_id"],status=status,utr="TESTUTR"+str(a["id"]),fees=5,tax=2,**{})|overrides

def test_sim_rider_accounting_and_reconciliation(sim):
    f=sim;rid,b=rider_batch(f)
    beneficiary(f,"rider",rid)
    call(f,"customer",A+"/beneficiaries",status=403)
    assert call(f,"rider","/rider/finance/payout-settings")["beneficiary"]["lastFour"]=="0000"
    a=submit(f,b);assert submit(f,b)["id"]==a["id"]
    call(f,"admin",FIN+f"/batches/{b['id']}/record-transfer",dict(amount_paise=b["amountPaise"],transfer_reference="BANK-QA-9001",confirmation="VERIFIED EXTERNAL TRANSFER"),409)
    call(f,"admin",FIN+f"/batches/{b['id']}/review",dict(decision="cancel",note="Do not duplicate test payout",no_transfer_sent=True),409)
    assert p.process_once() and not p.process_once()
    x=details(f,a);assert x["state"]=="processed" and x["sendCount"]==1
    assert submit(f,b)["id"]==a["id"]
    assert call(f,"rider",f"/rider/finance/batches/{b['id']}")["payout"]["state"]=="processed"
    assert call(f,"rider","/rider/finance/summary")["paidBatchPaise"]==2500
    rec=dict(mode="simulator",from_at=db.now()-86400000,to_at=db.now()+1000)
    assert call(f,"admin",A+"/reconciliation",**rec)["items"][0]["outcome"]=="missing_statement"
    entry=dict(provider_id=x["providerId"],utr=x["reference"],amount_paise=2500,fee_paise=0,tax_paise=0,statement_at=db.now())
    imp=dict(mode="simulator",confirmation="VERIFIED TEST STATEMENT",entries=[entry])
    assert call(f,"admin",A+"/statements/import",imp)["added"]==1
    assert call(f,"admin",A+"/statements/import",imp)["duplicates"]==1
    call(f,"admin",A+"/statements/import",{**imp,"entries":[{**entry,"amount_paise":2501}]},409)
    assert call(f,"admin",A+"/reconciliation",**rec)["items"][0]["outcome"]=="matched"
    unknown={**entry,"provider_id":"pout_UNKNOWN","utr":"UNKNOWNUTR"}
    call(f,"admin",A+"/statements/import",{**imp,"entries":[unknown]})
    assert {x["outcome"] for x in call(f,"admin",A+"/reconciliation",**rec)["items"]}=={"matched","unmatched_statement"}

def test_scheduled_restaurant_cod_settlement(sim):
    f=sim;rid=f[1]["rider"]["id"];rest=f[3]["id"];ready_rider(f);oid=job(f)
    payload=age(oid,rid);total=money(payload["bill"]["total"])
    with db.transaction(True) as tx:tx.execute("UPDATE rider_profiles SET cash=? WHERE user_id=?",(total,rid))
    d=call(f,"rider","/rider/cash-deposits",dict(amount=total/100,reference="PAYOUT-COD-RECEIPT",request_key="pay-schedule-cash"),201)
    call(f,"admin",f"/admin/cash-deposits/{d['id']}/review",dict(decision="confirmed",note="Confirmed test receipt",verified=True))
    call(f,"admin",FIN+"/cod-allocations",dict(order_id=oid,deposit_id=d["id"],amount_paise=total))
    q=beneficiary(f,"restaurant",rest)
    s=call(f,"admin",A+f"/beneficiaries/{q['id']}/schedule",dict(interval_days=7,minimum_paise=1,maximum_paise=10000000,enabled=True,auto_submit=True,confirmation="CONFIGURE TEST PAYOUT SCHEDULE"))
    assert call(f,"partner",f"/partner/finance/{rest}/payout-settings")["schedule"]["intervalDays"]==7
    call(f,"otherpartner",f"/partner/finance/{rest}/payout-settings",status=404)
    assert p.schedule_due(t=s["nextAt"]-1)==0
    assert p.schedule_due(t=s["nextAt"])==1
    assert p.schedule_due(t=s["nextAt"])==0
    assert p.process_once()
    rows=call(f,"partner",f"/partner/finance/{rest}/batches")["items"]
    assert len(rows)==1 and rows[0]["status"]=="paid"
    with db.transaction() as tx:
        assert db.one(tx,"SELECT count(*) n FROM settlements WHERE key=?",(f"r:{oid}",))["n"]==1
    # No duplicate settlement on second scheduled pass.
    assert p.schedule_due(t=s["nextAt"]+7*p.DAY)==1
    assert len(call(f,"partner",f"/partner/finance/{rest}/batches")["items"])==1

def test_uncertain_send_same_identity_and_fenced_worker(sim,monkeypatch):
    f=sim;rid,b=rider_batch(f);beneficiary(f,"rider",rid);a=submit(f,b)
    calls=[]
    def provider(a):
        calls.append(a["request_key"])
        if len(calls)==1:raise HTTPException(502,"Timeout after possible acceptance")
        return receipt(a)
    monkeypatch.setattr(g,"transfer",provider)
    assert p.process_once()
    assert details(f,a)["state"]=="submitting"
    call(f,"admin",FIN+f"/batches/{b['id']}/review",dict(decision="cancel",note="Do not release",no_transfer_sent=True),409)
    submit(f,b,a["id"],409)
    due(a);claim=p.claim();assert claim and p.claim() is None
    with db.transaction(True) as tx:tx.execute("UPDATE payout_attempts SET lease_until=0 WHERE id=?",(a["id"],))
    new=p.claim();assert new["lease_token"]!=claim["lease_token"]
    p.observe(claim,receipt(claim));assert details(f,a)["state"]=="submitting"
    p.observe(new,provider(new));assert calls[0]==calls[1]
    assert details(f,a)["state"]=="processed"

def test_failed_recovery_and_late_reversal(sim,monkeypatch):
    f=sim;rid,b=rider_batch(f);beneficiary(f,"rider",rid);a=submit(f,b)
    monkeypatch.setattr(g,"transfer",lambda x:receipt(x,"failed"))
    p.process_once();assert details(f,a)["state"]=="failed"
    retry=submit(f,b,a["id"]);assert retry["id"]!=a["id"] and submit(f,b,a["id"])["id"]==retry["id"]
    monkeypatch.setattr(g,"transfer",lambda x:receipt(x))
    assert p.process_once();assert details(f,retry)["state"]=="processed"
    due(retry);monkeypatch.setattr(g,"transfer",lambda x:receipt(x,"reversed"))
    p.process_once();assert details(f,retry)["issue"]=="paid_transfer_reversed"
    assert call(f,"rider",f"/rider/finance/batches/{b['id']}")["status"]=="paid"
    submit(f,b,retry["id"],409)
    # Historical reversal is not automatically repaid; new payable can be reserved but not sent.
    rid,b2=rider_batch(f,4000);submit(f,b2,status=409)

def test_provider_mismatch_and_disabled_recipient(sim,monkeypatch):
    f=sim;rid,b=rider_batch(f);ben=beneficiary(f,"rider",rid);a=submit(f,b)
    call(f,"admin",A+f"/beneficiaries/{ben['id']}/active",dict(active=False,confirmation="CONFIRM BENEFICIARY STATUS"))
    assert not p.process_once();assert details(f,a)["state"]=="blocked"
    call(f,"admin",A+f"/beneficiaries/{ben['id']}/active",dict(active=True,confirmation="CONFIRM BENEFICIARY STATUS"))
    retry=submit(f,b,a["id"])
    monkeypatch.setattr(g,"transfer",lambda x:receipt(x,amount=x["amount_paise"]+1))
    p.process_once();assert details(f,retry)["state"]=="review"
    submit(f,b,retry["id"],409)
    assert call(f,"rider","/rider/finance/summary")["paidBatchPaise"]==0

def test_test_gateway_request_and_signed_webhook(fixture,monkeypatch):
    f=fixture
    for k,v in dict(SWAD_PAYOUT_MODE="razorpay_test",SWAD_ENVIRONMENT="local",RAZORPAYX_KEY_ID="rzp_test_TESTKEY",
        RAZORPAYX_KEY_SECRET="synthetic-secret",RAZORPAYX_ACCOUNT_NUMBER="123456789012",RAZORPAYX_WEBHOOK_SECRET="synthetic-hook").items():monkeypatch.setenv(k,v)
    rid,b=rider_batch(f);calls=[];saved={}
    def fake(url,method="GET",data=None,headers=None):
        calls.append((url,method,data,headers))
        if "/fund_accounts/" in url:return dict(id="fa_TEST123",active=True,account_type="bank_account",bank_account={"account_number":"1234567890"})
        if method=="POST":
            saved.update(id="pout_TEST123",entity="payout",fund_account_id=data["fund_account_id"],amount=data["amount"],currency=data["currency"],reference_id=data["reference_id"],status="processing",utr=None,fees=5,tax=2)
            return dict(saved)
        return dict(saved)
    monkeypatch.setattr(providers,"http_json",fake)
    ben=beneficiary(f,"rider",rid,"fa_TEST123");assert ben["lastFour"]=="7890"
    a=submit(f,b);assert p.process_once()
    assert details(f,a)["state"]=="pending"
    posts=[x for x in calls if x[1]=="POST"];assert len(posts)==1 and posts[0][2]["mode"]=="NEFT" and posts[0][3]["X-Payout-Idempotency"]
    raw=json.dumps(dict(event="payout.processed",payload={"payout":{"entity":saved}})).encode()
    url="/api/v1/payouts/webhook";client=f[0]
    assert client.post(url,content=raw,headers={"X-Razorpay-Signature":"bad"}).status_code==401
    sig=hmac.new(b"synthetic-hook",raw,hashlib.sha256).hexdigest()
    assert client.post(url,content=raw,headers={"X-Razorpay-Signature":sig}).status_code==200
    assert details(f,a)["state"]=="pending"
    saved.update(status="processed",utr="TESTBANK98765")
    assert p.process_once()
    assert details(f,a)["state"]=="processed"
    assert len([x for x in calls if x[1]=="POST"])==1
    # Independent statement amount mismatch must not modify paid ledger.
    rec=dict(mode="razorpay_test",from_at=db.now()-p.DAY,to_at=db.now()+1000)
    call(f,"admin",A+"/statements/import",dict(mode="razorpay_test",confirmation="VERIFIED TEST STATEMENT",entries=[dict(provider_id="pout_TEST123",utr="TESTBANK98765",amount_paise=b["amountPaise"]+1,fee_paise=5,tax_paise=2,statement_at=db.now())]))
    assert call(f,"admin",A+"/reconciliation",**rec)["items"][0]["outcome"]=="mismatch"
    monkeypatch.setenv("RAZORPAYX_KEY_ID","rzp_live_TESTKEY");assert g.config() is None
    monkeypatch.setenv("SWAD_ENVIRONMENT","production")
    assert g.config() is None and not p.process_once()
    assert call(f,"admin",A+"/config")["mode"] is None
    call(f,"admin",A+"/attempts",status=403)

def test_manual_recovery_does_not_create_new_provider_payout(sim,monkeypatch):
    f=sim;rid,b=rider_batch(f);beneficiary(f,"rider",rid);a=submit(f,b)
    def timeout(x):raise HTTPException(502,"Synthetic timeout")
    monkeypatch.setattr(g,"transfer",timeout)
    for i in range(3):
        due(a);assert p.process_once()
    assert details(f,a)["state"]=="review"
    submit(f,b,a["id"],409)
    call(f,"admin",A+f"/attempts/{a['id']}/recover",dict(confirmation="RECHECK SAME PAYOUT"),409)
    monkeypatch.setattr(g,"transfer",lambda x:receipt(x))
    x=call(f,"admin",A+f"/attempts/{a['id']}/recover",dict(confirmation="RECHECK SAME PAYOUT",provider_id="pout_TEST"+str(a["id"])))
    assert x["state"]=="processed" and x["sendCount"]==3

def test_schedule_manual_draft_cap_and_disabled_configuration(sim,monkeypatch):
    f=sim;rid=f[1]["rider"]["id"];ready_rider(f)
    call(f,"admin",FIN+"/incentives",dict(rider_id=rid,reference="SCHED-CAP-ONE",amount_paise=5000,note="Test scheduled incentive"),201)
    ben=beneficiary(f,"rider",rid)
    settings=dict(interval_days=1,minimum_paise=1,maximum_paise=4000,enabled=True,auto_submit=False,confirmation="CONFIGURE TEST PAYOUT SCHEDULE")
    s=call(f,"admin",A+f"/beneficiaries/{ben['id']}/schedule",settings)
    p.schedule_due(t=s["nextAt"])
    assert call(f,"admin",A+"/beneficiaries")["items"][0]["schedule"]["lastOutcome"]=="above_schedule_limit"
    s=call(f,"admin",A+f"/beneficiaries/{ben['id']}/schedule",{**settings,"maximum_paise":6000})
    p.schedule_due(t=s["nextAt"])
    assert call(f,"rider","/rider/finance/batches")["items"][0]["status"]=="draft"
    assert not p.process_once()
    monkeypatch.delenv("SWAD_PAYOUT_MODE")
    assert not p.process_once() and p.schedule_due()==0
