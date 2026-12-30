package com.swadconnect.customer;
import com.getcapacitor.*;
import com.getcapacitor.annotation.CapacitorPlugin;
@CapacitorPlugin(name="SwadNativePush")
public class SwadNativePushPlugin extends Plugin {
    @PluginMethod public void getToken(PluginCall call) { call.reject("This build does not have Firebase configuration."); }
    @PluginMethod public void deleteToken(PluginCall call) { call.resolve(); }
}
