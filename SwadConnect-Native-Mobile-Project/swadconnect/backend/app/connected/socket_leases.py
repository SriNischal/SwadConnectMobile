"""Shared, expiring authenticated connection counts for multi-process WebSockets.
Dedicated hash tag keeps the paired keys in one Redis Cluster hash slot (Redis
Cluster clients are not configured by this release). Local limits still apply.
"""
import uuid
from . import cache
from .rate_limit import setting
from .scale_config import enabled

LUA="""
local t=redis.call('TIME')
local now=t[1]*1000+math.floor(t[2]/1000)
for i=1,2 do redis.call('ZREMRANGEBYSCORE',KEYS[i],'-inf',now) end
local existing=redis.call('ZSCORE',KEYS[1],ARGV[1]) and redis.call('ZSCORE',KEYS[2],ARGV[1])
if not existing and (redis.call('ZCARD',KEYS[1])>=tonumber(ARGV[2]) or redis.call('ZCARD',KEYS[2])>=tonumber(ARGV[3])) then return 0 end
for i=1,2 do redis.call('ZADD',KEYS[i],now+90000,ARGV[1]); redis.call('PEXPIRE',KEYS[i],95000) end
return 1
"""
RELEASE="for i=1,2 do redis.call('ZREM',KEYS[i],ARGV[1]) end; return 1"

class SocketLease:
    def __init__(self,user_key):
        ns=cache._namespace()
        self.keys=(f"swad:ws:{{{ns}}}:all",f"swad:ws:{{{ns}}}:user:{user_key[2]}")
        self.id=uuid.uuid4().hex
        self.shared=False
    def renew(self):
        try:
            r=cache._connection()
            if r is not None:
                self.shared=True
                return bool(r.eval(LUA,2,*self.keys,self.id,setting("SWAD_WS_GLOBAL_MAX_CONNECTIONS",10000),setting("SWAD_WS_MAX_PER_USER",5)))
        except (cache.redis.RedisError,ValueError,TypeError,OSError,AttributeError):cache._failure()
        # In production require shared coordination; rejected sockets fall back to HTTP.
        return not enabled("SWAD_WS_REQUIRE_REDIS")
    def release(self):
        if not self.shared:return
        try:
            r=cache._connection()
            if r is not None:r.eval(RELEASE,2,*self.keys,self.id)
        except (cache.redis.RedisError,ValueError,TypeError,OSError,AttributeError):cache._failure()
