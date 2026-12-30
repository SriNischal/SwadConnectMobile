"""Offline mobile checkout browser smoke. No real provider, ticket or network access."""
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

PAGE=Path(__file__).resolve().parents[1]/"backend/app/connected/mobile_checkout.html"
BASE="https://payment-fixture.invalid/api/v1/payments/"
TICKET="a"*43
FAKE_SCRIPT="""window.Razorpay=class{
 constructor(options){this.options=options;}
 open(){this.options.handler({razorpay_order_id:'order_fixture',razorpay_payment_id:'pay_fixture',razorpay_signature:'fixture'});}
};"""

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--chromium")
    args=parser.parse_args()
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=args.chromium,args=["--no-sandbox"])
        for width in (320,390,768,1440):
            page=browser.new_page(viewport={"width":width,"height":800})
            errors=[]
            page.on("pageerror",lambda exc:errors.append(str(exc)))
            page.route("**/*",lambda r:r.abort())
            page.route(BASE+"mobile-checkout",lambda r:r.fulfill(content_type="text/html",body=PAGE.read_text()))
            def config(r):
                assert r.request.post_data_json=={"ticket":TICKET}
                r.fulfill(json={"status":"pending","canCheckout":True,"keyId":"rzp_test_fixture","gatewayOrderId":"order_fixture","currency":"INR","amount":23900,"providerMode":"test"})
            def verify(r):
                assert r.request.post_data_json=={"ticket":TICKET,"razorpay_order_id":"order_fixture","razorpay_payment_id":"pay_fixture","razorpay_signature":"fixture"}
                r.fulfill(json={"status":"completed"})
            page.route(BASE+"mobile-config",config)
            page.route(BASE+"mobile-verify",verify)
            page.route("https://checkout.razorpay.com/v1/checkout.js",lambda r:r.fulfill(content_type="application/javascript",body=FAKE_SCRIPT))
            page.goto(BASE+"mobile-checkout#"+TICKET)
            expect(page.get_by_text("Test payment — no real charge")).to_be_visible()
            expect(page.get_by_text("₹239.00")).to_be_visible()
            assert page.evaluate("location.hash")==""  # remove ticket before third-party script
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            page.get_by_role("button",name="Continue to Razorpay").click()
            expect(page.get_by_text("Payment confirmed.",exact=False)).to_be_visible()
            assert not errors,errors
            page.close()
            print(f"Hosted checkout {width}px PASS",flush=True)
        browser.close()

if __name__=="__main__":main()
