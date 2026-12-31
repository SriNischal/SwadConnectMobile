"""Password and opaque session authentication, without relying on browser role flags."""
import hashlib
import hmac
import secrets
import time
from . import mfa,staff_policy
from fastapi import HTTPException, Request
from .db import now, one, insert, transaction, notify

SESSION_MS = 12 * 60 * 60 * 1000
CUSTOMER_REFRESH_MS = 7 * 24 * 60 * 60 * 1000
PHONE_ONLY_DOMAIN = "@phone-account.invalid"


def password_hash(password):
    salt = secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + ":" + value


def verify_password(password, stored):
    try:
        salt, expected = stored.split(":")
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8,p=1).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def event(db,uid,kind):
    # Fixed event names, no credential/token/IP/OTP or arbitrary provider text.
    sid=insert(db,"INSERT INTO security_events(user_id,event,at) VALUES(?,?,?)",(uid,kind,now()))
    from .fraud_rules import auth_event
    auth_event(db,uid,kind,sid)

def device_label(request):
    ua=(request.headers.get("User-Agent","")[:512].lower() if request else "")
    return next((label for pattern,label in (("android","Android"),("iphone","iPhone"),("ipad","iPad"),("windows","Windows"),("macintosh","Mac"),("linux","Linux")) if pattern in ua),"Other device")

def public_email(user):
    return "" if user.get("phone_only") else user["email"]

def session(db, user, request=None, method="password"):
    token = secrets.token_urlsafe(40)
    t=now()
    label=device_label(request)
    if request:
        existing=one(db,"SELECT 1 FROM sessions WHERE user_id=? AND expires>? LIMIT 1",(user["id"],t))
        familiar=one(db,"SELECT 1 FROM sessions WHERE user_id=? AND device=? AND expires>? LIMIT 1",(user["id"],label,t))
        failures=one(db,"SELECT count(*) n FROM security_events WHERE user_id=? AND at>? AND event IN ('sign_in_failed','mfa_failed')",(user["id"],t-900000))["n"]
        if (existing and not familiar and label!="Other device") or failures>=3:
            event(db,user["id"],"unusual_sign_in")
            # In-app only; do not reveal device/address details in push payloads.
            notify(db,user["id"],"Review recent sign-in","A different device category or repeated failed attempts preceded this sign-in. Review Account security if this was not you.",push=False)
    db.execute("INSERT INTO sessions(digest,user_id,expires,created_at,device,auth_method) VALUES(?,?,?,?,?,?)",
        (token_hash(token),user["id"],t+(900000 if method=="staff_setup" else SESSION_MS),t,label,method))
    event(db,user["id"],"sign_in_"+method)
    result={"access_token":token,"token_type":"bearer","expires_at":t+(900000 if method=="staff_setup" else SESSION_MS),
            "user":{"id":user["id"],"name":user["name"],"role":user["role"],"email":public_email(user),"phoneOnly":bool(user.get("phone_only"))}}
    # Opt in only customer sessions. Other roles retain legacy 12-hour tokens,
    # including active rider tracking capability bindings.
    if user["role"]=="customer" and request and request.headers.get("X-Swad-Session")=="rotate-v1":
        refresh=secrets.token_urlsafe(40)
        rec=one(db,"UPDATE sessions SET refresh_until=? WHERE digest=? RETURNING session_id",(t+CUSTOMER_REFRESH_MS,token_hash(token)))
        db.execute("INSERT INTO customer_refresh_tokens(digest,session_id,created_at) VALUES(?,?,?)",(token_hash(refresh),rec["session_id"],t))
        result.update(refresh_token=refresh,refresh_expires_at=t+CUSTOMER_REFRESH_MS)
    return result


def actor(db, request: Request, role=None):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(401, "Sign in to continue")
    user = one(db, """SELECT u.*,s.auth_method AS session_method FROM sessions s JOIN users u ON u.id=s.user_id
                    WHERE s.digest=? AND s.expires>?""", (token_hash(header[7:]), now()))
    if not user or user["blocked"]:
        raise HTTPException(401, "Session expired or account disabled")
    staff=staff_policy.managed(db,user["id"]) if user["role"] in ("admin","partner") else None
    if staff:request.state.staff_actor=user["id"]
    if not staff and mfa.protected(db,user) and user["session_method"]!="password_totp":
        raise HTTPException(401,"Admin authenticator sign-in required")
    if staff and user["session_method"] not in ("staff_setup","password_totp"):
        raise HTTPException(401,"Staff authenticator sign-in required")
    if role and user["role"] != role:
        raise HTTPException(403, "This account cannot access that application")
    if not getattr(request.state,"rate_checked",False):
        from .rate_limit import check_user
        request.state.rate_checked=True
        if not check_user(request,user["id"]):
            raise HTTPException(429,"Too many requests. Please retry shortly.",headers={"Retry-After":"60"})
    if staff:staff_policy.enforce(db,request,user,staff)
    return user


def create_user(db, email, name, password, role):
    if role not in ("admin","customer","partner","rider"):
        raise HTTPException(400,"Unknown account role")
    if not (8 <= len(password) <= 128):
        raise HTTPException(422,"Password must have 8–128 characters")
    email=email.strip().lower()
    name=name.strip()
    if not name or len(name)>100 or email.endswith(PHONE_ONLY_DOMAIN) or "@" not in email or len(email)>254 or "." not in email.split("@")[-1]:
        raise HTTPException(422,"Enter a valid name and email address")
    if one(db,"SELECT id FROM users WHERE lower(email)=?",(email,)):
        raise HTTPException(409,"An account already exists for this email")
    uid=insert(db,"INSERT INTO users(email,name,password,role,created_at) VALUES(?,?,?,?,?)",(email,name,password_hash(password),role,now()))
    return one(db,"SELECT * FROM users WHERE id=?",(uid,))
