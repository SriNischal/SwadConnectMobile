"""Deployment-readiness regression tests against isolated PostgreSQL."""
import pytest
from tests.test_phase3 import fixture, cart

def call(f,role,endpoint,body=None,status=200,**params):
    c,u,h,r,did=f
    resp=c.request("POST" if body is not None else "GET","/api/v1"+endpoint,headers=h[role],json=body,params=params)
    assert resp.status_code==status,(endpoint,resp.text)
    return resp.json()
from app.connected import db, reconciliation, providers

CITY="Vijayawada"
AREA="Benz Circle"
POINTS=[{"lat":16.50,"lng":80.64},{"lat":16.50,"lng":80.65},{"lat":16.52,"lng":80.65},{"lat":16.52,"lng":80.64}]

def test_boundary_access_validation_and_checkout(fixture,monkeypatch):
    c,u,h,r,did=fixture
    z=call(fixture,"admin","/admin/delivery-zones",dict(city=CITY,area=AREA,enabled=True,radius_km=5,minimum=0))
    path=f"/admin/delivery-zones/{z['id']}/boundary"
    call(fixture,"customer",path,{"points":POINTS},status=403)
    call(fixture,"admin",path,{"points":[POINTS[0],POINTS[2],POINTS[1],POINTS[3]]},status=422)
    assert call(fixture,"admin",path,{"points":POINTS})["points"]==POINTS
    assert call(fixture,"admin",path)["points"]==POINTS
    assert call(fixture,"customer","/customer/serviceability",restaurant_id=r["public_id"],address_id="customer-address")["serviceable"]
    call(fixture,"stranger","/customer/serviceability",restaurant_id=r["public_id"],address_id="customer-address",status=409)
    monkeypatch.setattr(providers,"maps_enabled",lambda:True)
    monkeypatch.setattr(providers,"route",lambda *_:{"distanceMeters":340,"duration":"60s"})
    assert call(fixture,"customer","/customer/serviceability",restaurant_id=r["public_id"],address_id="customer-address",road=True)["roadDurationSeconds"]==60
    body=cart(fixture)
    # Still within the radius but outside the configured destination polygon.
    with db.transaction(True) as tx:
        a=db.load(db.one(tx,"SELECT data FROM addresses WHERE id='customer-address'")["data"])
        a["coordinates"]["lng"]=80.651
        tx.execute("UPDATE addresses SET data=? WHERE id='customer-address'",(db.dump(a),))
    call(fixture,"customer","/customer/cart/quote",body,status=409)
    assert not call(fixture,"customer","/customer/discovery/page",city=CITY,area=AREA,lat=16.51,lng=80.651)["items"]
    assert not call(fixture,"customer","/customer/discovery/page",city=CITY,area=AREA)["items"]
    call(fixture,"admin",path,{"points":None})
    call(fixture,"customer","/customer/cart/quote",cart(fixture))

def test_preview_keyword_filters_and_paged_favourites(fixture):
    c,u,h,r,did=fixture
    with db.transaction(True) as tx:
        for i in range(28):
            db.insert(tx,"INSERT INTO dishes(public_id,restaurant_id,data) VALUES(?,?,?)",
                (f"new-dish-{i}",r["id"],db.dump(dict(n=f"Tomato meal {i}",sec="Meals",price=159,prep=10,veg=True,on=True,img="",protein=25))))
            tx.execute("INSERT INTO favourites VALUES(?,?,?)",(u["customer"]["id"],r["id"],f"new-dish-{i}"))
        tx.execute("INSERT INTO favourites VALUES(?,?,'')",(u["customer"]["id"],r["id"]))
    params=dict(city=CITY,area=AREA,lat=16.51,lng=80.646)
    preview=call(fixture,"customer","/customer/discovery/page",kind="restaurants",preview=True,**params)
    assert len(preview["items"][0]["restaurant"]["menu"])==8
    assert not preview["items"][0]["restaurant"]["reviews"]
    v=call(fixture,"customer","/customer/view",path="/",city=CITY,bounded_catalogue=True)
    assert v["catalogue"]==[]
    account=call(fixture,"customer","/customer/view",path="/account",city=CITY,bounded_catalogue=True)
    assert account["orders"]==account["catalogue"]==[] and account["accountSummary"]["orders"]==0
    result=call(fixture,"customer","/customer/discovery/page",q="meal tomato",search_mode="keywords",limit=9,min_protein=25,min_price=99,max_price=199,**params)
    assert len(result["items"])==9 and result["hasMore"]
    literal=call(fixture,"customer","/customer/discovery/page",q="meal tomato",**params)
    assert literal["items"]==[]
    ids=[];cursor=None
    while True:
        fav=call(fixture,"customer","/customer/favourites/page",kind="dishes",limit=7,**params,**({"cursor":cursor} if cursor else {}))
        ids.extend(x["dish"]["id"] for x in fav["items"])
        assert len(fav["items"])<=7 and all(x["available"] for x in fav["items"])
        if not fav["hasMore"]:break
        cursor=fav["nextCursor"]
    assert len(ids)==len(set(ids))==28
    assert not call(fixture,"stranger","/customer/favourites/page",kind="dishes",**params)["items"]
    assert len(call(fixture,"customer","/customer/favourites/page",kind="restaurants",**params)["items"])==1

