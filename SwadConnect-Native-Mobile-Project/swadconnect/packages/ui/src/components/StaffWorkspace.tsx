import {useEffect,useRef,useState} from 'react';
import type {ConnectedClient} from '@swad/shared';
import {AccountSecurity} from './AccountSecurity';
import {useServerPage,type ServerPage} from '../hooks/useServerPage';
import {ServerPageControls} from './ServerPageControls';
import {financeDate,financeError,financeMoney} from './FinanceStatements';
import {safetyKey} from './FraudSafety';

export type StaffScope={scopeKind:string;city:string|null;zoneId:number|null;restaurantId:number|null};
export type StaffContext=StaffScope&{userId:number;name:string;roleName:string;department:string;version:number;mustChangePassword:boolean;mfaEnabled:boolean;encryptionConfigured:boolean;setupRequired:boolean;permissions:string[]};
export const staffLabel=(s:string)=>s.replace(/[_.]/g,' ').replace(/^./,c=>c.toUpperCase());
export const staffScope=(s:StaffScope)=>s.scopeKind==='global'?'Platform-wide':s.scopeKind==='city'?'City · '+s.city:s.scopeKind==='zone'?'Zone #'+s.zoneId:'Restaurant #'+s.restaurantId;
const tabs=[['orders','Orders'],['menu','Menu'],['support','Support'],['finance','Finance'],['analytics','Analytics'],['security','Security events']] as const;
type Tab=typeof tabs[number][0];
type WorkRow={id:number;restaurantId?:number;restaurantName?:string;status?:string;createdAt?:number;lines?:{name:string;quantity:number;options:string[]}[];name?:string;section?:string;available?:boolean;topic?:string;priority?:string;stage?:string;at?:number;payee_type?:string;amount_paise?:number;environment?:string;created_at?:number;paid_at?:number;action?:string;resource_type?:string;resource_id?:number};
type Thread={id:number;sender:string;message:string;at:number};
type Ticket={id:number;topic:string;message:string;status:string;priority:string;thread:ServerPage<Thread>};
type Analytics={days:number;orders:number;delivered:number;cancelled:number;restaurants:number};
const ROOT='/staff/work';
const fmt=(n?:number)=>n?financeDate(n):'—';

