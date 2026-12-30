import {useEffect,useRef,useState} from 'react';
import {inr,type ConnectedClient} from '@swad/shared';
import {Badge} from './Badge';
import {localToday} from './previewFields';

type Campaign={code:string;label:string;kind:string;value:number;minimum:number;limit:number;perCustomerLimit:number|null;starts:string;ends:string;audience:string;enabled:boolean;city:string;area:string;restaurantId:number|null;cap:number|null;budget:number|null;committed:number;orders:number;delivered:number;cancelled:number;legacy:boolean};
type CampaignPage={items:Campaign[];next:string|null};
const initial=()=>({code:'',label:'',kind:'Percentage',value:'20',minimum:'199',redemption_limit:'100',per_customer_limit:'1',starts:localToday(),ends:localToday(),audience:'All',city:'',area:'',cap:'100',budget:'10000'});
const err=(e:unknown)=>e instanceof Error?e.message:'Operation failed. Please retry.';
export function GrowthCampaigns({client,role,restaurantId}:{client:ConnectedClient;role:'admin'|'partner';restaurantId?:number|null}){
 const [f,setF]=useState(initial),[items,setItems]=useState<Campaign[]>([]),[after,setAfter]=useState(''),[next,setNext]=useState<string|null>(null),[history,setHistory]=useState<string[]>([]),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[error,setError]=useState(''),[notice,setNotice]=useState(''),[version,setVersion]=useState(0);
 const path='/'+role+'/growth/campaigns',scope=restaurantId?{restaurant_id:restaurantId}:{},lock=useRef(false);
 useEffect(()=>{setAfter('');setHistory([]);setF(initial());setNotice('');},[restaurantId]);
 useEffect(()=>{let active=true;setLoading(true);setError('');const q=new URLSearchParams({after,limit:'20',...(restaurantId?{restaurant_id:String(restaurantId)}:{})});client.request<CampaignPage>(path+'?'+q).then(r=>{if(active){setItems(r.items);setNext(r.next);}}).catch(e=>{if(active){setError(err(e));setItems([]);setNext(null);}}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[client,path,restaurantId,after,version]);
 const change=(k:keyof ReturnType<typeof initial>,v:string)=>setF(x=>({...x,[k]:v}));
 const field=(k:keyof ReturnType<typeof initial>,label:string,props:React.InputHTMLAttributes<HTMLInputElement>={})=><label className="sc-feature-field">{label}<input {...props} required={props.required??true} value={f[k]} onChange={e=>change(k,e.target.value)}/></label>;
 const select=(k:keyof ReturnType<typeof initial>,label:string,options:string[])=><label className="sc-feature-field">{label}<select value={f[k]} onChange={e=>change(k,e.target.value)}>{options.map(x=><option key={x}>{x}</option>)}</select></label>;
 async function run(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn();setVersion(v=>v+1);}catch(e){setError(err(e));}finally{lock.current=false;setBusy(false);}}
 async function create(){const n=(s:string)=>Number(s);await client.request(path,{...f,...scope,value:f.kind==='Free delivery'?0:n(f.value),minimum:n(f.minimum),redemption_limit:n(f.redemption_limit),per_customer_limit:n(f.per_customer_limit),cap:n(f.cap),budget:n(f.budget)});setNotice('Campaign '+f.code.toUpperCase()+' created. Checkout enforces its rules.');setF(initial());setAfter('');setHistory([]);}
 return <section className="sc-feature-panel" style={{minWidth:0}}>
  <div className="sc-feature-section-head"><div><h2>{role==='partner'?'Restaurant coupon campaigns':'Checkout campaigns'}</h2><p>{role==='partner'?'Restaurant-funded discounts reduce your food settlement.':'Platform-funded discounts do not reduce the restaurant food settlement.'} Campaign rules are immutable once created; pause a campaign and use a new code for revised terms.</p></div><button className="btn alt sm" disabled={loading||busy} onClick={()=>setVersion(v=>v+1)}>Refresh</button></div>
  {error&&<p role="alert" className="sc-feature-error">{error}</p>}{notice&&<p role="status" className="sc-feature-notice">{notice}</p>}
  <form onSubmit={e=>{e.preventDefault();void run(create);}}><h3>Create campaign</h3><div className="sc-feature-form">
   {field('label','Campaign name',{maxLength:100})}{field('code','Unique coupon code',{maxLength:30,pattern:'[A-Za-z0-9_-]{3,30}'})}
   {select('kind','Discount type',role==='partner'?['Percentage','Fixed rupee amount']:['Percentage','Fixed rupee amount','Free delivery'])}
   {f.kind!=='Free delivery'&&field('value',f.kind==='Percentage'?'Discount (%)':'Discount (₹)',{type:'number',min:0.01,max:f.kind==='Percentage'?100:100000,step:0.01})}
   {field('minimum','Minimum food subtotal (₹)',{type:'number',min:0,step:0.01,max:100000})}{field('cap','Maximum saving per order (₹)',{type:'number',min:0.01,step:0.01,max:100000})}
   {field('budget','Total campaign budget (₹)',{type:'number',min:0.01,step:0.01,max:100000000})}
   {field('redemption_limit','Total usage limit',{type:'number',min:1,max:1000000})}{field('per_customer_limit','Usage limit per customer',{type:'number',min:1,max:10000})}
   {field('starts','Start date (IST)',{type:'date'})}{field('ends','End date (IST)',{type:'date'})}{select('audience','Eligible customers',['All','New customers','Returning customers'])}
   {field('city','Delivery city (optional)',{required:false,maxLength:100})}{field('area','Delivery locality (optional)',{required:false,maxLength:100})}
  </div><p className="m">Only one coupon or point redemption applies per order. Cancelled/rejected orders release campaign capacity; completed orders and partial refunds continue to consume it.</p><button className="btn" disabled={busy}>Create campaign</button></form>
  <h3>Campaign performance</h3><p className="m">Committed discount includes active and delivered orders. Historic legacy coupons may not have spend attribution.</p>
  {loading&&<p role="status">Loading campaigns…</p>}{!loading&&!items.length&&<p className="m">No campaigns found.</p>}
  {items.map(c=><article className="sc-feature-panel" key={c.code} style={{border:'1px solid var(--line)',overflowWrap:'anywhere'}}><div className="sc-feature-section-head"><div><h3>{c.code} · {c.label}</h3><p>{c.kind==='Percentage'?c.value+'% off':c.kind==='Free delivery'?'Free delivery':inr(c.value)+' off'} · Minimum {inr(c.minimum)} · {c.audience}</p></div><Badge tone={c.enabled?'ok':'mute'}>{c.enabled?'Enabled':'Paused'}</Badge></div><p className="m">{c.starts} – {c.ends} · {c.city||'All cities'}{c.area?' / '+c.area:''} · {c.restaurantId?'Restaurant #'+c.restaurantId:'Platform-funded'}</p>
   <div className="sc-feature-metrics"><div><span>Committed</span><strong>{inr(c.committed)}{c.budget!==null?' / '+inr(c.budget):''}</strong></div><div><span>Used / limit</span><strong>{c.orders} / {c.limit}</strong></div><div><span>Delivered</span><strong>{c.delivered}</strong></div><div><span>Cancelled</span><strong>{c.cancelled}</strong></div></div>
   <p className="m">{c.legacy?'Legacy coupon; original terms retained.':'Per-customer limit '+c.perCustomerLimit+' · Maximum saving '+inr(c.cap??0)}</p>
   <button className="btn alt sm" disabled={busy||loading} onClick={()=>void run(async()=>{await client.request(path+'/'+encodeURIComponent(c.code)+'/status',{...scope,enabled:!c.enabled});setNotice(c.code+(c.enabled?' paused.':' enabled.'));})}>{c.enabled?'Pause':'Enable'}</button></article>)}
  <div className="sc-feature-actions"><button className="btn alt sm" disabled={!history.length||busy||loading} onClick={()=>{setAfter(history[history.length-1]??'');setHistory(h=>h.slice(0,-1));}}>Previous</button><button className="btn alt sm" disabled={!next||busy||loading} onClick={()=>{setHistory(h=>[...h,after]);setAfter(next??'');}}>Next</button></div>
 </section>;
}

type Policy={redemption_enabled:boolean;delivery_points:number;referral_points:number;expiry_days:number;referral_min_paise:number;referral_cap:number;min_redeem:number;max_redeem:number;paise_per_point:number;min_cart_paise:number;max_discount_percent:number};
type Perf={earned:number;reversed:number;qualified:number;linked:number;spent:number;discount:number;restored:number};
const fields:{name:Exclude<keyof Policy,'redemption_enabled'>;label:string;min:number;max:number}[]=[
 {name:'delivery_points',label:'Points earned per completed order',min:0,max:1000},{name:'referral_points',label:'Points per referral participant',min:0,max:1000},
 {name:'expiry_days',label:'New points expire after (days)',min:1,max:3650},{name:'referral_min_paise',label:'Referral minimum food subtotal (paise)',min:0,max:10000000},
 {name:'referral_cap',label:'Lifetime referral limit per inviter',min:1,max:1000},{name:'min_redeem',label:'Minimum points per redemption',min:1,max:10000},
 {name:'max_redeem',label:'Maximum points per redemption',min:1,max:10000},{name:'paise_per_point',label:'Discount per point (paise)',min:1,max:1000},
 {name:'min_cart_paise',label:'Redemption minimum food subtotal (paise)',min:0,max:10000000},{name:'max_discount_percent',label:'Maximum share of food subtotal (%)',min:1,max:100}];
export function GrowthRewardsAdmin({client}:{client:ConnectedClient}){
 const [p,setP]=useState<Policy|null>(null),[metrics,setMetrics]=useState<Perf|null>(null),[days,setDays]=useState('30'),[msg,setMsg]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 useEffect(()=>{let live=true;client.request<Policy>('/admin/growth/reward-policy').then(x=>{if(live)setP(x);}).catch(e=>{if(live)setError(err(e));});return()=>{live=false;};},[client]);
 useEffect(()=>{let live=true;client.request<Perf>('/admin/growth/reward-performance?days='+days).then(x=>{if(live)setMetrics(x);}).catch(e=>{if(live)setError(err(e));});return()=>{live=false;};},[client,days]);
 async function save(){if(!p||busy)return;setBusy(true);setError('');setMsg('');try{setP(await client.request<Policy>('/admin/growth/reward-policy',p));setMsg('Reward policy saved. New awards use the updated terms; earlier expiry dates are unchanged.');}catch(e){setError(err(e));}finally{setBusy(false);}}
 return <section className="sc-feature-panel"><h2>Loyalty and referral policy</h2><p className="m">Points are platform-funded food discounts, not wallet money. Redemption is off until explicitly enabled. Verified mobile numbers are required for redemption and new referral qualification while enabled. Review approved commercial terms before enabling.</p>
 {error&&<p role="alert" className="sc-feature-error">{error}</p>}{msg&&<p role="status" className="sc-feature-notice">{msg}</p>}
 {p?<form onSubmit={e=>{e.preventDefault();void save();}}><label className="sc-feature-checkbox"><input type="checkbox" checked={p.redemption_enabled} onChange={e=>setP({...p,redemption_enabled:e.target.checked})}/><span>Enable checkout point redemption</span></label><div className="sc-feature-form">{fields.map(f=><label className="sc-feature-field" key={f.name}>{f.label}<input type="number" required step="1" min={f.min} max={f.max} value={p[f.name]} onChange={e=>setP({...p,[f.name]:Number(e.target.value)})}/></label>)}</div><button className="btn" disabled={busy}>Save reward policy</button></form>:<p role="status">Loading policy…</p>}
 <h3>Reward activity</h3><label className="sc-feature-field">Activity window<select value={days} onChange={e=>setDays(e.target.value)}><option value="7">7 days</option><option value="30">30 days</option><option value="90">90 days</option></select></label>
 {metrics&&<div className="sc-feature-metrics">{[['Points awarded',metrics.earned],['Points reversed',metrics.reversed],['Referrals linked',metrics.linked],['Qualified invitees',metrics.qualified],['Points redeemed',metrics.spent],['Points restored',metrics.restored],['Redeemed discount',inr(metrics.discount/100)]].map(([label,value])=><div key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>}
 <p className="m">Metrics cover awards, referrals and spends created in the selected window, reflecting their current status.</p></section>;
}
