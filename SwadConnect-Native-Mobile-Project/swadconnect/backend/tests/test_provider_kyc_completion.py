"""New integration tests: real isolated PostgreSQL, synthetic documents, mocked providers only."""
import base64,io
from PIL import Image
from app.connected import db,providers
from app.connected.push_worker import process_batch,InvalidDevice
from tests.test_phase3 import fixture,call
from tests.test_partner_ops import command
from tests.test_rider_ops import ready_rider,job

def image():
    f=io.BytesIO();Image.new("RGB",(64,64),"blue").save(f,"PNG")
    return base64.b64encode(f.getvalue()).decode()

def test_otp_config_and_admin_probe(fixture,monkeypatch):
    f=fixture
    monkeypatch.setenv("TWILIO_ACCOUNT_SID","AC"+"a"*32)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN","test")
    monkeypatch.setenv("TWILIO_VERIFY_SERVICE_SID","wrong")
    status=call(f,"customer","/integrations/status")
    assert not status["otp"] and status["otpStatus"]=="invalid"
    call(f,"customer","/auth/otp/start",{"role":"customer","phone":"9876543210","purpose":"login"},503)
    monkeypatch.setenv("TWILIO_VERIFY_SERVICE_SID","VA"+"b"*32)
    monkeypatch.setattr(providers,"http_json",lambda *a,**kw:{"sid":"VA"+"b"*32,"account_sid":"AC"+"a"*32})
    call(f,"customer","/admin/integrations/check",{},403)
    assert call(f,"admin","/admin/integrations/check",{})["otp"]=="reachable"

def test_native_push_registration_and_invalid_device(fixture,monkeypatch):
    f=fixture;_,u,_,_,_=f
    monkeypatch.setenv("FIREBASE_PROJECT_ID","fixture")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS","fixture.json")
    t="mock-native-registration-token"
    call(f,"customer","/notifications/devices",{"token":t,"platform":"android"})
    assert call(f,"customer","/notifications/devices/status")["devices"]=={"android":1}
    call(f,"stranger","/notifications/devices/remove",{"token":t})
    with db.transaction(True) as tx:db.notify(tx,u["customer"]["id"],"Test","private test")
    def reject(_):raise InvalidDevice()
    assert process_batch(reject)==1
    assert call(f,"customer","/notifications/devices/status")["devices"]=={}

def test_tracking_consent_fences_and_reassignment(fixture,monkeypatch):
    f=fixture;ready_rider(f);oid=job(f)
    monkeypatch.setenv("SWAD_TRACKING_REQUIRE_SESSION","true")
    p={"order_id":oid,"lat":16.51,"lng":80.645,"accuracy":10,"observed_at":db.now()}
    call(f,"rider","/rider/location",p,409)
    start=f"/rider/location/{oid}/start";stop=f"/rider/location/{oid}/stop"
    one=call(f,"rider",start,{})["shareId"];two=call(f,"rider",start,{})["shareId"]
    call(f,"rider","/rider/location",{**p,"share_id":one},409)
    call(f,"rider",stop,{"share_id":one})
    call(f,"rider","/rider/location",{**p,"share_id":two,"observed_at":db.now()-180000},422)
    assert call(f,"rider","/rider/location",{**p,"share_id":two})["accepted"]
    assert call(f,"customer",f"/tracking/{oid}")["location"]
    call(f,"stranger",f"/tracking/{oid}",status=404)
    call(f,"rider",stop,{"share_id":two})
    assert call(f,"customer",f"/tracking/{oid}")["location"] is None
    call(f,"rider","/rider/location",{**p,"share_id":two},409)
    three=call(f,"rider",start,{})["shareId"]
    call(f,"rider","/rider/location",{**p,"share_id":three})
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET rider_id=NULL,rider_stage='' WHERE id=?",(oid,))
    assert call(f,"customer",f"/tracking/{oid}")["location"] is None

