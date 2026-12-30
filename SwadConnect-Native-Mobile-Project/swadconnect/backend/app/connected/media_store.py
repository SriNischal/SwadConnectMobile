"""Optional private S3 mirror for validated public catalogue JPEGs.
Only existing catalogue rows are served; S3 is not a public source of authority.
Private verification documents never enter the public photo path.
"""
import hashlib
import logging
import os
from functools import lru_cache

from .db import one, rows, transaction

log = logging.getLogger("swad.media")


def bucket():
    return os.getenv("SWAD_MEDIA_BUCKET", "").strip()


@lru_cache(maxsize=1)
def client():
    import boto3
    from botocore.config import Config
    return boto3.client("s3", config=Config(connect_timeout=2, read_timeout=4,
                                          retries={"total_max_attempts": 2}))


def object_key(photo):
    return f"catalogue/{photo['id']}/{photo['digest']}.jpg"


def mirror_batch(limit=10):
    if not bucket():
        return 0
    with transaction() as db:
        batch = rows(db, """SELECT id,digest,content FROM catalogue_photos
             WHERE object_key IS NULL ORDER BY created_at,id LIMIT ?""", (max(1, min(limit, 20)),))
    count = 0
    for photo in batch:
        key = object_key(photo)
        content = bytes(photo["content"])
        if hashlib.sha256(content).hexdigest() != photo["digest"]:
            log.error("Catalogue content checksum mismatch")
            continue
        try:
            client().put_object(Bucket=bucket(), Key=key, Body=content,
                                ContentType="image/jpeg", ServerSideEncryption="AES256",
                                Metadata={"sha256": photo["digest"]})
            with transaction(True) as db:
                updated = db.execute("""UPDATE catalogue_photos SET object_key=?
                     WHERE id=? AND digest=? AND object_key IS NULL""",
                     (key, photo["id"], photo["digest"])).rowcount
                count += updated
                if not updated and not one(db,"SELECT 1 FROM catalogue_photos WHERE id=? AND digest=?",(photo["id"],photo["digest"])):
                    db.execute("INSERT INTO media_object_deletes VALUES(?) ON CONFLICT DO NOTHING",(key,))
        except Exception as exc:
            # S3 outage must not block orders or maintenance. No user data in logs.
            log.warning("Catalogue mirror unavailable (%s)", type(exc).__name__)
            break
    return count


def read_object(photo):
    if not bucket() or photo.get("object_key") != object_key(photo):
        return None
    try:
        result = client().get_object(Bucket=bucket(), Key=photo["object_key"])
        stream = result["Body"]
        try:
            if not 0 < result["ContentLength"] <= 1_500_000:
                return None
            content = stream.read(1_500_001)
            if hashlib.sha256(content).hexdigest() == photo["digest"]:
                return content
        finally:
            stream.close()
    except Exception as exc:
        log.warning("Catalogue object unavailable (%s)", type(exc).__name__)
    return None


def delete_batch(limit=20):
    if not bucket():
        return 0
    with transaction() as db:
        pending=rows(db,"SELECT object_key FROM media_object_deletes ORDER BY object_key LIMIT ?",(limit,))
    count=0
    for item in pending:
        key=item["object_key"]
        try:
            client().delete_object(Bucket=bucket(),Key=key)
            with transaction(True) as db:
                count+=db.execute("DELETE FROM media_object_deletes WHERE object_key=?",(key,)).rowcount
        except Exception as exc:
            log.warning("Catalogue mirror cleanup unavailable (%s)",type(exc).__name__)
            break
    return count


def verification_key(doc):
    digest=hashlib.sha256(bytes(doc["image"])).hexdigest()
    return f"verification/{doc['restaurant_id']}/{doc['kind']}/{doc['version']}/{digest}.bin"


def mirror_documents(limit=5):
    """Only authenticated ciphertext is copied; no plaintext or public URL."""
    if not bucket():return 0
    with transaction() as db:
        batch=rows(db,"""SELECT restaurant_id,kind,version,image FROM restaurant_verification_documents
            WHERE image_encrypted AND object_key IS NULL ORDER BY restaurant_id,kind LIMIT ?""",(max(1,min(limit,10)),))
    count=0
    for doc in batch:
        key=verification_key(doc)
        content=bytes(doc["image"])
        try:
            client().put_object(Bucket=bucket(),Key=key,Body=content,ContentType="application/octet-stream",
                                ServerSideEncryption="AES256",Metadata={"sha256":hashlib.sha256(content).hexdigest()})
            with transaction(True) as db:
                saved=db.execute("""UPDATE restaurant_verification_documents SET object_key=?
                     WHERE restaurant_id=? AND kind=? AND version=? AND image=? AND image_encrypted AND object_key IS NULL""",
                     (key,doc["restaurant_id"],doc["kind"],doc["version"],content)).rowcount
                count+=saved
                if not saved and not one(db,"SELECT 1 FROM restaurant_verification_documents WHERE object_key=?",(key,)):
                    db.execute("INSERT INTO media_object_deletes VALUES(?) ON CONFLICT DO NOTHING",(key,))
        except Exception as exc:
            log.warning("Encrypted document mirror unavailable (%s)",type(exc).__name__)
            break
    return count


def document_content(doc):
    # Caller has already performed admin/session/ownership authorization.
    fallback=bytes(doc["image"])
    if not bucket() or not doc["image_encrypted"] or doc.get("object_key")!=verification_key(doc):
        return fallback
    try:
        result=client().get_object(Bucket=bucket(),Key=doc["object_key"])
        stream=result["Body"]
        try:
            if 0<result["ContentLength"]<=2097180:
                content=stream.read(2097181)
                if hashlib.sha256(content).digest()==hashlib.sha256(fallback).digest():
                    return content
        finally:stream.close()
    except Exception as exc:
        log.warning("Encrypted document object unavailable (%s)",type(exc).__name__)
    return fallback
