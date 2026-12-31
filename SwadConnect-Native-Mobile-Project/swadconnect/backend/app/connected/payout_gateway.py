"""Deliberately test-only RazorpayX and deterministic isolated simulator.

Live credentials are rejected, including when the application is in production.
Do not store debit account numbers or full beneficiary bank details in the ledger.
"""
import hashlib
import os
import re
from fastapi import HTTPException
from . import providers

MODES=("simulator","razorpay_test")

def config():
    if os.getenv("SWAD_ENVIRONMENT")=="production":return None
    m=providers.env("SWAD_PAYOUT_MODE")
    if m=="simulator":return m
    if m=="razorpay_test":
        if (re.fullmatch(r"rzp_test_[A-Za-z0-9_]+",providers.env("RAZORPAYX_KEY_ID"))
            and providers.env("RAZORPAYX_KEY_SECRET")
            and re.fullmatch(r"[0-9]{8,40}",providers.env("RAZORPAYX_ACCOUNT_NUMBER"))
            and providers.env("RAZORPAYX_WEBHOOK_SECRET")
            and providers.env("RAZORPAYX_WEBHOOK_SECRET")!=providers.env("RAZORPAYX_KEY_SECRET")):
            return m
    return None

def require():
    m=config()
    if not m:raise HTTPException(503,"Test payouts are disabled or configuration is incomplete. Live payouts are not supported.")
    return m

def funding_fingerprint(mode):
    value="isolated-simulator" if mode=="simulator" else providers.env("RAZORPAYX_KEY_ID")+"|"+providers.env("RAZORPAYX_ACCOUNT_NUMBER")
    return hashlib.sha256(value.encode()).hexdigest()

def valid_id(value,prefix):
    return isinstance(value,str) and bool(re.fullmatch(prefix+r"_[A-Za-z0-9]{1,80}",value))

def request(path,data=None,key=None):
    if require()!="razorpay_test":raise HTTPException(503,"RazorpayX test provider is not enabled")
    headers=providers.basic(providers.env("RAZORPAYX_KEY_ID"),providers.env("RAZORPAYX_KEY_SECRET"))
    if key:headers["X-Payout-Idempotency"]=key
    result=providers.http_json("https://api.razorpay.com/v1"+path,"POST" if data is not None else "GET",data,headers)
    if not isinstance(result,dict):raise HTTPException(502,"Invalid payout provider response")
    return result

def fund_account(mode,fund_id):
    if mode!=require() or not valid_id(fund_id,"fa"):raise HTTPException(409,"Invalid beneficiary or test mode changed")
    if mode=="simulator":
        if not fund_id.startswith("fa_SIM"):raise HTTPException(422,"Use an isolated simulator fund ID beginning fa_SIM")
        return "0000"
    x=request("/fund_accounts/"+fund_id)
    if x.get("id")!=fund_id or x.get("active") is not True or x.get("account_type")!="bank_account":
        raise HTTPException(409,"Provider fund account must be active and bank-account type")
    bank=x.get("bank_account")
    number=str(bank.get("account_number","")) if isinstance(bank,dict) else ""
    if not re.search(r"[0-9]{4}$",number):raise HTTPException(502,"Cannot verify masked account number")
    return number[-4:]

def transfer(a):
    """Replay only the exact persisted identity and amount, or fetch by verified ID."""
    mode=require()
    if a["mode"]!=mode or a["funding_fingerprint"]!=funding_fingerprint(mode):
        raise HTTPException(409,"Payout provider configuration changed")
    if mode=="simulator":
        # Deterministic mock receipt; never contacts a real financial service.
        pid="pout_SIM"+a["request_key"].replace("-","")
        return dict(id=pid,entity="payout",fund_account_id=a["fund_account_id"],amount=a["amount_paise"],
                    currency="INR",reference_id=a["reference_id"],status="processed",
                    utr="SIM"+a["request_key"].replace("-","").upper(),fees=0,tax=0)
    if a["provider_id"]:
        if not valid_id(a["provider_id"],"pout"):raise HTTPException(409,"Invalid saved provider ID")
        return request("/payouts/"+a["provider_id"])
    return request("/payouts",dict(account_number=providers.env("RAZORPAYX_ACCOUNT_NUMBER"),
        fund_account_id=a["fund_account_id"],amount=a["amount_paise"],currency="INR",mode="NEFT",
        purpose="payout",queue_if_low_balance=True,reference_id=a["reference_id"],narration="SwadConnect payout"),a["request_key"])
