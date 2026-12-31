from contextlib import asynccontextmanager
import os
import asyncio
import logging
import time
import uuid
from starlette.concurrency import run_in_threadpool
from app.connected.rate_limit import check_ip
from contextlib import suppress
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from app.connected.request_security import BodyLimitMiddleware
from app.connected.security_ops import router as security_ops
from app.connected.scale_config import enabled
from app.connected import field_crypto
from app.connected.api import router
from app.connected.auth_extensions import router as auth_extensions
from app.connected.payments import router as payments
from app.connected.tracking import router as tracking
from app.connected.notifications import router as notifications
from app.connected.workflows import router as workflows
from app.connected.db import initialize, shutdown, transaction, one
from app.connected.pagination import router as pagination
from app.connected.views import router as views
from app.connected.photos import router as photos
from app.connected.realtime import Hub, router as realtime
from app.connected.phase3 import router as phase3
from app.connected.customer_ops import router as customer_ops
from app.connected.advanced_accounts import router as advanced_accounts
from app.connected.order_resolution import router as order_resolution
from app.connected.finance import router as finance
from app.connected.fraud import router as fraud
from app.connected.payouts import router as payouts
from app.connected.growth import router as growth
from app.connected.partner_ops import router as partner_ops
from app.connected.rider_ops import router as rider_ops
from app.connected.kyc import router as kyc
from app.connected.maps import router as maps
from app.connected.admin_ops import router as admin_ops
from app.connected.phase1 import router as phase1
from app.connected.dispatch import router as dispatch
from app.connected.promotion_analytics import router as promotion_analytics
from app.connected.support_triage import router as support_triage
from app.connected.support_ops import router as support_ops
from app.connected.staff_management import router as staff_management
from app.connected.staff_work import router as staff_work
from app.connected import cache, telemetry
from app.connected.db import required_versions
from app.connected.scale_config import postgis_enabled

@asynccontextmanager
async def lifespan(app):
    from app.connected.scale_config import enabled
    if os.getenv("SWAD_ENVIRONMENT") in ("staging","production"):
        if not (os.getenv("SWAD_HANDOVER_SECRET") or os.getenv("SWAD_HANDOVER_KEY_BASE64")):
            raise RuntimeError("Shared handover key required in cloud deployments")
        from app.connected.domain import handover_key
        handover_key()
    initialize()
    field_crypto.key() # fail fast for malformed configured keys
    if enabled("SWAD_REQUIRE_DOCUMENT_ENCRYPTION") and field_crypto.key() is None:raise RuntimeError("Document encryption requires SWAD_FIELD_ENCRYPTION_KEY")
    if enabled("SWAD_ADMIN_MFA_REQUIRED") and field_crypto.key() is None:raise RuntimeError("Admin MFA requires SWAD_FIELD_ENCRYPTION_KEY")
    hub=Hub();app.state.realtime=hub
    task=asyncio.create_task(hub.listen())
    async def sample():
        from app.connected.db import get_pool
        while True:
            try:
                stats=get_pool().get_stats()
                telemetry.emit("api_runtime",{"OpenWebSockets":hub.open_count,
                    "RealtimeConnected":int(hub.connected),"PoolSize":stats.get("pool_size",0),
                    "PoolAvailable":stats.get("pool_available",0),"PoolWaiting":stats.get("requests_waiting",0)})
            except Exception:pass
            await asyncio.sleep(30)
    sampler=asyncio.create_task(sample()) if enabled("SWAD_TELEMETRY_ENABLED") else None
    try:
        try:await asyncio.wait_for(hub.started.wait(),timeout=3)
        except asyncio.TimeoutError:pass  # polling fallback remains available
        yield
    finally:
        if sampler:
            sampler.cancel()
            with suppress(asyncio.CancelledError):await sampler
        hub.stop.set()
        with suppress(asyncio.CancelledError):await task
        shutdown()

