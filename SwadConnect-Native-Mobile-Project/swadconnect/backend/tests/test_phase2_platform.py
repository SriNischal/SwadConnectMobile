import base64
import hashlib
import io
import json
import os
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from app.connected import db, media_store, telemetry, domain
from app.connected.photos import save_photo
from app.main import create_app
from app.cloud_entry import configure
from tests.postgres_fixture import isolated_postgres
from PIL import Image


class FakeObjects:
    def __init__(self):self.objects={};self.fail=False
    def put_object(self,**kw):
        if self.fail:raise OSError()
        self.objects[kw["Key"]]=kw["Body"]
    def get_object(self,**kw):
        if self.fail:raise OSError()
        b=self.objects[kw["Key"]]
        return {"Body":io.BytesIO(b),"ContentLength":len(b)}
    def delete_object(self,**kw):self.objects.pop(kw["Key"],None)


def test_binary_handover_key_preserved():
    key=bytes(range(32))
    with patch.dict(os.environ,{"SWAD_HANDOVER_KEY_BASE64":base64.b64encode(key).decode()}):
        assert domain.handover_key()==key


def test_config_loader_bootstrap_does_not_need_runtime_password(monkeypatch):
    monkeypatch.setenv("SWAD_DB_HOST","db.example")
    monkeypatch.delenv("SWAD_DB_USER",raising=False)
    monkeypatch.setenv("SWAD_SECRET_CONFIG",'{}')
    monkeypatch.delenv("SWAD_ENVIRONMENT",raising=False)
    configure()


def test_secret_loader_rejects_security_override(monkeypatch):
    monkeypatch.setenv("SWAD_SECRET_CONFIG",'{"SWAD_RUN_MIGRATIONS":"true"}')
    with pytest.raises(ValueError):configure()


def test_structured_telemetry_does_not_log_secret_or_query(capsys,monkeypatch):
    monkeypatch.setenv("SWAD_TELEMETRY_ENABLED","true")
    class Route:path="/api/v1/orders/{order_id}"
    class Request:
        method="POST"
        scope={"route":Route()}
        url="/api/v1/orders/987?token=secret"
        headers={"Authorization":"Bearer secret"}
    telemetry.request_event(Request(),"request-id",503,3.5)
    output=capsys.readouterr().out
    parsed=json.loads(output)
    assert parsed["Errors5xx"]==1 and parsed["route"]==Route.path
    # Check all emitted fields except the independently generated numeric clock timestamp.
    # A timestamp can contain the sample order ID digits without leaking any request data.
    assert isinstance(parsed["_aws"].pop("Timestamp"),int)
    redacted_clock=json.dumps(parsed)
    assert parsed["LatencyMs"]==3.5 and "secret" not in output and "987" not in redacted_clock
    assert parsed["_aws"]["CloudWatchMetrics"][0]["Dimensions"]==[["Environment","Service"]]


def test_migration_gate_and_release_health():
    with isolated_postgres():
        with patch.dict(os.environ,{"SWAD_RUN_MIGRATIONS":"true"}):
            db.initialize()
            assert 13 in db.required_versions()
            with db.transaction(True) as tx:
                tx.execute("DELETE FROM swad_schema_migrations WHERE version=13")
            with patch.dict(os.environ,{"SWAD_RUN_MIGRATIONS":"false"}):
                with pytest.raises(RuntimeError):db.initialize()
            # Restore only the removed ledger row; DDL already applied.
            with db.transaction(True) as tx:
                tx.execute("INSERT INTO swad_schema_migrations VALUES(13,?)",(db.now(),))
            with patch.dict(os.environ,{"SWAD_RUN_MIGRATIONS":"false","SWAD_RELEASE":"qa-test"}):
                with TestClient(create_app()) as client:
                    assert client.get("/version").json()["release"]=="qa-test"
                    assert client.get("/live").status_code==200
                    assert client.get("/ready").status_code==200


