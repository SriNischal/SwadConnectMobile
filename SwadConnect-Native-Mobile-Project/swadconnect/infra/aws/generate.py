"""Generate deterministic CloudFormation JSON; review templates before deployment."""
import json
from pathlib import Path

def R(x): return {"Ref":x}
def A(x,y): return {"Fn::GetAtt":[x,y]}
def S(x, mapping=None): return {"Fn::Sub":[x,mapping]} if mapping else {"Fn::Sub":x}
def I(c,a,b): return {"Fn::If":[c,a,b]}
def J(sep,items): return {"Fn::Join":[sep,items]}
def equals(a,b):return {"Fn::Equals":[a,b]}
params={}
resources={}
outputs={}
def param(name,typ="String",**kw):params[name]={"Type":typ,**kw}
def add(name,typ,props,**extra):resources[name]={"Type":typ,"Properties":props,**extra}
def out(name,value,condition=None):outputs[name]={"Value":value,**({"Condition":condition} if condition else {})}
def retain():return {"DeletionPolicy":"Retain","UpdateReplacePolicy":"Retain"}
def tags():return [{"Key":"Application","Value":"SwadConnect"},{"Key":"Environment","Value":R("Environment")}]

param("Environment",AllowedValues=["staging","production"])
param("VpcCidr",Default="10.80.0.0/16",AllowedPattern=r"10\.\d{1,3}\.0\.0/16")
# Two AZs with dedicated public, application and data networks.
param("NetworkOctet", "Number", Default=80,MinValue=0,MaxValue=255)
param("HostedZoneId","AWS::Route53::HostedZone::Id")
for name in ("Customer","Partner","Rider","Admin","Api"):
    param(name+"Host",AllowedPattern=r"[a-z0-9][a-z0-9.-]+\.[a-z]{2,}")
param("CertificateArn",AllowedPattern=r"arn:aws[a-z-]*:acm:.*:certificate/.*")
param("RuntimeSecretArn",AllowedPattern=r"arn:aws[a-z-]*:secretsmanager:.*:secret:.*",Description="Existing JSON secret with persistent keys, optional providers; not actual secret values.")
param("GoogleBrowserKey",Default="",AllowedPattern=r"[a-zA-Z0-9_-]*")
param("AlertEmail",Default="",AllowedPattern=r"(^$|[^\s@]+@[^\s@]+\.[^\s@]+)")
param("MonthlyBudgetUSD","Number",Default=0,MinValue=0,Description="Optional account-level monthly cost alert, not a spending cap.")
param("DrVaultArn",Default="",AllowedPattern=r"(^$|arn:aws[a-z-]*:backup:.*:backup-vault:.*)",Description="Optional pre-created destination-region AWS Backup vault ARN.")
param("MigrationImage",Default="",AllowedPattern=r"(^$|[^\s]+@sha256:[a-f0-9]{64})")
param("ApiImage",Default="",AllowedPattern=r"(^$|[^\s]+@sha256:[a-f0-9]{64})")
param("WebImage",Default="",AllowedPattern=r"(^$|[^\s]+@sha256:[a-f0-9]{64})")
param("Release",Default="bootstrap",AllowedPattern=r"[a-zA-Z0-9._-]{1,80}")
param("EnableServices",Default="false",AllowedValues=["true","false"])
param("EnablePush",Default="false",AllowedValues=["true","false"])
param("RequireAdminMfa",Default="true",AllowedValues=["true","false"])
param("DbClass",Default="db.t4g.medium")
param("DbStorage","Number",Default=30,MinValue=20)
param("CacheClass",Default="cache.t4g.small")
param("ApiMinimum","Number",Default=2,MinValue=2,MaxValue=20)
param("ApiMaximum","Number",Default=6,MinValue=2,MaxValue=50)
param("ApiCpu","Number",Default=512,AllowedValues=[512,1024,2048])
param("ApiMemory","Number",Default=1024,AllowedValues=[1024,2048,4096,8192])
param("DbPoolMax","Number",Default=5,MinValue=1,MaxValue=30)
conditions={"Production":equals(R("Environment"),"production"),"HasEmail":{"Fn::Not":[equals(R("AlertEmail"),"")]},
 "HasCandidate":{"Fn::Not":[equals(R("MigrationImage"),"")]},
 "CrossRegionBackup":{"Fn::Not":[equals(R("DrVaultArn"),"")]},
 "BudgetEnabled":{"Fn::And":[{"Fn::Not":[equals(R("MonthlyBudgetUSD"),"0")]},{"Fn::Not":[equals(R("AlertEmail"),"")]}]},
 "Running":equals(R("EnableServices"),"true"),
 "Push":{"Fn::And":[equals(R("EnableServices"),"true"),equals(R("EnablePush"),"true")]}}
