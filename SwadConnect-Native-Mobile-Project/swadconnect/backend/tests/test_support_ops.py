"""Real PostgreSQL support workflow tests, synthetic data and encrypted image."""
import base64,io
from PIL import Image
from app.connected import db,support_ops
from tests.test_phase3 import fixture,call,cart
from tests.test_partner_ops import command,order
from tests.test_rider_ops import ready_rider,job
from tests.test_fraud import manual,confirm,hold
from tests.test_payouts import sim,rider_batch

A="/admin/support-center"
def root(role):return f"/{'customer' if role in ('guest','stranger') else role}/support-center"
def ticket(f,role,kind="general",key="support-request-0001",**kw):
    return call(f,role,root(role)+"/tickets",dict(kind=kind,topic="Other",message="Please investigate the support concern",request_key=key,**kw),201)
def staff(f,uid=None,queue="all",capacity=15,available=True):
    return call(f,"admin",A+"/agents",dict(user_id=uid or f[1]["admin"]["id"],queue=queue,capacity=capacity,available=available))
def detail(f,c):return call(f,"admin",A+f"/tickets/{c['id']}")
def message(f,role,c,key="support-message-0001",msg="An additional message"):
    prefix=A if role=="admin" else root(role)
    return call(f,role,prefix+f"/tickets/{c['id']}/messages",dict(message=msg,request_key=key),201)
def close(f,c,outcome="resolved"):
    return call(f,"admin",A+f"/tickets/{c['id']}/resolve",dict(expected_version=c["version"],outcome=outcome,note="Issue has been reviewed and resolved"))

def test_shared_tickets_owner_scope_and_specialized_order(fixture):
    f=fixture;staff(f);oid=order(f,"support-order-0001")["id"]
    c=ticket(f,"customer","order_dispute",order_id=oid)
    assert ticket(f,"customer","order_dispute",order_id=oid)["id"]==c["id"]
    assert detail(f,c)["assigneeId"]==f[1]["admin"]["id"] and c["queue"]=="operations" and c["priority"]=="high"
    p=ticket(f,"partner","order_dispute",order_id=oid)
    assert p["restaurantId"]==f[3]["id"]
    call(f,"stranger",root("customer")+f"/tickets/{c['id']}",status=404)
    call(f,"customer",root("partner")+"/tickets",status=403)
    call(f,"otherpartner",root("partner")+"/tickets",dict(kind="order_dispute",message="Access other order",order_id=oid,request_key="support-cross-owner"),404)
    assert call(f,"guest",root("customer")+"/tickets")["items"]==[]
    # Existing legacy ticket is automatically represented in new unified queue.
    old=call(f,"customer","/customer/operations/tickets",dict(topic="Order delayed",message="Legacy ticket shows in shared queue",order_id=oid,request_key="legacy-support-0001"),201)
    assert detail(f,old)["queue"]=="operations"

def test_staff_capacity_and_escalation(fixture):
    f=fixture;staff(f,queue="customer_support",capacity=1)
    first=ticket(f,"customer")
    second=ticket(f,"guest")
    assert detail(f,first)["assigneeId"] and detail(f,second)["assigneeId"] is None
    c=detail(f,second)
    # Cannot manually overbook agents.
    call(f,"admin",A+f"/tickets/{second['id']}/assign",dict(expected_version=c["version"],agent_id=f[1]["admin"]["id"],note="Try overbooking agent"),409)
    close(f,detail(f,first))
    with db.transaction(True) as tx:tx.execute("UPDATE support_work SET last_assignment_attempt=0 WHERE ticket_id=?",(second["id"],))
    support_ops.maintenance()
    assert detail(f,second)["assigneeId"]
    with db.transaction(True) as tx:tx.execute("UPDATE tickets SET at=? WHERE id=?",(db.now()-48*3600000,second["id"]))
    assert support_ops.maintenance()>=1
    d=detail(f,second);assert d["escalationLevel"]==2 and d["resolutionOverdue"]
    before=len([x for x in d["events"] if x["action"]=="resolution_overdue"])
    support_ops.maintenance();assert len([x for x in detail(f,second)["events"] if x["action"]=="resolution_overdue"])==before
    assert call(f,"admin",A+"/dashboard")["escalated"]>=1

