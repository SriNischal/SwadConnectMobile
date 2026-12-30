"""Create per-node Redis alarms once ElastiCache member IDs are known."""
import argparse
from aws_release import aws, stack
p=argparse.ArgumentParser();p.add_argument("--stack",required=True);p.add_argument("--apply",action="store_true");a=p.parse_args()
if not a.apply:
    print("PLAN: create per-node memory and eviction alarms");raise SystemExit(0)
o,_=stack(a.stack)
group=aws("elasticache","describe-replication-groups","--replication-group-id",o["CacheGroup"])["ReplicationGroups"][0]
for member in group["MemberClusters"]:
    for metric,threshold,stat in (("DatabaseMemoryUsagePercentage","75","Average"),("Evictions","0","Sum")):
        aws("cloudwatch","put-metric-alarm","--alarm-name",f"{a.stack}-{member}-{metric}","--namespace","AWS/ElastiCache",
            "--metric-name",metric,"--dimensions",f"Name=CacheClusterId,Value={member}","Name=CacheNodeId,Value=0001",
            "--statistic",stat,"--period","60","--evaluation-periods","3","--datapoints-to-alarm","2","--threshold",threshold,
            "--comparison-operator","GreaterThanThreshold","--treat-missing-data","notBreaching","--alarm-actions",o["Alerts"])
print("Redis per-node alarms created")
