import { CONNECTED, connected } from '../services/connected';
import { payOnline, checkPayment, PaymentPendingError } from '../services/payment.service';
import {Capacitor} from '@capacitor/core';
import { useIntegrationStatus } from '@swad/ui';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Empty, Modal, useToast, useMeasuredHeight } from '@swad/ui';
import type { Bill, CartLine } from '../types';
import { inr } from '@swad/shared';
import { restaurantById } from '../data/catalog';
import { isRestaurantServiceable } from '../lib/nearby';
import { locationLabel } from '../data/locations';
import { COUPONS, DONATION, FREE_DELIVERY_ABOVE, INSTRUCTIONS, MEMBERSHIP_PRICE, PAYMENT_METHODS } from '../data/content';
import { useCustomer } from '../store/useCustomerStore';
import { computeBill, couponDiscount, isFirstOrder, itemTotal } from '../store/selectors';
import { useT } from '../lib/i18n';
import { Icon } from '../components/Icon';
import { Img, VegMark, PhotoLabel } from '../components/Bits';
import { LocationModal } from '../components/LocationModal';
import { PageHeading, SectionHeading, CustomerEmpty } from '../components/CustomerUI';
import { DishOrderControl } from '../components/DishOrderControl';
import {futureIST,parseIST} from './Phase3Services';

function slots() {
  const out: string[] = [];
  const d = new Date();
  d.setMinutes(d.getMinutes() < 30 ? 30 : 60, 0, 0);
  d.setHours(d.getHours() + 1);
  for (let i = 0; i < 8; i++) {
    const end = new Date(d.getTime() + 30 * 60000);
    const day = d.toDateString() === new Date().toDateString() ? 'Today' : 'Tomorrow';
    const f = (x: Date) => x.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' });
    out.push(`${day}, ${f(d)} – ${f(end)}`);
    d.setTime(d.getTime() + 90 * 60000);
  }
  return out;
}

function CheckoutAction({total,label,onPlace,disabled}:{total:number;label:string;onPlace:()=>void;disabled:boolean}){
  const ref=useRef<HTMLDivElement>(null);
  useMeasuredHeight(ref,'--checkout-space');
  return <div className="checkout-confirm" ref={ref}><div className="checkout-confirm-total"><small>Total</small><b>{inr(total)}</b><a href="#bill-details">View bill</a></div><button className="btn go lg" onClick={onPlace} disabled={disabled}><span>{label}</span><span className="confirm-price">{inr(total)}</span></button></div>;
}