def test_live_conversation_idempotency_and_feedback(fixture):
    f=fixture;staff(f);c=ticket(f,"customer")
    first=message(f,"customer",c)
    assert message(f,"customer",c)["id"]==first["id"]
    call(f,"customer",root("customer")+f"/tickets/{c['id']}/messages",dict(message="Different text",request_key="support-message-0001"),409)
    reply=message(f,"admin",c,msg="Agent reviewed the concern")
    page=call(f,"customer",root("customer")+f"/tickets/{c['id']}/messages",limit=1)
    assert page["items"]==[reply] and page["hasMore"]
    assert call(f,"customer",root("customer")+f"/tickets/{c['id']}/messages",cursor=page["nextCursor"])["items"]==[first]
    c=detail(f,c);assert c["firstResponseAt"] and c["responseStatus"]=="responded"
    call(f,"customer",root("customer")+f"/tickets/{c['id']}/feedback",dict(score=5),409)
    closed=close(f,c);assert closed["status"]=="resolved"
    call(f,"customer",root("customer")+f"/tickets/{c['id']}/messages",dict(message="Closed message",request_key="support-message-new"),409)
    feedback=call(f,"customer",root("customer")+f"/tickets/{c['id']}/feedback",dict(score=5,comment="Helpful review"),201)
    assert call(f,"customer",root("customer")+f"/tickets/{c['id']}/feedback",dict(score=5,comment="Helpful review"),201)==feedback
    assert call(f,"admin",A+"/dashboard")["averageRating"]==5
    call(f,"admin",A+f"/tickets/{c['id']}/route",dict(expected_version=c["version"],queue="finance",priority="high",stage="in_progress",target_minutes=30,note="Stale version should fail"),409)

def test_staff_legacy_replies_and_routing(fixture):
    f=fixture;c=ticket(f,"rider")
    command(f,"admin","replyTicket",c["id"],"Legacy staff reply")
    m=call(f,"rider",root("rider")+f"/tickets/{c['id']}/messages")["items"]
    assert len(m)==1 and m[0]["message"]=="Legacy staff reply"
    c=detail(f,c);x=call(f,"admin",A+f"/tickets/{c['id']}/route",dict(expected_version=c["version"],queue="finance",priority="high",stage="waiting_for_user",target_minutes=45,note="Route to finance specialist"))
    assert x["queue"]=="finance" and x["status"]=="waiting_for_user" and x["targetMinutes"]==45
    command(f,"admin","resolveTicket",c["id"])
    assert detail(f,c)["status"]=="resolved"

def test_evidence_encrypted_scoped_and_bounded(fixture,monkeypatch):
    f=fixture;c=ticket(f,"customer")
    im=Image.new("RGB",(100,100),"orange");buf=io.BytesIO();im.save(buf,"PNG")
    data=dict(image_base64=base64.b64encode(buf.getvalue()).decode(),caption="QA receipt photo",request_key="support-evidence-0001")
    monkeypatch.delenv("SWAD_FIELD_ENCRYPTION_KEY",raising=False)
    call(f,"customer",root("customer")+f"/tickets/{c['id']}/evidence",data,503)
    monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(b"a"*32).decode())
    path=root("customer")+f"/tickets/{c['id']}/evidence"
    e=call(f,"customer",path,data,201)
    assert call(f,"customer",path,data,201)["id"]==e["id"]
    raw=call(f,"admin",A+f"/tickets/{c['id']}/evidence/{e['id']}")
    assert base64.b64decode(raw["imageBase64"]).startswith(b"\xff\xd8")
    with db.transaction() as tx:
        stored=db.one(tx,"SELECT content FROM support_evidence WHERE id=?",(e["id"],))["content"]
        assert not bytes(stored).startswith(b"\xff\xd8")
    call(f,"guest",path+f"/{e['id']}",status=404)
    call(f,"customer",path,{**data,"image_base64":"bm90LWltYWdl","request_key":"support-invalid-img-1"},422)
    for n in (2,3):call(f,"customer",path,{**data,"request_key":f"support-evidence-000{n}"},201)
    call(f,"customer",path,{**data,"request_key":"support-evidence-0004"},429)
    call(f,"admin",A+f"/tickets/{c['id']}/evidence",{**data,"request_key":"support-evidence-0004"},409)