def test_kyc_encrypted_upload_review_and_eligibility(fixture,monkeypatch):
    f=fixture;_,u,_,_,_=f;rid=u["rider"]["id"]
    monkeypatch.setenv("SWAD_REQUIRE_ONLINE_KYC","true")
    monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(b"k"*32).decode())
    command(f,"rider","saveProfile",{"name":"Rider","city":"Vijayawada","vehicle":"Bike","plate":"TEST"})
    root="/rider/operations";admin=f"/admin/rider-operations/{rid}"
    command(f,"admin","verifyRider",rid,status=409)
    call(f,"rider",root+"/verification",{"request_key":"test-document-req","ready_for_offline_review":True},409)
    v=call(f,"rider",root+"/documents")
    for kind in v["requiredKinds"]:
        call(f,"rider",root+"/documents",{"kind":kind,"image_base64":image(),"consent":True},201)
        call(f,"customer",admin+"/documents/"+kind+"/image",status=403,version=1)
        data=call(f,"admin",admin+"/documents/"+kind+"/image",version=1)
        assert data["imageData"].startswith("data:image/jpeg;")
        with db.transaction() as tx:
            assert not bytes(db.one(tx,"SELECT image FROM rider_verification_documents WHERE rider_id=? AND kind=?",(rid,kind))["image"]).startswith(b'\xff\xd8')
    req=call(f,"rider",root+"/verification",{"request_key":"test-document-req","document_review":True},201)
    review={"request_id":req["request"]["id"],"confirmed":True,"note":"Manual fixture review","decision":"approved"}
    call(f,"admin",admin+"/verification/review",review,409)
    for kind in v["requiredKinds"]:
        call(f,"admin",admin+"/documents/"+kind+"/review",{"version":1,"confirmed":True,"note":"Manual fixture review","decision":"approved"})
    assert call(f,"admin",admin+"/verification/review",review)["kycStatus"]=="verified"
    command(f,"rider","toggleOnline")
    call(f,"rider",root+"/documents",{"kind":"identity","image_base64":image(),"consent":True},201)
    assert call(f,"rider",root+"/verification")["kycStatus"]=="pending"
    command(f,"rider","toggleOnline",status=409)
    call(f,"admin",admin+"/documents/identity/review",{"version":1,"confirmed":True,"note":"Stale review","decision":"approved"},409)

def test_restaurant_strict_document_review(fixture,monkeypatch):
    f=fixture;_,_,_,r,_=f;rid=r["id"]
    monkeypatch.setenv("SWAD_REQUIRE_ONLINE_KYC","true")
    monkeypatch.setenv("SWAD_FIELD_ENCRYPTION_KEY",base64.urlsafe_b64encode(b"r"*32).decode())
    with db.transaction(True) as tx:
        p=db.load(db.one(tx,"SELECT profile FROM restaurants WHERE id=?",(rid,))["profile"])
        tx.execute("UPDATE restaurants SET profile=? WHERE id=?",(db.dump({**p,"fssaiNumber":"12345678901234"}),rid))
    root=f"/partner/operations/{rid}/documents";admin=f"/admin/partner-operations/{rid}/documents"
    command(f,"partner","setAccepting",True,status=409)
    for kind in ("fssai","business_registration"):
        v=call(f,"partner",root,{"kind":kind,"image_base64":image(),"consent":True},201)
        assert v["restaurantStatus"]=="pending"
        call(f,"admin",admin+"/"+kind+"/review",{"version":1,"decision":"approved","note":"Manual sample review"})
    command(f,"admin","approveRestaurant",rid)
    command(f,"partner","setAccepting",True)
    call(f,"partner",root,{"kind":"business_registration","image_base64":image(),"consent":True},201)
    command(f,"partner","setAccepting",True,status=409)

def test_google_places_country_scope_and_role(fixture,monkeypatch):
    f=fixture
    monkeypatch.setenv("GOOGLE_MAPS_SERVER_KEY","fixture")
    parts=[{"types":["country"],"shortText":"IN","longText":"India"},{"types":["locality"],"longText":"Hyderabad"},{"types":["sublocality"],"longText":"Madhapur"}]
    def mock(url,*args,**kwargs):
        if ":autocomplete" in url:return {"suggestions":[{"placePrediction":{"placeId":"ChIJ_test","text":{"text":"Madhapur"}}}]}
        return {"addressComponents":parts,"location":{"latitude":17.44,"longitude":78.39},"formattedAddress":"Madhapur, Hyderabad"}
    monkeypatch.setattr(providers,"http_json",mock)
    token="test-session-token-123"
    body={"query":"Madhapur","session_token":token}
    assert call(f,"customer","/maps/autocomplete",body)["suggestions"][0]["placeId"]=="ChIJ_test"
    call(f,"rider","/maps/autocomplete",body,403)
    choose={"place_id":"ChIJ_test","session_token":token}
    assert call(f,"customer","/maps/place",choose)["location"]["city"]=="Hyderabad"
    parts[0]["shortText"]="US"
    call(f,"customer","/maps/place",choose,422)

