"""Provider adapters. Explicit configuration only; never fabricate provider successes."""
import base64, hmac, hashlib, json, os, re
from urllib.request import Request, urlopen
from urllib.parse import urlencode, quote, urlsplit
from urllib.error import HTTPError, URLError
from fastapi import HTTPException

def env(name): return os.environ.get(name,"").strip()
def razorpay_mode():
    # Explicit live opt-in; never mix sandbox and production credentials.
    mode=env("SWAD_PAYMENT_MODE") or "test"
    if mode not in ("test","live"):return None
    if mode=="live" and (env("SWAD_ENVIRONMENT")!="production" or env("SWAD_ALLOW_LIVE_PAYMENTS").lower()!="true"):return None
    if mode=="test" and env("SWAD_ENVIRONMENT")=="production":return None
    key=env("RAZORPAY_KEY_ID")
    if not re.fullmatch(r"rzp_"+mode+r"_[A-Za-z0-9_]+",key):return None
    secret,hook=env("RAZORPAY_KEY_SECRET"),env("RAZORPAY_WEBHOOK_SECRET")
    if not secret or not hook or secret==hook:return None
    return mode

def razorpay_enabled(): return razorpay_mode() is not None

def payment_mode_matches(mode):
    active=razorpay_mode()
    return active is not None and (mode==active or (mode=="legacy" and active=="test"))
def payment_public_origin():
    # HTTPS origin only. Never trust Host headers or client-provided redirect URLs.
    origin=env("SWAD_PAYMENT_PUBLIC_ORIGIN").rstrip("/")
    try:
        u=urlsplit(origin)
        if u.scheme=="https" and u.hostname and not u.username and not u.password and not u.path and not u.query and not u.fragment and u.hostname not in ("localhost","127.0.0.1"):
            return origin
    except ValueError:pass
    return None

def otp_status():
    values=[env(n) for n in ("TWILIO_ACCOUNT_SID","TWILIO_AUTH_TOKEN","TWILIO_VERIFY_SERVICE_SID")]
    if not any(values):return "unconfigured"
    if not all(values) or not re.fullmatch(r"AC[a-fA-F0-9]{32}",values[0]) or not re.fullmatch(r"VA[a-fA-F0-9]{32}",values[2]):return "invalid"
    return "configured"
def otp_enabled(): return otp_status()=="configured"
def require_otp():
    if not otp_enabled():raise HTTPException(503,"Verification service configuration is invalid" if otp_status()=="invalid" else "SMS verification is not configured")
def otp_probe():
    require_otp()
    sid=env("TWILIO_VERIFY_SERVICE_SID")
    result=http_json("https://verify.twilio.com/v2/Services/"+sid,headers=basic(env("TWILIO_ACCOUNT_SID"),env("TWILIO_AUTH_TOKEN")))
    if not isinstance(result,dict) or result.get("sid")!=sid or result.get("account_sid")!=env("TWILIO_ACCOUNT_SID"):raise HTTPException(502,"Verify service does not belong to configured account")
    return "reachable"
def maps_enabled(): return bool(env("GOOGLE_MAPS_SERVER_KEY"))
def push_enabled(): return bool(env("GOOGLE_APPLICATION_CREDENTIALS") and env("FIREBASE_PROJECT_ID"))

def basic(user,password):
    return {"Authorization":"Basic "+base64.b64encode((user+":"+password).encode()).decode()}

def http_json(url, method="GET", data=None, headers=None, form=False, verification_check=False):
    h={"Accept":"application/json",**(headers or {})}; raw=None
    if data is not None:
        h["Content-Type"]="application/x-www-form-urlencoded" if form else "application/json"
        raw=urlencode(data).encode() if form else json.dumps(data,allow_nan=False).encode()
    try:
        with urlopen(Request(url,data=raw,headers=h,method=method),timeout=12) as response:
            return json.load(response)
    except HTTPError as error:
        if verification_check and error.code in (400,404):
            raise HTTPException(400,"Invalid or expired verification") from None
        raise HTTPException(502,"External service unavailable or rejected the request. Check configuration and provider dashboard.") from None
    except (URLError,TimeoutError,ValueError,OSError):
        # Provider response bodies may contain phone numbers or payment details.
        raise HTTPException(502,"External service unavailable or rejected the request. Check configuration and provider dashboard.")

def razorpay(path, data=None):
    if not razorpay_enabled(): raise HTTPException(503,"Online payments are not configured")
    # Path segments come from provider IDs validated by the caller.
    headers=basic(env("RAZORPAY_KEY_ID"),env("RAZORPAY_KEY_SECRET"))
    if data is not None and re.fullmatch(r"/payments/pay_[A-Za-z0-9]+/refund",path):
        receipt=data.get("receipt")
        if not isinstance(receipt,str) or not receipt:raise HTTPException(500,"Refund operation identity required")
        headers["X-Refund-Idempotency"]=hashlib.sha256((path+"|"+receipt).encode()).hexdigest()[:32]
    result=http_json("https://api.razorpay.com/v1"+path,"POST" if data is not None else "GET",data,headers)
    if not isinstance(result,dict):raise HTTPException(502,"Invalid payment provider response")
    return result

def sign_valid(message,signature,secret):
    if not secret or not isinstance(signature,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",signature):return False
    return hmac.compare_digest(hmac.new(secret.encode(), message, hashlib.sha256).hexdigest(),signature.lower())

def verify_api(action,data):
    require_otp()
    sid=env("TWILIO_VERIFY_SERVICE_SID")
    if not re.fullmatch(r"VA[a-fA-F0-9]{32}",sid):raise HTTPException(503,"Verification service configuration is invalid")
    return http_json("https://verify.twilio.com/v2/Services/"+sid+"/"+action,"POST",data,basic(env("TWILIO_ACCOUNT_SID"),env("TWILIO_AUTH_TOKEN")),form=True,verification_check=action=="VerificationCheck")

def route(origin,dest):
    if not maps_enabled():raise HTTPException(503,"Google Routes API is not configured")
    def waypoint(p):return {"location":{"latLng":{"latitude":p["lat"],"longitude":p["lng"]}}}
    result=http_json("https://routes.googleapis.com/directions/v2:computeRoutes","POST",{
        "origin":waypoint(origin),"destination":waypoint(dest),"travelMode":"DRIVE","routingPreference":"TRAFFIC_AWARE",
    },{"X-Goog-Api-Key":env("GOOGLE_MAPS_SERVER_KEY"),"X-Goog-FieldMask":"routes.distanceMeters,routes.duration,routes.polyline.encodedPolyline"})
    if not result.get("routes"):raise HTTPException(404,"No route available")
    r=result["routes"][0]
    return {"distanceMeters":r.get("distanceMeters"),"duration":r.get("duration"),"polyline":r.get("polyline",{}).get("encodedPolyline")}
