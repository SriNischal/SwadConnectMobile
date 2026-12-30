import {useEffect,useRef,useState} from 'react';
import {Link} from 'react-router-dom';
import {Modal,ServerPageControls,useServerPage} from '@swad/ui';
import {connected} from '../services/connected';
const ROOT='/customer/operations';
const err=(e:unknown)=>e instanceof Error?e.message:'Request failed';
const date=(n:number)=>new Date(n).toLocaleString('en-IN');
const key=()=>typeof crypto.randomUUID==='function'?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
const money=(p:number)=>'₹'+(p/100).toFixed(2);
type Prefs={orders:boolean;promotions:boolean;security:boolean};
export function AccountPreferences(){
 const [p,setP]=useState<Prefs>(),[privacy,setPrivacy]=useState<{blockers:string[];scope:string}>(),[busy,setBusy]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState(''),[attempt,setAttempt]=useState(0);
 useEffect(()=>{let active=true;setError('');Promise.all([connected.request<Prefs>('/customer/account/preferences'),connected.request<{blockers:string[];scope:string}>('/customer/account/privacy-status')]).then(([a,b])=>{if(active){setP(a);setPrivacy(b);}}).catch(e=>{if(active)setError(err(e));});return()=>{active=false;};},[attempt]);
 return <><section className="sc-feature-panel"><h2>Communication preferences</h2><p className="m">Essential in-app order and security updates remain available. Promotional consent controls in-app marketing campaigns. This does not activate SMS or email marketing.</p>
 {p&&<form className="customer-op-stack" onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');setSaved('');try{setP(await connected.request<Prefs>('/customer/account/preferences',p));setSaved('Preferences saved');}catch(e){setError(err(e));}finally{setBusy(false);}}}><label className="customer-op-check"><input type="checkbox" checked={p.orders} disabled={busy} onChange={e=>setP({...p,orders:e.target.checked})}/> Optional order push alerts</label><label className="customer-op-check"><input type="checkbox" checked={p.promotions} disabled={busy} onChange={e=>setP({...p,promotions:e.target.checked})}/> Receive in-app offers and recommendations</label><button className="btn" disabled={busy}>Save preferences</button></form>}
 {!p&&!error&&<p role="status">Loading preferences…</p>}{saved&&<p role="status">{saved}</p>}{error&&<p role="alert">{error} <button className="btn alt sm" onClick={()=>setAttempt(v=>v+1)}>Retry</button></p>}</section>
 <section className="sc-feature-panel"><h2>Privacy request readiness</h2>{privacy&&<><p className="m">{privacy.scope}</p>{privacy.blockers.length?<><p>Resolve these before account deactivation:</p><ul>{privacy.blockers.map(x=><li key={x}>{x}</li>)}</ul></>:<p>No current blockers detected. Admin review is still required.</p>}</>}<button className="btn alt sm" onClick={()=>setAttempt(v=>v+1)}>Check again</button></section></>;
}
type Order={status:string;deliveredAt:number|null;items:{name:string;quantity:number}[]};
type Case={id:number;ticketId:number;kind:string;reason:string;status:string;createdAt:number;reviewedAt:number|null;reviewNote:string|null;maximumPaise:number;timeline?:{state:string;at:number}[];refund:{amountPaise:number;status:string;updatedAt:number}|null};
const kinds=[['missing_item','Missing item'],['wrong_item','Wrong item'],['damaged_item','Damaged item'],['food_quality','Food quality']] as const;
export function OrderResolutionDialog({orderId,onClose}:{orderId:number;onClose:()=>void}){
 const [order,setOrder]=useState<Order>(),[kind,setKind]=useState('missing_item'),[line,setLine]=useState(0),[qty,setQty]=useState(1),[reason,setReason]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[msg,setMsg]=useState(''),[version,setVersion]=useState(0);
 const request=useRef<{signature:string;key:string}|undefined>(undefined);
 const page=useServerPage<Case>(connected,ROOT+'/cases',{order_id:orderId,limit:15});
 useEffect(()=>{let active=true;connected.request<Order>(ROOT+'/orders/'+orderId).then(o=>{if(active){setOrder(o);if(o.status==='accepted'||o.status==='ready')setKind('cancellation');}}).catch(e=>{if(active)setError(err(e));});return()=>{active=false;};},[orderId,version]);
 const cancel=order?.status==='accepted'||order?.status==='ready';
 const claim=order?.status==='delivered'&&!!order.deliveredAt&&Date.now()-order.deliveredAt<=48*3600000;
 async function submit(){if(busy)return;const payload={kind:cancel?'cancellation':kind,reason:reason.trim(),...(cancel?{}:{line_index:line,quantity:qty})};const signature=JSON.stringify(payload);if(request.current?.signature!==signature)request.current={signature,key:key()};setBusy(true);setError('');setMsg('');try{await connected.request(ROOT+'/orders/'+orderId+'/cases',{...payload,request_key:request.current.key});request.current=undefined;setReason('');setMsg('Request sent for review. No refund or cancellation is guaranteed yet.');page.controls.retry();setVersion(v=>v+1);}catch(e){setError(err(e));}finally{setBusy(false);}}
 return <Modal title={'Order support · #'+orderId} closeLabel="Close" onClose={()=>{if(!busy)onClose();}}><div className="customer-op-stack"><p className="m">Support reviews each request. Online item refunds are limited to eligible paid item value; COD cases require separate support review.</p>
 {(cancel||claim)&&<form className="customer-op-stack" onSubmit={e=>{e.preventDefault();void submit();}}>
 <label className="lab">Request type<select value={cancel?'cancellation':kind} disabled={busy} onChange={e=>setKind(e.target.value)}>{cancel?<option value="cancellation">Request cancellation before pickup</option>:kinds.map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
 {!cancel&&<><label className="lab">Ordered item<select value={line} disabled={busy} onChange={e=>{setLine(+e.target.value);setQty(1);}}>{order?.items.map((item,i)=><option value={i} key={i}>{item.name} (×{item.quantity})</option>)}</select></label><label className="lab">Affected quantity<input type="number" min={1} max={order?.items[line]?.quantity??1} value={qty} disabled={busy} onChange={e=>setQty(+e.target.value)} required/></label></>}
 <label className="lab">Describe the issue<textarea value={reason} minLength={5} maxLength={1000} required disabled={busy} onChange={e=>setReason(e.target.value)}/></label><button className="btn" disabled={busy||(!cancel&&!order?.items.length)}>{busy?'Submitting…':'Send for review'}</button></form>}
 {!order&&!error&&<p role="status">Loading order…</p>}{order&&!cancel&&!claim&&<p>Self-service review is not available at this stage. <Link to={'/help?order='+orderId}>Contact support</Link> for exceptions.</p>}
 {error&&<p role="alert">{error}</p>}{msg&&<p role="status">{msg}</p>}
 <h3>Request history</h3>{page.items.map(c=><article className="customer-op-block" key={c.id}><strong>#{c.id} · {c.kind.replaceAll('_',' ')} · {c.status.replaceAll('_',' ')}</strong><p className="m">Submitted {date(c.createdAt)} · Ticket #{c.ticketId}</p><p>{c.reason}</p>{c.reviewedAt&&<p>{date(c.reviewedAt)} · {c.reviewNote}</p>}{c.timeline&&<details><summary>Request timeline</summary><ol>{c.timeline.map((t,i)=><li key={i}>{t.state.replaceAll('_',' ')} · {date(t.at)}</li>)}</ol></details>}{c.refund&&<p>Refund: {money(c.refund.amountPaise)} · {c.refund.status} · {date(c.refund.updatedAt)}. Provider processed status is not proof of bank credit.</p>}</article>)}
 {!page.controls.loading&&!page.controls.error&&!page.items.length&&<p className="m">No requests yet.</p>}<ServerPageControls page={page.controls} count={page.items.length} noun="requests"/><button className="btn alt" onClick={()=>{page.controls.retry();setVersion(v=>v+1);}}>Refresh status</button></div></Modal>;
}
