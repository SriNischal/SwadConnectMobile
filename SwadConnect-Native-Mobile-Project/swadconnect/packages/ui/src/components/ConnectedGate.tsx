import { useEffect, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { isNativeMobile, canUseBackgroundTracking, backgroundTrackingStatus, stopBackgroundTracking, type NativeTrackingStatus, type ConnectedClient, type ServerState } from '@swad/shared';
import { ToastContext, useToast } from './Toast';
import { Modal } from './Modal';
import { PhoneVerification } from './PhoneVerification';
import { AccountSecurity } from './AccountSecurity';
import { StaffWorkspace, type StaffContext } from './StaffWorkspace';
import { GuestCatalogue } from './GuestCatalogue';
import { CustomerPhoneRegistration } from './CustomerPhoneRegistration';
import { NotificationPanel, useNativePushRefresh } from './NotificationPanel';

type Props={client:ConnectedClient;apply:(s:ServerState,initial:boolean)=>void;reset:()=>void;children:ReactNode};
type Shop={id:number;name:string;status:string};
/** Keeps live-mode screens inaccessible until an authenticated snapshot arrives. */
export function ConnectedGate({client,apply,reset,children}:Props){
  if(!client.enabled)return <>{isNativeMobile()&&<div role="status" style={{padding:'.35rem .75rem',background:'var(--panel2)',borderBottom:'1px solid var(--line)',fontSize:'.75rem',textAlign:'center',color:'var(--mute)'}}>UI preview · Sample data only</div>}{children}</>;
  return <ActiveGate client={client} apply={apply} reset={reset}>{children}</ActiveGate>;
}
function ActiveGate({client,apply,reset,children}:Props){
  const toast=useToast();
  const {pathname}=useLocation();
  const [loadedPath,setLoadedPath]=useState('');
  const [signed,setSigned]=useState(client.signedIn);
  const [ready,setReady]=useState(false);
  const [staffContext,setStaffContext]=useState<StaffContext|null>(null);
  useNativePushRefresh(client,signed&&ready&&!staffContext);
  const [register,setRegister]=useState(false);
  const [guest,setGuest]=useState(false);
  const [phoneRegistration,setPhoneRegistration]=useState(false);
  const [authMode,setAuthMode]=useState<'otp'|'reset'|null>(null);
  const [securityOpen,setSecurityOpen]=useState(false);
  const [notificationOpen,setNotificationOpen]=useState(false);
  const [busy,setBusy]=useState(false);
  const [status,setStatus]=useState('');
  const [offline,setOffline]=useState(navigator.onLine===false);
  const [reconnecting,setReconnecting]=useState(false);
  const [error,setError]=useState(false);
  const [shops,setShops]=useState<Shop[]>([]);
  const [active,setActive]=useState<number|undefined>();
  const [newShop,setNewShop]=useState('');
  const [adding,setAdding]=useState(false);
  const [epoch,setEpoch]=useState(0);
  const [form,setForm]=useState({email:'',password:'',name:'',restaurant_name:'',totp_code:''});
  const feedback=(message:string,failed:boolean)=>{setStatus(message);setError(failed);if(failed||message==='Saved to SwadConnect')toast(message);};
  useEffect(()=>{
    client.setHandlers((s,initial)=>{
      if(s.managedStaff===true)setStaffContext(s as unknown as StaffContext);else{setStaffContext(null);apply(s,initial);}setLoadedPath(client.viewPath);setReady(true);setSigned(true);
      if(Array.isArray(s.restaurants))setShops(s.restaurants as Shop[]);
      if(typeof s.restaurantId==='number')setActive(s.restaurantId);
      if(initial)setEpoch(v=>v+1);
    },()=>{reset();setStaffContext(null);setReady(false);setShops([]);setActive(undefined);setStatus('');},feedback,()=>{setSigned(client.signedIn);setReady(false);});
    let disposed=false,dirty=true,running=false,last=0;
    let lastErrorAt=0;
    let debounce:number|undefined;
    const tick=async()=>{
      if(disposed||running||!client.signedIn||client.busy||navigator.onLine===false)return;
      if(!dirty&&Date.now()-last<(document.visibilityState==='hidden'?120000:client.realtimeConnected?30000:5000))return;
      running=true;dirty=false;last=Date.now();
      try{await client.refresh();last=Date.now();if(!disposed)setReconnecting(false);if(!disposed&&client.signedIn&&!client.busy)setStatus(v=>v.startsWith('Connection lost')?'Connected':v);}
      catch(e){if(!disposed&&client.signedIn&&Date.now()-lastErrorAt>15000){lastErrorAt=Date.now();feedback('Connection lost — '+(e instanceof Error?e.message:'check the backend'),true);}}
      finally{running=false;}
    };
    const stopEvents=client.subscribeEvents(event=>{
      if(event==='connection_offline'){setOffline(true);setReconnecting(false);dirty=true;return;}
      if(event==='connection_resume'){setOffline(false);setReconnecting(true);dirty=true;void tick();return;}
      if(event!=='state_changed')return;
      dirty=true;
      if(debounce===undefined)debounce=window.setTimeout(()=>{debounce=undefined;void tick();},500+Math.random()*400);
    });
    const stopRealtime=client.startRealtime();
    void tick();
    const timer=window.setInterval(()=>void tick(),1000);
    return ()=>{disposed=true;clearInterval(timer);if(debounce!==undefined)clearTimeout(debounce);stopEvents();stopRealtime();};
  },[client,apply,reset]);
  useEffect(()=>{
    if(client.viewPath===pathname)return;
    client.setView(pathname);
    if(client.signedIn)void client.refresh(true).catch(e=>feedback(String(e),true));
  },[pathname,client]);
  const submit=async()=>{
    setBusy(true);setStatus('');setError(false);
    try{
      await client.authenticate(register?{email:form.email,password:form.password,name:form.name,restaurant_name:form.restaurant_name}:{email:form.email,password:form.password,...(form.totp_code?{totp_code:form.totp_code}:{})},register);
      setStatus('Connected to SwadConnect');setForm(v=>({...v,password:'',totp_code:''}));
    }catch(e){feedback(e instanceof Error?e.message:'Unable to connect',true);}
    finally{setBusy(false);}
  };
  const openAuth=(mode:'otp'|'reset')=>{
    setForm(v=>({...v,password:'',totp_code:''}));setStatus('');setError(false);setAuthMode(mode);
  };
  const finishAuth=(message?:string)=>{
    setAuthMode(null);setRegister(false);setForm(v=>({...v,password:'',totp_code:''}));
    if(message){setStatus(message);setError(false);}
  };
  if(!signed||!ready)return <main className="connected-auth" style={{minHeight:'100dvh',display:'grid',placeItems:'center',padding:'1rem'}}>
    <section className="card" style={{width:'min(100%,30rem)',padding:'1.5rem',margin:0}}>
      <div className="lab">SwadConnect · {client.role}</div>
      <h1>{signed?'Connecting your account':register?'Create your account':'Sign in to SwadConnect'}</h1>
      {offline&&<p role="status">You’re offline. Reconnect to sign in or load your account.</p>}
      {signed?<><p className="m">Loading your shared account from the backend.</p><button className="btn alt" onClick={()=>void client.refresh(true).catch(e=>feedback(String(e),true))}>Retry</button> <button className="btn alt" onClick={()=>void client.signOut()}>Sign out</button></>:<form style={{display:'grid',gap:'.8rem'}} onSubmit={e=>{e.preventDefault();void submit();}}>
        {register&&<label className="lab">Your name<input autoComplete="name" value={form.name} onChange={e=>setForm({...form,name:e.target.value})} required/></label>}
        {register&&client.role==='partner'&&<label className="lab">Restaurant name<input value={form.restaurant_name} onChange={e=>setForm({...form,restaurant_name:e.target.value})} required/></label>}
        <label className="lab">Email address<input type="email" autoComplete="email" value={form.email} onChange={e=>setForm({...form,email:e.target.value})} required/></label>
        <label className="lab">Password<input type="password" autoComplete={register?'new-password':'current-password'} minLength={8} maxLength={128} value={form.password} onChange={e=>setForm({...form,password:e.target.value})} required/></label>
        {(client.role==='admin'||client.role==='partner')&&!register&&<label className="lab">Authenticator code (if enrolled)<input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={form.totp_code} onChange={e=>setForm({...form,totp_code:e.target.value.replace(/\D/g,'')})}/></label>}
        <button className="btn lg" disabled={busy} type="submit">{busy?'Connecting…':register?'Register':'Sign in'}</button>
        {client.role!=='admin'&&<button className="btn alt" type="button" onClick={()=>{setRegister(!register);setStatus('');setError(false);setForm(v=>({...v,password:'',totp_code:''}));}} disabled={busy}>{register?'Already registered? Sign in':'Create an account'}</button>}
        {client.role==='admin'&&<p className="m">Admin accounts are created by the backend administrator.</p>}
      </form>}
      {!signed&&client.role==='customer'&&<button className="btn alt" style={{marginTop:'.75rem',width:'100%'}} onClick={()=>setPhoneRegistration(true)}>Register with verified mobile</button>}
      {!signed&&client.role==='customer'&&<button className="btn alt" style={{marginTop:'.75rem',width:'100%'}} onClick={()=>setGuest(true)}>Browse as guest</button>}
      {guest&&!signed&&<Modal title="Explore restaurants" closeLabel="Back to sign in" onClose={()=>setGuest(false)}><GuestCatalogue client={client}/></Modal>}
      {phoneRegistration&&client.role==='customer'&&!signed&&<Modal title="Register with verified mobile" closeLabel="Close" onClose={()=>setPhoneRegistration(false)}><CustomerPhoneRegistration client={client} onDone={()=>setPhoneRegistration(false)}/></Modal>}
      {!signed&&!register&&<div className="sc-auth-links" style={{marginTop:'.75rem'}}><button className="btn alt sm" type="button" onClick={()=>openAuth('otp')} disabled={busy}>Sign in with OTP</button><button className="btn alt sm" type="button" onClick={()=>openAuth('reset')} disabled={busy}>Forgot password?</button></div>}
      {authMode&&<Modal title={authMode==='otp'?'Sign in with OTP':'Recover password'} closeLabel="Close" onClose={()=>setAuthMode(null)}><PhoneVerification client={client} purpose={authMode==='otp'?'login':'reset'} onDone={finishAuth}/></Modal>}
      {status&&<p role={error?'alert':'status'} style={{overflowWrap:'anywhere',color:error?'var(--bad)':'var(--mute)'}}>{status}</p>}
    </section>
  </main>;
  if(staffContext)return <StaffWorkspace key={staffContext.userId+":"+staffContext.version} client={client} context={staffContext} offline={offline} onDone={message=>feedback(message,false)}/>;
  if(loadedPath!==pathname)return <main className="card" style={{margin:'1rem',padding:'1rem'}}>{client.role==='rider'&&<BackgroundTrackingIndicator/>}<p role="status">{offline?'Offline — reconnect to load this screen.':'Loading this screen…'}</p>{error&&<p role="alert">{status}</p>}<button className="btn alt" onClick={()=>void client.refresh(true).catch(e=>feedback(String(e),true))}>Retry</button> <button className="btn alt" onClick={()=>void client.signOut()}>Sign out</button></main>;
  return <>
    {offline||reconnecting?<div role="status" style={{padding:'.6rem .85rem',background:'var(--panel2)',borderBottom:'1px solid var(--line)',overflowWrap:'anywhere'}}>{offline?'Offline · displayed information may be out of date. Changes cannot be submitted while offline.':'Reconnecting · refreshing your account…'}</div>:null}
    {client.role==='rider'&&<BackgroundTrackingIndicator/>}
    <div className="connected-bar" aria-label="Server connection" style={{display:'flex',flexWrap:'wrap',alignItems:'center',justifyContent:'space-between',gap:'.45rem',padding:'.45rem max(.75rem,env(safe-area-inset-left))',background:'var(--panel2)',borderBottom:'1px solid var(--line)',fontSize:'.8rem',overflowWrap:'anywhere'}}>
      <span role={error?'alert':'status'} style={{color:error?'var(--bad)':'var(--mute)'}}>{status||'Connected · automatic updates'}</span>
      <div className="sc-feature-actions"><button className="btn alt sm" onClick={()=>setSecurityOpen(true)}>Account security</button><button className="btn alt sm" onClick={()=>setNotificationOpen(true)}>Notifications</button></div>
      {client.role==='partner'&&<div style={{display:'flex',gap:'.4rem',alignItems:'center',flexWrap:'wrap',minWidth:0,maxWidth:'100%'}}>
        <label style={{display:'grid',gap:'.2rem',minWidth:0,maxWidth:'100%'}}>Restaurant <select aria-label="Select restaurant" value={active??''} style={{width:'min(100%, 18rem)',minWidth:0,maxWidth:'100%'}} disabled={client.busy} onChange={e=>void client.chooseRestaurant(+e.target.value).catch(()=>{})}>{shops.map(r=><option key={r.id} value={r.id}>{r.name} ({r.status})</option>)}</select></label>
        <button type="button" className="btn alt sm" onClick={()=>setAdding(!adding)}>+ Add restaurant</button>
        {adding&&<form style={{display:'flex',flexWrap:'wrap',gap:'.3rem'}} onSubmit={async e=>{e.preventDefault();try{await client.command('createRestaurant',[newShop]);setAdding(false);setNewShop('');setEpoch(v=>v+1);}catch{}}}><input aria-label="New restaurant name" placeholder="Restaurant name" required value={newShop} onChange={e=>setNewShop(e.target.value)}/><button className="btn sm" type="submit" disabled={client.busy}>Register restaurant</button></form>}
      </div>}
    </div>
    {securityOpen&&<Modal title="Account security" closeLabel="Close" onClose={()=>setSecurityOpen(false)}><AccountSecurity client={client} onDone={message=>{setSecurityOpen(false);if(message){setStatus(message);setError(false);toast(message);}}}/></Modal>}
    {notificationOpen&&<Modal title="Notifications" closeLabel="Close" onClose={()=>setNotificationOpen(false)}><NotificationPanel client={client}/></Modal>}
    {/* Legacy prototype toasts cannot claim a server mutation succeeded while it is pending. */}
    <ToastContext.Provider value={m=>{if(!client.busy)toast(m);}}>
      <div key={epoch}>{children}</div>
    </ToastContext.Provider>
  </>;
}

function BackgroundTrackingIndicator(){
  const [tracking,setTracking]=useState<NativeTrackingStatus>();
  const [error,setError]=useState('');
  useEffect(()=>{
    if(!canUseBackgroundTracking())return;
    let active=true;
    const read=()=>void backgroundTrackingStatus().then(v=>{if(active)setTracking(v);}).catch(()=>{});
    read();const timer=window.setInterval(read,1500);
    return ()=>{active=false;clearInterval(timer);};
  },[]);
  if(!tracking?.active)return null;
  return <div role="status" style={{display:'flex',alignItems:'center',justifyContent:'space-between',flexWrap:'wrap',gap:'.4rem',padding:'.6rem .85rem',background:'var(--panel2)',borderBottom:'1px solid var(--line)'}}>
    <span>Background location · {tracking.message}{tracking.lastSent>0?' · Last upload '+new Date(tracking.lastSent).toLocaleTimeString():''}{error&&' · '+error}</span>
    <button className="btn alt sm" onClick={()=>void stopBackgroundTracking().then(()=>setTracking(undefined)).catch(()=>setError('Open device settings or the tracking notification to stop sharing.'))}>Stop sharing</button>
  </div>;
}
