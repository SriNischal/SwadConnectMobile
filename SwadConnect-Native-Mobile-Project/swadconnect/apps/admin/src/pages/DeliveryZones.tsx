import {useState} from 'react';
import {Badge,ServerPageControls,useServerPage} from '@swad/ui';
import {inr} from '@swad/shared';
import {connected} from '../services/connected';
type Zone={id:number;city:string;area:string;enabled:boolean;radius:number;minimum:number};
const initial={city:'',area:'',enabled:true,radius_km:'5',minimum:'0'};
export function DeliveryZones(){
 const page=useServerPage<Zone>(connected,'/admin/delivery-zones/page');
 const [boundary,setBoundary]=useState<{zone:Zone;text:string}|null>(null);
 async function editBoundary(z:Zone){setBusy(true);setError('');try{const v=await connected.request<{points:{lat:number;lng:number}[]|null}>('/admin/delivery-zones/'+z.id+'/boundary');setBoundary({zone:z,text:v.points?.map(p=>p.lat+', '+p.lng).join('\n')??''});}catch(e){setError(e instanceof Error?e.message:'Unable to load boundary');}finally{setBusy(false);}}
 async function saveBoundary(clear=false){if(!boundary)return;setBusy(true);setError('');setFeedback('');try{
   const points=clear?null:boundary.text.trim().split(/\r?\n/).map(row=>{const values=row.split(',').map(x=>x.trim());if(values.length!==2||values.some(x=>!x||!Number.isFinite(Number(x))))throw new Error('Enter latitude, longitude on each line.');return {lat:Number(values[0]),lng:Number(values[1])};});
   await connected.request('/admin/delivery-zones/'+boundary.zone.id+'/boundary',{points});setFeedback(clear?'Boundary removed; radius rules still apply.':'Boundary saved. Checkout and discovery enforce it.');setBoundary(null);page.controls.retry();
 }catch(e){setError(e instanceof Error?e.message:'Unable to save boundary');}finally{setBusy(false);}}
 const [form,setForm]=useState(initial);const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [feedback,setFeedback]=useState('');
 async function save(){setBusy(true);setError('');setFeedback('');try{await connected.request('/admin/delivery-zones',{...form,radius_km:Number(form.radius_km),minimum:Number(form.minimum)});setFeedback('Zone saved. Checkout uses the updated rules.');setForm(initial);page.controls.retry();}catch(e){setError(e instanceof Error?e.message:'Unable to save the zone');}finally{setBusy(false);}}
 return <section className="sc-feature-panel"><h2>City & locality service rules</h2><p className="m">Rules are scoped by city and locality. The stricter restaurant-origin or customer-destination radius and minimum apply; existing global radius and closed-area settings still apply. Distances are straight-line estimates, not road routes.</p>
   <form onSubmit={e=>{e.preventDefault();void save();}}><div className="sc-feature-form">
     <label className="sc-feature-field">City<input required maxLength={100} value={form.city} onChange={e=>setForm({...form,city:e.target.value})}/></label>
     <label className="sc-feature-field">Locality<input required maxLength={100} value={form.area} onChange={e=>setForm({...form,area:e.target.value})}/></label>
     <label className="sc-feature-field">Maximum distance (km)<input required type="number" min=".1" max="100" step=".1" value={form.radius_km} onChange={e=>setForm({...form,radius_km:e.target.value})}/></label>
     <label className="sc-feature-field">Minimum subtotal (₹)<input required type="number" min="0" max="100000" step=".01" value={form.minimum} onChange={e=>setForm({...form,minimum:e.target.value})}/></label>
     <label className="sc-feature-checkbox"><input type="checkbox" checked={form.enabled} onChange={e=>setForm({...form,enabled:e.target.checked})}/><span>Allow orders in this locality</span></label>
   </div><div className="sc-feature-actions"><button className="btn" disabled={busy}>Save zone</button><button type="button" className="btn alt" disabled={busy} onClick={()=>setForm(initial)}>Reset</button></div></form>
   {error&&<p role="alert" className="sc-feature-error">{error}</p>}{feedback&&<p role="status" className="sc-feature-notice">{feedback}</p>}
   <h3>Configured zones</h3>{page.items.map(z=><article key={z.id} className="card" style={{padding:'.8rem',marginBottom:'.5rem'}}><div className="sc-feature-actions" style={{justifyContent:'space-between'}}><b>{z.area}, {z.city}</b><Badge tone={z.enabled?'ok':'bad'}>{z.enabled?'Open':'Closed'}</Badge></div><p className="m">{z.radius} km · Minimum {inr(z.minimum)}</p><button className="btn alt sm" onClick={()=>{setForm({city:z.city,area:z.area,enabled:z.enabled,radius_km:String(z.radius),minimum:String(z.minimum)});setFeedback('Editing selected city and locality. Save to apply changes.');}}>Edit zone</button> <button className="btn alt sm" disabled={busy} onClick={()=>void editBoundary(z)}>Edit boundary</button></article>)}
   {!page.items.length&&!page.controls.loading&&<p className="m">No custom zones. Existing global serviceability rules remain active.</p>}
   {boundary&&<section className="card" style={{padding:'1rem'}}><h3>Boundary: {boundary.zone.area}, {boundary.zone.city}</h3><p className="m">Enter a surveyed simple polygon with 3–100 distinct vertices, one latitude, longitude pair per line. Mapped addresses and restaurant coordinates must be inside their configured locality boundary. Radius rules also apply.</p><label className="sc-feature-field">Boundary vertices<textarea rows={7} value={boundary.text} onChange={e=>setBoundary({...boundary,text:e.target.value})}/></label><div className="sc-feature-actions"><button className="btn" disabled={busy||!boundary.text.trim()} onClick={()=>void saveBoundary()}>Save boundary</button><button className="btn alt" disabled={busy} onClick={()=>{if(window.confirm('Remove the boundary and retain radius rules only?'))void saveBoundary(true);}}>Remove boundary</button><button className="btn alt" disabled={busy} onClick={()=>setBoundary(null)}>Cancel</button></div></section>}
   <ServerPageControls page={page.controls} noun="zones" count={page.items.length}/>
 </section>;
}