def test_provider_observations_do_not_mutate_payments(fixture,monkeypatch):
    c,u,h,r,did=fixture
    t=db.now();old=t-10*60_000
    with db.transaction(True) as tx:
        for i,gid,status in (("a","order_a","pending"),("b",None,"creating"),("c","order_c","pending")):
            tx.execute("""INSERT INTO payment_intents(id,customer_id,idempotency,amount,checkout_data,status,gateway_order_id,created_at,updated_at)
                          VALUES(?,?,?,10000,'{}',?,?,?,?)""",(i,u["customer"]["id"],i,status,gid,old,old))
    monkeypatch.setattr(providers,"razorpay_enabled",lambda:True)
    def gateway(path,data=None):
        assert data is None # no provider writes
        gid=path.split("/")[2]
        pay={"id":"pay_"+gid[-1],"order_id":gid,"currency":"INR","status":"captured","amount":10000}
        return {"count":1,"items":[pay]} if gid=="order_a" else {"count":2,"items":[pay,{**pay,"id":"pay_other"}]}
    monkeypatch.setattr(providers,"razorpay",gateway)
    assert reconciliation.collect_batch(t)==3
    assert reconciliation.collect_batch(t+1000)==0
    evidence=call(fixture,"admin","/admin/reconciliation/page",limit=1)
    assert evidence["hasMore"] and evidence["nextCursor"]
    next_page=call(fixture,"admin","/admin/reconciliation/page",limit=2,cursor=evidence["nextCursor"])
    outcomes={x["payment_id"]:x["outcome"] for x in evidence["items"]+next_page["items"]}
    assert outcomes=={"a":"single_capture","b":"creation_uncertain","c":"multiple_captures"}
    call(fixture,"customer","/admin/reconciliation/page",status=403)
    with db.transaction() as tx:
        assert not db.one(tx,"SELECT 1 FROM payment_intents WHERE gateway_payment_id IS NOT NULL OR order_id IS NOT NULL")
        assert not db.one(tx,"SELECT 1 FROM orders")

def test_rating_rollup_updates(fixture):
    c,u,h,r,did=fixture
    with db.transaction(True) as tx:
        oid=db.insert(tx,"""INSERT INTO orders(customer_id,restaurant_id,status,created_at,payload,code_digest,code_secret,idempotency)
        VALUES(?,?,'delivered',?,'{}','code','secret','rollup')""",(u["customer"]["id"],r["id"],db.now()))
        tx.execute("INSERT INTO ratings(order_id,food,rider,text) VALUES(?,5,4,'Good')",(oid,))
        assert db.one(tx,"SELECT rating_count,food_sum FROM restaurant_rating_summary WHERE restaurant_id=?",(r["id"],))=={"rating_count":1,"food_sum":5}
        tx.execute("UPDATE ratings SET food=3 WHERE order_id=?",(oid,))
        assert db.one(tx,"SELECT food_sum FROM restaurant_rating_summary WHERE restaurant_id=?",(r["id"],))["food_sum"]==3
        tx.execute("DELETE FROM ratings WHERE order_id=?",(oid,))
        assert db.one(tx,"SELECT rating_count FROM restaurant_rating_summary WHERE restaurant_id=?",(r["id"],))["rating_count"]==0

def test_global_filters_and_readiness(fixture,monkeypatch):
    c,u,h,r,did=fixture
    params=dict(city=CITY,area=AREA,kind="restaurants",sort="costHigh",preview=True)
    assert len(call(fixture,"customer","/customer/discovery/page",under30=True,high_protein=True,**params)["items"])==1
    assert not call(fixture,"customer","/customer/discovery/page",rated4=True,**params)["items"]
    assert not call(fixture,"customer","/customer/discovery/page",egg=True,**params)["items"]
    assert c.get("/ready").status_code==200
    monkeypatch.setenv("SWAD_PHASE1_REQUIRE_WORKER","true")
    assert c.get("/ready").status_code==503
    with db.transaction(True) as tx:
        tx.execute("INSERT INTO background_jobs(job_key,kind,status,available_at,created_at,finished_at) VALUES('ready-fixture','maintenance','done',?,?,?)",(db.now(),db.now(),db.now()))
    assert c.get("/ready").status_code==200