def test_fraud_appeal_release_preserves_fraud_audit(fixture):
    f=fixture;c=hold(f,confirm(f,manual(f,"user",f[1]["customer"]["id"])),"checkout")
    hid=c["holds"][0]["id"];appeal=ticket(f,"customer","fraud_appeal",hold_id=hid)
    assert appeal["holdId"]==hid and appeal["appeal"]["active"]
    call(f,"guest",root("customer")+"/tickets",dict(kind="fraud_appeal",message="Other person restriction",hold_id=hid,request_key="support-appeal-wrong"),404)
    command(f,"admin","resolveTicket",appeal["id"],status=409)
    d=detail(f,appeal)
    call(f,"admin",A+f"/tickets/{d['id']}/resolve",dict(expected_version=d["version"],note="Must use specialized appeal",outcome="resolved"),409)
    decision=dict(expected_version=d["version"],expected_fraud_version=d["appeal"]["fraudVersion"],decision="release",note="Independent review of dispute, evidence supports release",confirmation="INDEPENDENT APPEAL REVIEW")
    out=call(f,"admin",A+f"/tickets/{d['id']}/appeal",decision)
    assert out["outcome"]=="appeal_released" and out["status"]=="resolved" and not out["appeal"]["active"]
    assert call(f,"customer","/customer/fraud/status")["holds"]==[]
    assert any(e["action"]=="hold_released" for e in call(f,"admin",f"/admin/fraud/cases/{c['id']}")["events"])
    assert ticket(f,"customer","fraud_appeal",hold_id=hid)["id"]==appeal["id"]

def test_appeal_independent_review_in_staging(fixture,monkeypatch):
    f=fixture;c=hold(f,confirm(f,manual(f,"user",f[1]["customer"]["id"])),"checkout")
    a=ticket(f,"customer","fraud_appeal",hold_id=c["holds"][0]["id"])
    from app.connected.security import create_user,session
    with db.transaction(True) as tx:
        u=create_user(tx,"support-review@qa.test","Review","TestPassword123","admin")
        f[2]["reviewer"]={"Authorization":"Bearer "+session(tx,u)["access_token"]}
    d=detail(f,a);data=dict(expected_version=d["version"],expected_fraud_version=d["appeal"]["fraudVersion"],decision="release",note="Verified independent appeal review",confirmation="INDEPENDENT APPEAL REVIEW")
    monkeypatch.setenv("SWAD_ENVIRONMENT","staging")
    call(f,"admin",A+f"/tickets/{d['id']}/appeal",data,409)
    assert call(f,"reviewer",A+f"/tickets/{d['id']}/appeal",data)["outcome"]=="appeal_released"

def test_payout_dispute_no_financial_mutation(sim):
    f=sim;rid,b=rider_batch(f)
    c=ticket(f,"rider","payout_dispute",finance_batch_id=b["id"])
    assert c["batchId"]==b["id"] and c["queue"]=="finance"
    call(f,"partner",root("partner")+"/tickets",dict(kind="payout_dispute",message="Wrong payee",finance_batch_id=b["id"],request_key="support-wrong-payee"),404)
    with db.transaction() as tx:before=db.one(tx,"SELECT status,amount_paise FROM finance_batches WHERE id=?",(b["id"],))
    close(f,detail(f,c),"referred_to_specialist")
    with db.transaction() as tx:assert db.one(tx,"SELECT status,amount_paise FROM finance_batches WHERE id=?",(b["id"],))==before