def create_app():
    docs=not enabled("SWAD_DISABLE_API_DOCS")
    app=FastAPI(title="SwadConnect Connected API",version="1.0.0",openapi_url="/api/v1/openapi.json" if docs else None,
                docs_url="/docs" if docs else None,redoc_url="/redoc" if docs else None,lifespan=lifespan)
    app.add_middleware(BodyLimitMiddleware)
    @app.exception_handler(RequestValidationError)
    async def validation_error(request,exc):
        # Pydantic includes submitted values by default (including secrets).
        return JSONResponse({"detail":[{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]},422)
    origins=os.environ.get("SWAD_CORS_ORIGINS",",".join(f"http://{host}:{p}" for host in ("localhost","127.0.0.1") for p in range(5181,5185))).split(",")
    origins=[o.strip() for o in origins if o.strip()]
    if "*" in origins:raise RuntimeError("Use explicit SWAD_CORS_ORIGINS; wildcard origins not supported")
    app.state.allowed_origins=set(origins)
    app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=False,allow_methods=["GET","POST","OPTIONS"],allow_headers=["Authorization","Content-Type","X-Swad-Session"],expose_headers=["Retry-After"])
    @app.middleware("http")
    async def no_cache(request:Request,call_next):
        start=time.perf_counter();rid=uuid.uuid4().hex
        api=request.url.path.startswith("/api/v1/")
        excluded=request.url.path.startswith(("/api/v1/food/","/api/v1/catalogue-images/")) or request.url.path in ("/api/v1/payments/webhook","/api/v1/payouts/webhook")
        if api and not excluded and request.method in ("GET","POST","PUT","PATCH","DELETE") and not await run_in_threadpool(check_ip,request):
            response=JSONResponse({"detail":"Too many requests. Please retry shortly."},429,headers={"Retry-After":"60"})
        else:
            try:response=await call_next(request)
            except Exception as exc:
                if not enabled("SWAD_TELEMETRY_ENABLED"):raise
                logging.getLogger("swad.api").error("request_id=%s failure=%s",rid,type(exc).__name__)
                response=JSONResponse({"detail":"Internal server error"},500)
        if response.status_code in (403,404) and getattr(request.state,"staff_actor",None):
            # Record the safe matched route template (not the raw URL or credentials).
            try:
                from app.connected.staff_policy import evt,route_tuple
                def record_denial():
                    with transaction(True) as tx:
                        uid=request.state.staff_actor
                        evt(tx,uid,uid,"access_denied" if response.status_code==403 else "resource_denied",":".join(route_tuple(request)))
                await run_in_threadpool(record_denial)
            except Exception:
                logging.getLogger("swad.api").warning("Managed staff denial audit persistence unavailable")
        response.headers["X-Request-ID"]=rid
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        if enabled("SWAD_HSTS_ENABLED"):response.headers["Strict-Transport-Security"]="max-age=31536000"
        if api:
            telemetry.request_event(request,rid,response.status_code,(time.perf_counter()-start)*1000)
        if api and not excluded and not enabled("SWAD_TELEMETRY_ENABLED"):
            route=getattr(request.scope.get("route"),"path","unmatched")
            logging.getLogger("swad.api").info("request_id=%s method=%s route=%s status=%s duration_ms=%.1f",rid,request.method,route,response.status_code,(time.perf_counter()-start)*1000)
        if request.url.path.startswith("/api"):
            if request.url.path.startswith("/api/v1/food/") and response.status_code in (200,304):
                response.headers["Cache-Control"]="public, max-age=86400"
            elif not (request.url.path.startswith("/api/v1/catalogue-images/") and response.status_code in (200,304)):
                response.headers["Cache-Control"]="no-store"
            response.headers["X-Content-Type-Options"]="nosniff"
        return response
    @app.get("/live",include_in_schema=False)
    def live():
        return {"status":"alive"}

    @app.get("/version",include_in_schema=False)
    def version():
        return {"release":os.getenv("SWAD_RELEASE","local"),"environment":os.getenv("SWAD_ENVIRONMENT","local")}

    @app.get("/health",tags=["Health"])
    def health():
        with transaction() as db: one(db,"SELECT 1")
        return {"status":"ok","database":"postgresql","environment":os.getenv("SWAD_ENVIRONMENT","local-connected"),"redis":cache.status(),"postgis":"enabled" if postgis_enabled() else "disabled","realtime":"listening" if app.state.realtime.connected else "fallback"}
    @app.get("/ready",tags=["Health"])
    def ready():
        # Deployment probes fail closed on declared required dependencies. Local
        # developer installs may intentionally run without optional providers.
        checks={}
        try:
            with transaction() as db:
                checks["database"]=bool(one(db,"SELECT 1"))
                checks["schema"]=required_versions() <= {r["version"] for r in db.execute("SELECT version FROM swad_schema_migrations")}
                if enabled("SWAD_PHASE1_REQUIRE_POSTGIS"):
                    checks["postgis"]=postgis_enabled() and bool(one(db,"SELECT 1 FROM pg_extension WHERE extname='postgis'"))
                if enabled("SWAD_PHASE1_REQUIRE_WORKER"):
                    from app.connected.db import now
                    checks["worker"]=bool(one(db,"SELECT 1 FROM background_jobs WHERE kind='maintenance' AND status='done' AND finished_at>? LIMIT 1",(now()-180000,)))
        except Exception:
            checks["database"]=False
        if enabled("SWAD_PHASE1_REQUIRE_REDIS") or enabled("SWAD_REQUIRE_SHARED_AUTH_LIMITS") or enabled("SWAD_WS_REQUIRE_REDIS"):
            checks["redis"]=cache.status()=="ok"
        ok=bool(checks) and all(checks.values())
        return JSONResponse({"status":"ready" if ok else "not_ready","checks":checks},200 if ok else 503)
    app.include_router(staff_management,prefix="/api/v1")
    app.include_router(staff_work,prefix="/api/v1")
    app.include_router(security_ops,prefix="/api/v1")
    app.include_router(photos,prefix="/api/v1")
    app.include_router(pagination,prefix="/api/v1")
    app.include_router(views,prefix="/api/v1")
    app.include_router(phase3,prefix="/api/v1")
    app.include_router(phase1,prefix="/api/v1")
    app.include_router(dispatch,prefix="/api/v1")
    app.include_router(promotion_analytics,prefix="/api/v1")
    app.include_router(support_triage,prefix="/api/v1")
    app.include_router(support_ops,prefix="/api/v1")
    app.include_router(customer_ops,prefix="/api/v1")
    app.include_router(advanced_accounts,prefix="/api/v1")
    app.include_router(order_resolution,prefix="/api/v1")
    app.include_router(finance,prefix="/api/v1")
    app.include_router(fraud,prefix="/api/v1")
    app.include_router(payouts,prefix="/api/v1")
    app.include_router(growth,prefix="/api/v1")
    app.include_router(partner_ops,prefix="/api/v1")
    app.include_router(rider_ops,prefix="/api/v1")
    app.include_router(kyc,prefix="/api/v1")
    app.include_router(maps,prefix="/api/v1")
    app.include_router(admin_ops,prefix="/api/v1")
    app.include_router(realtime,prefix="/api/v1")
    app.include_router(router,prefix="/api/v1")
    for extension in (auth_extensions,payments,tracking,notifications,workflows):
        app.include_router(extension,prefix="/api/v1")
    food=Path(__file__).resolve().parents[2]/"apps"/"customer"/"public"/"food"
    if not food.exists():food=Path("/app/food")
    if food.exists():app.mount("/api/v1/food",StaticFiles(directory=food),name="sample-food")
    return app

app=create_app()