def test_native_tracking_capability_lifecycle(fixture):
    f=fixture;c,u,h,_,_=f;ready_rider(f);oid=job(f)
    start=f"/rider/location/{oid}/start"
    a=call(f,"rider",start,{"background":True})
    assert a["expiresAt"]>db.now()
    auth={"Authorization":"Bearer "+a["credential"]}
    p={"order_id":oid,"lat":16.51,"lng":80.645,"accuracy":9,"observed_at":db.now(),"share_id":a["shareId"]}
    def post(path,body,expected,headers=auth):
        r=c.post("/api/v1"+path,json=body,headers=headers)
        assert r.status_code==expected,r.text
        return r.json()
    post("/tracking/native/sample",p,401,h["rider"])
    post("/tracking/native/sample",{**p,"order_id":oid+1},403)
    post("/tracking/native/sample",{**p,"observed_at":db.now()-180000},422)
    assert post("/tracking/native/sample",p,200)["accepted"]
    assert not post("/tracking/native/sample",p,200)["accepted"]
    assert c.get("/api/v1/rider/view",headers=auth).status_code==401
    assert call(f,"customer",f"/tracking/{oid}")["location"]
    b=call(f,"rider",start,{"background":True})
    post("/tracking/native/sample",p,401)
    post("/tracking/native/stop",{},401)
    new={"Authorization":"Bearer "+b["credential"]}
    pb={**p,"share_id":b["shareId"],"observed_at":db.now()}
    post("/tracking/native/sample",pb,200,new)
    post("/tracking/native/stop",{},200,new)
    assert call(f,"customer",f"/tracking/{oid}")["location"] is None
    post("/tracking/native/sample",pb,401,new)
    d=call(f,"rider",start,{"background":True})
    new={"Authorization":"Bearer "+d["credential"]}
    post("/tracking/native/sample",{**pb,"share_id":d["shareId"]},200,new)
    with db.transaction(True) as tx:
        tx.execute("DELETE FROM sessions WHERE user_id=?",(u["rider"]["id"],))
    assert call(f,"customer",f"/tracking/{oid}")["location"] is None
    post("/tracking/native/sample",{**pb,"share_id":d["shareId"]},401,new)

def test_native_location_visibility_on_expiry_reassignment_and_block(fixture):
    f=fixture;c,u,_,_,_=f;ready_rider(f);oid=job(f)
    start=f"/rider/location/{oid}/start"
    def share():
        data=call(f,"rider",start,{"background":True})
        headers={"Authorization":"Bearer "+data["credential"]}
        sample={"order_id":oid,"lat":16.51,"lng":80.645,"accuracy":9,"observed_at":db.now(),"share_id":data["shareId"]}
        assert c.post("/api/v1/tracking/native/sample",headers=headers,json=sample).status_code==200
        return headers,sample
    def hidden(headers,sample):
        assert call(f,"customer",f"/tracking/{oid}")["location"] is None
        assert c.post("/api/v1/tracking/native/sample",headers=headers,json=sample).status_code==401
    h,s=share()
    with db.transaction(True) as tx:tx.execute("UPDATE rider_tracking_sessions SET expires_at=? WHERE order_id=?",(db.now()-1,oid))
    hidden(h,s)
    h,s=share()
    with db.transaction(True) as tx:tx.execute("UPDATE users SET blocked=1 WHERE id=?",(u["rider"]["id"],))
    hidden(h,s)
    with db.transaction(True) as tx:tx.execute("UPDATE users SET blocked=0 WHERE id=?",(u["rider"]["id"],))
    h,s=share()
    with db.transaction(True) as tx:tx.execute("UPDATE orders SET rider_id=NULL,rider_stage='' WHERE id=?",(oid,))
    hidden(h,s)