export function StaffWorkspace({client,context,offline,onDone}:{client:ConnectedClient;context:StaffContext;offline:boolean;onDone:(message:string)=>void}){
 const available=tabs.filter(([t])=>context.permissions.includes(t+'.read'));
 const [selected,setSelected]=useState<Tab>('orders');
 const tab=available.some(([t])=>t===selected)?selected:available[0]?.[0];
 const [secure,setSecure]=useState(false);
 const [current,setCurrent]=useState(''),[next,setNext]=useState(''),[repeat,setRepeat]=useState('');
 const [status,setStatus]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const lock=useRef(false),replyKey=useRef(safetyKey());
 const [days,setDays]=useState('7'),[metrics,setMetrics]=useState<Analytics|null>(null),[metricsError,setMetricsError]=useState('');
 const [ticket,setTicket]=useState<Ticket|null>(null),[reply,setReply]=useState('');
 const [older,setOlder]=useState<Thread[]>([]);
 const [eta,setEta]=useState('20'),[refresh,setRefresh]=useState(0);
 const enabled=!context.setupRequired&&!!tab&&!offline;
 const page=useServerPage<WorkRow>(client,ROOT+'/'+(tab??'orders'),{status:tab==='orders'?status||undefined:undefined,limit:20},enabled&&tab!=='analytics');
 useEffect(()=>{setTicket(null);setOlder([]);setReply('');setNotice('');setError('');},[tab,context.version]);
 useEffect(()=>{if(tab!=='analytics'||!enabled)return;const c=new AbortController();setMetrics(null);setMetricsError('');client.request<Analytics>(ROOT+'/analytics?days='+days,undefined,c.signal).then(v=>{if(!c.signal.aborted)setMetrics(v)}).catch(e=>{if(!c.signal.aborted)setMetricsError(financeError(e))});return()=>c.abort()},[client,tab,days,enabled,refresh]);
 const has=(p:string)=>context.permissions.includes(p);
 async function run(fn:()=>Promise<void>){if(lock.current||offline)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(financeError(e))}finally{lock.current=false;setBusy(false)}}
 async function openTicket(id:number){const t=await client.request<Ticket>(ROOT+'/support/'+id);setTicket(t);setOlder([]);setReply('');replyKey.current=safetyKey();}
 async function savePassword(){await client.request('/auth/staff/password',{current_password:current,new_password:next});setCurrent('');setNext('');setRepeat('');await client.signOut();onDone('Private password saved. Sign in again to enroll your authenticator.');}
 return <main className="sc-staff-shell">
  <section className="sc-feature-panel"><div className="sc-feature-actions" style={{justifyContent:'space-between'}}><div><small className="m">SwadConnect · Enterprise access</small><h1>Managed staff workspace</h1></div><button className="btn alt" onClick={()=>void client.signOut()}>Sign out</button></div>
  <strong>{context.name} · {context.roleName}</strong><p className="m">{staffLabel(context.department)} · {staffScope(context)}</p>
  {offline&&<p role="status">Offline. Reconnect to view or change operational information.</p>}
  {!context.setupRequired&&<><div className="sc-feature-actions"><button className="btn alt" onClick={()=>setSecure(v=>!v)}>{secure?'Close security':'Account security'}</button><button className="btn alt" disabled={offline} onClick={()=>void run(async()=>{await client.refresh(true);page.controls.retry();setRefresh(v=>v+1)})}>Refresh access</button></div>{secure&&<AccountSecurity client={client} onDone={m=>{setSecure(false);if(m)onDone(m)}}/>}</>}
  </section>
  {context.setupRequired?context.mustChangePassword?<form className="sc-feature-panel" onSubmit={e=>{e.preventDefault();void run(savePassword)}}><h2>Change initial password</h2><p>Choose a private password before accessing work data. You will then enroll an authenticator.</p><label className="sc-feature-field">Temporary password<input type="password" autoComplete="current-password" required value={current} onChange={e=>setCurrent(e.target.value)}/></label><label className="sc-feature-field">New password<input type="password" autoComplete="new-password" minLength={12} maxLength={128} required value={next} onChange={e=>setNext(e.target.value)}/></label><label className="sc-feature-field">Confirm new password<input type="password" autoComplete="new-password" required value={repeat} onChange={e=>setRepeat(e.target.value)}/></label><button className="btn" type="submit" disabled={busy||offline||next.length<12||next!==repeat||next===current}>Change password and sign in again</button></form>:<section className="sc-feature-panel"><h2>Authenticator required</h2><p>Operational access remains locked until you sign in using both your private password and a valid authenticator code.</p>{context.mfaEnabled?<button className="btn" onClick={()=>void client.signOut()}>Sign in with authenticator</button>:<AccountSecurity client={client} onDone={m=>{if(m)onDone(m)}}/>}</section>:<>
  <nav className="sc-feature-panel" aria-label="Staff workspace sections"><div className="sc-feature-actions">{available.map(([value,label])=><button type="button" key={value} className={'btn '+(tab===value?'':'alt')} aria-pressed={tab===value} onClick={()=>setSelected(value)}>{label}</button>)}</div>{!available.length&&<p>No operational permissions assigned. Ask your access administrator.</p>}</nav>
  {tab&&!offline&&<section className="sc-feature-panel"><h2>{tabs.find(([v])=>v===tab)?.[1]}</h2>
   {tab==='orders'&&<div className="sc-feature-form"><label className="sc-feature-field">Order status<select value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statuses</option>{['placed','accepted','ready','picked','delivered','rejected','cancelled'].map(s=><option key={s} value={s}>{staffLabel(s)}</option>)}</select></label>{has('orders.prepare')&&<label className="sc-feature-field">Preparation time (minutes)<input type="number" min={1} max={240} value={eta} onChange={e=>setEta(e.target.value)}/></label>}</div>}
   {tab==='support'&&<p className="m">General and operational support only. Contact patterns are masked; never include private or financial information in replies.</p>}
   {tab==='finance'&&<p className="m">Read-only settlement summaries. Bank details, payment execution and approvals are not available here.</p>}
   {tab==='analytics'?<><label className="sc-feature-field">Reporting period<select value={days} onChange={e=>setDays(e.target.value)}><option value="7">Last 7 days</option><option value="30">Last 30 days</option></select></label>{metricsError&&<p role="alert">{metricsError}</p>}{metrics?<div className="sc-feature-metrics">{[['Orders',metrics.orders],['Delivered',metrics.delivered],['Cancelled or rejected',metrics.cancelled],['Restaurants',metrics.restaurants]].map(([label,value])=><div className="sc-feature-panel" key={label}><strong>{value}</strong><span>{label}</span></div>)}</div>:!metricsError&&<p role="status">Loading metrics…</p>}</>:<>
   {!page.items.length&&!page.controls.loading&&!page.controls.error&&<p>No records in your assigned scope.</p>}
   {!page.controls.error&&page.items.map(r=><article className="sc-feature-panel" key={r.id}>
    {tab==='orders'?<><strong>Order #{r.id} · {staffLabel(r.status??'')}</strong><span>{r.restaurantName} · {fmt(r.createdAt)}</span>{r.lines?.map((l,i)=><p key={i}>{l.quantity} × {l.name}{l.options.length?' · '+l.options.join(', '):''}</p>)}{has('orders.prepare')&&(r.status==='placed'||r.status==='accepted')&&<button className="btn" disabled={busy||!Number.isInteger(+eta)||+eta<1||+eta>240} onClick={()=>void run(async()=>{await client.request(ROOT+'/orders/'+r.id+'/prepare',{action:r.status==='placed'?'accept':'ready',expected_status:r.status,eta:+eta});page.controls.retry();setNotice('Order preparation updated.');})}>{r.status==='placed'?'Accept order':'Mark ready'}</button>}</>:tab==='menu'?<><strong>{r.name}</strong><span>{r.restaurantName} · {r.section}</span><span>{r.available?'Available':'Unavailable'}</span>{has('menu.availability')&&<button className="btn alt" disabled={busy} onClick={()=>void run(async()=>{await client.request(ROOT+'/menu/'+r.id+'/availability',{available:!r.available,expected_available:r.available});page.controls.retry();setNotice('Menu availability updated.');})}>{r.available?'Make unavailable':'Make available'}</button>}</>:tab==='support'?<><strong>Ticket #{r.id} · {r.topic}</strong><span>{staffLabel(r.stage??r.status??'')} · {r.priority} · {fmt(r.at)}</span><button className="btn alt" disabled={busy} onClick={()=>void run(()=>openTicket(r.id))}>Open ticket #{r.id}</button></>:tab==='finance'?<><strong>Batch #{r.id} · {financeMoney(r.amount_paise??0)}</strong><p>{r.payee_type} · {r.status} · {r.environment}</p><small>Created {fmt(r.created_at)} · Paid {fmt(r.paid_at)}</small></>:<><strong>{staffLabel(r.action??'')}</strong><span>{r.resource_type||'Access'} {r.resource_id?'#'+r.resource_id:''} · {fmt(r.at)}</span></>}
   </article>)}<ServerPageControls page={page.controls} count={page.items.length}/>
   </>}
   {tab==='support'&&ticket&&<section className="sc-feature-panel"><div className="sc-feature-actions"><h3>Ticket #{ticket.id}</h3><button className="btn alt" onClick={()=>setTicket(null)}>Close ticket</button></div><strong>{ticket.topic}</strong><p>{ticket.message}</p>{[...ticket.thread.items,...older].map(m=><div key={m.id}><small>{staffLabel(m.sender)} · {fmt(m.at)}</small><p>{m.message}</p></div>)}{ticket.thread.nextCursor&&<button className="btn alt" disabled={busy} onClick={()=>void run(async()=>{const t=await client.request<Ticket>(ROOT+'/support/'+ticket.id+'?cursor='+encodeURIComponent(ticket.thread.nextCursor!));setOlder(v=>[...v,...t.thread.items]);setTicket({...ticket,thread:{...ticket.thread,nextCursor:t.thread.nextCursor}});})}>Older replies</button>}{has('support.reply')&&ticket.status!=='resolved'&&<form className="sc-feature-panel" onSubmit={e=>{e.preventDefault();void run(async()=>{await client.request(ROOT+'/support/'+ticket.id+'/reply',{message:reply,request_key:replyKey.current});await openTicket(ticket.id);setNotice('Reply sent.');})}}><label className="sc-feature-field">Reply<textarea rows={3} required maxLength={3000} value={reply} onChange={e=>{setReply(e.target.value);replyKey.current=safetyKey()}}/></label><button className="btn" disabled={busy||!reply.trim()} type="submit">Send reply</button></form>}</section>}
  </section>}
  </>}
  {error&&<p className="sc-feature-error" role="alert">{error}</p>}{notice&&<p className="sc-feature-notice" role="status">{notice}</p>}
 </main>;
}
