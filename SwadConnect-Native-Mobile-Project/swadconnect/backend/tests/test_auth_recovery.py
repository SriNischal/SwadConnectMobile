"""OTP lifecycle/security regression. Real PostgreSQL, simulated SMS provider only."""
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.main import create_app
from app.connected import db, providers
from app.connected.security import create_user
from tests.postgres_fixture import isolated_postgres

PASSWORD="fixture-password-123"
NEW_PASSWORD="fixture-recovery-456"
PHONE="+919876543210"
CODE="123456"
API="/api/v1"
ROLES=("customer","partner","rider","admin")

@pytest.fixture
def auth(monkeypatch):
    with isolated_postgres():
        for k,v in {"TWILIO_ACCOUNT_SID":"AC"+"a"*32,"TWILIO_AUTH_TOKEN":"fixture",
                    "TWILIO_VERIFY_SERVICE_SID":"VA"+"a"*32}.items():
            monkeypatch.setenv(k,v)
        messages={}
        calls=[]
        def verify(action,data):
            calls.append(action)
            if action=="Verifications":
                sid="VE"+format(len(messages)+1,"032x")
                messages[sid]=data["To"]
                return {"sid":sid,"status":"pending"}
            sid=data["VerificationSid"]
            return {"sid":sid,"to":messages.get(sid),"status":"approved" if data["Code"]==CODE else "pending"}
        monkeypatch.setattr(providers,"verify_api",verify)
        with TestClient(create_app()) as c:
            with db.transaction(True) as tx:
                create_user(tx,"admin@fixture.test","Admin",PASSWORD,"admin")
            yield c,calls

def post(c,path,body,token=None,status=200):
    response=c.post(API+path,json=body,headers={"Authorization":"Bearer "+token} if token else {})
    assert response.status_code==status,(path,response.status_code,response.text)
    return response.json()

def user(c,role,register=True):
    body=dict(role=role,email=role+"@fixture.test",password=PASSWORD)
    if role!="admin" and register:
        body.update(name=role.title(),restaurant_name="Fixture kitchen")
        return post(c,"/auth/register",body,status=201)["access_token"]
    return post(c,"/auth/login",body)["access_token"]

def start(c,role="customer",purpose="login",phone=PHONE,token=None,password=None,status=200):
    body=dict(role=role,purpose=purpose,phone=phone)
    if password is not None:body["password"]=password
    return post(c,"/auth/otp/start",body,token,status)

def check(c,challenge,token=None,code=CODE,new_password=None,status=200):
    body=dict(challenge_id=challenge,code=code)
    if new_password is not None:body["new_password"]=new_password
    return post(c,"/auth/otp/verify",body,token,status)

def allow_resend():
    # Simulate passage of time without sleeping. Disposable schema only.
    with db.transaction(True) as tx:tx.execute("UPDATE otp_challenges SET created_at=created_at-61000")

def enroll(c,role,token,phone=PHONE):
    v=start(c,role,"enroll",phone,token,PASSWORD)
    assert 0<v["expires_in"]<=300 and v["resend_after"]==60
    assert check(c,v["challenge_id"],token)["verified"]
    return v["challenge_id"]

@pytest.mark.parametrize("role",ROLES)
def test_full_account_recovery_all_roles(auth,role):
    c,calls=auth
    token=user(c,role)
    # Unauthenticated enrollment is forbidden.
    start(c,role,"enroll",password=PASSWORD,status=401)
    start(c,role,"enroll",token=token,password="wrong-password",status=403)
    old=enroll(c,role,token,PHONE[3:]) # Indian local number normalization
    assert c.get(API+"/auth/phone",headers={"Authorization":"Bearer "+token}).json()["masked"]=="••••3210"
    check(c,old,token,status=400)
    allow_resend()
    challenge=start(c,role)["challenge_id"]
    check(c,challenge,code="999999",status=400)
    check(c,challenge,new_password=NEW_PASSWORD,status=422)
    otp_session=check(c,challenge)
    assert otp_session["user"]["role"]==role
    check(c,challenge,status=400)
    allow_resend()
    reset=start(c,role,"reset")["challenge_id"]
    check(c,reset,status=422)
    check(c,reset,new_password=NEW_PASSWORD,code="999999",status=400)
    assert check(c,reset,new_password=NEW_PASSWORD)=={"reset":True}
    for old_token in (token,otp_session["access_token"]):
        assert c.get(API+"/auth/me",headers={"Authorization":"Bearer "+old_token}).status_code==401
    check(c,reset,new_password=NEW_PASSWORD,status=400)
    post(c,"/auth/login",dict(role=role,email=role+"@fixture.test",password=PASSWORD),status=401)
    assert post(c,"/auth/login",dict(role=role,email=role+"@fixture.test",password=NEW_PASSWORD))["user"]["role"]==role
    with db.transaction() as tx:
        stored=db.one(tx,"SELECT password FROM users WHERE email=?",(role+"@fixture.test",))["password"]
        assert stored!=NEW_PASSWORD and ":" in stored
        assert db.one(tx,"SELECT COUNT(*) n FROM audit_log WHERE action='Password reset by verified mobile'")["n"]==1

