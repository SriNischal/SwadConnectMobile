"""Phase 6 integration tests with isolated PostgreSQL schemas and optional real Redis."""
import base64
import io
import os
import secrets
import time
import pytest
from PIL import Image
from app.connected import db,mfa,field_crypto
from app.connected.socket_leases import SocketLease
from tests.test_phase3 import fixture,call,cart

PASSWORD="TestPassword123"
def login(f,role,**extra):
    return f[0].post("/api/v1/auth/login",json={"role":role,"email":role+"@phase3.test","password":PASSWORD,**extra})
def bearer(response):
    assert response.status_code==200,response.text
    return {"Authorization":"Bearer "+response.json()["access_token"]}
def key(monkeypatch):
    monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())

def test_admin_mfa_enrollment_encryption_replay_and_policy(fixture,monkeypatch):
    f=fixture;key(monkeypatch);c,u,h,*_=f
    call(f,"customer","/auth/security/mfa/start",{"password":PASSWORD},403)
    secret=call(f,"admin","/auth/security/mfa/start",{"password":PASSWORD})["secret"]
    with db.transaction() as tx:
        r=db.one(tx,"SELECT secret,enabled FROM admin_mfa WHERE user_id=?",(u["admin"]["id"],))
        assert secret.encode() not in bytes(r["secret"]) and not r["enabled"]
    # Consume the previous step for setup, then the current step for login.
    step=int(time.time())//30
    call(f,"admin","/auth/security/mfa/confirm",{"code":mfa.totp(secret,step-1)})
    call(f,"admin","/auth/me",status=401)
    assert login(f,"admin").status_code==401
    monkeypatch.setenv("SWAD_ADMIN_MFA_REQUIRED","true")
    code=mfa.totp(secret,int(time.time())//30)
    h["admin"]=bearer(login(f,"admin",totp_code=code))
    assert login(f,"admin",totp_code=code).status_code==401
    assert call(f,"admin","/auth/security")["mfaEnabled"]
    assert call(f,"admin","/admin/security/events")["items"]
    call(f,"partner","/admin/security/events",status=403)

def test_sessions_activity_and_suspicious_login(fixture):
    f=fixture;c,u,h,*_=f
    old=h["customer"].copy()
    resp=c.post("/api/v1/auth/login",json={"role":"customer","email":"customer@phase3.test","password":PASSWORD},headers={"User-Agent":"Android"})
    h["customer"]=bearer(resp)
    resp=c.post("/api/v1/auth/login",json={"role":"customer","email":"customer@phase3.test","password":PASSWORD},headers={"User-Agent":"iPhone"})
    h["customer"]=bearer(resp)
    state=call(f,"customer","/auth/security")
    assert state["activeCount"]==3
    assert any(e["event"]=="unusual_sign_in" for e in state["events"])
    assert all("digest" not in s and "token" not in s for s in state["sessions"])
    target=next(s["id"] for s in state["sessions"] if not s["current"] and s["device"]=="Other device")
    call(f,"partner","/auth/security/revoke",{"password":PASSWORD,"session_id":target},404)
    call(f,"customer","/auth/security/revoke",{"password":"wrong","session_id":target},403)
    call(f,"customer","/auth/security/revoke",{"password":PASSWORD,"session_id":target})
    assert c.get("/api/v1/auth/me",headers=old).status_code==401
    assert call(f,"customer","/auth/security")["activeCount"]==2
    for _ in range(7):assert login(f,"customer",password="wrong").status_code==401
    assert login(f,"customer").status_code==200 # 10th permitted attempt
    assert login(f,"customer").status_code==429

def test_request_limits_error_redaction_and_headers(fixture,monkeypatch):
    f=fixture;c,*_=f
    monkeypatch.setenv("SWAD_MAX_REQUEST_BYTES","1024")
    r=c.post("/api/v1/auth/login",content=b"x"*1025,headers={"Content-Type":"application/json"})
    assert r.status_code==413
    r=c.post("/api/v1/auth/login",content=iter([b"x"*600,b"y"*600]),headers={"Content-Type":"application/json"})
    assert r.status_code==413
    marker="sensitive_marker_"+("Q"*129)
    r=login(f,"customer",password=marker)
    assert r.status_code==422 and marker not in r.text
    assert r.headers["cache-control"]=="no-store" and r.headers["x-content-type-options"]=="nosniff"
    assert r.headers.get("x-request-id") and r.headers.get("x-frame-options")=="DENY"
    call(f,"customer","/admin/security/events",status=403)

def test_encrypted_document_and_wrong_key(fixture,monkeypatch):
    f=fixture;key(monkeypatch);c,u,h,r,did=f
    with db.transaction(True) as tx:
        p=db.load(db.one(tx,"SELECT profile FROM restaurants WHERE id=?",(r["id"],))["profile"])
        tx.execute("UPDATE restaurants SET profile=? WHERE id=?",(db.dump({**p,"fssaiNumber":"12345678901234"}),r["id"]))
    out=io.BytesIO();Image.new("RGB",(50,50),"white").save(out,"PNG")
    root=f"/partner/operations/{r['id']}/documents"
    admin=f"/admin/partner-operations/{r['id']}/documents/fssai/image"
    call(f,"partner",root,{"kind":"fssai","image_base64":base64.b64encode(out.getvalue()).decode()},201)
    with db.transaction() as tx:
        d=db.one(tx,"SELECT image,image_encrypted FROM restaurant_verification_documents WHERE restaurant_id=?",(r["id"],))
        assert d["image_encrypted"] and not bytes(d["image"]).startswith(b"\xff\xd8")
        assert field_crypto.decrypt_document(d["image"],True,r["id"],"fssai").startswith(b"\xff\xd8")
    call(f,"partner",admin,status=403,version=1)
    assert call(f,"admin",admin,version=1)["imageData"].startswith("data:image/jpeg;base64,")
    key(monkeypatch)
    call(f,"admin",admin,status=503,version=1)

def test_privacy_export_processing_and_active_order_block(fixture):
    f=fixture;c,u,h,*_=f
    path="/customer/operations/account/deletion-request"
    export=call(f,"customer","/customer/privacy/profile-export")
    assert export["profile"]["email"]=="customer@phase3.test" and export["addresses"]
    req=call(f,"customer",path,{"password":PASSWORD},201)
    process=f"/admin/privacy/{req['id']}/process"
    body={"password":PASSWORD,"confirmation":"DEACTIVATE AND ERASE PROFILE","note":"Reviewed test account"}
    call(f,"partner",process,body,403)
    call(f,"admin",process,{**body,"confirmation":"wrong"},422)
    order=call(f,"customer","/customer/orders",{**cart(f),"payment":"cod","idempotency":"phase6-retained-order"},201)
    call(f,"admin",process,body,409)
    call(f,"customer","/customer/operations/orders/"+str(order["id"])+"/cancel",{"reason":"Other","details":"Test account cleanup"},200)
    assert call(f,"admin",process,body)["historicalRecordsRetained"]
    call(f,"customer","/auth/me",status=401)
    assert login(f,"customer").status_code==401
    with db.transaction() as tx:
        uid=u["customer"]["id"]
        assert db.one(tx,"SELECT deactivated_at FROM users WHERE id=?",(uid,))["deactivated_at"]
        assert not db.one(tx,"SELECT 1 FROM addresses WHERE customer_id=?",(uid,))
        assert db.one(tx,"SELECT 1 FROM orders WHERE customer_id=?",(uid,))

def test_redis_cross_process_socket_admission(fixture,monkeypatch):
    url=os.environ.get("SWAD_TEST_REDIS_URL")
    if not url:pytest.skip("Set SWAD_TEST_REDIS_URL to expendable Redis")
    monkeypatch.setenv("SWAD_REDIS_URL",url);monkeypatch.setenv("SWAD_WS_REQUIRE_REDIS","true")
    monkeypatch.setenv("SWAD_WS_MAX_PER_USER","1");monkeypatch.setenv("SWAD_WS_GLOBAL_MAX_CONNECTIONS","2")
    first=SocketLease(("db","customer",101));second=SocketLease(("db","customer",101));third=SocketLease(("db","customer",102));fourth=SocketLease(("db","customer",103))
    try:
        assert first.renew() and first.renew() and not second.renew()
        assert third.renew() and not fourth.renew()
        first.release();assert second.renew()
    finally:
        for lease in (first,second,third,fourth):lease.release()
