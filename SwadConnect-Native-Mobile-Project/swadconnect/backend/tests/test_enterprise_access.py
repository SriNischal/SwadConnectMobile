"""Real PostgreSQL integration tests of the managed staff identity boundary."""
import base64,time
import pytest
from app.connected import db,mfa,staff_management,staff_policy,realtime
from app.connected.security import create_user,session
from tests.test_phase3 import fixture,call
from tests.test_partner_ops import order,command
from tests.test_support_ops import ticket
from tests.test_payouts import sim,rider_batch
A="/staff/manage"
W="/staff/work"
PW="TestPassword123"
TEMP="SyntheticTemporary123!"
PRIVATE="SyntheticPrivate456!"

@pytest.fixture
def staff_fixture(fixture,monkeypatch):
    monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(b"z"*32).decode())
    f=fixture
    with db.transaction(True) as tx:
        u=create_user(tx,"reviewer@phase3.test","Independent reviewer",PW,"admin")
        f[1]["reviewer"]=u;f[2]["reviewer"]={"Authorization":"Bearer "+session(tx,u)["access_token"]}
    return f

def role(f,owner="admin",perms=None,name="Ops staff",dept="operations"):
    return call(f,owner,A+"/roles",dict(name=name,department=dept,permissions=perms or ["orders.read"],password=PW),201)

def create(f,r,who="admin",kind="restaurant",email="staff@phase3.test",name="QA staff",scope=None,key="staff-request-create-001",**kw):
    g=dict(role_id=r["id"],scope_kind=kind,**(scope if scope is not None else {"restaurant_id":f[3]["id"]} if kind=="restaurant" else {}))
    body=dict(**g,name=name,email=email,temporary_password=TEMP,password=PW,reason="Verified synthetic staffing request",request_key=key,**kw)
    return call(f,who,A+"/accounts",body,201)

def review(f,q,who="reviewer",decision="approve",expected=200,**kw):
    return call(f,who,A+f"/requests/{q['id']}/review",dict(decision=decision,note="Independently verified staffing request",password=PW,confirmation="INDEPENDENT STAFF ACCESS REVIEW",**kw),expected)

def login(f,email,role_name="admin",pw=TEMP,code=None,status=200,label="staff"):
    r=f[0].post("/api/v1/auth/login",json=dict(email=email,role=role_name,password=pw,totp_code=code))
    assert r.status_code==status,r.text
    if status==200:
        f[2][label]={"Authorization":"Bearer "+r.json()["access_token"]}
        return r.json()
def detail(f,q,who="admin"):return call(f,who,A+f"/accounts/{q['staffId']}")
def setup(f,q,email="staff@phase3.test",role_name="admin",label="staff"):
    review(f,q)
    login(f,email,role_name,label=label)
    context=call(f,label,f"/{role_name}/view")
    assert context["managedStaff"] and context["setupRequired"] and context["mustChangePassword"]
    call(f,label,W+"/orders",status=403)
    call(f,label,"/auth/security/mfa/start",{"password":TEMP},403)
    call(f,label,"/auth/staff/password",dict(current_password=TEMP,new_password=PRIVATE))
    call(f,label,"/auth/me",status=401)
    login(f,email,role_name,PRIVATE,label=label)
    s=call(f,label,"/auth/security/mfa/start",{"password":PRIVATE})["secret"]
    step=int(time.time())//30
    call(f,label,"/auth/security/mfa/confirm",{"code":mfa.totp(s,step)})
    login(f,email,role_name,PRIVATE,status=401,label=label)
    login(f,email,role_name,PRIVATE,mfa.totp(s,step+1),label=label)
    ctx=call(f,label,f"/{role_name}/view")
    assert ctx["mfaEnabled"] and not ctx["setupRequired"]
    return s

def change(f,q,kind="emergency",who="admin",key="staff-change-key-0001",**kw):
    a=detail(f,q,who)
    return call(f,who,A+f"/accounts/{q['staffId']}/requests",dict(kind=kind,expected_version=a["version"],reason="Documented synthetic staffing review",password=PW,request_key=key,**kw),201)