# VPC uses NetworkOctet for matching trusted proxy CIDRs; ignore no independent CIDR setting.
params.pop("VpcCidr")
cidr=lambda i,bits=24:S("10.${NetworkOctet}."+str(i)+".0/"+str(bits))
add("Vpc","AWS::EC2::VPC",{"CidrBlock":cidr(0,16),"EnableDnsSupport":True,"EnableDnsHostnames":True,"Tags":tags()})
add("Internet","AWS::EC2::InternetGateway",{"Tags":tags()})
add("InternetAttach","AWS::EC2::VPCGatewayAttachment",{"VpcId":R("Vpc"),"InternetGatewayId":R("Internet")})
add("PublicRoutes","AWS::EC2::RouteTable",{"VpcId":R("Vpc")})
add("PublicDefault","AWS::EC2::Route",{"RouteTableId":R("PublicRoutes"),"DestinationCidrBlock":"0.0.0.0/0","GatewayId":R("Internet")},DependsOn="InternetAttach")
for i in range(2):
    n=str(i+1)
    az={"Fn::Select":[i,{"Fn::GetAZs":""}]}
    for tier,offset in (("Public",0),("App",10),("Data",20)):
        add(tier+n,"AWS::EC2::Subnet",{"VpcId":R("Vpc"),"AvailabilityZone":az,"CidrBlock":cidr(offset+i),"MapPublicIpOnLaunch":False,"Tags":tags()})
        if tier!="Public":add(tier+"Routes"+n,"AWS::EC2::RouteTable",{"VpcId":R("Vpc")})
        add(tier+"Association"+n,"AWS::EC2::SubnetRouteTableAssociation",
            {"SubnetId":R(tier+n),"RouteTableId":R("PublicRoutes" if tier=="Public" else tier+"Routes"+n)})
    add("NatIp"+n,"AWS::EC2::EIP",{"Domain":"vpc"},DependsOn="InternetAttach")
    add("Nat"+n,"AWS::EC2::NatGateway",{"AllocationId":A("NatIp"+n,"AllocationId"),"SubnetId":R("Public"+n),"Tags":tags()},DependsOn="InternetAttach")
    add("AppDefault"+n,"AWS::EC2::Route",{"RouteTableId":R("AppRoutes"+n),"DestinationCidrBlock":"0.0.0.0/0","NatGatewayId":R("Nat"+n)})
add("S3Endpoint","AWS::EC2::VPCEndpoint",{"VpcId":R("Vpc"),"ServiceName":S("com.amazonaws.${AWS::Region}.s3"),"VpcEndpointType":"Gateway","RouteTableIds":[R("AppRoutes1"),R("AppRoutes2")]})
for name,desc in (("AlbSecurity","Public TLS edge"),("ServiceSecurity","Private ECS tasks"),("DatabaseSecurity","PostgreSQL from tasks only"),("CacheSecurity","Redis TLS from tasks only")):
    add(name,"AWS::EC2::SecurityGroup",{"VpcId":R("Vpc"),"GroupDescription":desc,"Tags":tags()})
for name,sg,port,source in (("HttpsIngress","AlbSecurity",443,None),("HttpIngress","AlbSecurity",80,None),
 ("ApiIngress","ServiceSecurity",8000,"AlbSecurity"),("WebIngress","ServiceSecurity",8080,"AlbSecurity"),
 ("DbIngress","DatabaseSecurity",5432,"ServiceSecurity"),("RedisIngress","CacheSecurity",6379,"ServiceSecurity")):
    add(name,"AWS::EC2::SecurityGroupIngress",{"GroupId":R(sg),"IpProtocol":"tcp","FromPort":port,"ToPort":port,
       **({"SourceSecurityGroupId":R(source)} if source else {"CidrIp":"0.0.0.0/0"})})
add("DbSubnets","AWS::RDS::DBSubnetGroup",{"DBSubnetGroupDescription":"Private data subnets","SubnetIds":[R("Data1"),R("Data2")]})
add("DbParameters","AWS::RDS::DBParameterGroup",{"Description":"Require encrypted PostgreSQL connections","Family":"postgres16","Parameters":{"rds.force_ssl":"1","log_min_duration_statement":"-1","log_statement":"none","log_min_error_statement":"panic","log_parameter_max_length_on_error":"0"}})
add("Database","AWS::RDS::DBInstance",{
 "DBName":"swadconnect","Engine":"postgres","EngineVersion":"16","DBInstanceClass":R("DbClass"),
 "AllocatedStorage":R("DbStorage"),"MaxAllocatedStorage":1000,"StorageType":"gp3","StorageEncrypted":True,
 "PubliclyAccessible":False,"DBSubnetGroupName":R("DbSubnets"),"VPCSecurityGroups":[R("DatabaseSecurity")],
 "DBParameterGroupName":R("DbParameters"),"MasterUsername":"swad_platform_admin","ManageMasterUserPassword":True,
 "BackupRetentionPeriod":I("Production",14,7),"MultiAZ":I("Production",True,False),
 "AutoMinorVersionUpgrade":True,"CopyTagsToSnapshot":True,"DeletionProtection":I("Production",True,False),
 "EnableCloudwatchLogsExports":["postgresql"],"Tags":tags()},DeletionPolicy="Snapshot",UpdateReplacePolicy="Snapshot")
# Managed backup recovery points are independent of the release snapshots and RDS PITR.
add("BackupVault","AWS::Backup::BackupVault",{"BackupVaultName":S("${AWS::StackName}-database")},**retain())
add("BackupRole","AWS::IAM::Role",{"AssumeRolePolicyDocument":{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"backup.amazonaws.com"},"Action":"sts:AssumeRole"}]},
 "ManagedPolicyArns":[S("arn:${AWS::Partition}:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup")]})
