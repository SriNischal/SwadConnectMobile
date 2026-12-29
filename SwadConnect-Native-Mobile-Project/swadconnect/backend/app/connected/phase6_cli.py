"""Offline operator procedures. Run against the intended DB only after backup.
No implicit destructive changes. Keep field key in .env/secret manager.
"""
import argparse
import getpass
from .db import initialize,transaction,one,rows,audit,shutdown
from .security import verify_password,event
from .customer_ops import revoke_sessions
from . import field_crypto,mfa

def main():
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=["enroll-admin-mfa","reset-admin-mfa","encrypt-documents"])
    p.add_argument("--email")
    args=p.parse_args()
    if field_crypto.key() is None:p.error("Set SWAD_FIELD_ENCRYPTION_KEY before using this command")
    initialize()
    try:
        if args.command=="encrypt-documents":
            if input("Type ENCRYPT DOCUMENTS after backing up the intended database: ")!="ENCRYPT DOCUMENTS":p.error("Cancelled")
            count=0
            while True:
                with transaction(True) as db:
                    batch=rows(db,"SELECT restaurant_id,kind,image FROM restaurant_verification_documents WHERE NOT image_encrypted LIMIT 25 FOR UPDATE")
                    for d in batch:
                        encrypted=field_crypto.seal(bytes(d["image"]),field_crypto.document_aad(d["restaurant_id"],d["kind"]))
                        db.execute("UPDATE restaurant_verification_documents SET image=?,image_encrypted=true WHERE restaurant_id=? AND kind=?",(encrypted,d["restaurant_id"],d["kind"]))
                        count+=1
                if not batch:break
            print(f"Encrypted {count} legacy documents; earlier database backups still require protection.")
        else:
            if not args.email:p.error("--email required")
            password=getpass.getpass("Current admin password: ")
            with transaction(True) as db:
                u=one(db,"SELECT * FROM users WHERE role='admin' AND blocked=0 AND lower(email)=?",(args.email.strip().lower(),))
                if not u or not verify_password(password,u["password"]):p.error("Authentication failed")
                rec=mfa.factor(db,u["id"])
                if args.command=="reset-admin-mfa":
                    if input("After independent identity verification, type RESET ADMIN MFA: ")!="RESET ADMIN MFA":p.error("Cancelled")
                    db.execute("DELETE FROM admin_mfa WHERE user_id=?",(u["id"],))
                    revoke_sessions(db,u["id"]);event(db,u["id"],"mfa_operator_reset");audit(db,u["id"],"Operator reset admin authenticator; reenrollment required")
                    print("Authenticator removed. Immediately reenroll offline before allowing admin traffic.")
                    return
                if rec and rec["enabled"]:p.error("Authenticator already enabled; use authorized recovery process")
                uid=u["id"];secret=mfa.store_pending(db,uid)
            print("Manual authenticator setup key (private; do not save in logs):",secret)
            code=getpass.getpass("Enter current 6-digit authenticator code: ")
            with transaction(True) as db:
                if not mfa.check(db,mfa.factor(db,uid),code,confirm=True):p.error("Invalid or expired code")
                revoke_sessions(db,uid);event(db,uid,"mfa_enabled");audit(db,uid,"Authenticator enrolled through operator CLI")
            print("Authenticator enabled. Sign in again with password and authenticator.")
    finally:shutdown()
if __name__=="__main__":main()
