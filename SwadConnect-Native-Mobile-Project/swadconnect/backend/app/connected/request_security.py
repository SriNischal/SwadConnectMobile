"""Bound ASGI request bodies before FastAPI JSON validation; no provider/body logging."""
from starlette.responses import JSONResponse
from .rate_limit import setting

class BodyLimitMiddleware:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http" or scope.get("method") not in ("POST","PUT","PATCH"):
            return await self.app(scope,receive,send)
        limit=128000 if scope["path"]=="/api/v1/payouts/webhook" else 262144 if scope["path"]=="/api/v1/payments/webhook" else setting("SWAD_MAX_REQUEST_BYTES",8*1024*1024,1024,32*1024*1024)
        headers=[v for k,v in scope.get("headers",[]) if k.lower()==b"content-length"]
        try:
            if len(headers)>1 or headers and (not headers[0].isdigit() or len(headers[0])>12):raise ValueError()
            if headers and int(headers[0])>limit:
                return await JSONResponse({"detail":"Request body too large"},413)(scope,receive,send)
        except ValueError:return await JSONResponse({"detail":"Invalid request length"},400)(scope,receive,send)
        body=bytearray()
        while True:
            message=await receive()
            if message["type"]=="http.disconnect":return
            data=message.get("body",b"")
            if len(body)+len(data)>limit:
                return await JSONResponse({"detail":"Request body too large"},413)(scope,receive,send)
            body.extend(data)
            if not message.get("more_body",False):break
        sent=False
        async def replay():
            nonlocal sent
            if sent:return await receive()
            sent=True
            return {"type":"http.request","body":bytes(body),"more_body":False}
        return await self.app(scope,replay,send)
