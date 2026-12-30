import { useEffect, useState } from 'react';
import type { ConnectedClient } from '@swad/shared';
export type IntegrationStatus={payments:boolean;paymentMode?:"test"|"live"|null;mobilePayments?:boolean;otp:boolean;otpStatus?:string;routes:boolean;places?:boolean;push:boolean;nativePush?:boolean;firebase?:Record<string,string>|null;vapidKey?:string|null};
export function useIntegrationStatus(client:ConnectedClient){
 const [value,setValue]=useState<IntegrationStatus|null>(null);
 useEffect(()=>{if(!client.enabled)return;let active=true;client.request<IntegrationStatus>('/integrations/status').then(v=>{if(active)setValue(v);}).catch(()=>{if(active)setValue(null);});return()=>{active=false;};},[client]);
 return value;
}
export function IntegrationStatusPanel({client}:{client:ConnectedClient}){
 const status=useIntegrationStatus(client);const [probe,setProbe]=useState<Record<string,unknown>|null>(null);const [error,setError]=useState("");const [busy,setBusy]=useState(false);
 return <section className="sc-feature-panel"><h2>Provider configuration</h2><p className="sc-feature-muted">Configuration detection is not a live provider health test. Secrets are never displayed.</p>
 {client.enabled&&status?<dl className="sc-feature-summary">{([['Online payments','payments'],['Phone verification','otp'],['Google Routes','routes'],['Address lookup','places'],['Web push','push'],['Native push','nativePush']] as const).map(([title,key])=><div key={key}><dt>{title}</dt><dd>{status[key]?(key==='payments'?'Configured · '+(status.paymentMode==='live'?'Live':'Test'):'Configured'):(key==='otp'&&status.otpStatus==='invalid'?'Invalid SID or missing credential':'Not configured')}</dd></div>)}</dl>:<p>Provider status {client.enabled?'unavailable':'available in connected mode'}.</p>}{client.role==='admin'&&client.enabled&&<><button className="btn alt" disabled={busy} onClick={()=>{setBusy(true);setError('');void client.request<Record<string,unknown>>('/admin/integrations/check',{}).then(setProbe).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>{busy?'Checking…':'Check Verify service and push queue'}</button>{probe&&<p role="status">OTP: {String(probe.otp)} · Push: {String(probe.push)} · Maps: {String(probe.maps)} · Queue: {JSON.stringify(probe.pushQueue)}</p>}{error&&<p role="alert">{error}</p>}</>}</section>;
}