def test_password_mfa_maker_checker_boundary(staff_fixture):
    f=staff_fixture;r=role(f);q=create(f,r)
    assert create(f,r)["id"]==q["id"]
    login(f,"staff@phase3.test",status=401)
    review(f,q,who="admin",expected=403)
    call(f,"customer",A+"/context",status=403)
    setup(f,q)
    call(f,"staff","/admin/dashboard",status=403)
    call(f,"staff","/admin/state",status=403)
    call(f,"staff","/admin/orders/page",status=403)
    call(f,"staff","/admin/fraud/cases",status=403)
    call(f,"staff","/admin/finance/batches",status=403)
    call(f,"staff",A+"/context",status=403)
    assert realtime.session_keys(f[2]["staff"]["Authorization"][7:]) is None
    assert call(f,"admin",A+"/dashboard")["denied24h"]>=6
    assert call(f,"staff","/auth/security")["managedStaff"]
    assert call(f,"admin","/admin/dashboard") # root retained

def test_partner_owner_scope_and_actual_order_menu_actions(staff_fixture):
    f=staff_fixture
    call(f,"partner",A+"/roles",dict(name="Forbidden",department="finance",permissions=["security.read"],password=PW),422)
    r=role(f,"partner",["orders.read","orders.prepare","menu.read","menu.availability"],"Kitchen","kitchen")
    with db.transaction(True) as tx:
        other=db.one(tx,"SELECT id FROM restaurants WHERE owner_id=?",(f[1]["otherpartner"]["id"],))["id"]
        other_did=db.insert(tx,"INSERT INTO dishes(public_id,restaurant_id,data) VALUES(?,?,?)",("other-qa",other,db.dump(dict(n="Other food",on=True,sec="Meals"))))
    body=dict(role_id=r["id"],scope_kind="restaurant",restaurant_id=other,name="Other",email="otherstaff@qa.test",temporary_password=TEMP,password=PW,reason="Unauthorized kitchen access",request_key="invalid-scope-0001")
    call(f,"partner",A+"/accounts",body,404)
    q=create(f,r,"partner");call(f,"otherpartner",A+f"/accounts/{q['staffId']}",status=404)
    setup(f,q,role_name="partner")
    o=order(f,"staff-order-0001")
    items=call(f,"staff",W+"/orders")["items"]
    assert len(items)==1 and items[0]["id"]==o["id"] and "address" not in items[0] and "customerName" not in str(items)
    call(f,"staff","/partner/menu/dishes",status=403)
    call(f,"staff",W+f"/menu/{other_did}/availability",dict(available=False,expected_available=True),404)
    assert call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=False,expected_available=True))["available"] is False
    call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=True,expected_available=True),409)
    call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=True,expected_available=False))
    assert call(f,"staff",W+f"/orders/{o['id']}/prepare",dict(action="accept",expected_status="placed",eta=15))["status"]=="accepted"
    assert call(f,"staff",W+f"/orders/{o['id']}/prepare",dict(action="ready",expected_status="accepted"))["status"]=="ready"
    with db.transaction() as tx:
        assert db.one(tx,"SELECT actor_id FROM order_events WHERE order_id=? ORDER BY id DESC LIMIT 1",(o["id"],))["actor_id"]==q["staffId"]

