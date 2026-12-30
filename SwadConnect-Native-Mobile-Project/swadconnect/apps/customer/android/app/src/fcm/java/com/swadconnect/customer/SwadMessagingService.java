package com.swadconnect.customer;
import android.app.NotificationManager;
import android.app.NotificationChannel;
import android.app.PendingIntent;
import android.content.Intent;
import android.os.Build;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;
public class SwadMessagingService extends FirebaseMessagingService {
    @Override public void onMessageReceived(RemoteMessage message) {
        if (!NotificationManagerCompat.from(this).areNotificationsEnabled()) return;
        if (Build.VERSION.SDK_INT>=26) getSystemService(NotificationManager.class).createNotificationChannel(new NotificationChannel("swad_updates","SwadConnect updates",NotificationManager.IMPORTANCE_DEFAULT));
        Intent intent=getPackageManager().getLaunchIntentForPackage(getPackageName());
        if(intent==null)return;
        PendingIntent open=PendingIntent.getActivity(this,0,intent,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        NotificationCompat.Builder alert=new NotificationCompat.Builder(this,"swad_updates").setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("SwadConnect").setContentText("You have a new update. Open your app to view it.").setAutoCancel(true).setContentIntent(open);
        try { NotificationManagerCompat.from(this).notify((int)(System.currentTimeMillis()%Integer.MAX_VALUE),alert.build()); } catch(SecurityException ignored) {}
    }
}
