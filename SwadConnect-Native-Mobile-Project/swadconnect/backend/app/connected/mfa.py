"""RFC 6238-style six-digit TOTP; server accepts a small clock window, never a reused step."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from .db import one,now
from .field_crypto import seal,unseal
from .scale_config import enabled

def required():return enabled("SWAD_ADMIN_MFA_REQUIRED")
def factor(db,uid):return one(db,"SELECT * FROM admin_mfa WHERE user_id=?",(uid,))
def protected(db,user):
    from .staff_policy import managed
    if user["role"] in ("admin","partner") and managed(db,user["id"]):return True
    if user["role"]!="admin":return False
    rec=factor(db,user["id"])
    return required() or bool(rec and rec["enabled"])

def secret():return base64.b32encode(secrets.token_bytes(20)).decode("ascii")
def aad(uid):return f"swad:admin-totp:v1:{uid}"
def store_pending(db,uid):
    s=secret()
    db.execute("""INSERT INTO admin_mfa(user_id,secret,enabled,pending_until,last_step)
        VALUES(?,?,false,?,-1) ON CONFLICT(user_id) DO UPDATE SET secret=excluded.secret,pending_until=excluded.pending_until,last_step=-1
        WHERE NOT admin_mfa.enabled""",(uid,seal(s.encode(),aad(uid)),now()+600000))
    return s

def totp(secret_value,step):
    digest=hmac.new(base64.b32decode(secret_value),struct.pack(">Q",step),hashlib.sha1).digest()
    i=digest[-1]&15
    return f"{(struct.unpack('>I',digest[i:i+4])[0]&0x7fffffff)%1000000:06d}"

def check(db,rec,code,confirm=False):
    if not rec or not code or len(code)!=6 or not code.isascii() or not code.isdigit():return False
    if confirm:
        if rec["enabled"] or rec["pending_until"]<=now():return False
    elif not rec["enabled"]:return False
    s=unseal(rec["secret"],aad(rec["user_id"])).decode("ascii")
    current=int(time.time())//30
    for step in (current,current-1,current+1):
        if step>rec["last_step"] and hmac.compare_digest(totp(s,step),code):
            return db.execute("""UPDATE admin_mfa SET last_step=?,enabled=true,pending_until=0
                WHERE user_id=? AND last_step<? AND enabled=?""",(step,rec["user_id"],step,not confirm)).rowcount==1
    return False
