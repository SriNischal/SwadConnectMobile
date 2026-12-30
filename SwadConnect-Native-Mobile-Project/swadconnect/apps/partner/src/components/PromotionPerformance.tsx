import {useEffect,useState} from 'react';
import {inr} from '@swad/shared';
import {Badge,Empty} from '@swad/ui';
import {connected} from '../services/connected';

type Report={restaurantId:number;truncated:boolean;items:{offerId:number|null;title:string;orders:number;delivered:number;cancelled:number;active:number;discount:number;netFoodSales:number}[]};
export function PromotionPerformance({restaurantId}:{restaurantId:number|undefined}){
 const [period,setPeriod]=useState('month'),[report,setReport]=useState<Report|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState(''),[version,setVersion]=useState(0);
 useEffect(()=>{const abort=new AbortController();setLoading(true);setError('');setReport(null);
  const q=new URLSearchParams({period});if(restaurantId)q.set('restaurant_id',String(restaurantId));
  connected.request<Report>('/partner/promotions/performance?'+q,undefined,abort.signal).then(v=>{if(!abort.signal.aborted)setReport(v);}).catch(e=>{if(!abort.signal.aborted)setError(e.message);}).finally(()=>{if(!abort.signal.aborted)setLoading(false);});
  return()=>abort.abort();},[period,restaurantId,version]);
 return <section className="card partner-panel" style={{marginTop:'var(--space,16px)',padding:'var(--space,16px)'}}>
  <h2>Offer performance</h2><p className="m">Actual orders with merchant discounts. Sales below are delivered food subtotals less the merchant discount, before commission, tax and other charges.</p>
  <div className="sc-feature-actions"><label className="sc-feature-field"><span>Reporting period</span><select value={period} onChange={e=>setPeriod(e.target.value)}><option value="week">Last 7 days</option><option value="month">Last 30 days</option><option value="quarter">Last 90 days</option></select></label><button className="btn alt" disabled={loading} onClick={()=>setVersion(v=>v+1)}>Refresh</button></div>
  {loading&&<p role="status">Loading performance…</p>}{error&&<p className="partner-field-error" role="alert">{error}</p>}
  {report&&!report.items.length&&<Empty>No merchant-discount orders in this period.</Empty>}
  {report&&report.items.length>0&&<div className="partner-record-grid">{report.items.map(o=><article className="card partner-list-card" style={{padding:'var(--space,16px)'}} key={o.offerId??'legacy'}>
   <div className="partner-record-title"><strong>{o.title}</strong><Badge tone="ok">{o.delivered} delivered</Badge></div>
   <p className="m">{o.orders} orders · {o.active} active · {o.cancelled} cancelled / rejected</p>
   <dl className="delivery-breakdown"><div><dt>Delivered food sales after discount</dt><dd><strong>{inr(o.netFoodSales)}</strong></dd></div><div><dt>Delivered merchant discount</dt><dd>{inr(o.discount)}</dd></div></dl>
  </article>)}</div>}
  {report?.truncated&&<p className="m">Showing the first 100 offer groups. Choose a shorter period if necessary.</p>}
  <p className="m">Earlier orders have no offer ID and are grouped separately. This is not an accounting report, advertising ROI or evidence of incremental sales.</p>
 </section>;
}
