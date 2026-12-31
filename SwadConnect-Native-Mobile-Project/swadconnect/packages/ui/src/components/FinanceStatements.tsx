import {useEffect,useState} from 'react';
import type {ConnectedClient} from '@swad/shared';
import {useServerPage} from '../hooks/useServerPage';
import {ServerPageControls} from './ServerPageControls';
import {Badge} from './Badge';
import {ResponsiveTable} from './ResponsiveTable';

export type FinanceLine={key:string;kind:'order'|'refund_adjustment'|'incentive';orderId:number|null;amountPaise:number;detail:Record<string,unknown>};
export type FinanceBatch={id:number;payeeName:string;payeeType:'restaurant'|'rider';payeeId:number;status:'draft'|'approved'|'paid'|'cancelled';amountPaise:number;environment:string;cutoffAt:number;createdAt:number;reviewedAt:number|null;reviewNote:string;paidAt:number|null;transferReference:string|null;lines?:FinanceLine[];reviewRequired?:boolean;payout?:{state:string;mode:string;providerStatus:string|null;reference:string|null;requiresReview:boolean;updatedAt:number}};
export type FinanceSummary={nextBatchPaise:number;moreAvailable:boolean;recipientEligible:boolean;holdHours:number;paidBatchPaise:number;openBatchPaise:number;environment:string;manualReview?:boolean};
export type IncentiveRow={id:number;riderId:number;reference:string;amountPaise:number;note:string;status:string;createdAt:number;batchId:number|null};
export const financeMoney=(p:number)=>new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',minimumFractionDigits:2}).format(p/100);
export const financeDate=(d:number|null)=>d?new Date(d).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}):'—';
export const financeError=(e:unknown)=>e instanceof Error?e.message:'Could not complete this request';
export const toPaise=(input:string):number=>{const match=/^(\d{1,7})(?:\.(\d{1,2}))?$/.exec(input.trim());if(!match)throw new Error('Enter a valid rupee amount with up to two decimal places.');const p=Number(match[1])*100+Number((match[2]??'').padEnd(2,'0'));if(p>100_000_000)throw new Error('Amount exceeds ₹10,00,000.');return p;};
const labels:Record<string,string>={order:'Delivered order',refund_adjustment:'Refund deduction',incentive:'Incentive credit'};
export function FinanceStatus({status}:{status:string}){return <Badge tone={['paid','processed','matched','active'].includes(status)?'ok':['cancelled','failed','reversed','review','blocked','rejected','mismatch','needs_review','unmatched_statement'].includes(status)?'bad':'mute'}>{status.replaceAll('_',' ')}</Badge>;}
function cellData(l:FinanceLine){
 return Object.entries(l.detail).map(([k,v])=>({label:k.replace(/Paise$/,'').replace(/([A-Z])/g,' $1').replace(/^./,c=>c.toUpperCase()),value:k.endsWith('Paise')&&typeof v==='number'?financeMoney(v):k.endsWith('At')&&typeof v==='number'?financeDate(v):String(v??'—')}));
}
export function FinanceLines({lines}:{lines:FinanceLine[]}){
 return lines.length?<ResponsiveTable head={['Source','Breakdown','Net amount']}>{lines.map(l=><tr key={l.key}><td><b>{labels[l.kind]}</b>{l.orderId&&<div>Order #{l.orderId}</div>}</td><td style={{overflowWrap:'anywhere'}}>{cellData(l).map(x=><div className="m" key={x.label}>{x.label}: {x.value}</div>)}</td><td><b>{financeMoney(l.amountPaise)}</b></td></tr>)}</ResponsiveTable>:<p className="m">No eligible entries.</p>;
}
function csvCell(v:unknown){let s=String(v??'');if(/^[\s]*[=+@-]/.test(s)&&typeof v!=='number')s="'"+s;return '"'+s.replaceAll('"','""')+'"';}
export function exportFinance(b:FinanceBatch){
 const rows=[['Batch','Recipient','Environment','Status','Transfer reference','Line type','Order','Amount (paise)','Details'],...(b.lines??[]).map(l=>[b.id,b.payeeName,b.environment,b.status,b.transferReference,l.kind,l.orderId,l.amountPaise,JSON.stringify(l.detail)])];
 const url=URL.createObjectURL(new Blob([rows.map(r=>r.map(csvCell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
 const a=document.createElement('a');a.href=url;a.download='swadconnect-payout-'+b.id+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
export function FinanceBatchDetail({batch:b}:{batch:FinanceBatch}){
 return <div style={{minWidth:0}}><div className="sc-feature-actions" style={{justifyContent:'space-between'}}><h3>Batch #{b.id} · {financeMoney(b.amountPaise)}</h3><FinanceStatus status={b.payout?.state??b.status}/></div><p>{b.payeeName} · {b.payeeType} · {b.environment}</p><p className="m">Created: {financeDate(b.createdAt)} · Cutoff: {financeDate(b.cutoffAt)}</p>{b.reviewedAt&&<p className="m">Reviewed: {financeDate(b.reviewedAt)} · {b.reviewNote}</p>}{b.transferReference&&<p style={{overflowWrap:'anywhere'}}>External reference: <b>{b.transferReference}</b> · {financeDate(b.paidAt)}</p>}{b.payout&&<section className="sc-feature-panel"><b>Automated test payout · {b.payout.mode.replaceAll('_',' ')}</b><p>Transfer status: {b.payout.state}{b.payout.providerStatus?' · Provider: '+b.payout.providerStatus:''}</p>{b.payout.requiresReview&&<p className="sc-feature-error" role="alert">Finance review required. A historical paid record is not a guarantee of current bank credit.</p>}<p className="m">Updated {financeDate(b.payout.updatedAt)}. This is not a real payment.</p></section>}{b.reviewRequired&&<p className="sc-feature-error" role="alert">Eligibility or refund deductions have changed since approval. Finance review required before any external transfer.</p>}<FinanceLines lines={b.lines??[]}/><button className="btn alt sm" onClick={()=>exportFinance(b)}>Export statement CSV</button></div>;
}
type PayoutSettings={mode:string|null;beneficiary:{lastFour:string;active:boolean;verifiedAt:number}|null;schedule:{enabled:boolean;intervalDays:number;nextAt:number;autoSubmit:boolean}|null};
export function FinanceStatements({client,path}:{client:ConnectedClient;path:string}){
 const [summary,setSummary]=useState<FinanceSummary|null>(null),[error,setError]=useState(''),[detail,setDetail]=useState<FinanceBatch|null>(null),[busy,setBusy]=useState(false),[revision,setRevision]=useState(0);
 const [status,setStatus]=useState('');
 const [payoutSettings,setPayoutSettings]=useState<PayoutSettings|null>(null);
 const page=useServerPage<FinanceBatch>(client,path+'/batches',{status:status||undefined});
 useEffect(()=>{const controller=new AbortController();setError('');
   client.request<PayoutSettings>(path+'/payout-settings',undefined,controller.signal).then(s=>{if(!controller.signal.aborted)setPayoutSettings(s);}).catch(()=>{if(!controller.signal.aborted)setPayoutSettings(null);});
   client.request<FinanceSummary>(path+'/summary',undefined,controller.signal).then(s=>{if(!controller.signal.aborted)setSummary(s);}).catch(e=>{if(!controller.signal.aborted)setError(financeError(e));});return ()=>controller.abort();
 },[client,path,revision]);
 useEffect(()=>client.subscribeEvents(e=>{if(e==='view_refreshed')setRevision(v=>v+1);}),[client]);
 async function show(b:FinanceBatch){setBusy(true);setError('');try{setDetail(await client.request<FinanceBatch>(path+'/batches/'+b.id));}catch(e){setError(financeError(e));}finally{setBusy(false);}}
 const rows=page.items;
 return <section className="sc-feature-panel" style={{minWidth:0,marginBottom:'1rem'}}>
  <div className="sc-feature-section-head"><div><h2>Payout statements</h2><p>Reviewed settlement batches, adjustments and recorded external payments.</p></div><button className="btn alt sm" onClick={()=>{setRevision(v=>v+1);page.controls.retry();}}>Refresh</button></div>
  {error&&<p role="alert" className="sc-feature-error">{error}</p>}
  {summary?<><div className="sc-feature-metrics">{[['Next eligible batch',summary.nextBatchPaise],['Under review / approved',summary.openBatchPaise],['Paid in batches',summary.paidBatchPaise]].map(([label,p])=><div key={String(label)} className="sc-feature-panel"><span>{label}</span><strong>{financeMoney(Number(p))}</strong></div>)}</div>
  <p className="m">Delivery hold: {summary.holdHours} hours. {summary.moreAvailable?'Additional entries are available in subsequent batches. ':''}{!summary.recipientEligible?'Your account requires eligibility review before payout. ':''}{summary.manualReview?'Finance reconciliation is required before the next batch. ':''}{summary.environment==='qa'?'QA environment: not proof of real payment. ':''}The next eligible batch is not a guaranteed payout date; earlier legacy records are shown separately.</p></>:!error&&<p role="status">Loading totals…</p>}
  {payoutSettings?.mode&&<section className="sc-feature-panel"><h3>Test payout schedule</h3>{payoutSettings.beneficiary?<p>Bank account ending {payoutSettings.beneficiary.lastFour} · {payoutSettings.beneficiary.active?'Verified for testing':'Disabled'}</p>:<p>Bank beneficiary verification pending. Contact finance.</p>}{payoutSettings.schedule?.enabled?<p>Every {payoutSettings.schedule.intervalDays} day(s) · Next window {financeDate(payoutSettings.schedule.nextAt)} · {payoutSettings.schedule.autoSubmit?'Automatic test processing':'Finance review required'}</p>:<p>No active schedule.</p>}<p className="m">A processing window is not a promise of payment. Sandbox only.</p></section>}
  <label className="sc-feature-field">Statement status<select value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statements</option>{['draft','approved','paid','cancelled'].map(s=><option key={s}>{s}</option>)}</select></label>
  {rows.map(b=><article className="card" style={{padding:'.75rem',marginBottom:'.5rem'}} key={b.id}><div className="sc-feature-actions" style={{justifyContent:'space-between'}}><b>#{b.id} · {financeMoney(b.amountPaise)}</b><FinanceStatus status={b.payout?.state??b.status}/></div><p className="m">{financeDate(b.createdAt)}</p><button className="btn alt sm" disabled={busy} onClick={()=>void show(b)}>View statement</button></article>)}
  {!rows.length&&!page.controls.loading&&<p className="m">No statements on this page.</p>}<ServerPageControls page={page.controls} count={page.items.length} noun="statements"/>
  {detail&&<section className="sc-feature-panel" style={{border:'1px solid var(--line)',marginTop:'.75rem'}}><FinanceBatchDetail batch={detail}/><button className="btn alt sm" onClick={()=>setDetail(null)}>Close statement</button></section>}
 </section>;
}
export function FinanceIncentives({client,path,riderId}:{client:ConnectedClient;path:string;riderId?:number}){
 const page=useServerPage<IncentiveRow>(client,path,{rider_id:riderId});
 return <section className="sc-feature-panel" style={{marginBottom:'1rem',minWidth:0}}><h2>Approved incentive credits</h2><p className="m">Credits are included in the next eligible payout batch; paid only after external reconciliation.</p>{page.items.map(x=><article className="card" key={x.id} style={{padding:'.75rem',marginBottom:'.5rem',overflowWrap:'anywhere'}}><div className="sc-feature-actions" style={{justifyContent:'space-between'}}><strong>{financeMoney(x.amountPaise)} · {x.reference}</strong><FinanceStatus status={x.status}/></div><p>{x.note}</p><p className="m">Rider #{x.riderId} · {financeDate(x.createdAt)}{x.batchId?' · Batch #'+x.batchId:''}</p></article>)}{!page.items.length&&!page.controls.loading&&<p className="m">No approved credits.</p>}<ServerPageControls page={page.controls} count={page.items.length} noun="credits"/></section>;
}
