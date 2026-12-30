"""Connected browser smoke for all four built frontends. Only disposable fixture accounts."""
import json,os
from playwright.sync_api import sync_playwright,expect

results=[]
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None,headless=True,args=["--no-sandbox"])
    for role,port in (("customer",5184),("partner",5182),("rider",5183),("admin",5181)):
        page=browser.new_page(viewport={"width":390,"height":900})
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(f"http://localhost:{port}/",wait_until="domcontentloaded")
        page.get_by_label("Email address",exact=True).fill(role+"@swad.local")
        page.get_by_label("Password",exact=True).fill(os.environ["SWAD_BROWSER_FIXTURE_PASSWORD"])
        page.get_by_role("button",name="Sign in",exact=True).click()
        expect(page.get_by_role("button",name="Account security",exact=True)).to_be_visible(timeout=30000)
        if role=="admin":
            page.goto(f"http://localhost:{port}/tools/zones",wait_until="domcontentloaded")
            expect(page.get_by_role("heading",name="Configured zones")).to_be_visible(timeout=20000)
        for width in (320,390,768,1440):
            page.set_viewport_size({"width":width,"height":900});page.wait_for_timeout(150)
            assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 2"),f"{role} overflow at {width}"
        assert not errors,errors
        results.append({"role":role,"widths":[320,390,768,1440],"status":"PASS"})
        page.close()
    browser.close()
print(json.dumps(results,indent=2))
