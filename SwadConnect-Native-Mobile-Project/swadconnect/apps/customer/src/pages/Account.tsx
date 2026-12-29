import { CONNECTED, connected } from '../services/connected';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChipTabs, DisplaySettings, Empty, Switch, useToast, useServerPage, ServerPageControls } from '@swad/ui';
import { inr } from '@swad/shared';
import { RESTAURANTS } from '../data/catalog';
import { MEMBERSHIP_PRICE } from '../data/content';
import { useCustomer } from '../store/useCustomerStore';
import { LANGS } from '../lib/i18n';
import { Icon } from '../components/Icon';
import { MiniCard } from '../components/RestaurantCard';
import { SuggestedFoodCard } from '../components/SuggestedFoodCard';
import { favouriteDishKey, restaurantsForLocation } from '../lib/nearby';
import type {Restaurant,Dish} from '../types';
import { locationLabel, knownLocation } from '../data/locations';
import { LocationModal } from '../components/LocationModal';
import { SectionHeading, CustomerEmpty } from '../components/CustomerUI';

export default function Account() {
  const s = useCustomer();
  const toast = useToast();
  const [addr, setAddr] = useState(false);
  const [display,setDisplay]=useState(false);
  const [favTab,setFavTab]=useState<"restaurants"|"dishes">(()=>!s.favourites.length&&s.favouriteDishes.length?"dishes":"restaurants");
  const nearby=restaurantsForLocation(s.deliveryLocation);
  const location=knownLocation(s.deliveryLocation);
  const favPage=useServerPage<{restaurant:Restaurant;dish:Dish|null;available:boolean}>(connected,'/customer/favourites/page',{kind:favTab,city:location.city,area:location.area,lat:location.coordinates?.lat,lng:location.coordinates?.lng,limit:12},CONNECTED);
  useEffect(()=>{
    if(!CONNECTED)return;
    const current=new Map(RESTAURANTS.filter(r=>r.id===s.cart.restaurantId).map(r=>[r.id,r]));
    for(const x of favPage.items){
      const prev=current.get(x.restaurant.id)??x.restaurant;
      current.set(prev.id,x.dish&&!prev.menu.some(d=>d.id===x.dish?.id)?{...prev,menu:[...prev.menu,x.dish]}:prev);
    }
    RESTAURANTS.splice(0,RESTAURANTS.length,...current.values());
  },[favPage.items,s.cart.restaurantId]);
  const availableIds=new Set(CONNECTED?favPage.items.filter(x=>x.available).map(x=>x.restaurant.id):nearby.map(r=>r.id));
  const dishAvailable=(r:Restaurant,d:Dish)=>CONNECTED?!!favPage.items.find(x=>x.restaurant.id===r.id&&x.dish?.id===d.id&&x.available):availableIds.has(r.id);
  const favs = CONNECTED?favPage.items.filter(x=>!x.dish).map(x=>x.restaurant): RESTAURANTS.filter((r) => s.favourites.includes(r.id));
  const favDishes=CONNECTED?favPage.items.flatMap(x=>x.dish?[{r:x.restaurant,d:x.dish}]:[]):RESTAURANTS.flatMap(r=>r.menu.filter(d=>s.favouriteDishes.includes(favouriteDishKey(r.id,d.id))).map(d=>({r,d})));
  const orders = s.orders.filter((o) => !o.cancelled);
  const saved = orders.reduce((a, o) => a + o.bill.discount + (o.bill.deliveryWaived ? o.bill.delivery : 0), 0);

  return (
    <div className="account-page">
      <div className="card account-profile premium-profile">
        <div className="avatar profile-avatar">
          {s.name.charAt(0)}
        </div>
        <div className="profile-copy">
          <h1 className="page-title">{s.name}</h1>
          <div className="m">
            {s.phone || (CONNECTED?'Customer account':'Demo account')} · {s.member ? 'Swad One member' : 'Free account'}
          </div>
        </div>
        <div className="profile-stats"><div><b>{CONNECTED?s.accountSummary?.orders??0:orders.length}</b><span>Orders</span></div><div><b>{inr(CONNECTED?s.accountSummary?.savings??0:saved)}</b><span>Savings</span></div></div>
      </div>

      <nav className="account-quicklinks" aria-label="Account shortcuts"><a href="#favourites"><Icon name="heart"/> Favourites</a><a href="#addresses"><Icon name="bookmark"/> Addresses</a><Link to="/orders"><Icon name="bag"/> Orders</Link><Link to="/help"><Icon name="help"/> Help</Link></nav>
      <Link className="sc-feature-tile" to="/account/services"><span className="sc-feature-icon"><Icon name="sliders" size={24}/></span><span className="sc-feature-tile-copy"><strong>More services</strong><span>Payments, order planning, receipts, refunds and account preferences</span></span><Icon name="chevronR"/></Link>
      {CONNECTED&&<nav className="account-quicklinks" aria-label="Account services"><Link to="/account/services/security"><Icon name="shield"/> Security & privacy</Link><Link to="/account/services/receipts"><Icon name="bag"/> Order summaries</Link><Link to="/account/services/refunds"><Icon name="repeat"/> Refund status</Link></nav>}
      <section className="card favourites-card" id="favourites">
        <SectionHeading title="My favourites" icon="heart"/>
        <ChipTabs value={favTab} onChange={setFavTab} options={[{value:'restaurants',label:'Restaurants',count:CONNECTED?s.favourites.length:favs.length},{value:'dishes',label:'Dishes',count:CONNECTED?s.favouriteDishes.length:favDishes.length}]}/>
        {CONNECTED&&favPage.controls.loading&&!favPage.items.length?<p role="status">Loading favourites…</p>:favTab==='restaurants'?(favs.length?<div className="food-grid">{favs.map(r=><MiniCard key={r.id} r={r} note={r.city} available={availableIds.has(r.id)}/>)}</div>:<CustomerEmpty icon="heart" title="Save your favourite restaurants" description="Tap a restaurant’s heart to keep it here." action={<Link to="/" className="btn alt">Browse restaurants</Link>}/>):(favDishes.length?<div className="food-grid">{favDishes.map(({r,d})=><SuggestedFoodCard key={favouriteDishKey(r.id,d.id)} dish={d} restaurant={r} protein={d.protein!=null} available={dishAvailable(r,d)}/>)}</div>:<CustomerEmpty icon="heart" title="Save dishes you love" description="Tap the heart on a dish to add it here." action={<Link to="/" className="btn alt">Explore food</Link>}/>)}
        {CONNECTED&&<ServerPageControls page={favPage.controls} count={favPage.items.length} noun="favourites"/>}
      </section>

      <div className="split" >
        <section className="card" id="addresses">
          <SectionHeading title="Saved addresses" icon="bookmark" actions={<button className="link" onClick={()=>setAddr(true)}><Icon name="plus"/> Add</button>}/>
          {!s.addresses.length&&<Empty>No saved addresses. Add one to order food.</Empty>}
          {s.addresses.map((a) => (
            <div key={a.id} className={`address-card${s.addressId===a.id?" selected":""}`}>
              <Icon name={a.label === 'Work' ? 'briefcase' : a.label === 'Home' ? 'home' : 'pin'} />
              <div className="g">
                <b>{a.label}</b>
                <div className="m">
                  {a.line}, {locationLabel(a)}
                </div>
              </div>
              <div className="seg address-actions">
                {s.addressId===a.id?<span className="tag" style={{color:'var(--ok)'}}><Icon name="check"/> Selected</span>:<button className="btn alt sm" onClick={()=>{s.selectAddress(a.id);toast('Delivery address selected');}}>Deliver here</button>}
                <button className="link" style={{color:'var(--bad)'}} aria-label={`Remove ${a.label} address`} onClick={()=>s.removeAddress(a.id)}>Remove</button>
              </div>
            </div>
          ))}
        </section>

        <section className="card" id="preferences">
          <SectionHeading title="Preferences" icon="sliders"/>
          <div className="row"><span className="g"><b>Display size</b><div className="m">Adjust text and controls</div></span><button className="btn alt" onClick={()=>setDisplay(true)}>Adjust</button></div>
          <div className="row">
            <span className="g">
              <b>Veg mode</b>
              <div className="m">Hide non-veg and egg dishes everywhere</div>
            </span>
            <Switch checked={s.vegMode} label="Veg mode" onChange={s.toggleVegMode} />
          </div>
          <div className="row">
            <span className="g">
              <b>Dark theme</b>
            </span>
            <Switch checked={s.theme === 'dark'} label="Dark theme" onChange={s.toggleTheme} />
          </div>
          <div className="row">
            <span className="g">
              <b>Language</b>
            </span>
            <select aria-label="Language" value={s.lang} onChange={(e) => s.setLang(e.target.value as typeof s.lang)} style={{ width: 'auto' }}>
              {LANGS.map(([k, l]) => (
                <option key={k} value={k}>
                  {l}
                </option>
              ))}
            </select>
          </div>
        </section>
      </div>

      <div className="split account-benefits">
        <section className="card membership-card" id="one">
          <div className="head">
            <SectionHeading title="Swad One" icon="crown"/>
            {s.member && <span className="tag" style={{ color: 'var(--ok)' }}>Active</span>}
          </div>
          <ul className="m" style={{ lineHeight: 1.9, paddingLeft: '1.125rem' }}>
            <li>Free delivery on orders above ₹149</li>
            <li>Up to 30% extra off at partner kitchens</li>
            <li>No surge fee in rain or late at night</li>
            <li>Priority support</li>
          </ul>
          {!s.member && (
            <button className="btn" disabled={CONNECTED} onClick={() => (s.joinMembership(), toast('Welcome to Swad One!'))}>
              Join for {inr(MEMBERSHIP_PRICE)} / 3 months
            </button>
          )}
        </section>

        <section className="card wallet-card">
          <SectionHeading title="Swad Money" icon="wallet"/>
          <div className="big" style={{ fontSize: '2.125rem' }}>
            {inr(s.wallet)}
          </div>
          <p className="m">{CONNECTED?'Wallet and membership payments require a payment gateway.':'Demo balance for refunds and checkout payments.'}</p>
          <div className="seg">
            {[100, 250, 500].map((n) => (
              <button key={n} className="chip" disabled={CONNECTED} onClick={() => (s.addMoney(n), toast(`${inr(n)} added (demo)`))}>
                + {inr(n)}
              </button>
            ))}
          </div>
        </section>
      </div>

      <section className="card">
        <SectionHeading title="Refer a friend" icon="gift"/>
        <p className="m">{CONNECTED?"Earn non-cash points with eligible referrals and delivered orders.":"They get 50% off their first order and you get ₹100 in Swad Money when they order."}</p>
        {CONNECTED?<Link className="btn alt" to="/account/services/rewards">Referral code & reward points</Link>:<div className="seg">
          <span className="coupon" style={{ fontWeight: 800 }}>
            {s.name.toUpperCase().slice(0, 6)}100
          </span>
          <button
            className="btn alt" disabled={CONNECTED}
            onClick={() => {
              navigator.clipboard?.writeText(`${s.name.toUpperCase().slice(0, 6)}100`).catch(() => {});
              toast('Referral code copied');
            }}
          >
            Copy code
          </button>
        </div>}
      </section>
      {display&&<DisplaySettings onClose={()=>setDisplay(false)}/>}
      {addr && <LocationModal startAdding onClose={() => setAddr(false)} />}
    </div>
  );
}