export default function Checkout() {
  const s = useCustomer();
  const t = useT();
  const nav = useNavigate();
  const toast = useToast();
  const [instructions, setInstructions] = useState<string[]>([]);
  const [note, setNote] = useState('');
  const [mode, setMode] = useState<'now' | 'schedule'>(location.hash === '#schedule' ? 'schedule' : 'now');
  const [slot, setSlot] = useState(slots()[0]);
  const [scheduledTime,setScheduledTime]=useState(futureIST(120));
  const [payment, setPayment] = useState(CONNECTED?'cod':'upi-gpay');
  const integrations=useIntegrationStatus(connected);
  const [code, setCode] = useState('');
  const [reward,setReward]=useState<{points:number;redemptionEnabled:boolean;verified:boolean;minRedeem:number;maxRedeem:number;pointValue:number;minCart:number;maximumPercent:number}|null>(null);
  const [rewardInput,setRewardInput]=useState('');
  const [rewardPoints,setRewardPoints]=useState(0);
  const [available,setAvailable]=useState<{code:string;label:string;saving:number}[]>([]);
  const [offerLoading,setOfferLoading]=useState(false);
  const [offerError,setOfferError]=useState('');
  useEffect(()=>{if(!CONNECTED)return;let live=true;connected.request<typeof reward>('/customer/rewards').then(v=>{if(live)setReward(v);}).catch(()=>{});return()=>{live=false;};},[]);

  const [couponsOpen, setCouponsOpen] = useState(false);
  const [addrOpen, setAddrOpen] = useState(false);
  const [customTip, setCustomTip] = useState('');
  const [couponError,setCouponError]=useState('');
  const [placeError,setPlaceError]=useState('');
  const [pendingPayment,setPendingPayment]=useState<string|null>(null);
  const [checkingPayment,setCheckingPayment]=useState(false);
  const pendingCart=useRef('');
  const onlineAvailable=!!integrations?.payments&&(!Capacitor.isNativePlatform()||integrations.paymentMode!=='live'||!!integrations.mobilePayments);

  const r = restaurantById(s.cart.restaurantId ?? '');
  const [quoted,setQuoted]=useState<{bill:Bill;lines:CartLine[];key:string}|null>(null);
  const [quoteError,setQuoteError]=useState('');
  const [quoteVersion,setQuoteVersion]=useState(0);
  const [placing,setPlacing]=useState(false);
  const nonce=useRef<{key:string;id:string}|null>(null);
  const requestBody=JSON.stringify({restaurant_id:s.cart.restaurantId,address_id:s.addressId,lines:s.cart.lines,coupon:s.coupon,tip:s.tip,donate:CONNECTED?false:s.donate,...(CONNECTED&&mode==='now'&&rewardPoints>0?{reward_points:rewardPoints}:{})});
  const quoteKey=requestBody+':'+quoteVersion;
  useEffect(()=>{if(!CONNECTED||!couponsOpen||!s.addressId||!s.cart.lines.length)return;let live=true;setOfferLoading(true);setOfferError('');setAvailable([]);connected.request<{items:{code:string;label:string;saving:number}[]}>('/customer/growth/coupons',JSON.parse(requestBody)).then(v=>{if(live)setAvailable(v.items);}).catch(e=>{if(live)setOfferError(e instanceof Error?e.message:'Unable to find offers');}).finally(()=>{if(live)setOfferLoading(false);});return()=>{live=false;};},[couponsOpen,requestBody,s.addressId,s.cart.lines.length]);

  useEffect(()=>{
    if(!CONNECTED||!s.cart.lines.length||!s.addressId)return;
    let cancelled=false;
    setQuoteError('');
    const timer=window.setTimeout(()=>{connected.request<{bill:Bill;lines:CartLine[]}>('/customer/cart/quote',JSON.parse(requestBody))
      .then(q=>{if(!cancelled){setQuoted({...q,key:quoteKey});setQuoteError('');}})
      .catch(e=>{if(!cancelled){setQuoted(null);setQuoteError(e instanceof Error?e.message:'Could not quote your order');}});},150);
    return ()=>{cancelled=true;clearTimeout(timer);};
  },[quoteKey,requestBody,s.addressId,s.cart.lines.length]);
  const validQuote=quoted?.key===quoteKey;
  const bill=CONNECTED&&validQuote?quoted!.bill:computeBill(s);
  const coupons=COUPONS.filter(c=>!CONNECTED||c.code!=='UPI25');
  const addr = s.addresses.find((a) => a.id === s.addressId);
  const items = itemTotal(s);
  const serviceable=!!(r&&addr&&(CONNECTED?validQuote:isRestaurantServiceable(addr,r.id)));
  const routeKey=JSON.stringify([s.cart.restaurantId,s.addressId]);
  const [road,setRoad]=useState<{key:string;message:string}|null>(null);
  const [roadBusy,setRoadBusy]=useState(false);
  async function checkRoad(){
    if(!r||!addr||roadBusy)return;
    setRoadBusy(true);setRoad(null);
    try{
      const data=await connected.request<{routeStatus:string;roadDistanceMeters:number|null;roadDurationSeconds:number|null}>('/customer/serviceability?'+new URLSearchParams({restaurant_id:r.id,address_id:addr.id,road:'true'}));
      setRoad({key:routeKey,message:data.routeStatus==='provider'&&data.roadDistanceMeters!==null&&data.roadDurationSeconds!==null?((data.roadDistanceMeters/1000).toFixed(1)+' km by road · about '+Math.ceil(data.roadDurationSeconds/60)+' min driving (excludes kitchen preparation and pickup).'):'Road estimate unavailable. The kitchen estimate is not a guaranteed delivery time.'});
    }catch(e){setRoad({key:routeKey,message:e instanceof Error?e.message:'Route estimate unavailable'});}
    finally{setRoadBusy(false);}
  }

  if (!r || !s.cart.lines.length)
    return (
      <CustomerEmpty icon="bag" title={s.cart.lines.length?"Restaurant currently unavailable":"Your cart is empty"} description={s.cart.lines.length?"The kitchen is not accepting orders right now. You may clear your cart or choose another restaurant.":"Find something delicious from a restaurant near you."} action={<><Link className="btn" to="/">Browse restaurants</Link>{s.cart.lines.length>0&&<button className="btn alt" onClick={s.clearCart}>Clear cart</button>}</>}/>
    );

  const apply = (c: string) => {
    const code = c.trim().toUpperCase();
    if(CONNECTED){
      if(!/^[A-Z0-9_-]{3,30}$/.test(code))return setCouponError('Enter a valid coupon code.');
      setRewardPoints(0);s.applyCoupon(code);setCouponsOpen(false);setCouponError('');return;
    }
    const coupon = coupons.find((x) => x.code === code);
    if (!coupon && CONNECTED && /^[A-Z0-9_-]{3,30}$/.test(code)){s.applyCoupon(code);setCouponsOpen(false);setCouponError('');return;}
    if (!coupon) return setCouponError('That code is not valid.');
    if (coupon.firstOrderOnly && !isFirstOrder(s)) return setCouponError(`${code} is for your first order only.`);
    if (items < coupon.min) return setCouponError(`Add ${inr(coupon.min - items)} more to use ${code}.`);
    setCouponError('');
    s.applyCoupon(code);
    setCouponsOpen(false);
    toast(`${code} applied. You save ${inr(couponDiscount(s, code))}`);
  };

  const recoverPayment=async()=>{
    if(!pendingPayment||checkingPayment)return;
    setCheckingPayment(true);
    try{
      const p=await checkPayment(pendingPayment);
      if(p.status==='completed'&&p.orderId){
        // Do not clear a cart the customer may have changed while away.
        await connected.refresh(true).catch(()=>{});
        const latest=useCustomer.getState();
        if(pendingCart.current===JSON.stringify([latest.cart.restaurantId,latest.cart.lines])){latest.clearCart();latest.applyCoupon(null);latest.setTip(0);}
        try{sessionStorage.removeItem('swad_checkout_retry');}catch{}
        nav('/orders/'+p.orderId);toast('Payment confirmed');return;
      }
      setPlaceError(p.status==='pending'?(p.canCheckout?'No captured payment found. If you still wish to pay, retry this same checkout.':'Payment is still being checked. Do not pay again.'):'Payment status: '+p.status.replace(/_/g,' ')+'. Check payment history or contact support.');
      if(p.status==='pending'&&p.canCheckout)setPendingPayment(null);
    }catch(e){setPlaceError(e instanceof Error?e.message:'Unable to verify payment status');}
    finally{setCheckingPayment(false);}
  };

  const place = async () => {
    if(placing||pendingPayment||CONNECTED&&!validQuote)return;
    if (!addr) return toast('Add a delivery address for this location');
    if (!serviceable) return toast('This restaurant cannot deliver to the selected address. Change location.');
    if (payment === 'wallet' && s.wallet < bill.total) {setPlaceError('Not enough Swad Money. Pick another method or add money.');document.getElementById('bill-details')?.scrollIntoView({block:'start'});return;}
    let id:number;
    setPlacing(true);
    const orderKey=requestBody+JSON.stringify({payment,instructions,note,mode,slot:mode==='schedule'?(CONNECTED?scheduledTime:slot):undefined});
    if(CONNECTED&&nonce.current?.key!==orderKey){
      try{const saved=JSON.parse(sessionStorage.getItem('swad_checkout_retry')||'null');if(saved?.key===orderKey&&typeof saved.id==='string')nonce.current=saved;}catch{}
    }
    if(nonce.current?.key!==orderKey)nonce.current={key:orderKey,id:globalThis.crypto?.randomUUID?.()??String(Date.now())+Math.random()};
    if(CONNECTED)try{sessionStorage.setItem('swad_checkout_retry',JSON.stringify(nonce.current));}catch{}
    try {
      if(CONNECTED&&mode==='schedule'){
        if(payment!=='cod'||!Number.isFinite(parseIST(scheduledTime)))throw Error('Choose a valid delivery target and pay on delivery.');
        await connected.request('/customer/scheduled-orders',{...JSON.parse(requestBody),instructions,note:note.trim(),expected_total:bill.total,requested_at:parseIST(scheduledTime),request_key:nonce.current.id});
        sessionStorage.removeItem('swad_checkout_retry');s.clearCart();s.applyCoupon(null);s.setTip(0);
        toast('Booking saved — no payment taken');nav('/account/services/schedule');return;
      }else if(CONNECTED&&payment==='online'){
        id=await payOnline({...JSON.parse(requestBody),payment:'online',instructions,note:note.trim(),expected_total:bill.total,idempotency:nonce.current.id},!!integrations?.mobilePayments);
        await connected.refresh(true).catch(()=>{});
        const latest=useCustomer.getState();
        if(JSON.stringify(latest.cart.lines)===JSON.stringify(s.cart.lines)&&latest.cart.restaurantId===s.cart.restaurantId){latest.clearCart();latest.applyCoupon(null);latest.setTip(0);}
      }else id=await s.placeOrder({payment,instructions,note:note.trim(),scheduledFor:mode==='schedule'?slot:undefined,expectedTotal:bill.total,idempotency:nonce.current.id,rewardPoints:CONNECTED?rewardPoints:undefined});
    }
    catch(error){if(error instanceof PaymentPendingError){pendingCart.current=JSON.stringify([s.cart.restaurantId,s.cart.lines]);setPendingPayment(error.paymentId);}setPlaceError(error instanceof Error?error.message:'Unable to place order');if(CONNECTED)setQuoteVersion(v=>v+1);return;}
    finally{setPlacing(false);}
    if(CONNECTED)sessionStorage.removeItem('swad_checkout_retry');
    toast(mode === 'schedule' ? 'Order scheduled' : 'Order placed');
    nav(`/orders/${id}`);
  };

  const suggestions = serviceable ? r.menu.filter((d) => !s.cart.lines.some((l) => l.dishId === d.id) && d.price <= 150 && (!s.vegMode || d.diet === 'veg')).slice(0, 4) : [];
  const toFree = FREE_DELIVERY_ABOVE - items;

  return (
    <div className="checkout-page">
      <PageHeading title="Checkout" subtitle="Review your items, delivery and payment." back={{to:'/r/'+r.id,label:'Back to menu'}}/>

      {!serviceable&&(!CONNECTED||!addr||quoteError)&&<div className="banner"><b>{quoteError|| (addr?'The selected address is outside the delivery area or needs a mapped location.':'Save or select a complete delivery address before placing your order.')}</b><br/><button className="link" onClick={()=>setAddrOpen(true)}>Change delivery address</button></div>}
      {CONNECTED&&validQuote&&integrations?.routes&&<section className="card" style={{padding:".75rem",marginBottom:".75rem"}}><button className="btn alt" disabled={roadBusy} onClick={()=>void checkRoad()}>{roadBusy?"Checking route…":"Check road distance and driving time"}</button>{road?.key===routeKey&&<p className="m" role="status">{road.message}</p>}</section>}
      <div className="co">
        <div>
          <section className="card checkout-items">
            <div className="checkout-restaurant-head">
              <div className="checkout-restaurant-info">
                <Img src={r.img} alt={r.name} style={{ width: '3.25rem', height: '3.25rem', borderRadius: '0.875rem', objectFit: 'cover' }} />
                <div>
                  <h2>{r.name}</h2><PhotoLabel source={r.imageSource}/>
                  <div className="m">{r.area} · {s.cart.lines.reduce((n,l)=>n+l.qty,0)} items</div>
                </div>
              </div>
              <Link className="link" to={`/r/${r.id}`}>
                Add more
              </Link>
            </div>
            {(CONNECTED&&validQuote?quoted!.lines:s.cart.lines).map((l) => (
              <div key={l.key} className="checkout-line">
                <div className="checkout-item-thumb"><Img src={r.menu.find(d=>d.id===l.dishId)?.img} alt=""/></div>
                <div className="line-name"><VegMark diet={l.diet}/> 
                  <b>{l.name}</b><PhotoLabel source={r.menu.find(d=>d.id===l.dishId)?.imageSource}/>
                  {l.options.length > 0 && <div className="m">{l.options.join(', ')}</div>}
                </div>
                <span className="stepper">
                  <button aria-label={`Remove one ${l.name}`} onClick={() => s.changeQty(l.key, -1)}>
                    −
                  </button>
                  {l.qty}
                  <button aria-label={`Add one ${l.name}`} onClick={() => s.changeQty(l.key, 1)}>
                    +
                  </button>
                </span>
                <b className="line-total">{inr(l.unit * l.qty)}</b>
              </div>
            ))}
            <label className="lab" htmlFor="kitchen-note">Cooking note (optional)</label>
            <textarea id="kitchen-note" rows={2} aria-label="Note for the kitchen" placeholder="Note for the kitchen, e.g. less spicy, allergies" value={note} onChange={(e) => setNote(e.target.value)} style={{ marginTop: '0.625rem' }} />
            {suggestions.length>0&&<details className="meal-complements"><summary>Complete your meal <span className="m">({suggestions.length} picks)</span></summary><div className="meal-extras">{suggestions.map(d=><div key={d.id} className="meal-extra"><Img src={d.img} alt=""/><div><b>{d.name}</b><div className="m">{inr(d.price)}</div><PhotoLabel source={d.imageSource}/></div><DishOrderControl dish={d} r={r}/></div>)}</div></details>}
          </section>

          <section className="card">
            <SectionHeading title="Deliver to" icon="pin" actions={<button className="link" onClick={()=>setAddrOpen(true)}>Change</button>}/>
            {addr ? (
              <div className="opt on" style={{ marginTop: '0.75rem', cursor: 'default' }}>
                <Icon name={addr.label === 'Work' ? 'briefcase' : 'home'} />
                <span className="g">
                  <b>{addr.label}</b>
                  <div className="m">
                    {addr.line}, {locationLabel(addr)}
                  </div>
                </span>
              </div>
            ) : (
              <button className="btn alt" onClick={() => setAddrOpen(true)}>
                Add address
              </button>
            )}
            <div className="lab" style={{ margin: '0.875rem 0 0.5rem' }}>
              Delivery instructions
            </div>
            <div className="seg">
              {INSTRUCTIONS.map((i) => (
                <button key={i} className={`chip${instructions.includes(i) ? ' on' : ''}`} aria-pressed={instructions.includes(i)} onClick={() => setInstructions((x) => (x.includes(i) ? x.filter((y) => y !== i) : [...x, i]))}>
                  {i}
                </button>
              ))}
            </div>
            {CONNECTED&&<p className="m">Contactless instructions do not bypass handover verification. Share the delivery code only when you receive the order.</p>}
          </section>

          <section className="card" id="schedule">
            <SectionHeading title="Delivery time" icon="clock"/>
            <div className="seg" style={{ marginTop: '0.625rem' }}>
              <button className={`chip${mode === 'now' ? ' on' : ''}`} aria-pressed={mode==='now'} onClick={() => setMode('now')}>
                <Icon name="bike" /> Now · {r.eta}–{r.eta + 10} min
              </button>
              {<button className={`chip${mode === 'schedule' ? ' on' : ''}`} aria-pressed={mode==='schedule'} onClick={() => {setMode('schedule');if(CONNECTED){setPayment('cod');setRewardPoints(0);}}}>
                <Icon name="calendar" /> Schedule
              </button>}
            </div>
            {CONNECTED&&<p className="m"><Link to="/account/services/schedule">Schedule delivery</Link> · <Link to="/account/services/group">Group ordering</Link> </p>}
            {mode==='schedule'&&CONNECTED&&<div className="sc-feature-field" style={{marginTop:'.75rem'}}><label htmlFor="scheduled-target">Preferred delivery date and time (IST)</label><input id="scheduled-target" type="datetime-local" value={scheduledTime} onChange={e=>setScheduledTime(e.target.value)}/><p className="m">Within the next 7 days. Cash on delivery only. Menu, total and availability are rechecked before release; no stock is reserved and the delivery time is not guaranteed.</p></div>}
            {mode === 'schedule' && !CONNECTED && (
              <select aria-label="Delivery slot" value={slot} onChange={(e) => setSlot(e.target.value)} style={{ marginTop: '0.75rem' }}>
                {slots().map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            )}
          </section>

          <section className="card">
            <SectionHeading title="Tip your delivery partner" icon="bike"/>
            <p className="m" style={{ marginTop: '0.25rem' }}>
              100% of the tip goes to them. You can also tip after delivery.
            </p>
            <div className="seg">
              {[0, 20, 30, 50].map((n) => (
                <button key={n} className={`chip${s.tip === n ? ' on' : ''}`} aria-pressed={s.tip===n} onClick={() => {setCustomTip('');s.setTip(n);}}>
                  {n ? inr(n) : 'No tip'}
                </button>
              ))}
              <input type="number" min={0} placeholder="Other" aria-label="Custom tip" value={customTip} onChange={(e) => setCustomTip(e.target.value)} onBlur={() => customTip && s.setTip(Math.max(0, Number.isFinite(+customTip)?+customTip:0))} style={{ width: '6.875rem', borderRadius: '999rem' }} />
            </div>
          </section>

        </div>

        <aside className="checkout-summary">
          <section className="card">
            <SectionHeading title="Offers" icon="ticket"/>
            {s.coupon ? (
              <div className="opt on" style={{ cursor: 'default' }}>
                <Icon name="ticket" style={{ color: 'var(--acc)' }} />
                <span className="g">
                  <b>{s.coupon} applied</b>
                  <div className="m">{CONNECTED&&!validQuote?'Pending server validation':'You save '+inr(bill.discount)}</div>
                </span>
                <button className="link" onClick={() => s.applyCoupon(null)}>
                  Remove
                </button>
              </div>
            ) : (
              <button className="opt" onClick={() => {setCouponError('');setCouponsOpen(true);}}>
                <Icon name="ticket" style={{ color: 'var(--acc)' }} />
                <span className="g">
                  <b>Apply a coupon</b>
                  <div className="m">{CONNECTED?'Find offers for this cart':coupons.length+' offers available'}</div>
                </span>
                <Icon name="chevronR" />
              </button>
            )}
            {CONNECTED&&reward&&<div className="sc-feature-panel"><h3>Swad reward points</h3><p className="m">{reward.points} available · {reward.redemptionEnabled?inr(reward.pointValue)+' per point':'Redemption not enabled'}</p>
              {rewardPoints>0?<><p>{rewardPoints} points selected {validQuote&&bill.rewardDiscount?('· '+inr(bill.rewardDiscount)+' saved'):''}</p><button className="btn alt sm" onClick={()=>setRewardPoints(0)}>Remove points</button></>:reward.redemptionEnabled&&mode==='now'&&reward.verified?<><label className="sc-feature-field">Points to redeem<input type="number" step="1" min={reward.minRedeem} max={Math.min(reward.maxRedeem,reward.points)} value={rewardInput} onChange={e=>setRewardInput(e.target.value)}/></label><p className="m">Minimum food subtotal {inr(reward.minCart)}. Up to {reward.maximumPercent}% off; replaces other offers.</p><button className="btn alt sm" disabled={Number(rewardInput)<reward.minRedeem||Number(rewardInput)>Math.min(reward.points,reward.maxRedeem)||!Number.isInteger(Number(rewardInput))} onClick={()=>{s.applyCoupon(null);setRewardPoints(Number(rewardInput));}}>Apply points</button></>:reward.redemptionEnabled&&!reward.verified?<Link className="link" to="/account">Verify your mobile number to redeem</Link>:null}</div>}
            {!CONNECTED&&!s.member && (
              <Link to="/account#one" className="opt" style={{ textDecoration: 'none' }}>
                <Icon name="crown" style={{ color: 'var(--acc)' }} />
                <span className="g">
                  <b>Free delivery with Swad One</b>
                  <div className="m">{inr(MEMBERSHIP_PRICE)} for 3 months</div>
                </span>
              </Link>
            )}
          </section>

          <section className="card payment-card">
            <SectionHeading title="Pay with" icon="wallet"/>
            {CONNECTED&&<label className={`opt${payment==='online'?' on':''}`}><input type="radio" name="pay" checked={payment==='online'} disabled={mode==='schedule'||!onlineAvailable||placing||!!pendingPayment} style={{width:'auto'}} onChange={()=>{setPayment('online');setPlaceError('');}}/><span className="g"><b>Online payment</b><span className="m" style={{display:'block'}}>{onlineAvailable?(integrations?.paymentMode==='test'?'Razorpay test mode · no real payment':'Pay securely through Razorpay · UPI, card or supported methods'):'Secure online checkout unavailable'}</span></span></label>}
            {(CONNECTED?['Pay on delivery']:['UPI', 'Cards', 'Wallet', 'Pay on delivery']).map((g) => (
              <fieldset className="payment-group" key={g}>
                <legend className="lab">
                  {g}
                </legend>
                {PAYMENT_METHODS.filter((p) => p.group === g).map((p) => (
                  <label key={p.id} className={`opt${payment === p.id ? ' on' : ''}`}>
                    <input type="radio" name="pay" checked={payment === p.id} onChange={() => {setPayment(p.id);setPlaceError('');}} style={{ width: 'auto' }} />
                    <span className="g">
                      {p.label}
                      {p.id === 'wallet' && <span className="m"> · balance {inr(s.wallet)}</span>}
                    </span>
                  </label>
                ))}
              </fieldset>
            ))}
            {CONNECTED&&<Link className="btn alt sm" to="/account/services/payments">Payment history and status</Link>}
            <p className="demo-payment-note"><Icon name="shield"/> {CONNECTED?(integrations?.payments?'Online payments are verified by the server. Use payment history if checkout closes before confirmation.':'Pay on delivery is available; online payment requires provider configuration.'):'Payment methods are simulated. No bank or UPI app opens and no real payment is charged.'}</p>
          </section>
          <section className="card" id="bill-details">
            <SectionHeading title="Bill details" icon="wallet" description={CONNECTED&&!validQuote?"Estimate — waiting for server confirmation":undefined}/>
            {!bill.deliveryWaived && toFree > 0 && (
              <div className="vegbar" style={{ borderColor: 'var(--acc)', background: 'color-mix(in srgb, var(--acc) 10%, var(--panel))' }}>
                Add {inr(toFree)} more for free delivery
              </div>
            )}
            <div className="billrow">
              <span>Item total</span>
              <span>{inr(bill.items)}</span>
            </div>
            <div className="billrow">
              <span>Delivery fee</span>
              <span>
                {bill.deliveryWaived ? (
                  <>
                    <span className="strike">{inr(bill.delivery)}</span>
                    <span className="free">FREE</span>
                  </>
                ) : (
                  inr(bill.delivery)
                )}
              </span>
            </div>
            <div className="billrow">
              <span>Platform fee</span>
              <span>{inr(bill.platform)}</span>
            </div>
            <div className="billrow">
              <span>Packaging (by kitchen)</span>
              <span>{inr(bill.packaging)}</span>
            </div>
            <div className="billrow">
              <span>GST on food</span>
              <span>{inr(bill.gst)}</span>
            </div>
            {bill.discount > 0 && (
              <div className="billrow free">
                <span>{bill.rewardPoints?'Reward point discount':'Offer discount'}</span>
                <span>− {inr(bill.discount)}</span>
              </div>
            )}
            {bill.tip > 0 && (
              <div className="billrow">
                <span>Delivery partner tip</span>
                <span>{inr(bill.tip)}</span>
              </div>
            )}
            {!CONNECTED&&<label className="billrow donation-choice">
              <span className="choice-inline">
                <input type="checkbox" checked={s.donate} onChange={s.toggleDonate} style={{ width: 'auto', marginRight: '0.5rem' }} />
                Donate {inr(DONATION)} (demo)
              </span>
              <span>{bill.donation ? inr(bill.donation) : ''}</span>
            </label>}
            <div className="billrow total">
              <span>To pay</span>
              <span>{inr(bill.total)}</span>
            </div>
            {CONNECTED&&(!validQuote||quoteError)&&<p className={quoteError?'field-error':'m'} role={quoteError?'alert':'status'}>{quoteError||'Confirming prices with the backend…'} {quoteError&&<button className="link" onClick={()=>setQuoteVersion(v=>v+1)}>Retry quote</button>}</p>}
            {placeError&&<p className="field-error" role="alert">{placeError}</p>}
            {pendingPayment&&<div className="banner"><button className="btn alt" disabled={checkingPayment} onClick={()=>void recoverPayment()}>{checkingPayment?'Checking…':'Check payment status'}</button><p><Link to="/account/services/payments">Online payment history</Link></p></div>}
            <CheckoutAction total={bill.total} label={mode==='schedule'?(CONNECTED?'Save booking':'Schedule order'):payment==='online'?'Pay securely':t('placeOrder')} onPlace={place} disabled={!serviceable||placing||!!pendingPayment||(CONNECTED&&!validQuote)||(CONNECTED&&payment==='online'&&!onlineAvailable)}/>
            <p className="m checkout-cancel-note">
              {CONNECTED?'Cancel before the kitchen accepts. Review your address and confirmed bill before placing the order.':<>Free cancellation within 60 seconds. Review the {r.pureVeg ? '' : 'dish types and '}address before you pay.</>}
            </p>
          </section>
        </aside>
      </div>

      {couponsOpen && (
        <Modal title="Apply a coupon" onClose={() => setCouponsOpen(false)} closeLabel="Close">
          <form
            className="searchrow coupon-form"
            onSubmit={(e) => {
              e.preventDefault();
              apply(code);
            }}
          >
            <input placeholder="Enter coupon code" aria-label="Coupon code" value={code} onChange={(e) => {setCode(e.target.value);setCouponError('');}} style={{ borderRadius: '999rem' }} />
            <button className="btn">Apply</button>
          </form>
          {couponError&&<p className="field-error" role="alert">{couponError}</p>}
          {CONNECTED&&<>{offerLoading&&<p role="status">Checking offers for this cart…</p>}{offerError&&<p role="alert" className="field-error">{offerError}</p>}{!offerLoading&&!offerError&&!available.length&&<p className="m">No matching listed coupons. You can enter a code manually.</p>}{available.map(c=><div className="opt" key={c.code} style={{cursor:'default'}}><span className="g"><b>{c.code}</b><div>{c.label}</div><div className="m">Save {inr(c.saving)} · Rechecked at checkout</div></span><button className="btn sm" onClick={()=>apply(c.code)}>Apply</button></div>)}</>}
          {!CONNECTED&&coupons.map((c) => {
            const ok = c.apply(items, isFirstOrder(s)) > 0;
            return (
              <div key={c.code} className="opt" style={{ cursor: 'default', opacity: ok ? 1 : 0.6 }}>
                <span className="g">
                  <b className="coupon" style={{ display: 'inline-block', padding: '0.125rem 0.625rem', marginBottom: '0.375rem' }}>
                    {c.code}
                  </b>
                  <div>
                    <b>{c.title}</b>
                  </div>
                  <div className="m">{c.detail}</div>
                </span>
                <button className="btn sm" disabled={!ok} onClick={() => apply(c.code)}>
                  Apply
                </button>
              </div>
            );
          })}
        </Modal>
      )}
      {addrOpen && <LocationModal onClose={() => setAddrOpen(false)} />}
    </div>
  );
}