def test_city_zone_scope_and_least_privilege(staff_fixture):
    f=staff_fixture
    with db.transaction(True) as tx:
        other=db.one(tx,"SELECT id FROM restaurants WHERE owner_id=?",(f[1]["otherpartner"]["id"],))["id"]
        tx.execute("UPDATE restaurants SET profile=? WHERE id=?",(db.dump(dict(name="Other Kitchen",city="Hyderabad",area="Madhapur")),other))
        did=db.insert(tx,"INSERT INTO dishes(public_id,restaurant_id,data) VALUES(?,?,?)",("other-qa",other,db.dump(dict(n="Other food",on=True,sec="Meals"))))
        zid=db.insert(tx,"INSERT INTO delivery_zones(city,area,city_key,area_key,enabled,radius_km,minimum_paise,updated_at,updated_by) VALUES(?,?,?,?,true,10,0,?,?)",("Vijayawada","Benz Circle","vijayawada","benz circle",db.now(),f[1]["admin"]["id"]))
    r=role(f,perms=["menu.read","analytics.read"])
    q=create(f,r,kind="zone",scope={"zone_id":zid});setup(f,q)
    assert [x["id"] for x in call(f,"staff",W+"/menu")["items"]]==[f[4]]
    call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=False,expected_available=True),403)
    assert call(f,"staff",W+"/analytics",days=30)["orders"]==0
    q2=create(f,r,kind="city",scope={"city":"Hyderabad"},email="citystaff@qa.test",key="city-staff-key-0001")
    setup(f,q2,email="citystaff@qa.test",label="citystaff")
    assert [x["id"] for x in call(f,"citystaff",W+"/menu")["items"]]==[did]

def test_emergency_expiry_change_grant_disable_and_reenable(staff_fixture):
    f=staff_fixture;r=role(f,perms=["orders.read","menu.read"]);q=create(f,r);setup(f,q)
    req=change(f,q,permission="menu.availability",duration_minutes=5)
    review(f,req,who="admin",expected=403);review(f,req)
    assert call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=False,expected_available=True))["available"] is False
    with db.transaction(True) as tx:tx.execute("UPDATE staff_temporary_permissions SET expires_at=? WHERE staff_id=?",(db.now()-1,q["staffId"]))
    call(f,"staff",W+f"/menu/{f[4]}/availability",dict(available=True,expected_available=False),403)
    assert staff_management.maintenance()>=1
    r2=role(f,perms=["analytics.read"],name="Analyst",dept="marketing")
    rchange=change(f,q,"change_grant",key="replace-grant-key-001",grant=dict(role_id=r2["id"],scope_kind="restaurant",restaurant_id=f[3]["id"]))
    review(f,rchange)
    call(f,"staff",W+"/menu",status=401)
    a=detail(f,q)
    call(f,"admin",A+f"/accounts/{q['staffId']}/disable",dict(expected_version=a["version"],password=PW,reason="Emergency access removed"))
    assert detail(f,q)["status"]=="disabled"
    login(f,"staff@phase3.test",pw=PRIVATE,status=401)
    req=change(f,q,"enable",key="enable-staff-key-0001");review(f,req)
    assert detail(f,q)["status"]=="active" and detail(f,q)["permissions"]==["analytics.read"]

def test_support_masking_and_no_specialized_actions(staff_fixture):
    f=staff_fixture;r=role(f,perms=["support.read","support.reply"],dept="support");q=create(f,r,kind="global");setup(f,q)
    t=call(f,"customer","/customer/support-center/tickets",dict(kind="general",topic="Other",message="Please check person@example.test or 9876543210",request_key="staff-support-test-001"),201)
    case=call(f,"customer","/customer/support-center/tickets",dict(kind="general",topic="Safety concern",message="Synthetic safety concern",request_key="staff-safety-test-001"),201)
    items=call(f,"staff",W+"/support")["items"];assert [x["id"] for x in items]==[t["id"]]
    d=call(f,"staff",W+f"/support/{t['id']}");assert "person@example.test" not in d["message"] and "9876543210" not in d["message"]
    call(f,"staff",W+f"/support/{case['id']}",status=404)
    call(f,"staff",W+f"/support/{t['id']}/reply",dict(message="Agent reviewed the synthetic concern",request_key="staff-reply-000001"),201)
    assert "Agent reviewed" in call(f,"customer",f"/customer/support-center/tickets/{t['id']}/messages")["items"][0]["message"]
    call(f,"staff",f"/admin/support-center/tickets/{t['id']}/resolve",dict(expected_version=1,note="Unsafe closure test",outcome="resolved"),403)

