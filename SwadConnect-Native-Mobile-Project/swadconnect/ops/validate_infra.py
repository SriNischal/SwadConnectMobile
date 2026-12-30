"""Offline structural/security invariants (not a replacement for cfn-lint/AWS validation)."""
import json
from pathlib import Path
import re
import subprocess
T=Path(__file__).resolve().parents[1]/"infra/aws/platform.json"
t=json.loads(T.read_text());r=t["Resources"];p=t["Parameters"];conditions=t["Conditions"]
known=set(r)|set(p)|{"AWS::Region","AWS::StackName","AWS::Partition","AWS::AccountId","AWS::NoValue","AWS::URLSuffix"}
def walk(x):
    if isinstance(x,dict):
        if "Ref" in x:assert x["Ref"] in known,x
        if "Fn::GetAtt" in x:assert x["Fn::GetAtt"][0] in r,x
        if "Fn::If" in x:assert x["Fn::If"][0] in conditions,x
        if "Fn::Sub" in x:
            v=x["Fn::Sub"]
            expr=v[0] if isinstance(v,list) else v
            locals_=set(v[1]) if isinstance(v,list) else set()
            for var in re.findall(r"\$\{([^}]+)\}",expr):
                assert var.split(".")[0] in known or var in locals_,(var,expr)
        if "DependsOn" in x:
            deps=x["DependsOn"]; assert all(d in r for d in ([deps] if isinstance(deps,str) else deps))
        for y in x.values():walk(y)
    elif isinstance(x,list):
        for y in x:walk(y)
walk(t)
def props(x): return r[x]["Properties"]
assert props("Database")["PubliclyAccessible"] is False and props("Database")["StorageEncrypted"] is True
assert props("Cache")["AtRestEncryptionEnabled"] and props("Cache")["TransitEncryptionEnabled"]
assert all(props("Media")["PublicAccessBlockConfiguration"].values())
for name,value in r.items():
    if value["Type"]=="AWS::EC2::SecurityGroupIngress" and value["Properties"].get("CidrIp"):
        assert value["Properties"]["FromPort"] in (80,443),name
    if value["Type"]=="AWS::ECS::Service":
        assert value["Properties"]["NetworkConfiguration"]["AwsvpcConfiguration"]["AssignPublicIp"]=="DISABLED"
        assert value["Properties"]["DeploymentConfiguration"]["DeploymentCircuitBreaker"]["Rollback"] is True
    if value["Type"]=="AWS::ElasticLoadBalancingV2::ListenerRule":
        evaluations=[]
        for c in value["Properties"]["Conditions"]:
            vs=c.get("PathPatternConfig",c.get("HostHeaderConfig"))["Values"]
            assert len(vs)<=3,name
            evaluations+=vs
        assert len(evaluations)<=5,name
for name in ("ApiTask","WorkerTask","PushTask","OpsTask"):
    d=props(name)["ContainerDefinitions"][0]
    names={x["Name"] for x in d["Secrets"]}
    assert "SWAD_ADMIN_DB_PASSWORD" not in names and "SWAD_MIGRATOR_PASSWORD" not in names
    assert {"Name":"SWAD_RUN_MIGRATIONS","Value":"false"} in d["Environment"]
assert props("ApiTarget")["HealthCheckPath"]=="/ready"
assert props("MediaCache")["CachePolicyConfig"]["MinTTL"]==0
# Exercise exact CloudFront function code using Node (no network).
js=props("MediaGate")["FunctionCode"]
tests="""
for (const [method,uri,allowed] of [
 ['GET','/api/v1/food/dosa.webp',true],
 ['HEAD','/api/v1/catalogue-images/0123456789abcdef0123456789abcdef',true],
 ['GET','/api/v1/catalogue-images/abc',false],
 ['GET','/api/v1/admin/dashboard',false],
 ['POST','/api/v1/food/dosa.webp',false],
 ['GET','/api/v1/food/../admin/dashboard',false]
]) {
 const request={method,uri}; const response=handler({request});
 if ((response===request)!==allowed) throw Error(uri);
}
"""
subprocess.run(["node","-e",js+tests],check=True)
print(f"PASS: {len(r)} resources; references, private networks, roles, health checks, listener limits, CDN allowlist (6 cases)")
