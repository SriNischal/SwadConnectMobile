"""Bounded, privacy-safe structured logs and CloudWatch Embedded Metric Format."""
import json
import os
import time
import logging
from .scale_config import enabled

log = logging.getLogger("swad.telemetry")


def emit(event, metrics, **context):
    if not enabled("SWAD_TELEMETRY_ENABLED"):
        return
    payload = {"event": event, "Environment": os.getenv("SWAD_ENVIRONMENT", "local"),
               "Service": os.getenv("SWAD_SERVICE", "api"), **context, **metrics}
    payload["_aws"] = {"Timestamp": int(time.time()*1000), "CloudWatchMetrics": [{
        "Namespace": "SwadConnect", "Dimensions": [["Environment", "Service"]],
        "Metrics": [{"Name": name, "Unit": "Milliseconds" if name.endswith("Ms") else "Count"}
                    for name in metrics]}]}
    # Direct single JSON line: awslogs ingests EMF without a logging-prefix wrapper.
    print(json.dumps(payload, separators=(",", ":"), allow_nan=False), flush=True)


def request_event(request, rid, status, duration):
    # Only a matched route template, not raw path, query, body, headers or identity.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if not isinstance(route, str):
        route = "unmatched"
    method = request.method if request.method in ("GET","POST","PUT","PATCH","DELETE","OPTIONS","HEAD") else "OTHER"
    emit("http", {"Requests":1, "Errors5xx":int(status>=500), "Errors4xx":int(400<=status<500),
                  "LatencyMs":round(duration,2)}, request_id=rid, route=route, method=method, status=status)


def worker_metrics():
    if not enabled("SWAD_TELEMETRY_ENABLED"):
        return
    from .db import one, transaction, now
    from . import providers, cache
    with transaction() as db:
        # Capped counts are lower bounds once 10,001 is reached, never full
        # scans of an unbounded operational table every sampling interval.
        def capped(table,predicate):
            return one(db,"SELECT count(*) n FROM (SELECT 1 FROM "+table+" WHERE "+predicate+" LIMIT 10001) q")["n"]
        jobs={"dead":capped("background_jobs","status='dead'"),
              "pending":capped("background_jobs","status IN ('pending','running')")}
        oldest=one(db,"SELECT created_at FROM background_jobs WHERE status IN ('pending','running') ORDER BY created_at LIMIT 1")
        jobs["oldest"]=oldest["created_at"] if oldest else 0
        push={"failed":capped("push_queue","status='failed'"),"pending":capped("push_queue","status IN ('pending','sending')")}
        pay_events={"dead":capped("payment_webhook_inbox","status='dead'"),
                    "pending":capped("payment_webhook_inbox","status IN ('pending','running')")}
        oldest_event=one(db,"SELECT received_at FROM payment_webhook_inbox WHERE status IN ('pending','running') ORDER BY received_at LIMIT 1")
        pending=capped("catalogue_photos","object_key IS NULL")
        private_pending=capped("restaurant_verification_documents","image_encrypted AND object_key IS NULL")
    emit("worker", {"WorkerHeartbeat":1,"DeadJobs":jobs["dead"], "PendingJobs":jobs["pending"],
        "OldestJobMs":max(0,now()-jobs["oldest"]) if jobs["oldest"] else 0,
        "FailedPush":push["failed"],"PendingPush":push["pending"],"PendingMedia":pending,"PendingPrivateMedia":private_pending,
        "DeadPaymentEvents":pay_events["dead"],"PendingPaymentEvents":pay_events["pending"],
        "OldestPaymentEventMs":max(0,now()-oldest_event["received_at"]) if oldest_event else 0,
        "RedisAvailable":int(cache.status()=="ok")}, providers_configured={
        "otp":providers.otp_enabled(),"payments":providers.razorpay_enabled(),
        "maps":providers.maps_enabled(),"push":providers.push_enabled()})
