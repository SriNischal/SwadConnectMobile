import {useEffect,useRef,useState} from 'react';
import {currentDevicePosition} from '@swad/shared';
import {Badge} from '@swad/ui';
import {connected} from '../services/connected';
type State={policyEnabled:boolean;eligible:boolean;expiresAt:number|null};
export function DispatchAvailability({online,city}:{online:boolean;city:string}){
 const alive=useRef(false);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
 const [state,setState]=useState<State|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[clock,setClock]=useState(Date.now());
 useEffect(()=>{const abort=new AbortController();setState(null);connected.request<State>('/rider/dispatch/availability',undefined,abort.signal).then(v=>{if(!abort.signal.aborted)setState(v);}).catch(e=>{if(!abort.signal.aborted)setError(e.message);});return()=>abort.abort();},[online,city]);
 useEffect(()=>{const refresh=window.setInterval(()=>{setClock(Date.now());if(document.visibilityState==='visible')void connected.request<State>('/rider/dispatch/availability').then(setState).catch(()=>{});},30000);return()=>clearInterval(refresh);},[]);
 const share=async()=>{setBusy(true);setError('');try{
  const p=await currentDevicePosition({enableHighAccuracy:true,timeout:15000,maximumAge:0});
  if(!alive.current||!connected.signedIn)return;
  const {latitude,longitude,accuracy}=p.coords;
  setState(await connected.request<State>('/rider/dispatch/availability',{lat:latitude,lng:longitude,accuracy,consent:true}));setClock(Date.now());
 }catch(e){setError((e as {message?:string})?.message||'Unable to share location. Check your device settings.');}finally{setBusy(false);}};
 const stop=async()=>{setBusy(true);setError('');try{setState(await connected.request<State>('/rider/dispatch/stop',{}));}catch(e){setError((e as {message?:string})?.message||'Could not stop sharing. Your position expires automatically.');}finally{setBusy(false);}};
 const expires=state?.expiresAt??0;const active=state?.eligible&&expires>clock;
 if(!state?.policyEnabled&&!error&&!active)return null;
 return <section className="card rider-panel" aria-label="Nearby dispatch">
  <div className="delivery-card-top"><h2>Nearby delivery offers</h2><Badge tone={active?'ok':'mute'}>{active?'Available':'Not sharing'}</Badge></div>
  <p className="m">Share your current location once to receive nearby automatic offers for up to five minutes. Refresh your location when you move. No background location tracking is used here.</p>
  {active&&<p role="status">Location valid until {new Date(expires).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit'})}.</p>}
  <div className="sc-feature-actions"><button className="btn" type="button" disabled={!online||!state?.eligible||!state.policyEnabled||busy} onClick={()=>void share()}>{busy?'Please wait…':active?'Refresh my location':'Share my location'}</button>{active&&<button className="btn alt" type="button" disabled={busy} onClick={()=>void stop()}>Stop sharing</button>}</div>
  <p className="m">You can still use manual delivery requests without sharing. An existing offer must be accepted or declined separately.</p>
  {error&&<p className="rider-field-error" role="alert">{error}</p>}
 </section>;
}
