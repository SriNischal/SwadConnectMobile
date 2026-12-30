import {useEffect,useState} from 'react';
import type {ConnectedClient} from '@swad/shared';

type Restaurant={id:number;name:string;city:string;area:string;cuisines:string[];rating:number;accepting:boolean;menu:{id:number;name:string;price:number}[]};
export function GuestCatalogue({client}:{client:ConnectedClient}){
 const [city,setCity]=useState(''),[search,setSearch]=useState(''),[query,setQuery]=useState({city:'',q:''}),[after,setAfter]=useState(0),[next,setNext]=useState<number|null>(null),[items,setItems]=useState<Restaurant[]>([]),[busy,setBusy]=useState(true),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 useEffect(()=>{const c=new AbortController();setBusy(true);setError('');setItems([]);
 const p=new URLSearchParams({...query,after:String(after),limit:'12'});
 client.request<{items:Restaurant[];nextCursor:number|null}>('/public/catalogue?'+p,undefined,c.signal).then(v=>{if(!c.signal.aborted){setItems(v.items);setNext(v.nextCursor);}}).catch(e=>{if(!c.signal.aborted)setError(e instanceof Error?e.message:'Could not load restaurants');}).finally(()=>{if(!c.signal.aborted)setBusy(false);});return()=>c.abort();},[client,query,after,retry]);
 return <div className="sc-feature-panel" style={{display:'grid',gap:'.8rem'}}>
 <p className="m">Explore restaurants without an account. Sign in to check delivery availability for your address, save favourites or order.</p>
 <form style={{display:'grid',gap:'.6rem'}} onSubmit={e=>{e.preventDefault();setAfter(0);setQuery({city,q:search});}}><label className="lab">City<input value={city} maxLength={80} onChange={e=>setCity(e.target.value)} placeholder="e.g. Hyderabad"/></label><label className="lab">Restaurant or cuisine<input value={search} maxLength={80} onChange={e=>setSearch(e.target.value)}/></label><button className="btn" type="submit">Browse</button></form>
 {busy?<p role="status">Loading restaurants…</p>:error?<p role="alert">{error} <button className="btn alt sm" onClick={()=>setRetry(v=>v+1)}>Retry</button></p>:items.length===0?<p>No restaurants found. Try another city or search.</p>:items.map(r=><article key={r.id} className="card" style={{padding:'.85rem',overflowWrap:'anywhere'}}><strong>{r.name}</strong><p className="m">{[r.area,r.city].filter(Boolean).join(', ')} · {r.accepting?'Open':'Currently closed'}{r.rating>0?' · ★ '+r.rating:''}</p><p>{r.cuisines.join(', ')}</p>{r.menu.length>0&&<details><summary>Sample menu</summary>{r.menu.map(d=><p key={d.id}>{d.name} · ₹{d.price}</p>)}</details>}</article>)}
 <div className="seg"><button className="btn alt" disabled={busy||after===0} onClick={()=>setAfter(0)}>First page</button><button className="btn alt" disabled={busy||!!error||next===null} onClick={()=>{if(next!==null)setAfter(next);}}>Next page</button></div>
 </div>;
}