def test_unknown_wrong_role_and_blocked_never_send(auth):
    c,calls=auth
    token=user(c,"customer")
    unknown=start(c,phone="+919876543211")
    assert check(c,unknown["challenge_id"],status=400)
    assert calls==[]
    enroll(c,"customer",token)
    allow_resend()
    before=len(calls)
    wrong=start(c,"partner")
    assert wrong["message"]==unknown["message"]
    check(c,wrong["challenge_id"],status=400)
    assert len(calls)==before
    allow_resend()
    with db.transaction(True) as tx:tx.execute("UPDATE users SET blocked=1 WHERE role='customer'")
    blocked=start(c)
    check(c,blocked["challenge_id"],status=400)
    assert len(calls)==before

def test_resend_invalidates_previous_and_limits_requests(auth):
    c,calls=auth
    token=user(c,"customer");enroll(c,"customer",token);allow_resend()
    first=start(c)["challenge_id"]
    r=c.post(API+"/auth/otp/start",json=dict(role="customer",purpose="login",phone=PHONE))
    assert r.status_code==429 and 1<=int(r.headers["Retry-After"])<=60
    allow_resend()
    second=start(c)["challenge_id"]
    assert first!=second
    check(c,first,status=400)
    assert check(c,second)["access_token"]
    for _ in range(2):
        allow_resend();start(c)
    allow_resend()
    r=c.post(API+"/auth/otp/start",json=dict(role="customer",purpose="login",phone=PHONE))
    assert r.status_code==429 and int(r.headers["Retry-After"])>60

def test_five_attempts_expiration_and_concurrent_replay(auth):
    c,calls=auth
    token=user(c,"customer");enroll(c,"customer",token);allow_resend()
    challenge=start(c)["challenge_id"]
    for _ in range(5):check(c,challenge,code="999999",status=400)
    before=len(calls);check(c,challenge,status=400);assert len(calls)==before
    allow_resend();expired=start(c)["challenge_id"]
    with db.transaction(True) as tx:tx.execute("UPDATE otp_challenges SET expires=? WHERE id=?",(db.now()-1,expired))
    before=len(calls);check(c,expired,status=400);assert len(calls)==before
    allow_resend();live=start(c)["challenge_id"]
    def verify(_):
        return c.post(API+"/auth/otp/verify",json={"challenge_id":live,"code":CODE}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:statuses=sorted(pool.map(verify,range(2)))
    assert statuses[0]==200 and statuses[1] in (400,409)
    with db.transaction() as tx:assert db.one(tx,"SELECT COUNT(*) n FROM sessions s JOIN users u ON u.id=s.user_id WHERE u.role='customer'")["n"]==2

def test_public_provider_failure_generic_and_unconfigured(auth,monkeypatch):
    c,calls=auth
    token=user(c,"customer");enroll(c,"customer",token);allow_resend()
    def failed(*args):raise HTTPException(502,"provider failure")
    monkeypatch.setattr(providers,"verify_api",failed)
    result=start(c)
    check(c,result["challenge_id"],status=400)
    unknown=start(c,phone="+919876543211")
    assert unknown["message"]==result["message"]
    monkeypatch.setenv("TWILIO_VERIFY_SERVICE_SID","")
    start(c,status=503)

def test_provider_expired_check_is_safe(monkeypatch):
    def bad(*args,**kwargs):
        raise HTTPError("https://verify.twilio.com",404,"expired",{},None)
    monkeypatch.setattr(providers,"urlopen",bad)
    with pytest.raises(HTTPException) as error:
        providers.http_json("https://verify.twilio.com",verification_check=True)
    assert error.value.status_code==400
    with pytest.raises(HTTPException) as error:
        providers.http_json("https://verify.twilio.com")
    assert error.value.status_code==502
