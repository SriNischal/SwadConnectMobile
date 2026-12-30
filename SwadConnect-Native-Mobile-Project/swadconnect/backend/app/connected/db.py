"""PostgreSQL persistence for the active SwadConnect API.

All parameters are bound by Psycopg; writes use SERIALIZABLE isolation
to preserve invariants previously protected by SQLite's single writer.
A conflict rolls back and returns a retryable 409; no global write lock.
"""
import json
import os
import time
from threading import RLock
from pathlib import Path
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from fastapi import HTTPException
from dotenv import load_dotenv
from .scale_config import postgis_enabled

BACKEND_DIR=Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env", override=False)
MIGRATIONS=Path(__file__).with_name("migrations")
_pool=None
_pool_url=None
_pool_lock=RLock()
_replica_pool=None
_replica_url=None

DEFAULT_SETTINGS = dict(comm=15, gst=18, fee=6, base=30, perkm=7, peak=20, peakFrom="18:00", peakTo="22:00", minOrder=0, radius=25, slabs=[[5,50],[8,120],[12,250]], zones={})


def now():
    return int(time.time() * 1000)


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def load(value):
    return json.loads(value)



def database_url():
    url=os.environ.get("SWAD_DATABASE_URL","").strip()
    if not url:
        raise RuntimeError("Set SWAD_DATABASE_URL in backend/.env to a PostgreSQL connection URL. See docs/postgresql-migration.md.")
    return url


def get_pool():
    global _pool,_pool_url
    url=database_url()
    with _pool_lock:
        if _pool is not None and _pool_url!=url:
            _pool.close();_pool=None
        if _pool is None:
            maximum=int(os.environ.get("SWAD_DB_POOL_MAX","10"))
            minimum=int(os.environ.get("SWAD_DB_POOL_MIN","1"))
            if not 0<=minimum<=maximum<=100 or maximum<1:raise RuntimeError("DB pool requires 0<=min<=max<=100 and max>=1")
            pool=ConnectionPool(url, kwargs={"row_factory":dict_row,"connect_timeout":5,**({"prepare_threshold":None} if os.getenv("SWAD_PGBOUNCER_TRANSACTION_MODE","").lower()=="true" else {})},
                                min_size=minimum,max_size=maximum,timeout=10,max_waiting=64,open=False)
            try:pool.open(wait=True,timeout=12)
            except BaseException:
                pool.close()
                raise
            _pool=pool;_pool_url=url
        return _pool


def listen_url():
    # LISTEN needs a direct/session-mode connection, not transaction-pooled PgBouncer.
    return os.getenv("SWAD_DB_LISTEN_URL","").strip() or database_url()

def public_replica_pool():
    global _replica_pool,_replica_url
    url=os.getenv("SWAD_PUBLIC_READ_REPLICA_URL","").strip()
    if not url:return None
    with _pool_lock:
        if _replica_pool is not None and _replica_url!=url:
            _replica_pool.close();_replica_pool=None
        if _replica_pool is None:
            maximum=int(os.getenv("SWAD_REPLICA_POOL_MAX","5"))
            if not 1<=maximum<=50:raise RuntimeError("Invalid replica pool maximum")
            _replica_pool=ConnectionPool(url,kwargs={"row_factory":dict_row,"connect_timeout":2},min_size=0,max_size=maximum,timeout=1,max_waiting=16,open=True)
            _replica_url=url
        return _replica_pool

def public_read(query):
    """Only use for immutable public data. Primary fallback on miss/lag/failure.
    Never route authentication, orders, payments, or private data to replicas.
    """
    try:
        pool=public_replica_pool()
        if pool is not None:
            with pool.connection() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                conn.execute("SET LOCAL statement_timeout='1500ms'")
                state=conn.execute("""SELECT pg_is_in_recovery() replica,
                    EXTRACT(EPOCH FROM clock_timestamp()-pg_last_xact_replay_timestamp()) lag""").fetchone()
                max_lag=max(0,min(60,int(os.getenv("SWAD_REPLICA_MAX_LAG_SECONDS","5"))))
                if state["replica"] and state["lag"] is not None and 0<=state["lag"]<=max_lag:
                    value=query(DB(conn))
                    if value is not None:return value
    except (psycopg.Error,PoolTimeout,ValueError):
        pass
    with transaction() as db:return query(db)

def shutdown():
    global _pool,_pool_url,_replica_pool,_replica_url
    with _pool_lock:
        if _pool is not None:_pool.close()
        _pool=None;_pool_url=None
        if _replica_pool is not None:_replica_pool.close()
        _replica_pool=None;_replica_url=None


