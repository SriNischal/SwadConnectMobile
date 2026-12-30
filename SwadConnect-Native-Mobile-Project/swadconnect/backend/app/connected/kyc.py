"""Encrypted, human-reviewed KYC evidence. No government database or biometric verification."""
import base64
from typing import Literal, Annotated
from fastapi import APIRouter, Depends, Request, Query, Response
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction, one, rows, load, now, audit, notify
from .security import actor
from .validation import fail, text
from .api import throttle
from .field_crypto import seal, unseal, key
from .scale_config import enabled

router=APIRouter(tags=["Identity document review"],dependencies=[Depends(HTTPBearer(auto_error=False))])
P="/rider/operations/documents"
A="/admin/rider-operations/{rider_id}/documents"
Kind=Literal["identity","driving_licence","vehicle_registration","insurance"]

def required():
    return enabled("SWAD_REQUIRE_ONLINE_KYC")

def required_rider_kinds(r):
    vehicle=str(load(r["profile"]).get("vehicle","")).strip().lower()
    return ["identity"] if vehicle in ("cycle","bicycle","walking","on foot") else ["identity","driving_licence","vehicle_registration","insurance"]

def document_view(db,r):
    from .rider_ops import identity_digest
    ident=identity_digest(load(r["profile"]))
    docs=rows(db,"SELECT kind,version,identity_digest,status,submitted_at,reviewed_at,review_note FROM rider_verification_documents WHERE rider_id=? ORDER BY kind",(r["user_id"],))
    views=[dict(kind=d["kind"],version=d["version"],status=d["status"],current=d["identity_digest"]==ident,submittedAt=d["submitted_at"],reviewedAt=d["reviewed_at"],reviewNote=d["review_note"]) for d in docs]
    needed=required_rider_kinds(r)
    submitted=all(any(d["kind"]==k and d["current"] and d["status"] in ("pending","approved") for d in views) for k in needed)
    approved=all(any(d["kind"]==k and d["current"] and d["status"]=="approved" for d in views) for k in needed)
    return {"documents":views,"requiredKinds":needed,"documentReviewRequired":required(),"documentUploadEnabled":key() is not None,"documentsReady":submitted,"documentsApproved":approved}

def require_approved(db,r):
    if required():
        from .rider_ops import latest_verification, identity_digest
        v=latest_verification(db,r["user_id"])
        if not v or v["status"]!="approved" or v["review_mode"]!="document" or v["identity_digest"]!=identity_digest(load(r["profile"])) or not document_view(db,r)["documentsApproved"]:
            fail("Current rider documents and eligibility request must be reviewed before going online",409)

def aad(uid,kind,version):
    return f"swad:rider-document:v1:{uid}:{kind}:{version}"

class Upload(BaseModel):
    kind:Kind
    image_base64:str=Field(min_length=8,max_length=4194304)
    consent:bool

class Review(BaseModel):
    version:int=Field(ge=1)
    decision:Literal["approved","rejected"]
    note:str=Field(min_length=3,max_length=500)
    confirmed:bool

@router.get(P)
def get_documents(request:Request):
    from .rider_ops import rider
    with transaction() as db:
        u=actor(db,request,"rider");return document_view(db,rider(db,u["id"]))

