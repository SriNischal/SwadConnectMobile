package com.swadconnect.customer;

import android.content.Intent;
import android.net.Uri;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

@CapacitorPlugin(name = "SwadPaymentBrowser")
public class PaymentBrowserPlugin extends Plugin {
    @PluginMethod
    public void open(PluginCall call) {
        String value = call.getString("url");
        if (value == null) { call.reject("Missing checkout URL"); return; }
        Uri uri = Uri.parse(value);
        if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getUserInfo() != null
            || !"/api/v1/payments/mobile-checkout".equals(uri.getPath()) || uri.getQuery() != null
            || uri.getFragment() == null || !uri.getFragment().matches("[A-Za-z0-9_-]{43}")) {
            call.reject("Invalid secure checkout URL"); return;
        }
        try {
            getActivity().startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
            call.resolve();
        } catch (Exception e) { call.reject("Unable to open a secure browser"); }
    }
}