add("BackupPlan","AWS::Backup::BackupPlan",{"BackupPlan":{"BackupPlanName":S("${AWS::StackName}-daily"),
 "BackupPlanRule":[{"RuleName":"DailyDatabase","TargetBackupVault":R("BackupVault"),"ScheduleExpression":"cron(0 20 * * ? *)",
 "StartWindowMinutes":60,"CompletionWindowMinutes":360,"Lifecycle":{"DeleteAfterDays":35},
 "CopyActions":I("CrossRegionBackup",[{"DestinationBackupVaultArn":R("DrVaultArn"),"Lifecycle":{"DeleteAfterDays":35}}],R("AWS::NoValue"))}]}})
add("BackupSelection","AWS::Backup::BackupSelection",{"BackupPlanId":R("BackupPlan"),"BackupSelection":{
 "SelectionName":"SwadDatabase","IamRoleArn":A("BackupRole","Arn"),"Resources":[S("arn:${AWS::Partition}:rds:${AWS::Region}:${AWS::AccountId}:db:${Database}")]}})
add("Budget","AWS::Budgets::Budget",{"Budget":{"BudgetName":S("${AWS::StackName}-account-monthly"),"BudgetType":"COST","TimeUnit":"MONTHLY",
 "BudgetLimit":{"Amount":R("MonthlyBudgetUSD"),"Unit":"USD"}},"NotificationsWithSubscribers":[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"},
 "Subscribers":[{"SubscriptionType":"EMAIL","Address":R("AlertEmail")}]}]},Condition="BudgetEnabled")
for name in ("RuntimeDbSecret","MigratorDbSecret","RedisSecret"):
    add(name,"AWS::SecretsManager::Secret",{"Description":name+" for SwadConnect","GenerateSecretString":{"PasswordLength":40,"ExcludePunctuation":True},"Tags":tags()},**retain())
add("CacheSubnets","AWS::ElastiCache::SubnetGroup",{"Description":"Private Redis subnets","SubnetIds":[R("Data1"),R("Data2")]})
add("RedisParameters","AWS::ElastiCache::ParameterGroup",{"CacheParameterGroupFamily":"redis7","Description":"Preserve auth/socket rate-limit keys; monitor memory","Properties":{"maxmemory-policy":"noeviction"}})
add("Cache","AWS::ElastiCache::ReplicationGroup",{"ReplicationGroupDescription":"TLS authenticated shared Redis",
 "Engine":"redis","EngineVersion":"7.1","CacheNodeType":R("CacheClass"),"NumCacheClusters":2,
 "AutomaticFailoverEnabled":True,"MultiAZEnabled":True,"AtRestEncryptionEnabled":True,"TransitEncryptionEnabled":True,
 "AuthToken":S("{{resolve:secretsmanager:${RedisSecret}:SecretString}}"),"CacheSubnetGroupName":R("CacheSubnets"),
 "SecurityGroupIds":[R("CacheSecurity")],"CacheParameterGroupName":R("RedisParameters"),"SnapshotRetentionLimit":3,"Tags":tags()})