class DB:
    """Accept the existing SQL statements' qmark placeholders, using bound PG parameters.
    Only application-authored SQL is passed here (never raw user input).
    """
    def __init__(self, conn, write=False):
        self.conn=conn
        self.write=write
    def execute(self, statement, args=()):
        if args:
            return self.conn.execute(statement.replace("%","%%").replace("?","%s"),tuple(args))
        return self.conn.execute(statement)


def migrate():
    # Serialize only DDL initialization across processes, not business transactions.
    # Each numbered migration runs once, atomically, within the target schema.
    with get_pool().connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(732161201199)")
        conn.execute("CREATE TABLE IF NOT EXISTS swad_schema_migrations (version BIGINT PRIMARY KEY, applied_at BIGINT NOT NULL)")
        applied={r["version"] for r in conn.execute("SELECT version FROM swad_schema_migrations").fetchall()}
        paths=sorted(MIGRATIONS.glob("*.sql"))
        if postgis_enabled():
            if not conn.execute("SELECT 1 FROM pg_extension WHERE extname='postgis'").fetchone():
                raise RuntimeError("SWAD_POSTGIS_ENABLED=true but PostGIS is not installed in this database. See docs/scaling.md.")
            paths+=sorted(MIGRATIONS.with_name("geo_migrations").glob("*.sql"))
        for path in paths:
            version=int(path.stem.split("_",1)[0])
            if version not in applied:
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO swad_schema_migrations VALUES(%s,%s)",(version,now()))
        conn.execute("INSERT INTO platform_settings VALUES(1,%s) ON CONFLICT(id) DO NOTHING",(dump(DEFAULT_SETTINGS),))


def required_versions():
    paths=list(MIGRATIONS.glob("*.sql"))
    if postgis_enabled():paths+=list(MIGRATIONS.with_name("geo_migrations").glob("*.sql"))
    return {int(p.stem.split("_",1)[0]) for p in paths}


def verify_schema():
    with get_pool().connection() as conn:
        applied={r["version"] for r in conn.execute("SELECT version FROM swad_schema_migrations")}
        if not required_versions() <= applied:
            raise RuntimeError("Database migration required; run the controlled migrator first")


def initialize():
    if os.getenv("SWAD_RUN_MIGRATIONS","true").lower() in ("false","0","no"):
        verify_schema()
    else:
        migrate()


@contextmanager
def transaction(write=False):
    try:
        with get_pool().connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE" if write else
                         "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            for var,setting in (("SWAD_DB_STATEMENT_TIMEOUT_MS","statement_timeout"),("SWAD_DB_LOCK_TIMEOUT_MS","lock_timeout")):
                limit=int(os.getenv(var,"0"))
                if limit>0:conn.execute("SELECT set_config(%s,%s,true)",(setting,str(min(limit,1200000))))
            yield DB(conn,write)
            # Pool connection context commits on success, rolls back on exceptions.
    except (psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected):
        raise HTTPException(409,"Concurrent update. Refresh and retry the same operation.") from None
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"Record already exists or was updated concurrently. Refresh and retry.") from None
    except (PoolTimeout, psycopg.OperationalError,psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable):
        raise HTTPException(503,"Database temporarily unavailable. Please retry.",headers={"Retry-After":"2"}) from None


def one(db, sql, args=()):
    return db.execute(sql,args).fetchone()


def rows(db, sql, args=()):
    return db.execute(sql,args).fetchall()


def insert(db, sql, args=()):
    return db.execute(sql+" RETURNING id",args).fetchone()["id"]


def settings(db):
    return load(one(db,"SELECT data FROM platform_settings WHERE id=1")["data"])


def audit(db, actor, action):
    db.execute("INSERT INTO audit_log(actor_id,action,at) VALUES(?,?,?)", (actor, action, now()))


def notify(db, user, title, body, *, push=True, preference=None, scope=0):
    nid=insert(db,"INSERT INTO notifications(user_id,title,body,at) VALUES(?,?,?,?)", (user,title,body,now()))
    # Essential in-app updates stay visible even if optional push alerts are disabled.
    if not push:return
    if preference:
        module,key=preference
        pref=one(db,"SELECT data FROM feature_preferences WHERE user_id=? AND scope=? AND module=?",(user,str(scope),module))
        if pref and load(pref["data"]).get(key) is False:return
    # Never send sensitive order data in OS-level push alerts. The authenticated inbox supplies details.
    db.execute("""INSERT INTO push_queue(notification_id,token)
        SELECT ?,d.token FROM push_devices d JOIN sessions s ON s.digest=d.session_digest
        WHERE d.user_id=? AND s.user_id=d.user_id AND s.expires>? ON CONFLICT DO NOTHING""",(nid,user,now()))
