import { connected } from './connected';
import { Capacitor, registerPlugin } from '@capacitor/core';
import type { PaymentRecord } from '@swad/ui';

type GatewayResponse={razorpay_order_id:string;razorpay_payment_id:string;razorpay_signature:string};
type CheckoutOptions={key:string;amount:number;currency:string;order_id:string;name:string;description:string;handler:(r:GatewayResponse)=>void;modal:{ondismiss:()=>void}};
type CheckoutInstance={open:()=>void;on:(event:string,callback:()=>void)=>void};
type PaymentWindow=Window&{Razorpay?:new(o:CheckoutOptions)=>CheckoutInstance};
const browser=registerPlugin<{open(options:{url:string}):Promise<void>}>('SwadPaymentBrowser');
export class PaymentPendingError extends Error {
 constructor(readonly paymentId:string,message:string){super(message);this.name='PaymentPendingError';}
}
let loader:Promise<NonNullable<PaymentWindow['Razorpay']>>|undefined;
function loadCheckout(){
 const w=window as PaymentWindow;
 if(w.Razorpay)return Promise.resolve(w.Razorpay);
 if(!loader)loader=new Promise((resolve,reject)=>{
  const tag=document.createElement('script');tag.async=true;tag.src='https://checkout.razorpay.com/v1/checkout.js';
  const fail=()=>{clearTimeout(timer);tag.remove();loader=undefined;reject(new Error('Secure payment checkout could not load.'));};
  const timer=window.setTimeout(fail,15000);
  tag.onload=()=>{clearTimeout(timer);if(w.Razorpay)resolve(w.Razorpay);else fail();};tag.onerror=fail;document.head.append(tag);
 });
 return loader;
}
export async function checkPayment(paymentId:string){
 const p=await connected.request<PaymentRecord>('/customer/payments/'+encodeURIComponent(paymentId)+'/reconcile',{});
 return p;
}
export async function payOnline(checkout:Record<string,unknown>,mobileHosted=false):Promise<number>{
 const native=Capacitor.isNativePlatform();
 const external=native&&mobileHosted;
 // Never run live mobile payments inside a WebView lacking UPI deep-link support.
 const Razorpay=external?undefined:await loadCheckout();
 const p=await connected.request<PaymentRecord&{keyId:string}>('/customer/payments/intents',{...checkout,checkoutChannel:external?'native-browser':'web'});
 if(p.orderId&&p.status==='completed')return p.orderId;
 const pending=(message:string)=>new PaymentPendingError(p.id,message);
 if(!p.gatewayOrderId||p.status!=='pending')throw pending('Payment requires review. Check online payment history before trying again.');
 if(native&&!external&&p.providerMode==='live')throw pending('Live payments require secure browser configuration. Use the web app or contact support.');
 // Recover a capture even if a previous browser callback was lost.
 let existing:PaymentRecord;
 try{existing=await checkPayment(p.id);}catch{throw pending('Unable to check payment status. Do not pay again if money was debited.');}
 if(existing.orderId&&existing.status==='completed')return existing.orderId;
 if(existing.status!=='pending'||existing.canCheckout!==true)throw pending('Payment is still being verified or requires review. Check its status before trying again.');
 if(external){
  try{
   const session=await connected.request<PaymentRecord&{checkoutUrl?:string}>('/customer/payments/'+encodeURIComponent(p.id)+'/mobile-session',{});
   if(session.status==='completed'&&session.orderId)return session.orderId;
   if(!session.checkoutUrl)throw pending('Payment is being verified. Check payment status.');
   await browser.open({url:session.checkoutUrl});
  }catch(e){if(e instanceof PaymentPendingError)throw e;throw pending('Could not open secure checkout. Check payment status before retrying.');}
  throw pending('Complete payment in your browser, return here, and select Check payment status.');
 }
 return new Promise<number>((resolve,reject)=>{
  let verifying=false,settled=false;
  const settleError=(message:string)=>{if(!settled){settled=true;clearTimeout(timer);reject(pending(message));}};
  const timer=window.setTimeout(()=>settleError('Payment is taking longer than expected. Check payment status before retrying.'),5*60*1000);
  try{
   const instance=new Razorpay!({key:p.keyId,amount:p.amount,currency:p.currency,order_id:p.gatewayOrderId!,name:'SwadConnect',description:'Food order',
    handler:r=>{if(settled||verifying)return;verifying=true;void connected.request<PaymentRecord>('/customer/payments/'+p.id+'/verify',r).then(result=>{if(result.status==='completed'&&result.orderId){settled=true;clearTimeout(timer);resolve(result.orderId);}else settleError('Payment captured but order requires review. Do not pay again.');}).catch(()=>settleError('Payment not yet confirmed. Check payment history before paying again.'));},
    modal:{ondismiss:()=>{if(!verifying)settleError('Checkout closed. Check payment status if money was debited.');}}});
   // Failed attempts remain on the same Razorpay order so the provider may offer a retry.
   instance.open();
  }catch{settleError('Secure checkout could not open. Check payment status before trying again.');}
 });
}
