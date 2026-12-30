package com.swadconnect.rider;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import androidx.core.content.ContextCompat;
import com.getcapacitor.*;
import com.getcapacitor.annotation.*;

@CapacitorPlugin(name="SwadBackgroundTracking",permissions={
    @Permission(alias="gps",strings={Manifest.permission.ACCESS_FINE_LOCATION,Manifest.permission.ACCESS_COARSE_LOCATION}),
    @Permission(alias="notification",strings={Manifest.permission.POST_NOTIFICATIONS})
})
public class SwadBackgroundTrackingPlugin extends Plugin {
    private boolean gps() {
        return ContextCompat.checkSelfPermission(getContext(),Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED
            || ContextCompat.checkSelfPermission(getContext(),Manifest.permission.ACCESS_COARSE_LOCATION)==PackageManager.PERMISSION_GRANTED;
    }
    @PluginMethod public void prepare(PluginCall call) {
        if(!gps()) requestPermissionForAlias("gps",call,"gpsResult");
        else gpsResult(call);
    }
    @PermissionCallback private void gpsResult(PluginCall call) {
        if(!gps()){call.reject("GPS permission is required.");return;}
        if(Build.VERSION.SDK_INT>=33 && getPermissionState("notification")!=PermissionState.GRANTED)
            requestPermissionForAlias("notification",call,"notificationResult");
        else notificationResult(call);
    }
    @PermissionCallback private void notificationResult(PluginCall call) {
        if(Build.VERSION.SDK_INT>=33 && getPermissionState("notification")!=PermissionState.GRANTED){
            call.reject("Allow notifications so the active location-sharing indicator remains visible.");return;
        }
        if(!androidx.core.app.NotificationManagerCompat.from(getContext()).areNotificationsEnabled()){
            call.reject("Enable rider notifications before sharing in the background.");return;
        }
        call.resolve();
    }
    @PluginMethod public void start(PluginCall call) {
        try {
            if(!gps() || !androidx.core.app.NotificationManagerCompat.from(getContext()).areNotificationsEnabled())
                throw new IllegalStateException();
            String endpoint=call.getString("endpoint"), credential=call.getString("credential"), share=call.getString("shareId");
            long order=call.getData().optLong("orderId",0L), expiry=call.getData().optLong("expiresAt",0L);
            if(!SwadTrackingService.validEndpoint(getContext(),endpoint) || credential==null || credential.length()<32 || share==null || order<=0 || expiry<=System.currentTimeMillis())
                throw new IllegalArgumentException();
            Intent intent=new Intent(getContext(),SwadTrackingService.class).putExtra("endpoint",endpoint)
                .putExtra("credential",credential).putExtra("share",share).putExtra("order",order).putExtra("expiry",expiry);
            // Invoked only from an explicit visible UI action; never from a boot/background receiver.
            ContextCompat.startForegroundService(getContext(),intent);
            call.resolve();
        } catch(Exception ignored){call.reject("Unable to start background GPS. Open the rider app, enable location and notifications, and retry.");}
    }
    @PluginMethod public void stop(PluginCall call) {
        getContext().stopService(new Intent(getContext(),SwadTrackingService.class));call.resolve();
    }
    @PluginMethod public void status(PluginCall call) {call.resolve(SwadTrackingService.status());}
}
