"""Safe RDS snapshot / point-in-time recovery drill. Never changes the live database.
Creates an isolated, nonpublic recovery target; operator must remove it after validation.
"""
import argparse
import datetime as dt
import re
from aws_release import aws, stack

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--stack",required=True)
    p.add_argument("--target",required=True,help="New isolated instance identifier, e.g. swad-dr-20261229")
    p.add_argument("--security-group",required=True,help="Dedicated recovery SG, initially no inbound access")
    p.add_argument("--class",dest="dbclass",default="db.t4g.medium")
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--snapshot");g.add_argument("--point-in-time",help="UTC ISO 8601, or latest")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    if not re.fullmatch(r"swad-dr-[a-z0-9-]{1,45}",a.target):p.error("Use a fresh swad-dr-* identifier")
    if not a.apply:
        print("PLAN: create new private recovery RDS instance; live RDS, DNS and app services unchanged.")
        return
    o,_=stack(a.stack)
    if a.target==o["Database"] or a.security_group==o["DbSecurity"]:p.error("Recovery must be isolated from live DB")
    if a.snapshot:
        snaps=aws("rds","describe-db-snapshots","--db-snapshot-identifier",a.snapshot)["DBSnapshots"]
        if len(snaps)!=1 or snaps[0]["DBInstanceIdentifier"]!=o["Database"] or snaps[0]["Status"]!="available":
            p.error("Snapshot must be available and belong to selected source")
    groups=aws("ec2","describe-security-groups","--group-ids",a.security_group)["SecurityGroups"]
    if len(groups)!=1 or groups[0]["IpPermissions"]:p.error("Use a dedicated recovery SG with no inbound access")
    source=aws("rds","describe-db-instances","--db-instance-identifier",o["Database"])["DBInstances"][0]
    if groups[0]["VpcId"] != source["DBSubnetGroup"]["VpcId"]:p.error("Recovery SG must be in source VPC")
    # No replace or delete operation. AWS rejects an existing target name.
    args=["--db-instance-identifier",a.target,"--db-instance-class",a.dbclass,
          "--db-subnet-group-name",o["DbSubnetGroup"],"--vpc-security-group-ids",a.security_group,
          "--no-publicly-accessible","--no-multi-az","--db-parameter-group-name",source["DBParameterGroups"][0]["DBParameterGroupName"],
          "--tags","Key=ManagedBy,Value=SwadConnectDRDrill"]
    started=dt.datetime.now(dt.timezone.utc)
    if a.snapshot:aws("rds","restore-db-instance-from-db-snapshot","--db-snapshot-identifier",a.snapshot,*args)
    else:
        # PITR uses a different target argument.
        args[0]="--target-db-instance-identifier"
        timing=["--use-latest-restorable-time"] if a.point_in_time=="latest" else ["--restore-time",a.point_in_time]
        aws("rds","restore-db-instance-to-point-in-time","--source-db-instance-identifier",o["Database"],*timing,*args)
    aws("rds","wait","db-instance-available","--db-instance-identifier",a.target,json_output=False)
    restored=aws("rds","describe-db-instances","--db-instance-identifier",a.target)["DBInstances"][0]
    print("Recovery target available:",a.target,"endpoint:",restored["Endpoint"]["Address"])
    print("Elapsed seconds (infrastructure only):",int((dt.datetime.now(dt.timezone.utc)-started).total_seconds()))
    print("Now run read-only validation per runbook; do not point live services at drill target.")

if __name__=="__main__":main()
