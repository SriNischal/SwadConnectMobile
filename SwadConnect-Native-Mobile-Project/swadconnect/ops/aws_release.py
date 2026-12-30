#!/usr/bin/env python3
"""Cloud deployment driver. AWS CLI v2 and authenticated, authorized CLI profile required.
No secret values passed as parameters. Default action prints a plan only.
"""
import argparse
import datetime as dt
import json
import re
import subprocess as sp
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
TEMPLATE=ROOT/"infra/aws/platform.json"
DIGEST=r"[^\s]+@sha256:[a-f0-9]{64}"


def aws(*args, json_output=True):
    cmd=["aws",*args,"--no-cli-pager"]
    if json_output:cmd+=["--output","json"]
    result=sp.run(cmd,text=True,capture_output=True)
    if result.returncode:
        # CLI output can accidentally include confidential stack parameters; do not echo.
        raise RuntimeError(f"AWS CLI operation failed: {' '.join(args[:2])}; inspect CloudFormation/ECS events in console")
    return json.loads(result.stdout or "{}") if json_output else result.stdout


def stack(name):
    data=aws("cloudformation","describe-stacks","--stack-name",name)["Stacks"][0]
    return ({v["OutputKey"]:v["OutputValue"] for v in data.get("Outputs",[])},
            {v["ParameterKey"]:v["ParameterValue"] for v in data["Parameters"]})


def deploy(name,bucket,params,role_arn=None):
    cmd=["cloudformation","deploy","--stack-name",name,"--template-file",str(TEMPLATE),
         "--s3-bucket",bucket,"--s3-prefix","swadconnect/cloudformation","--capabilities","CAPABILITY_IAM","CAPABILITY_AUTO_EXPAND",
         "--no-fail-on-empty-changeset","--parameter-overrides",*[f"{k}={v}" for k,v in params.items()]]
    if role_arn:cmd+=["--role-arn",role_arn]
    aws(*cmd,json_output=False)
    print("CloudFormation deployment complete",flush=True)


def network(o):
    return json.dumps({"awsvpcConfiguration":{"subnets":o["AppSubnets"].split(","),
                      "securityGroups":[o["ServiceSecurity"]],"assignPublicIp":"DISABLED"}})


def task(o,kind,wait=True,execute=False):
    cmd=["ecs","run-task","--cluster",o["Cluster"],"--task-definition",o[kind+"Task"],
         "--launch-type","FARGATE","--platform-version","1.4.0","--network-configuration",network(o),
         "--count","1","--started-by","swad-phase2"]
    if execute:cmd+=["--enable-execute-command"]
    result=aws(*cmd)
    if result.get("failures") or len(result.get("tasks",[]))!=1:raise RuntimeError("ECS task could not start")
    arn=result["tasks"][0]["taskArn"]
    print(f"{kind} task: {arn}",flush=True)
    if wait:
        aws("ecs","wait","tasks-stopped","--cluster",o["Cluster"],"--tasks",arn,json_output=False)
        stopped=aws("ecs","describe-tasks","--cluster",o["Cluster"],"--tasks",arn)["tasks"][0]
        if any(c.get("exitCode")!=0 for c in stopped["containers"]):
            raise RuntimeError(f"{kind} task failed; inspect private ECS logs")
    return arn


def snapshot(o):
    identifier=o["Database"]+"-release-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    # RDS snapshot identifiers are limited to 255 chars, lower-case letters/hyphens.
    identifier=identifier.lower()[:255]
    aws("rds","create-db-snapshot","--db-instance-identifier",o["Database"],
        "--db-snapshot-identifier",identifier,"--tags","Key=ManagedBy,Value=SwadConnectRelease")
    aws("rds","wait","db-snapshot-available","--db-snapshot-identifier",identifier,json_output=False)
    print("Pre-release snapshot ready:",identifier,flush=True)
    return identifier


def wait_services(o,release):
    names=[o[k] for k in ("ApiService","WorkerService","WebService","PushService") if k in o]
    aws("ecs","wait","services-stable","--cluster",o["Cluster"],"--services",*names,json_output=False)
    # ECS may roll back automatically while waiter still reports success; confirm
    # the API release endpoint and all service task definition references below.
    from smoke import smoke
    for _ in range(12):
        try:
            smoke(o, release, quiet=True)
            break
        except Exception:time.sleep(10)
    else:raise RuntimeError("Post-deploy HTTP release smoke failed")
    services=aws("ecs","describe-services","--cluster",o["Cluster"],"--services",*names)["services"]
    expected={o[k+"Service"]:o[k+"TaskDefinition"] for k in ("Api","Worker","Web","Push") if k+"Service" in o}
    for service in services:
        if service["taskDefinition"]!=expected[service["serviceName"]]:
            raise RuntimeError("Service reverted to a different task revision")
        if service["runningCount"]!=service["desiredCount"] or service.get("pendingCount"):
            raise RuntimeError("Service did not reach desired replica count")
    print("Service stability and release smoke passed",flush=True)


