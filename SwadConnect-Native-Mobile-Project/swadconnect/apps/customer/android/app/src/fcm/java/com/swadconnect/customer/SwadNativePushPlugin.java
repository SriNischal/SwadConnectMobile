package com.swadconnect.customer;
import android.Manifest;
import android.os.Build;
import android.app.NotificationManager;
import android.app.NotificationChannel;
import androidx.core.app.NotificationManagerCompat;
import com.getcapacitor.*;
import com.getcapacitor.annotation.*;
import com.google.firebase.messaging.FirebaseMessaging;

@CapacitorPlugin(name="SwadNativePush", permissions={@Permission(alias="notifications", strings={Manifest.permission.POST_NOTIFICATIONS})})
public class SwadNativePushPlugin extends Plugin {
    @PluginMethod public void getToken(PluginCall call) {
        if (Build.VERSION.SDK_INT >= 33 && getPermissionState("notifications") != PermissionState.GRANTED) {
            if (!call.getBoolean("prompt",false)) { call.reject("Notification permission not granted"); return; }
            requestPermissionForAlias("notifications",call,"notificationPermission"); return;
        }
        register(call);
    }
    @PermissionCallback private void notificationPermission(PluginCall call) {
        if (getPermissionState("notifications") != PermissionState.GRANTED) { call.reject("Notification permission denied"); return; }
        register(call);
    }
    private void register(PluginCall call) {
        if (!NotificationManagerCompat.from(getContext()).areNotificationsEnabled()) { call.reject("Enable notifications in Android settings."); return; }
        if (Build.VERSION.SDK_INT>=26) getContext().getSystemService(NotificationManager.class).createNotificationChannel(new NotificationChannel("swad_updates","SwadConnect updates",NotificationManager.IMPORTANCE_DEFAULT));
        FirebaseMessaging.getInstance().getToken().addOnCompleteListener(task -> {
            if (!task.isSuccessful() || task.getResult()==null) { call.reject("Firebase registration failed"); return; }
            JSObject result=new JSObject();result.put("token",task.getResult());call.resolve(result);
        });
    }
    @PluginMethod public void deleteToken(PluginCall call) {
        FirebaseMessaging.getInstance().deleteToken().addOnCompleteListener(task -> {
            if (task.isSuccessful()) call.resolve(); else call.reject("Unable to delete Firebase registration");
        });
    }
}