def test_catalogue_object_mirror_fallback_and_deletion():
    from app.connected.security import create_user
    from app.connected.domain import DEFAULT_PROFILE
    from app.connected.db import dump,insert
    image=Image.new("RGB",(32,32),(255,0,0))
    buf=io.BytesIO();image.save(buf,"JPEG")
    value="data:image/jpeg;base64,"+base64.b64encode(buf.getvalue()).decode()
    fake=FakeObjects()
    with isolated_postgres(),patch.dict(os.environ,{"SWAD_MEDIA_BUCKET":"test-only"}),patch.object(media_store,"client",return_value=fake):
        with TestClient(create_app()) as client:
            with db.transaction(True) as tx:
                owner=create_user(tx,"object@example.test","Fixture","FixturePassword123!","partner")
                rid=insert(tx,"INSERT INTO restaurants(public_id,owner_id,profile,status,accepting,docs_checked,sections) VALUES(?,?,?,'approved',1,1,?)",
                  ("phase2-fixture",owner["id"],dump(DEFAULT_PROFILE),"[]"))
                path=save_photo(tx,rid,value)
            first=client.get(path);assert first.status_code==200
            assert media_store.mirror_batch()==1
            assert media_store.mirror_batch()==0
            assert client.get(path).content==first.content
            assert client.get(path,headers={"If-None-Match":first.headers["etag"]}).status_code==304
            key=next(iter(fake.objects))
            assert hashlib.sha256(fake.objects[key]).hexdigest() in key
            fake.objects[key]=b"corrupt"
            assert client.get(path).content==first.content
            fake.fail=True
            assert client.get(path).content==first.content
            fake.fail=False
            with db.transaction(True) as tx:
                tx.execute("DELETE FROM catalogue_photos WHERE id=?",(path.rsplit("/",1)[1],))
            assert client.get(path).status_code==404
            assert media_store.delete_batch()==1
            assert not fake.objects


def test_private_document_ciphertext_mirror():
    from app.connected.security import create_user
    from app.connected.domain import DEFAULT_PROFILE
    from app.connected.db import dump,insert
    from app.connected.field_crypto import seal,document_aad,unseal
    key=base64.urlsafe_b64encode(bytes(range(32))).decode()
    fake=FakeObjects()
    with isolated_postgres(),patch.dict(os.environ,{"SWAD_MEDIA_BUCKET":"test-only","SWAD_FIELD_ENCRYPTION_KEY":key}),patch.object(media_store,"client",return_value=fake):
        db.initialize()
        with db.transaction(True) as tx:
            owner=create_user(tx,"private@example.test","Fixture","FixturePassword123!","partner")
            rid=insert(tx,"INSERT INTO restaurants(public_id,owner_id,profile,status,accepting,docs_checked,sections) VALUES(?,?,?,'approved',1,1,?)",
                ("private-fixture",owner["id"],dump(DEFAULT_PROFILE),"[]"))
            cipher=seal(b"private fixture",document_aad(rid,"fssai"))
            tx.execute("""INSERT INTO restaurant_verification_documents
                 (restaurant_id,kind,version,identity_digest,image,image_encrypted,status,submitted_at)
                 VALUES(?,'fssai',1,?, ?,true,'pending',?)""",(rid,"fixture",cipher,db.now()))
        assert media_store.mirror_documents()==1
        with db.transaction() as tx:
            doc=db.one(tx,"SELECT * FROM restaurant_verification_documents WHERE restaurant_id=?",(rid,))
        obj=doc["object_key"]
        assert obj.startswith("verification/") and fake.objects[obj]==cipher and b"private fixture" not in fake.objects[obj]
        assert unseal(media_store.document_content(doc),document_aad(rid,"fssai"))==b"private fixture"
        with db.transaction(True) as tx:
            tx.execute("UPDATE restaurant_verification_documents SET version=2,image=? WHERE restaurant_id=?",
              (seal(b"new private fixture",document_aad(rid,"fssai")),rid))
        assert media_store.delete_batch()==1 and obj not in fake.objects
        assert media_store.mirror_documents()==1
