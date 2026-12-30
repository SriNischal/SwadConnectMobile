import { useEffect, useId, useRef, useState } from 'react';
import { ConnectedRequestError, type ConnectedClient } from '@swad/shared';
import { useIntegrationStatus } from './IntegrationStatus';

type Purpose = 'login' | 'reset' | 'enroll';
type Challenge = {challenge_id:string;expires_in:number;resend_after?:number;message:string};
const secondsLeft=(deadline:number)=>Math.max(0,Math.ceil((deadline-Date.now())/1000));
const clock=(seconds:number)=>Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');

/** Uses only the backend's verified number and provider-issued challenge. */
export function PhoneVerification({client,purpose,onDone}:{client:ConnectedClient;purpose:Purpose;onDone:(message?:string)=>void}){
  const config=useIntegrationStatus(client);
  const phoneHelp=useId(),passwordHelp=useId();
  const [phone,setPhone]=useState(''),[password,setPassword]=useState(''),[code,setCode]=useState('');
  const [newPassword,setNewPassword]=useState(''),[confirm,setConfirm]=useState(''),[showPassword,setShowPassword]=useState(false);
  const [challenge,setChallenge]=useState(''),[masked,setMasked]=useState('');
  const [expires,setExpires]=useState(0),[resendAt,setResendAt]=useState(0),[time,setTime]=useState(Date.now());
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
  const mounted=useRef(true),inFlight=useRef(false),codeInput=useRef<HTMLInputElement>(null);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(()=>{
    if(purpose==='enroll')client.request<{masked:string|null}>('/auth/phone').then(v=>{if(mounted.current)setMasked(v.masked??'');}).catch(()=>{});
  },[client,purpose]);
  useEffect(()=>{
    if(!expires&&!resendAt)return;
    const timer=window.setInterval(()=>setTime(Date.now()),500);
    return()=>window.clearInterval(timer);
  },[expires,resendAt]);
  useEffect(()=>{if(challenge)codeInput.current?.focus();},[challenge]);
  const remaining=Math.max(0,Math.ceil((expires-time)/1000));
  const cooldown=Math.max(0,Math.ceil((resendAt-time)/1000));
  function clearCode(){
    setCode('');setNewPassword('');setConfirm('');setShowPassword(false);
  }
  function back(changeNumber=false){
    setChallenge('');setExpires(0);clearCode();setPassword('');setMessage('');setError('');
    if(changeNumber){setPhone('');setResendAt(0);}
  }
  async function start(){
    if(inFlight.current||secondsLeft(resendAt)>0)return;
    inFlight.current=true;setBusy(true);setError('');setMessage('');
    try{
      const result=await client.request<Challenge>('/auth/otp/start',{role:client.role,phone,purpose,...(purpose==='enroll'?{password}:{})});
      if(!mounted.current)return;
      const now=Date.now();
      setChallenge(result.challenge_id);setExpires(now+result.expires_in*1000);setResendAt(now+(result.resend_after??60)*1000);setTime(now);
      setPassword('');clearCode();
      setMessage(purpose==='enroll'?'Enter the code sent to your mobile.':result.message);
    }catch(e){
      if(!mounted.current)return;
      if(e instanceof ConnectedRequestError&&e.status===429){const now=Date.now();setTime(now);setResendAt(now+(e.retryAfter??60)*1000);}
      setError(e instanceof Error?e.message:'Verification unavailable');
    }finally{inFlight.current=false;if(mounted.current)setBusy(false);}
  }
  async function verify(){
    if(inFlight.current||secondsLeft(expires)===0)return;
    if(purpose==='reset'&&newPassword!==confirm){setError('Passwords do not match.');return;}
    inFlight.current=true;setBusy(true);setError('');
    try{
      const result=await client.request<{access_token?:string;refresh_token?:string;expires_at?:number;refresh_expires_at?:number;reset?:boolean;verified?:boolean}>('/auth/otp/verify',{challenge_id:challenge,code,...(purpose==='reset'?{new_password:newPassword}:{})});
      if(!mounted.current)return;
      if(purpose==='login'&&result.access_token){await client.acceptSession(result.access_token,result);onDone();return;}
      if(purpose==='reset'&&result.reset){clearCode();onDone('Password changed successfully. Sign in with your new password.');return;}
      if(purpose==='enroll'&&result.verified){clearCode();onDone('Mobile verified successfully. OTP sign-in and password recovery are now available.');return;}
      throw new Error('Unexpected verification response. Please try again.');
    }catch(e){
      if(mounted.current){setError(e instanceof Error?e.message:'Verification failed');setCode('');}
    }finally{inFlight.current=false;if(mounted.current)setBusy(false);}
  }
  const sendLabel=busy?'Requesting…':cooldown>0?'Try again in '+clock(cooldown):'Request OTP';
  return <div className="sc-auth-panel">
    {purpose==='enroll'?<p className="m">{masked?'Verified mobile: '+masked+'.':'No mobile number verified.'} Verify a mobile number to activate OTP sign-in and recovery. Changing your verified number requires your current password.</p>:
      <p className="m">{purpose==='reset'?'Recover your account with a code sent to your verified mobile.':'Sign in without your password using your previously verified mobile.'} If you have not enrolled a number, use your email/password or contact account support.</p>}
    {config?.otp===false&&<div className="sc-feature-notice"><strong>SMS verification unavailable</strong><span>SMS service is not configured. Use email/password sign-in or contact support.</span></div>}
    {!challenge?<form className="sc-auth-form" onSubmit={e=>{e.preventDefault();void start();}}>
      <label className="sc-feature-field">Mobile number
        <input aria-label="Mobile number" aria-describedby={phoneHelp} type="tel" autoComplete="tel" placeholder="+91 98765 43210" maxLength={20} minLength={8} value={phone} onChange={e=>{setPhone(e.target.value);setResendAt(0);setError('');}} required disabled={busy}/>
        <small id={phoneHelp}>Enter your number with country code, or a 10-digit Indian mobile number.</small>
      </label>
      {purpose==='enroll'&&<label className="sc-feature-field">Current password<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} required maxLength={128} disabled={busy}/></label>}
      <button className="btn lg" type="submit" disabled={busy||config?.otp===false||cooldown>0}>{sendLabel}</button>
    </form>:<form className="sc-auth-form" onSubmit={e=>{e.preventDefault();void verify();}}>
      <div className="sc-auth-code-info"><span>Mobile ending in {phone.replace(/\D/g,'').slice(-4)}</span><span className="sc-auth-timer">{remaining>0?'Expires in '+clock(remaining):'Code expired'}</span></div>
      <label className="sc-feature-field">Verification code
        <input ref={codeInput} className="sc-auth-code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{4,10}" minLength={4} maxLength={10} value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,'').slice(0,10))} placeholder="Enter OTP" required disabled={busy||remaining===0}/>
      </label>
      {purpose==='reset'&&<>
        <label className="sc-feature-field">New password<input aria-label="New password" aria-describedby={passwordHelp} type={showPassword?'text':'password'} autoComplete="new-password" minLength={8} maxLength={128} value={newPassword} onChange={e=>setNewPassword(e.target.value)} required disabled={busy||remaining===0}/><small id={passwordHelp}>Use 8–128 characters. Choose a unique password.</small></label>
        <label className="sc-feature-field">Confirm new password<input type={showPassword?'text':'password'} autoComplete="new-password" minLength={8} maxLength={128} value={confirm} onChange={e=>setConfirm(e.target.value)} required disabled={busy||remaining===0}/></label>
        <label className="sc-feature-checkbox"><input type="checkbox" checked={showPassword} onChange={e=>setShowPassword(e.target.checked)}/> Show passwords</label>
        <p className="m">Resetting your password signs you out on all existing devices.</p>
      </>}
      <button className="btn lg" type="submit" disabled={busy||remaining===0}>{busy?'Verifying…':purpose==='reset'?'Reset password':purpose==='login'?'Verify & sign in':'Verify mobile'}</button>
      <div className="sc-auth-links">
        <button className="btn alt" type="button" disabled={busy||cooldown>0||config?.otp===false} onClick={()=>purpose==='enroll'?back():void start()}>{cooldown>0?'Resend in '+clock(cooldown):'Resend OTP'}</button>
        <button className="btn alt" type="button" disabled={busy} onClick={()=>back(true)}>Change number</button>
      </div>
      {remaining===0&&<p role="status" className="m">Request a new OTP to continue.</p>}
    </form>}
    {message&&<p role="status" className="sc-auth-message">{message}</p>}
    {error&&<p role="alert" className="sc-feature-error">{error}</p>}
  </div>;
}