@router.post(P,status_code=201)
def upload(body:Upload,request:Request):
    from .rider_ops import rider, identity_digest, end_session
    from .partner_ops import sanitized_image
    throttle(request,"rider-doc-upload",8)
    if not body.consent:fail("Confirm that the image is necessary and redacted, and you consent to review")
    if not key():fail("Secure document upload is not configured",503)
    with transaction() as db:
        u=actor(db,request,"rider");r=rider(db,u["id"]);ident=identity_digest(load(r["profile"]))
    image=sanitized_image(body.image_base64)
    with transaction(True) as db:
        u=actor(db,request,"rider");r=rider(db,u["id"])
        if ident!=identity_digest(load(r["profile"])):fail("Profile changed; refresh and retry",409)
        if one(db,"SELECT id FROM orders WHERE rider_id=? AND status NOT IN ('cancelled','rejected','delivered')",(u["id"],)):fail("Finish active deliveries before replacing verification documents",409)
        old=one(db,"SELECT version FROM rider_verification_documents WHERE rider_id=? AND kind=? FOR UPDATE",(u["id"],body.kind))
        version=old["version"]+1 if old else 1
        t=now()
        db.execute("""INSERT INTO rider_verification_documents(rider_id,kind,version,identity_digest,image,status,submitted_at)
        VALUES(?,?,?,?,?,'pending',?) ON CONFLICT(rider_id,kind) DO UPDATE SET version=excluded.version,identity_digest=excluded.identity_digest,
        image=excluded.image,status='pending',submitted_at=excluded.submitted_at,reviewed_at=NULL,reviewer_id=NULL,review_note=''""",
        (u["id"],body.kind,version,ident,seal(image,aad(u["id"],body.kind,version)),t))
        end_session(db,r,t)
        db.execute("DELETE FROM dispatch_positions WHERE rider_id=?",(u["id"],))
        db.execute("""UPDATE rider_profiles SET kyc=CASE WHEN kyc='suspended' THEN 'suspended' ELSE 'pending' END,
          online=0,mins=mins+CASE WHEN online=1 THEN greatest(0,(?-since)/60000) ELSE 0 END WHERE user_id=?""",(t,u["id"]))
        db.execute("UPDATE rider_verification_requests SET status='superseded' WHERE rider_id=? AND status='pending'",(u["id"],))
        audit(db,u["id"],f"Rider submitted {body.kind} version {version}")
        return document_view(db,rider(db,u["id"]))

@router.get(A)
def admin_documents(rider_id:int,request:Request):
    from .rider_ops import rider
    with transaction() as db:
        actor(db,request,"admin");return document_view(db,rider(db,rider_id))

@router.get(A+"/{kind}/image")
def view_image(rider_id:int,kind:Kind,request:Request,response:Response,version:Annotated[int,Query(ge=1)]):
    throttle(request,"rider-doc-view",30)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        d=one(db,"SELECT image FROM rider_verification_documents WHERE rider_id=? AND kind=? AND version=?",(rider_id,kind,version))
        if not d:fail("Document changed or not found",404)
        image=unseal(d["image"],aad(rider_id,kind,version))
        audit(db,u["id"],f"Admin viewed rider #{rider_id} {kind} version {version}")
        response.headers["Cache-Control"]="private, no-store"
        return {"imageData":"data:image/jpeg;base64,"+base64.b64encode(image).decode("ascii")}

@router.post(A+"/{kind}/review")
def review(rider_id:int,kind:Kind,body:Review,request:Request):
    from .rider_ops import rider,identity_digest
    note=text(body.note,500,True)
    if not body.confirmed or len(note)<3:fail("Confirm manual review and provide a non-sensitive note")
    with transaction(True) as db:
        u=actor(db,request,"admin");r=rider(db,rider_id)
        d=one(db,"SELECT * FROM rider_verification_documents WHERE rider_id=? AND kind=? FOR UPDATE",(rider_id,kind))
        if not d or d["version"]!=body.version or d["status"]!="pending" or d["identity_digest"]!=identity_digest(load(r["profile"])):fail("Document changed, outdated or already reviewed",409)
        db.execute("UPDATE rider_verification_documents SET status=?,reviewed_at=?,reviewer_id=?,review_note=? WHERE rider_id=? AND kind=?",(body.decision,now(),u["id"],note,rider_id,kind))
        notify(db,rider_id,"Verification document reviewed",f"Your {kind.replace('_',' ')} document was {body.decision}. See verification tools.")
        audit(db,u["id"],f"Admin reviewed rider #{rider_id} {kind} version {body.version}: {body.decision}")
        return document_view(db,r)