def test_finance_read_only_and_masking(sim,monkeypatch):
    f=sim;monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(b"z"*32).decode())
    with db.transaction(True) as tx:
        u=create_user(tx,"reviewer@qa.test","Independent reviewer",PW,"admin")
        f[2]["reviewer"]={"Authorization":"Bearer "+session(tx,u)["access_token"]}
    rid,b=rider_batch(f)
    r=role(f,perms=["finance.read"],dept="finance")
    q=create(f,r,kind="global");setup(f,q)
    rows_=call(f,"staff",W+"/finance")["items"]
    assert rows_[0]["id"]==b["id"] and "transfer_reference" not in rows_[0] and "payee_id" not in rows_[0]
    call(f,"staff",f"/admin/payouts/batches/{b['id']}/submit",dict(expected_paise=b["amountPaise"],confirmation="QUEUE TEST PAYOUT",previous_attempt_id=0),403)
    call(f,"staff",W+"/orders",status=403)
    q2=create(f,r,email="regional@qa.test",key="regional-staff-0001");setup(f,q2,email="regional@qa.test",label="regional")
    assert not call(f,"regional",W+"/finance")["items"]

def test_revoke_and_reviewed_credential_reset(staff_fixture):
    f=staff_fixture;r=role(f);q=create(f,r);setup(f,q)
    a=detail(f,q);assert a["mfaEnabled"] and a["sessions"] and "digest" not in str(a["sessions"])
    call(f,"admin",A+f"/accounts/{q['staffId']}/revoke-sessions",dict(expected_version=a["version"],password=PW,reason="Revoke verified lost device"))
    call(f,"staff","/auth/me",status=401)
    req=change(f,q,"reset_credentials",key="reset-staff-000001")
    review(f,req,who="admin",expected=403,temporary_password="NewTemporary789!")
    review(f,req,temporary_password="NewTemporary789!")
    a=detail(f,q);assert a["mustChangePassword"] and not a["mfaEnabled"] and not a["sessions"]
    login(f,"staff@phase3.test",pw=PRIVATE,status=401)
    login(f,"staff@phase3.test",pw="NewTemporary789!")
    call(f,"staff",W+"/orders",status=403)

def test_expired_request_and_root_staging_mfa(staff_fixture,monkeypatch):
    f=staff_fixture;r=role(f);q=create(f,r)
    with db.transaction(True) as tx:tx.execute("UPDATE staff_access_requests SET requested_at=?,expires_at=? WHERE id=?",(db.now()-2000,db.now()-1000,q["id"]))
    review(f,q,expected=409)
    assert staff_management.maintenance()>=1
    response=f[0].get("/api/v1"+A+"/requests",headers=f[2]["admin"],params={"status":"expired"})
    assert response.status_code==200 and response.json()["items"][0]["id"]==q["id"]
    monkeypatch.setenv("SWAD_ENVIRONMENT","staging")
    call(f,"admin",A+"/context",status=403)

def test_rejected_activation_resubmission_and_audit_reason(staff_fixture):
    f=staff_fixture;r=role(f);q=create(f,r)
    assert q["proposedRole"]["permissions"]==["orders.read"]
    review(f,q,decision="reject")
    login(f,"staff@phase3.test",status=401)
    req=change(f,q,"activate",key="reactivate-staff-0001")
    assert req["proposedRole"]["id"]==r["id"] and req["payload"]["restaurant_id"]==f[3]["id"]
    review(f,req)
    a=detail(f,q)
    call(f,"admin",A+f"/accounts/{q['staffId']}/disable",dict(expected_version=a["version"],password=PW,reason="Verified staffing departure"))
    events=call(f,"admin",A+"/events")["items"]
    assert any(e["action"]=="staff_disabled" and e["note"]=="Verified staffing departure" for e in events)
