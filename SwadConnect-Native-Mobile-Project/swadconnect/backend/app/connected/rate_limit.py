"""Bounded API admission control. Redis provides shared limits when enabled.
The local fallback is per-process; production can require shared auth limits.
"""
import hashlib
import os
import time
from collections import OrderedDict
from threading import Lock
from . import cache

_lock=Lock()
_local=OrderedDict()
MAX_KEYS=20000
_SCRIPT="""
local n=redis.call('INCR',KEYS[1])
if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end
return n
"""

def setting(name,default,minimum=1,maximum=1000000):
    try:return max(minimum,min(maximum,int(os.getenv(name,str(default)))))
    except ValueError:return default

def allow(identity,category,limit,window=60):
    # Window starts on the first request, not at a global wall-clock boundary.
    # Redis expiry and monotonic local expiry follow the same policy.
    digest=hashlib.sha256(f'{category}:{identity}:{window}'.encode()).hexdigest()
    try:
        r=cache._connection()
        if r is not None:
            key=cache.key("rate-limit-v3",[digest],epoch="fixed")
            return int(r.eval(_SCRIPT,1,key,window))<=limit
    except (cache.redis.RedisError,ValueError,TypeError,OSError,AttributeError):
        cache._failure()
    if os.getenv("SWAD_REQUIRE_SHARED_AUTH_LIMITS","").lower() in ("true","1","yes") and category.startswith(("password-login","otp-","security-","mfa-","privacy-","register","refund")):
        return False
    key=(cache._namespace(),category,digest)
    with _lock:
        count,expires=_local.pop(key,(0,time.monotonic()+window))
        if expires<=time.monotonic():count=0;expires=time.monotonic()+window
        _local[key]=(count+1,expires)
        while len(_local)>MAX_KEYS:_local.popitem(last=False)
        return count<limit

def check_ip(request):
    # Trusted socket peer. Never trust arbitrary X-Forwarded-For values.
    ip=request.client.host if request.client else "unknown"
    category="write" if request.method in ("POST","PUT","PATCH","DELETE") else "read"
    limit=setting("SWAD_API_WRITE_PER_MINUTE",240) if category=="write" else setting("SWAD_API_READ_PER_MINUTE",1200)
    return allow(ip,"ip:"+category,limit)

def check_user(request,uid):
    category="write" if request.method in ("POST","PUT","PATCH","DELETE") else "read"
    limit=setting("SWAD_USER_WRITE_PER_MINUTE",120) if category=="write" else setting("SWAD_USER_READ_PER_MINUTE",600)
    return allow(str(uid),"user:"+category,limit)
