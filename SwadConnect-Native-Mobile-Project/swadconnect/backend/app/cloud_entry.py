"""Container-only entry point. Use task-role credentials, not AWS access keys."""
import json
import os
import sys
import tempfile

SECRET_FIELDS = {
    "SWAD_FIELD_ENCRYPTION_KEY","SWAD_HANDOVER_SECRET","SWAD_HANDOVER_KEY_BASE64",
    "RAZORPAY_KEY_ID","RAZORPAY_KEY_SECRET","RAZORPAY_WEBHOOK_SECRET","SWAD_PAYMENT_MODE","SWAD_ALLOW_LIVE_PAYMENTS","SWAD_PAYMENT_PUBLIC_ORIGIN",
    "TWILIO_ACCOUNT_SID","TWILIO_AUTH_TOKEN","TWILIO_VERIFY_SERVICE_SID",
    "SWAD_REQUIRE_ONLINE_KYC","SWAD_TRACKING_REQUIRE_SESSION",
    "GOOGLE_MAPS_SERVER_KEY","FIREBASE_PROJECT_ID","FIREBASE_WEB_API_KEY",
    "FIREBASE_AUTH_DOMAIN","FIREBASE_MESSAGING_SENDER_ID","FIREBASE_WEB_APP_ID","FIREBASE_VAPID_PUBLIC_KEY",
}


def configure():
    from psycopg.conninfo import make_conninfo
    from urllib.parse import quote
    config=json.loads(os.environ.pop("SWAD_SECRET_CONFIG","{}"))
    if not isinstance(config,dict) or set(config)-SECRET_FIELDS-{"FIREBASE_SERVICE_ACCOUNT"}:
        raise ValueError("Unknown secret config fields")
    for k,v in config.items():
        if k == "FIREBASE_SERVICE_ACCOUNT":
            fd,path=tempfile.mkstemp(prefix="swad-firebase-",suffix=".json",dir="/tmp")
            with os.fdopen(fd,"w") as f:
                json.dump(v, f)
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"]=str(path)
        elif isinstance(v,str):
            os.environ[k]=v
        else:
            raise ValueError("Secret config values must be strings")
    if os.getenv("SWAD_DB_HOST") and os.getenv("SWAD_DB_USER"):
        os.environ["SWAD_DATABASE_URL"]=make_conninfo(
            host=os.environ["SWAD_DB_HOST"], port="5432", dbname="swadconnect",
            user=os.environ["SWAD_DB_USER"],password=os.environ.pop("SWAD_DB_PASSWORD"),
            sslmode=os.getenv("SWAD_DB_SSLMODE","verify-full"),
            sslrootcert=os.getenv("SWAD_DB_SSLROOTCERT","/app/rds-ca.pem"),
            options="-c search_path=swad,public")
    if os.getenv("SWAD_REDIS_HOST"):
        token=quote(os.environ.pop("SWAD_REDIS_TOKEN"),safe="")
        os.environ["SWAD_REDIS_URL"]=f"rediss://:{token}@{os.environ['SWAD_REDIS_HOST']}:6379/0"
    if os.getenv("SWAD_ENVIRONMENT") in ("staging","production"):
        from app.connected.field_crypto import key
        from app.connected.domain import handover_key
        if os.environ.get("SWAD_SERVICE") not in ("bootstrap","migrate"):
            if not (os.getenv("SWAD_HANDOVER_SECRET") or os.getenv("SWAD_HANDOVER_KEY_BASE64")) or key() is None:
                raise ValueError("Persistent encryption and handover keys required")
            handover_key()


def main():
    try:
        configure()
        if len(sys.argv)<2:raise ValueError("Missing service command")
    except Exception as exc:
        print(f"Cloud configuration rejected ({type(exc).__name__})",file=sys.stderr)
        raise SystemExit(1) from None
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__=="__main__":main()