add("Media","AWS::S3::Bucket",{"BucketEncryption":{"ServerSideEncryptionConfiguration":[{"ServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]},
 "VersioningConfiguration":{"Status":"Enabled"},"PublicAccessBlockConfiguration":{k:True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")},
 "OwnershipControls":{"Rules":[{"ObjectOwnership":"BucketOwnerEnforced"}]},
 "LifecycleConfiguration":{"Rules":[{"Id":"OldVersions","Status":"Enabled","NoncurrentVersionExpiration":{"NoncurrentDays":30},
    "AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]},"Tags":tags()},**retain())
add("MediaPolicy","AWS::S3::BucketPolicy",{"Bucket":R("Media"),"PolicyDocument":{"Version":"2012-10-17","Statement":[
 {"Effect":"Deny","Principal":"*","Action":"s3:*","Resource":[A("Media","Arn"),S("${Media.Arn}/*")],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}})
for image in ("ApiRepository","WebRepository"):
    add(image,"AWS::ECR::Repository",{"ImageTagMutability":"IMMUTABLE","ImageScanningConfiguration":{"ScanOnPush":True},
        "EncryptionConfiguration":{"EncryptionType":"AES256"},"Tags":tags()},**retain())
add("Cluster","AWS::ECS::Cluster",{"ClusterSettings":[{"Name":"containerInsights","Value":"enabled"}],"Configuration":{"ExecuteCommandConfiguration":{"Logging":"NONE"}},"Tags":tags()})
for service in ("api","worker","push","web","migrate","bootstrap","ops"):
    add(service.title()+"Logs","AWS::Logs::LogGroup",{"LogGroupName":S("/swad/${AWS::StackName}/"+service),"RetentionInDays":I("Production",90,30)},**retain())

def role(name,statements,execution=False):
    add(name,"AWS::IAM::Role",{"AssumeRolePolicyDocument":{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]},
     **({"ManagedPolicyArns":[S("arn:${AWS::Partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy")]} if execution else {}),
     **({"Policies":[{"PolicyName":"Access","PolicyDocument":{"Version":"2012-10-17","Statement":statements}}]} if statements else {}),"Tags":tags()})
def secret_access(items):return [{"Effect":"Allow","Action":["secretsmanager:GetSecretValue"],"Resource":items}]
role("RuntimeExecution",secret_access([R("RuntimeSecretArn"),R("RuntimeDbSecret"),R("RedisSecret")]),True)
role("MigrateExecution",secret_access([R("MigratorDbSecret")]),True)
role("BootstrapExecution",secret_access([A("Database","MasterUserSecret.SecretArn"),R("MigratorDbSecret"),R("RuntimeDbSecret")]),True)
role("WebExecution",[],True)
role("ApiRole",[{"Effect":"Allow","Action":["s3:GetObject"],"Resource":[S("${Media.Arn}/catalogue/*"),S("${Media.Arn}/verification/*")]}])
role("WorkerRole",[{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject"],"Resource":[S("${Media.Arn}/catalogue/*"),S("${Media.Arn}/verification/*")]}])
role("PlainRole",[])
role("OpsRole",[{"Effect":"Allow","Action":["ssmmessages:CreateControlChannel","ssmmessages:CreateDataChannel","ssmmessages:OpenControlChannel","ssmmessages:OpenDataChannel"],"Resource":"*"}])
add("Alb","AWS::ElasticLoadBalancingV2::LoadBalancer",{"Type":"application","Scheme":"internet-facing",
 "Subnets":[R("Public1"),R("Public2")],"SecurityGroups":[R("AlbSecurity")],
 "LoadBalancerAttributes":[{"Key":"idle_timeout.timeout_seconds","Value":"120"},{"Key":"routing.http.drop_invalid_header_fields.enabled","Value":"true"}],"Tags":tags()})
for n,port,path in (("Api",8000,"/ready"),("Web",8080,"/live")):
    add(n+"Target","AWS::ElasticLoadBalancingV2::TargetGroup",{"VpcId":R("Vpc"),"TargetType":"ip","Protocol":"HTTP","Port":port,
     "HealthCheckPath":path,"HealthCheckIntervalSeconds":20,"HealthCheckTimeoutSeconds":8,"HealthyThresholdCount":2,"UnhealthyThresholdCount":3,
     "Matcher":{"HttpCode":"200"},"TargetGroupAttributes":[{"Key":"deregistration_delay.timeout_seconds","Value":"30"}]})
add("HttpListener","AWS::ElasticLoadBalancingV2::Listener",{"LoadBalancerArn":R("Alb"),"Port":80,"Protocol":"HTTP","DefaultActions":[
 {"Type":"redirect","RedirectConfig":{"Protocol":"HTTPS","Port":"443","StatusCode":"HTTP_301"}}]})
add("HttpsListener","AWS::ElasticLoadBalancingV2::Listener",{"LoadBalancerArn":R("Alb"),"Port":443,"Protocol":"HTTPS",
 "Certificates":[{"CertificateArn":R("CertificateArn")}],"SslPolicy":"ELBSecurityPolicy-TLS13-1-2-2021-06","DefaultActions":[
 {"Type":"fixed-response","FixedResponseConfig":{"StatusCode":"404","ContentType":"text/plain","MessageBody":"Not found"}}]})
hosts=[R(n+"Host") for n in ("Customer","Partner","Rider","Admin","Api")]
add("ApiRule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":10,
 "Conditions":[{"Field":"host-header","HostHeaderConfig":{"Values":hosts}},{"Field":"path-pattern","PathPatternConfig":{"Values":["/api/v1/*","/live","/ready","/health","/version"]}}],
 "Actions":[{"Type":"forward","TargetGroupArn":R("ApiTarget")}]})
# ALB max evaluations per rule is five; split API route paths and hosts into separate rules.
resources["ApiRule"]["Properties"]["Conditions"]=[{"Field":"path-pattern","PathPatternConfig":{"Values":["/api/v1/*"]}},{"Field":"host-header","HostHeaderConfig":{"Values":hosts[:2]}}]
add("OtherWebApiRule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":13,
 "Conditions":[{"Field":"path-pattern","PathPatternConfig":{"Values":["/api/v1/*"]}},{"Field":"host-header","HostHeaderConfig":{"Values":hosts[2:4]}}],
 "Actions":[{"Type":"forward","TargetGroupArn":R("ApiTarget")}]})
add("MobileApiRule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":12,
 "Conditions":[{"Field":"path-pattern","PathPatternConfig":{"Values":["/api/v1/*"]}},{"Field":"host-header","HostHeaderConfig":{"Values":[R("ApiHost")]}}],
 "Actions":[{"Type":"forward","TargetGroupArn":R("ApiTarget")}]})
add("ProbeRule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":11,
 "Conditions":[{"Field":"path-pattern","PathPatternConfig":{"Values":["/live","/ready","/version"]}}],
 "Actions":[{"Type":"forward","TargetGroupArn":R("ApiTarget")}]})
add("HealthRule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":14,
 "Conditions":[{"Field":"path-pattern","PathPatternConfig":{"Values":["/health"]}}],
 "Actions":[{"Type":"forward","TargetGroupArn":R("ApiTarget")}]})
# One rule per host avoids per-condition wildcard/evaluation quotas.
for idx,n in enumerate(("Customer","Partner","Rider","Admin"),20):
    add(n+"Rule","AWS::ElasticLoadBalancingV2::ListenerRule",{"ListenerArn":R("HttpsListener"),"Priority":idx,
        "Conditions":[{"Field":"host-header","HostHeaderConfig":{"Values":[R(n+"Host")]}}],
        "Actions":[{"Type":"forward","TargetGroupArn":R("WebTarget")}]})
for n in ("Customer","Partner","Rider","Admin","Api"):
    add(n+"Dns","AWS::Route53::RecordSet",{"HostedZoneId":R("HostedZoneId"),"Name":R(n+"Host"),"Type":"A",
        "AliasTarget":{"DNSName":A("Alb","DNSName"),"HostedZoneId":A("Alb","CanonicalHostedZoneID"),"EvaluateTargetHealth":True}})
def visibility(name):return {"CloudWatchMetricsEnabled":True,"SampledRequestsEnabled":False,"MetricName":name}
add("Waf","AWS::WAFv2::WebACL",{"Scope":"REGIONAL","DefaultAction":{"Allow":{}},"VisibilityConfig":visibility("SwadEdge"),
 "Rules":[{"Name":"IPRate","Priority":0,"Action":{"Block":{}},"Statement":{"RateBasedStatement":{"Limit":2000,"AggregateKeyType":"IP"}},"VisibilityConfig":visibility("IPRate")},
 {"Name":"Core","Priority":1,"OverrideAction":{"None":{}},"Statement":{"ManagedRuleGroupStatement":{"VendorName":"AWS","Name":"AWSManagedRulesCommonRuleSet",
 "RuleActionOverrides":[{"Name":"SizeRestrictions_BODY","ActionToUse":{"Count":{}}}]}},"VisibilityConfig":visibility("Core")},
 {"Name":"KnownBadInputs","Priority":2,"OverrideAction":{"None":{}},"Statement":{"ManagedRuleGroupStatement":{"VendorName":"AWS","Name":"AWSManagedRulesKnownBadInputsRuleSet"}},"VisibilityConfig":visibility("KnownBadInputs")}],"Tags":tags()})
add("WafAssociation","AWS::WAFv2::WebACLAssociation",{"ResourceArn":R("Alb"),"WebACLArn":A("Waf","Arn")})
# Only public, immutable/versioned media can use the CDN. Every other path fails before origin.
add("MediaGate","AWS::CloudFront::Function",{"Name":S("${AWS::StackName}-media-gate"),"AutoPublish":True,
 "FunctionConfig":{"Comment":"Allow only read-only public photo paths","Runtime":"cloudfront-js-2.0"},
 "FunctionCode":"""function handler(event){var r=event.request; if((r.method==='GET'||r.method==='HEAD')&&/^\\/api\\/v1\\/(food\\/[a-z0-9-]+\\.webp|catalogue-images\\/[a-f0-9]{32})$/.test(r.uri)) return r; return {statusCode:403,statusDescription:'Forbidden'};}"""})
add("MediaCache","AWS::CloudFront::CachePolicy",{"CachePolicyConfig":{"Name":S("${AWS::StackName}-public-media"),"DefaultTTL":0,"MinTTL":0,"MaxTTL":86400,
 "ParametersInCacheKeyAndForwardedToOrigin":{"EnableAcceptEncodingGzip":True,"EnableAcceptEncodingBrotli":True,
 "CookiesConfig":{"CookieBehavior":"none"},"HeadersConfig":{"HeaderBehavior":"none"},"QueryStringsConfig":{"QueryStringBehavior":"none"}}}})
add("PublicMediaCdn","AWS::CloudFront::Distribution",{"DistributionConfig":{"Enabled":True,"HttpVersion":"http2and3","IPV6Enabled":True,
 "Origins":[{"Id":"MediaApi","DomainName":R("ApiHost"),"CustomOriginConfig":{"OriginProtocolPolicy":"https-only","OriginSSLProtocols":["TLSv1.2"],"HTTPSPort":443,"HTTPPort":80}}],
 "DefaultCacheBehavior":{"TargetOriginId":"MediaApi","ViewerProtocolPolicy":"redirect-to-https","AllowedMethods":["GET","HEAD"],"CachedMethods":["GET","HEAD"],
 "Compress":True,"CachePolicyId":R("MediaCache"),"FunctionAssociations":[{"EventType":"viewer-request","FunctionARN":A("MediaGate","FunctionARN")}]},
 "PriceClass":"PriceClass_200","ViewerCertificate":{"CloudFrontDefaultCertificate":True}}},DependsOn="ApiDns")

def env(vals):return [{"Name":k,"Value":v if isinstance(v,dict) else str(v)} for k,v in vals.items()]
def secrets(vals):return [{"Name":k,"ValueFrom":v} for k,v in vals.items()]
runtime_env={
 "SWAD_ENVIRONMENT":R("Environment"),"SWAD_RELEASE":R("Release"),"SWAD_DB_HOST":A("Database","Endpoint.Address"),"SWAD_DB_USER":"swad_runtime",
 "SWAD_DB_POOL_MAX":S("${DbPoolMax}"),"SWAD_DB_POOL_MIN":"1","SWAD_REDIS_HOST":A("Cache","PrimaryEndPoint.Address"),
 "SWAD_CACHE_NAMESPACE":S("${AWS::StackName}"),"SWAD_POSTGIS_ENABLED":"true","SWAD_RUN_MIGRATIONS":"false",
 "SWAD_CORS_ORIGINS":J(",",[S("https://${"+n+"Host}") for n in ("Customer","Partner","Rider","Admin","Api")]+["http://localhost","https://localhost","capacitor://localhost"]),
 "SWAD_REQUIRE_SHARED_AUTH_LIMITS":"true","SWAD_WS_REQUIRE_REDIS":"true","SWAD_REQUIRE_DOCUMENT_ENCRYPTION":"true",
 "SWAD_ADMIN_MFA_REQUIRED":R("RequireAdminMfa"),"SWAD_HSTS_ENABLED":"true","SWAD_DISABLE_API_DOCS":"true",
 "SWAD_PHASE1_REQUIRE_POSTGIS":"true","SWAD_PHASE1_REQUIRE_REDIS":"true","SWAD_PHASE1_REQUIRE_WORKER":"true",
 "SWAD_DB_STATEMENT_TIMEOUT_MS":"10000","SWAD_DB_LOCK_TIMEOUT_MS":"3000","SWAD_TELEMETRY_ENABLED":"true","SWAD_MEDIA_BUCKET":R("Media")}
runtime_secrets={"SWAD_DB_PASSWORD":R("RuntimeDbSecret"),"SWAD_REDIS_TOKEN":R("RedisSecret"),"SWAD_SECRET_CONFIG":R("RuntimeSecretArn")}
def task(name,image,command,variables,secretmap,execution,role_name,condition,cpu="256",memory="512",port=None,health=None):
    props={"Family":S("${AWS::StackName}-"+name.lower()),"Cpu":cpu,"Memory":memory,"RequiresCompatibilities":["FARGATE"],
      "NetworkMode":"awsvpc","ExecutionRoleArn":A(execution,"Arn"),"TaskRoleArn":A(role_name,"Arn"),
      "RuntimePlatform":{"CpuArchitecture":"X86_64","OperatingSystemFamily":"LINUX"},
      "ContainerDefinitions":[{"Name":name.lower(),"Image":image,"Essential":True,"StopTimeout":45,
       "Environment":env(variables),"Secrets":secrets(secretmap),
       "LogConfiguration":{"LogDriver":"awslogs","Options":{"awslogs-group":R(name+"Logs"),"awslogs-region":R("AWS::Region"),"awslogs-stream-prefix":"task"}},
       **({"Command":command} if command else {}),**({"PortMappings":[{"ContainerPort":port,"Protocol":"tcp"}]} if port else {}),
       **({"HealthCheck":{"Command":health,"Interval":30,"Timeout":5,"Retries":3,"StartPeriod":60}} if health else {})}]}
    add(name+"Task","AWS::ECS::TaskDefinition",props,Condition=condition)
task("Bootstrap",R("MigrationImage"),["python","-m","app.connected.deployment","bootstrap"],
     {"SWAD_SERVICE":"bootstrap","SWAD_DB_HOST":A("Database","Endpoint.Address")},
     {"SWAD_ADMIN_DB_USER":S("${Database.MasterUserSecret.SecretArn}:username::"),"SWAD_ADMIN_DB_PASSWORD":S("${Database.MasterUserSecret.SecretArn}:password::"),
      "SWAD_MIGRATOR_PASSWORD":R("MigratorDbSecret"),"SWAD_RUNTIME_PASSWORD":R("RuntimeDbSecret")},
     "BootstrapExecution","PlainRole","HasCandidate")
task("Migrate",R("MigrationImage"),["python","-m","app.connected.deployment","migrate"],
     {"SWAD_SERVICE":"migrate","SWAD_DB_HOST":A("Database","Endpoint.Address"),"SWAD_DB_USER":"swad_migrator","SWAD_POSTGIS_ENABLED":"true"},
     {"SWAD_DB_PASSWORD":R("MigratorDbSecret")},"MigrateExecution","PlainRole","HasCandidate")
# Uvicorn trusts only the ALB subnet ranges. ALB appends actual source IP to XFF.
task("Api",R("ApiImage"),["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log","--ws-max-size","16384",
     "--forwarded-allow-ips",J(",",[cidr(0),cidr(1)])],{**runtime_env,"SWAD_SERVICE":"api"},runtime_secrets,
     "RuntimeExecution","ApiRole","Running",cpu=S("${ApiCpu}"),memory=S("${ApiMemory}"),port=8000,
     health=["CMD","python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/live',timeout=3)"])
task("Worker",R("ApiImage"),["python","-m","app.connected.task_worker"],{**runtime_env,"SWAD_SERVICE":"worker"},runtime_secrets,"RuntimeExecution","WorkerRole","Running")
task("Push",R("ApiImage"),["python","-m","app.connected.push_worker"],{**runtime_env,"SWAD_SERVICE":"push"},runtime_secrets,"RuntimeExecution","PlainRole","Push")
task("Ops",R("MigrationImage"),["sleep","1800"],{**runtime_env,"SWAD_SERVICE":"ops"},runtime_secrets,"RuntimeExecution","OpsRole","HasCandidate")
resources["OpsTask"]["Properties"]["ContainerDefinitions"][0]["LinuxParameters"]={"InitProcessEnabled":True}
task("Web",R("WebImage"),None,{**{n.upper()+"_HOST":R(n+"Host") for n in ("Customer","Partner","Rider","Admin")},
     "GOOGLE_BROWSER_KEY":R("GoogleBrowserKey"),"PUBLIC_MEDIA_BASE":S("https://${PublicMediaCdn.DomainName}/api/v1")},
     {},"WebExecution","PlainRole","Running",port=8080)
network={"AwsvpcConfiguration":{"AssignPublicIp":"DISABLED","Subnets":[R("App1"),R("App2")],"SecurityGroups":[R("ServiceSecurity")]}}
for n,count,port,cond,depends in (("Worker",2,None,"Running",[]),("Api",R("ApiMinimum"),8000,"Running",["ApiRule","MobileApiRule","OtherWebApiRule","ProbeRule","HealthRule","WorkerService"]),
    ("Web",2,8080,"Running",["CustomerRule","PartnerRule","RiderRule","AdminRule"]),("Push",1,None,"Push",["WorkerService"])):
    add(n+"Service","AWS::ECS::Service",{"Cluster":R("Cluster"),"TaskDefinition":R(n+"Task"),"DesiredCount":count,
        "LaunchType":"FARGATE","PlatformVersion":"1.4.0","NetworkConfiguration":network,
        "DeploymentConfiguration":{"MinimumHealthyPercent":100,"MaximumPercent":200,"DeploymentCircuitBreaker":{"Enable":True,"Rollback":True}},
        "EnableECSManagedTags":True,"PropagateTags":"SERVICE","Tags":tags(),
        **({"LoadBalancers":[{"TargetGroupArn":R(n+"Target"),"ContainerName":n.lower(),"ContainerPort":port}],"HealthCheckGracePeriodSeconds":180} if port else {})},
        Condition=cond,**({"DependsOn":depends} if depends else {}))
add("ApiScale","AWS::ApplicationAutoScaling::ScalableTarget",{"ServiceNamespace":"ecs","ScalableDimension":"ecs:service:DesiredCount",
 "ResourceId":S("service/${Cluster}/${ApiService.Name}"),"MinCapacity":R("ApiMinimum"),"MaxCapacity":R("ApiMaximum")},Condition="Running")
add("ApiCpuPolicy","AWS::ApplicationAutoScaling::ScalingPolicy",{"PolicyName":"ApiCPU","PolicyType":"TargetTrackingScaling","ScalingTargetId":R("ApiScale"),
 "TargetTrackingScalingPolicyConfiguration":{"TargetValue":60,"PredefinedMetricSpecification":{"PredefinedMetricType":"ECSServiceAverageCPUUtilization"},
 "ScaleInCooldown":120,"ScaleOutCooldown":60}},Condition="Running")
add("Alerts","AWS::SNS::Topic",{"Tags":tags()})
add("EmailSubscription","AWS::SNS::Subscription",{"Protocol":"email","Endpoint":R("AlertEmail"),"TopicArn":R("Alerts")},Condition="HasEmail")
def alarm(name,namespace,metric,dimensions,threshold,comparison="GreaterThanThreshold",stat="Average",missing="notBreaching",running=True):
    add(name,"AWS::CloudWatch::Alarm",{"AlarmDescription":name+" — see Phase 2 incident runbook","Namespace":namespace,"MetricName":metric,
      "Dimensions":[{"Name":k,"Value":v} for k,v in dimensions.items()],"EvaluationPeriods":3,"DatapointsToAlarm":2,"Period":60,
      "Statistic":stat,"Threshold":threshold,"ComparisonOperator":comparison,"TreatMissingData":missing,"AlarmActions":[R("Alerts")],"OKActions":[R("Alerts")]},
      **({"Condition":"Running"} if running else {}))
alb_dim={"LoadBalancer":A("Alb","LoadBalancerFullName"),"TargetGroup":A("ApiTarget","TargetGroupFullName")}
alarm("UnhealthyApi","AWS/ApplicationELB","HealthyHostCount",alb_dim,1,"LessThanThreshold","Minimum","breaching")
alarm("Api5xx","AWS/ApplicationELB","HTTPCode_Target_5XX_Count",alb_dim,10,stat="Sum")
alarm("ApiLatency","AWS/ApplicationELB","TargetResponseTime",alb_dim,1)
db_dim={"DBInstanceIdentifier":R("Database")}
alarm("DbCpu","AWS/RDS","CPUUtilization",db_dim,80,running=False)
alarm("DbFreeStorage","AWS/RDS","FreeStorageSpace",db_dim,5*1024**3,"LessThanThreshold",running=False)
alarm("DbConnections","AWS/RDS","DatabaseConnections",db_dim,100,running=False)
worker_dim={"Environment":R("Environment"),"Service":"worker"}
alarm("WorkerMissing","SwadConnect","WorkerHeartbeat",worker_dim,1,"LessThanThreshold","Sum","breaching")
alarm("DeadJobs","SwadConnect","DeadJobs",worker_dim,0,stat="Maximum")
alarm("OldestJob","SwadConnect","OldestJobMs",worker_dim,180000,stat="Maximum")
alarm("DeadPaymentEvents","SwadConnect","DeadPaymentEvents",worker_dim,0,stat="Maximum")
alarm("OldestPaymentEvent","SwadConnect","OldestPaymentEventMs",worker_dim,180000,stat="Maximum")
alarm("RedisOutage","SwadConnect","RedisAvailable",worker_dim,1,"LessThanThreshold","Minimum","breaching")
alarm("PushFailures","SwadConnect","FailedPush",worker_dim,0,stat="Maximum")
alarm("ApiPoolWait","SwadConnect","PoolWaiting",{"Environment":R("Environment"),"Service":"api"},4,stat="Maximum")
add("DeploymentEvents","AWS::Events::Rule",{"EventPattern":{"source":["aws.ecs"],"detail-type":["ECS Deployment State Change"],"detail":{"eventName":["SERVICE_DEPLOYMENT_FAILED"]}},
 "State":"ENABLED","Targets":[{"Arn":R("Alerts"),"Id":"alerts"}]})
add("AlertsPolicy","AWS::SNS::TopicPolicy",{"Topics":[R("Alerts")],"PolicyDocument":{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"events.amazonaws.com"},"Action":"sns:Publish","Resource":R("Alerts")}]}})
dashboard={"widgets":[{"type":"metric","width":12,"height":6,"properties":{"title":"API health","region":R("AWS::Region"),"metrics":[["AWS/ApplicationELB","HealthyHostCount","LoadBalancer",A("Alb","LoadBalancerFullName"),"TargetGroup",A("ApiTarget","TargetGroupFullName")],[".","TargetResponseTime",".",".",".","."]]}},
 {"type":"metric","width":12,"height":6,"properties":{"title":"Database","region":R("AWS::Region"),"metrics":[["AWS/RDS","CPUUtilization","DBInstanceIdentifier",R("Database")],[".","DatabaseConnections",".","."]]}},
 {"type":"metric","width":12,"height":6,"properties":{"title":"Worker / queue","region":R("AWS::Region"),"metrics":[["SwadConnect",m,"Environment",R("Environment"),"Service","worker"] for m in ("WorkerHeartbeat","PendingJobs","DeadJobs","PendingPush","FailedPush","PendingMedia","PendingPaymentEvents","DeadPaymentEvents","OldestPaymentEventMs","RedisAvailable")]}},
 {"type":"metric","width":12,"height":6,"properties":{"title":"API metrics","region":R("AWS::Region"),"metrics":[["SwadConnect",m,"Environment",R("Environment"),"Service","api"] for m in ("Requests","Errors5xx","LatencyMs","OpenWebSockets","PoolWaiting","RealtimeConnected")]}}]}
# Fn::ToJsonString supports intrinsic expressions in dashboard JSON.
add("Dashboard","AWS::CloudWatch::Dashboard",{"DashboardName":S("${AWS::StackName}-operations"),"DashboardBody":{"Fn::ToJsonString":dashboard}})
for name,value,cond in [
 ("Cluster",R("Cluster"),None),("AppSubnets",J(",",[R("App1"),R("App2")]),None),("ServiceSecurity",R("ServiceSecurity"),None),
 ("Database",R("Database"),None),("DbSubnetGroup",R("DbSubnets"),None),("DbSecurity",R("DatabaseSecurity"),None),
 ("MediaBucket",R("Media"),None),("ApiRepository",A("ApiRepository","RepositoryUri"),None),("WebRepository",A("WebRepository","RepositoryUri"),None),
 ("ApiUrl",S("https://${ApiHost}"),None),("CustomerUrl",S("https://${CustomerHost}"),None),("PartnerUrl",S("https://${PartnerHost}"),None),
 ("RiderUrl",S("https://${RiderHost}"),None),("AdminUrl",S("https://${AdminHost}"),None),
 ("BootstrapTask",R("BootstrapTask"),"HasCandidate"),("MigrateTask",R("MigrateTask"),"HasCandidate"),("OpsTask",R("OpsTask"),"HasCandidate"),
 ("ApiTaskDefinition",R("ApiTask"),"Running"),("WorkerTaskDefinition",R("WorkerTask"),"Running"),("WebTaskDefinition",R("WebTask"),"Running"),("PushTaskDefinition",R("PushTask"),"Push"),
 ("ApiService",A("ApiService","Name"),"Running"),("WorkerService",A("WorkerService","Name"),"Running"),
 ("WebService",A("WebService","Name"),"Running"),("PushService",A("PushService","Name"),"Push"),
 ("Alerts",R("Alerts"),None),("MigratorExecutionRole",A("MigrateExecution","Arn"),None),("PlainTaskRole",A("PlainRole","Arn"),None),("CacheGroup",R("Cache"),None),("CdnDomain",A("PublicMediaCdn","DomainName"),None)
]:out(name,value,cond)
template={"AWSTemplateFormatVersion":"2010-09-09","Transform":"AWS::LanguageExtensions",
 "Description":"SwadConnect Phase 2 private multi-AZ cloud platform. Review costs before deployment.",
 "Parameters":params,"Rules":{"ProductionMfa":{"RuleCondition":equals(R("Environment"),"production"),"Assertions":[{"Assert":equals(R("RequireAdminMfa"),"true"),"AssertDescription":"Production requires administrator MFA"}]},"ServiceImages":{"RuleCondition":equals(R("EnableServices"),"true"),"Assertions":[{"Assert":{"Fn::Not":[equals(R("ApiImage"),"")]},"AssertDescription":"API release digest required"},{"Assert":{"Fn::Not":[equals(R("WebImage"),"")]},"AssertDescription":"Web release digest required"}]}},"Conditions":conditions,"Resources":resources,"Outputs":outputs}
Path(__file__).with_name("platform.json").write_text(json.dumps(template,indent=2)+"\n")
