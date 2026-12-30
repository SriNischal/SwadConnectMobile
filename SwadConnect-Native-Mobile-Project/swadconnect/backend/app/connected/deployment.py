"""Explicit migrator identity and one-time database bootstrap.
No password or DSN is printed. Run bootstrap only with RDS administrative secret.
"""
import argparse
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from . import db


def bootstrap():
    host=os.environ["SWAD_DB_HOST"]
    admin=make_conninfo(host=host,dbname="swadconnect",user=os.environ["SWAD_ADMIN_DB_USER"],
                       password=os.environ["SWAD_ADMIN_DB_PASSWORD"],
                       sslmode=os.getenv("SWAD_DB_SSLMODE","verify-full"),
                       sslrootcert=os.getenv("SWAD_DB_SSLROOTCERT","/app/rds-ca.pem"))
    with psycopg.connect(admin,autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
        for name,var in (("swad_migrator","SWAD_MIGRATOR_PASSWORD"),("swad_runtime","SWAD_RUNTIME_PASSWORD")):
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",(name,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(name),sql.Literal(os.environ[var])))
            else:
                # Idempotent rerun after an explicit password-secret rotation.
                conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(name),sql.Literal(os.environ[var])))
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT CONNECT ON DATABASE swadconnect TO swad_runtime,swad_migrator")
        conn.execute("GRANT CREATE ON DATABASE swadconnect TO swad_migrator")
    print("Database roles and PostGIS ready")


def migrate():
    with db.get_pool().connection() as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS swad")
        conn.execute("GRANT USAGE ON SCHEMA swad TO swad_runtime")
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA swad GRANT SELECT,INSERT,UPDATE,DELETE ON TABLES TO swad_runtime")
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA swad GRANT USAGE,SELECT ON SEQUENCES TO swad_runtime")
    db.migrate()
    with db.get_pool().connection() as conn:
        # Includes restored tables. Runtime cannot change migration history or own DDL.
        conn.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA swad TO swad_runtime")
        conn.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA swad TO swad_runtime")
        conn.execute("REVOKE INSERT,UPDATE,DELETE ON swad_schema_migrations FROM swad_runtime")
    db.verify_schema()
    db.shutdown()
    print("Schema migration and runtime grants verified")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("operation",choices=["bootstrap","migrate","verify"])
    args=parser.parse_args()
    try:
        if args.operation=="bootstrap":bootstrap()
        elif args.operation=="migrate":migrate()
        else:db.verify_schema();db.shutdown();print("Schema verified")
    except Exception as exc:
        print(f"Deployment operation failed ({type(exc).__name__})")
        raise SystemExit(1) from None


if __name__=="__main__":main()