def release(args):
    o,old=stack(args.stack)
    if not re.fullmatch(DIGEST,args.api) or not re.fullmatch(DIGEST,args.web):
        raise ValueError("Both images must be immutable sha256 digest URIs")
    if not re.fullmatch(r"[0-9a-f]{40}",args.release):raise ValueError("Release must be a full Git commit SHA")
    if old["Environment"]=="production" and args.bootstrap:
        raise ValueError("Bootstrap production separately with explicit operator approval")
    if not args.apply:
        print("PLAN: snapshot -> register candidate -> controlled migration -> rolling deployment -> smoke -> rollback app if smoke fails")
        return
    snap=snapshot(o)
    deploy(args.stack,args.bucket,{"MigrationImage":args.api},args.role)
    o,_=stack(args.stack)
    if args.bootstrap:task(o,"Bootstrap")
    task(o,"Migrate")
    try:
        deploy(args.stack,args.bucket,{"ApiImage":args.api,"WebImage":args.web,"Release":args.release,
                                      "EnableServices":"true"},args.role)
        o,_=stack(args.stack)
        wait_services(o,args.release)
    except Exception:
        if old["EnableServices"]=="true":
            print("Deployment verification failed; reverting application task definitions only.",flush=True)
            deploy(args.stack,args.bucket,{k:old[k] for k in ("ApiImage","WebImage","Release","EnableServices")},args.role)
            wait_services(stack(args.stack)[0],old["Release"])
        else:
            print("First release failed; disabling services. No database rollback attempted.",flush=True)
            deploy(args.stack,args.bucket,{"EnableServices":"false"},args.role)
        print("Schema remains forward-migrated. Snapshot retained:",snap,flush=True)
        raise


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--stack",required=True)
    p.add_argument("--bucket",help="Private staging bucket for CloudFormation templates")
    p.add_argument("--role",help="CloudFormation execution role ARN (optional)")
    p.add_argument("--apply",action="store_true",help="Explicitly apply changes/charge AWS")
    sp_=p.add_subparsers(dest="cmd",required=True)
    foundation=sp_.add_parser("foundation");foundation.add_argument("--parameters",required=True)
    x=sp_.add_parser("candidate");x.add_argument("--image",required=True)
    x=sp_.add_parser("release");x.add_argument("--api",required=True);x.add_argument("--web",required=True);x.add_argument("--release",required=True);x.add_argument("--bootstrap",action="store_true")
    x=sp_.add_parser("rollback");x.add_argument("--api",required=True);x.add_argument("--web",required=True);x.add_argument("--release",required=True)
    sp_.add_parser("bootstrap");sp_.add_parser("migrate");sp_.add_parser("ops");sp_.add_parser("snapshot");sp_.add_parser("smoke")
    args=p.parse_args()
    if args.cmd in ("foundation","candidate","release","rollback") and not args.bucket:p.error("--bucket required")
    if not args.apply and args.cmd!="smoke":
        print(f"PLAN ONLY: {args.cmd} on {args.stack}. No cloud writes. Add --apply before subcommand after reviewing costs.")
        return
    if args.cmd=="foundation":
        params=json.loads(Path(args.parameters).read_text())
        if not isinstance(params,dict) or "RuntimeSecretArn" not in params:raise ValueError("Invalid infrastructure parameters")
        deploy(args.stack,args.bucket,params,args.role)
    elif args.cmd=="candidate":
        if not re.fullmatch(DIGEST,args.image):raise ValueError("Candidate requires image digest")
        deploy(args.stack,args.bucket,{"MigrationImage":args.image},args.role)
    elif args.cmd=="release":release(args)
    elif args.cmd=="rollback":
        if not all(re.fullmatch(DIGEST,v) for v in (args.api,args.web)):raise ValueError("Rollback requires known prior digests")
        deploy(args.stack,args.bucket,{"ApiImage":args.api,"WebImage":args.web,"Release":args.release,"EnableServices":"true"},args.role)
        wait_services(stack(args.stack)[0],args.release)
    else:
        o,params=stack(args.stack)
        if args.cmd=="smoke":
            from smoke import smoke
            smoke(o,params["Release"])
        elif args.cmd=="snapshot":snapshot(o)
        elif args.cmd=="ops":task(o,"Ops",wait=False,execute=True)
        else:task(o,args.cmd.title())

if __name__=="__main__":
    try:main()
    except (RuntimeError,ValueError,KeyError) as exc:
        print(str(exc),file=sys.stderr);sys.exit(1)
