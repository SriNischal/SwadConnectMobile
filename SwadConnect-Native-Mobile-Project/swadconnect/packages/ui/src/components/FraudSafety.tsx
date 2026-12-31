import {Link} from 'react-router-dom';
import {useEffect,useRef,useState} from 'react';
import type {ConnectedClient} from '@swad/shared';
import {useServerPage} from '../hooks/useServerPage';
import {ServerPageControls} from './ServerPageControls';
import {financeDate,financeError} from './FinanceStatements';

type Role='customer'|'partner'|'rider';
type Hold={id:number;label:string;expiresAt:number;restaurantName?:string};
type Report={id:number;category:string;orderId:number|null;message:string;createdAt:number;status:string};
export const safetyCategories={account_security:'Account security',order_payment:'Order or payment',delivery:'Delivery issue',promotion:'Coupon or referral',payout:'Payout or cash receipt',other:'Other safety concern'};
export function safetyKey(){return crypto.randomUUID?.()??Array.from(crypto.getRandomValues(new Uint8Array(24)),n=>n.toString(16).padStart(2,'0')).join('');}
export function FraudSafety({client,role}:{client:ConnectedClient;role:Role}){
 const root='/'+role+'/fraud',pager=useServerPage<Report>(client,root+'/reports',{limit:15});
 const [holds,setHolds]=useState<Hold[]>([]),[loadError,setLoadError]=useState(''),[loading,setLoading]=useState(true),[refresh,setRefresh]=useState(0);
 const [category,setCategory]=useState('account_security'),[order,setOrder]=useState(''),[message,setMessage]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const lock=useRef(false),key=useRef(safetyKey());
 useEffect(()=>{if(!client.enabled)return;const ctrl=new AbortController();setLoading(true);setLoadError('');client.request<{holds:Hold[]}>(root+'/status',undefined,ctrl.signal).then(v=>{if(!ctrl.signal.aborted){setHolds(v.holds);setLoading(false);}}).catch(e=>{if(!ctrl.signal.aborted){setLoadError(financeError(e));setLoading(false);}});return()=>ctrl.abort();},[client,root,refresh]);
 useEffect(()=>client.enabled?client.subscribeEvents(e=>{if(e==='view_refreshed')setRefresh(v=>v+1)}):undefined,[client]);
 async function submit(){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{
  const v=await client.request<Report>(root+'/reports',{category,order_id:order?Number(order):null,message:message.trim(),request_key:key.current});
  setNotice('Safety report #'+v.id+' submitted. Track its review below.');key.current=safetyKey();setMessage('');setOrder('');pager.controls.retry();
 }catch(e){setError(financeError(e));}finally{lock.current=false;setBusy(false);}}
 if(!client.enabled)return <section className="sc-feature-panel"><h1>Safety centre</h1><p>Connect to the SwadConnect backend to use safety reporting.</p></section>;
 return <div className="sc-feature-grid" style={{gridTemplateColumns:'minmax(0,1fr)',minWidth:0}}>
 <section className="sc-feature-panel"><h1>Safety centre</h1><p className="m">Report suspicious activity, review temporary restrictions and track your reports. A report does not automatically restrict an account.</p>
 <div className="sc-feature-actions"><h2>Account and service status</h2><button className="btn alt sm" onClick={()=>{setRefresh(v=>v+1);pager.controls.retry();}}>Refresh status</button></div>
 {loading?<p role="status">Checking safety status…</p>:loadError?<p role="alert" className="sc-feature-error">{loadError}</p>:holds.length?holds.map(h=><article className="sc-feature-notice" key={h.id}><strong>{h.label} temporarily under review</strong>{h.restaurantName&&<span>{h.restaurantName}</span>}<span>Expires {financeDate(h.expiresAt)}</span><span>Contact support if you believe this is incorrect. Existing deliveries and payment reconciliation continue.</span><Link className="btn alt sm" to="/support-center">Open a safety appeal</Link></article>):<p role="status">No active safety restrictions.</p>}
 </section>
 <section className="sc-feature-panel"><h2>Report a safety concern</h2><p className="m">Do not include passwords, OTPs, card numbers, bank details or identity documents. For urgent operational help use Help &amp; support.</p>
 <form onSubmit={e=>{e.preventDefault();void submit();}}><div className="sc-feature-form">
 <label className="sc-feature-field">Category<select value={category} disabled={busy} onChange={e=>{setCategory(e.target.value);key.current=safetyKey();}}>{Object.entries(safetyCategories).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label>
 <label className="sc-feature-field">Order ID (optional)<input inputMode="numeric" pattern="[1-9][0-9]*" maxLength={15} value={order} disabled={busy} onChange={e=>{setOrder(e.target.value);key.current=safetyKey();}}/></label>
 <label className="sc-feature-field" style={{gridColumn:'1/-1'}}>Describe your concern<textarea required minLength={10} maxLength={500} rows={4} disabled={busy} value={message} onChange={e=>{setMessage(e.target.value);key.current=safetyKey();}}/><small>{message.length}/500 characters</small></label></div>
 <div className="sc-feature-actions"><button className="btn" type="submit" disabled={busy||message.trim().length<10}>{busy?'Submitting…':'Submit safety report'}</button></div></form>
 {error&&<p className="sc-feature-error" role="alert">{error}</p>}{notice&&<p className="sc-feature-notice" role="status">{notice}</p>}
 </section>
 <section className="sc-feature-panel"><h2>Your safety reports</h2>
 {!pager.controls.loading&&!pager.controls.error&&!pager.items.length&&<p>No safety reports yet.</p>}
 {pager.items.map(r=><article className="card" style={{padding:'.8rem',minWidth:0,overflowWrap:'anywhere'}} key={r.id}><strong>Report #{r.id} · {safetyCategories[r.category as keyof typeof safetyCategories]||r.category}</strong><p>{r.status.replaceAll('_',' ')} · {financeDate(r.createdAt)}</p>{r.orderId&&<p>Order #{r.orderId}</p>}<p>{r.message}</p></article>)}
 <ServerPageControls page={pager.controls} count={pager.items.length} noun="reports"/></section></div>;
}
