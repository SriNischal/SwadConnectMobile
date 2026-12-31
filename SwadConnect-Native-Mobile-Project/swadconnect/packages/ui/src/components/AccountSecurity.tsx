import {useEffect,useState} from 'react';
import type {ConnectedClient} from '@swad/shared';
import {PhoneVerification} from './PhoneVerification';

type Device={id:string;createdAt:number;expiresAt:number;renewableUntil?:number|null;device:string;method:string;current:boolean};
type Event={id:number;event:string;at:number;user_id?:number};
type Status={sessions:Device[];activeCount:number;events:Event[];mfaEnabled:boolean;mfaRequired:boolean;encryptionConfigured:boolean;managedStaff?:boolean};
const format=(n:number)=>n?new Date(n).toLocaleString():'Previous session';
const label=(s:string)=>s.replaceAll('_',' ');

export function AccountSecurity({client,onDone}:{client:ConnectedClient;onDone:(message?:string)=>void}){
 const [state,setState]=useState<Status|null>(null),[error,setError]=useState(''),[message,setMessage]=useState('');
 const [mode,setMode]=useState<'phone'|'revoke'|'mfa'|null>(null),[session,setSession]=useState<string|null>(null);
 const [password,setPassword]=useState(''),[secret,setSecret]=useState(''),[code,setCode]=useState(''),[busy,setBusy]=useState(false);
 const [adminEvents,setAdminEvents]=useState<Event[]|null>(null),[cursor,setCursor]=useState<number|null>(null);
 async function reload(){try{setState(await client.request<Status>('/auth/security'));}catch(e){setError(e instanceof Error?e.message:'Security data unavailable');}}
 useEffect(()=>{void reload();},[client]);
 const change=(m:typeof mode)=>{setMode(m);setPassword('');setCode('');setSecret('');setError('');setMessage('');};
 async function action(){
  if(busy)return;
  setBusy(true);setError('');setMessage('');
  try{
   if(mode==='revoke'){
    await client.request('/auth/security/revoke',{password,session_id:session});
    change(null);setMessage('Selected sessions revoked.');await reload();
   }else if(mode==='mfa'&&!secret){
    const r=await client.request<{secret:string}>('/auth/security/mfa/start',{password});
    setPassword('');setSecret(r.secret);
   }else if(mode==='mfa'){
    await client.request('/auth/security/mfa/confirm',{code});
    change(null);await client.signOut();onDone('Authenticator enabled. Sign in with your password and a new authenticator code.');
   }
  }catch(e){setError(e instanceof Error?e.message:'Security action failed');}
  finally{setBusy(false);}
 }
 async function download(){
  setBusy(true);setError('');
  try{
   const data=await client.request<Record<string,unknown>>('/customer/privacy/profile-export');
   const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
   const a=document.createElement('a');a.href=url;a.download='swadconnect-profile.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
   setMessage('Profile export prepared. Keep your downloaded file private.');
  }catch(e){setError(e instanceof Error?e.message:'Export failed');}
  finally{setBusy(false);}
 }
 async function auditPage(before?:number){
  setBusy(true);setError('');
  try{const response=await client.request<{items:Event[];nextCursor:number|null}>('/admin/security/events?limit=25'+(before?'&before='+before:''));
   setAdminEvents(response.items);setCursor(response.nextCursor);}
  catch(e){setError(e instanceof Error?e.message:'Security events unavailable');}
  finally{setBusy(false);}
 }
 if(mode==='phone')return <div className="sc-auth-panel"><button className="btn alt" onClick={()=>change(null)}>Back to security</button><PhoneVerification client={client} purpose="enroll" onDone={m=>{change(null);setMessage(m||'Mobile verified');void reload();}}/></div>;
 return <div className="sc-auth-panel">
  {message&&<p role="status" className="sc-auth-message">{message}</p>}
  {error&&<p role="alert" className="sc-feature-error">{error}</p>}
  {!state?<button className="btn alt" onClick={()=>void reload()}>Refresh security</button>:<>
  {!state.managedStaff&&<button className="btn alt" disabled={busy} onClick={()=>change('phone')}>Verify or change mobile</button>}
  {(client.role==='admin'||state.managedStaff)&&<section className="sc-feature-panel"><h3>Authenticator MFA</h3><p className="m">{state.mfaEnabled?'Enabled. Sign-in requires password plus authenticator.':'Not enrolled. Set up an authenticator before public deployment.'}</p>
    {!state.mfaEnabled&&<button className="btn" disabled={busy||!state.encryptionConfigured} onClick={()=>change('mfa')}>Set up authenticator</button>}
    {!state.encryptionConfigured&&!state.mfaEnabled&&<p className="m">Configure the server field encryption key before enrollment.</p>}
  </section>}
  <section className="sc-feature-panel"><h3>Signed-in devices ({state.activeCount})</h3>
    {state.sessions.map(s=><div className="sc-feature-panel" key={s.id}><strong>{s.device}{s.current?' · Current device':''}</strong><small>{label(s.method)} · {format(s.createdAt)}</small><small>Access expires {format(s.expiresAt)}</small>{s.renewableUntil&&<small>Session can renew until {format(s.renewableUntil)}</small>}
    {!s.current&&<button className="btn alt" disabled={busy} onClick={()=>{setSession(s.id);change('revoke');}}>Revoke session</button>}</div>)}
    {state.activeCount>1&&<button className="btn alt" disabled={busy} onClick={()=>{setSession(null);change('revoke');}}>Sign out all other devices</button>}
  </section>
  {mode&&<form className="sc-auth-form" onSubmit={e=>{e.preventDefault();void action();}}>
    <h3>{mode==='revoke'?'Confirm session revocation':'Enroll authenticator'}</h3>
    {mode==='mfa'&&secret?<><p className="m">In your authenticator app, add a time-based account manually using this private key. Do not share it. Setup expires after ten minutes.</p><code style={{overflowWrap:'anywhere',userSelect:'all'}}>{secret}</code><label className="sc-feature-field">Authenticator code<input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,''))} required/></label></>:
    <label className="sc-feature-field">Current password<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} maxLength={128} required/></label>}
    <button className="btn" disabled={busy} type="submit">{busy?'Processing…':mode==='revoke'?'Confirm revoke':secret?'Confirm authenticator':'Generate setup key'}</button>
    <button className="btn alt" disabled={busy} type="button" onClick={()=>change(null)}>Cancel</button>
  </form>}
  <section className="sc-feature-panel"><h3>Recent security activity</h3>{state.events.length?state.events.map(e=><p key={e.id}>{label(e.event)} · {format(e.at)}</p>):<p className="m">No recent events.</p>}</section>
  {client.role==='customer'&&<button className="btn alt" disabled={busy} onClick={()=>void download()}>Download account profile</button>}
  {client.role==='admin'&&!state.managedStaff&&<section className="sc-feature-panel"><h3>Security event review</h3><button className="btn alt" disabled={busy} onClick={()=>void auditPage()}>Load platform security events</button>{adminEvents?.map(e=><p key={e.id}>Account #{e.user_id??'—'} · {label(e.event)} · {format(e.at)}</p>)}{cursor&&<button className="btn alt" onClick={()=>void auditPage(cursor)} disabled={busy}>Older events</button>}</section>}
  </>}
 </div>;
}
