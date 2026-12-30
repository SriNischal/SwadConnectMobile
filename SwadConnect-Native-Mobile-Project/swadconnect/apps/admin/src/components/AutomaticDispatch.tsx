import {useEffect,useState} from 'react';
import {Badge,Empty,ServerPageControls,useServerPage} from '@swad/ui';
import {connected} from '../services/connected';
import {Table} from './Table';
import {Link} from 'react-router-dom';

type Policy={city:string;enabled:boolean;radiusKm:number;offerSeconds:number;maxOffers:number;cashLimitRupees:number;updatedAt:number};
type Offer={id:number;orderId:number;riderId:number;city:string;pickupKm:number;status:string;expiresAt:number;resolvedAt:number|null};
const initial={city:'',enabled:false,radiusKm:5,offerSeconds:120,maxOffers:3,cashLimitRupees:2000};
const format=(t:number)=>new Date(t).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'short',timeStyle:'short'});
const err=(e:unknown)=>e instanceof Error?e.message:'Request failed. Please retry.';
export function AutomaticDispatch(){
 const [policies,setPolicies]=useState<Policy[]>([]),[form,setForm]=useState(initial),[confirmed,setConfirmed]=useState(false),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[error,setError]=useState(''),[success,setSuccess]=useState('');
 const page=useServerPage<Offer>(connected,'/admin/dispatch/offers');
 const refresh=async()=>{setLoading(true);setError('');try{setPolicies((await connected.request<{items:Policy[]}>('/admin/dispatch/policies')).items);}catch(e){setError(err(e));}finally{setLoading(false);}};
 useEffect(()=>{void refresh();},[]);
 const save=async()=>{setBusy(true);setError('');setSuccess('');try{
  await connected.request('/admin/dispatch/policies',{city:form.city.trim(),enabled:form.enabled,radius_km:form.radiusKm,offer_seconds:form.offerSeconds,max_offers:form.maxOffers,cash_limit_rupees:form.cashLimitRupees,confirmed});
  setConfirmed(false);setSuccess('Dispatch policy saved. The background worker will apply it.');await refresh();page.controls.retry();
 }catch(e){setError(err(e));}finally{setBusy(false);}};
 return <div className="sc-feature-stack">
  <section className="card admin-list-panel">
   <h2>Automatic dispatch</h2><p className="m">Offer accepted and ready orders to nearby verified online riders who have shared a recent location. Riders must accept before the delivery is assigned. Manual assignment remains available.</p>
   <div className="sc-feature-actions"><button className="btn alt sm" onClick={()=>void refresh()} disabled={loading||busy}>Refresh policies</button><button className="btn alt sm" onClick={()=>{setForm(initial);setConfirmed(false);setSuccess('');}}>New city policy</button></div>
   {loading?<p role="status">Loading policies…</p>:policies.length?<div className="sc-feature-actions">{policies.map(p=><button type="button" key={p.city} className="btn alt" onClick={()=>{setForm(p);setConfirmed(false);setSuccess('');}}>{p.city} <Badge tone={p.enabled?'ok':'mute'}>{p.enabled?'Enabled':'Disabled'}</Badge></button>)}</div>:<Empty>No automatic dispatch policies configured.</Empty>}
   <form onSubmit={e=>{e.preventDefault();if(confirmed&&!busy)void save();}}>
    <div className="ops-filters">
     <label className="sc-feature-field"><span>City</span><input required maxLength={100} value={form.city} onChange={e=>{setForm({...form,city:e.target.value});setConfirmed(false);}} placeholder="Hyderabad"/></label>
     <label className="sc-feature-field"><span>Max pickup radius (km)</span><input required type="number" min=".5" max="20" step=".5" value={form.radiusKm} onChange={e=>{setForm({...form,radiusKm:+e.target.value});setConfirmed(false);}}/></label>
     <label className="sc-feature-field"><span>Offer validity (seconds)</span><input required type="number" min="60" max="300" value={form.offerSeconds} onChange={e=>{setForm({...form,offerSeconds:+e.target.value});setConfirmed(false);}}/></label>
     <label className="sc-feature-field"><span>Max automatic attempts</span><input required type="number" min="1" max="5" value={form.maxOffers} onChange={e=>{setForm({...form,maxOffers:+e.target.value});setConfirmed(false);}}/></label>
     <label className="sc-feature-field"><span>Cash in hand + order limit (₹)</span><input required type="number" min="0" max="100000" step=".01" value={form.cashLimitRupees} onChange={e=>{setForm({...form,cashLimitRupees:+e.target.value});setConfirmed(false);}}/></label>
    </div>
    <label className="ops-check"><input type="checkbox" checked={form.enabled} onChange={e=>{setForm({...form,enabled:e.target.checked});setConfirmed(false);}}/><span>Enable automatic offers in this city</span></label>
    <p className="m">Distance is straight-line, not driving ETA. Zero cash limit excludes COD from automatic dispatch. Disabling a city stops new offers and releases pending automatic offers on the next worker cycle.</p>
    <label className="ops-check"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/><span>I confirm this city policy and its operational limits.</span></label>
    {error&&<p className="sc-feature-error" role="alert">{error}</p>}{success&&<p role="status">{success}</p>}
    <button className="btn" type="submit" disabled={busy||!confirmed||!form.city.trim()}>{busy?'Saving…':'Save dispatch policy'}</button>
   </form>
  </section>
  <section className="card admin-list-panel"><h2>Automatic offer history</h2><p className="m">Recent attempts, accepted offers and fallback outcomes.</p>
   {page.items.length>0?<Table head={['Order','Rider','City','Pickup km','Status','Expires (IST)']}>{page.items.map(o=><tr key={o.id}><td><Link to={'/orders?q='+o.orderId}>#{o.orderId}</Link></td><td>#{o.riderId}</td><td>{o.city}</td><td>{o.pickupKm.toFixed(2)}</td><td><Badge tone={o.status==='accepted'?'ok':o.status==='offered'?'warn':'mute'}>{o.status}</Badge></td><td>{format(o.expiresAt)}</td></tr>)}</Table>:!page.controls.loading&&!page.controls.error?<Empty>No automatic dispatch attempts yet.</Empty>:null}
   <ServerPageControls page={page.controls} count={page.items.length} noun="offers"/>
  </section>
 </div>;
}
