package com.swadconnect.rider;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.location.*;
import android.os.*;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import org.json.JSONObject;
import java.net.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

/** In-memory GPS only. A delivery-scoped capability, never an account token, authorizes uploads. */
public final class SwadTrackingService extends Service implements LocationListener {
    private static final String CHANNEL="swad_active_delivery";
    private static final ExecutorService NETWORK=Executors.newSingleThreadExecutor();
    private static volatile long visibleOrder=0, lastSent=0;
    private static volatile String message="Not sharing";
    private static final long MAX_AGE=30000;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private LocationManager manager;
    private Location latest;
    private String endpoint,credential,share;
    private long order,expiry,lastAttempt,nextAttempt,version,lastObserved;
    private int failures;
    private boolean sending,started;
    static JSObject status(){
        JSObject o=new JSObject();o.put("active",visibleOrder>0);o.put("orderId",visibleOrder);
        o.put("lastSent",lastSent);o.put("message",message);return o;
    }
    static boolean validEndpoint(Context c,String value) {
        try {
            URI u=new URI(value);
            boolean debug=(c.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE)!=0;
            boolean local=debug && "http".equals(u.getScheme()) && ("10.0.2.2".equals(u.getHost()) || "127.0.0.1".equals(u.getHost()) || "localhost".equals(u.getHost()));
            return ("https".equals(u.getScheme())||local) && u.getHost()!=null && u.getUserInfo()==null && u.getQuery()==null && u.getFragment()==null && "/api/v1".equals(u.getPath());
        }catch(Exception ignored){return false;}
    }
    @Override public IBinder onBind(Intent intent){return null;}
    @Override public int onStartCommand(Intent intent,int flags,int startId) {
        if(intent==null || "STOP".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        if(started)finishSession();
        endpoint=intent.getStringExtra("endpoint");credential=intent.getStringExtra("credential");share=intent.getStringExtra("share");
        order=intent.getLongExtra("order",0);expiry=intent.getLongExtra("expiry",0);
        if(!validEndpoint(this,endpoint)||credential==null||share==null||order<=0||expiry<=System.currentTimeMillis()){stopSelf();return START_NOT_STICKY;}
        try {
            NotificationManager nm=getSystemService(NotificationManager.class);
            if(Build.VERSION.SDK_INT>=26){
                nm.createNotificationChannel(new NotificationChannel(CHANNEL,"Active delivery location",NotificationManager.IMPORTANCE_LOW));
                if(nm.getNotificationChannel(CHANNEL).getImportance()==NotificationManager.IMPORTANCE_NONE)
                    throw new IllegalStateException("Tracking notification channel disabled");
            }
            PendingIntent stop=PendingIntent.getService(this,1,new Intent(this,SwadTrackingService.class).setAction("STOP"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
            PendingIntent open=PendingIntent.getActivity(this,2,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
            Notification.Builder builder=Build.VERSION.SDK_INT>=26?new Notification.Builder(this,CHANNEL):new Notification.Builder(this);
            Notification notification=builder.setSmallIcon(android.R.drawable.ic_menu_mylocation).setContentTitle("Delivery location sharing")
                .setContentText("Sharing only during your active delivery").setOngoing(true).setContentIntent(open)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel,"Stop sharing",stop).build();
            if(Build.VERSION.SDK_INT>=29)startForeground(71,notification,ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION);
            else startForeground(71,notification);
            started=true;visibleOrder=order;lastSent=0;lastObserved=0;failures=0;sending=false;nextAttempt=0;lastAttempt=0;message="Waiting for GPS";
            manager=(LocationManager)getSystemService(LOCATION_SERVICE);
            boolean requested=false;
            if(ContextCompat.checkSelfPermission(this,Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED && manager.isProviderEnabled(LocationManager.GPS_PROVIDER)){
                manager.requestLocationUpdates(LocationManager.GPS_PROVIDER,5000,0,this,Looper.getMainLooper());requested=true;
            }
            if(manager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)){
                manager.requestLocationUpdates(LocationManager.NETWORK_PROVIDER,10000,0,this,Looper.getMainLooper());requested=true;
            }
            if(!requested){message="Turn on device location and start sharing again";stopSelf();}
            else handler.post(tick);
        }catch(Exception ignored){message="GPS service could not start";stopSelf();}
        return START_NOT_STICKY;
    }
    @Override public void onLocationChanged(Location fix){
        if(fix.hasAccuracy() && fix.getAccuracy()<=5000 && (latest==null||fix.getTime()>latest.getTime()))latest=new Location(fix);
    }
    @Override public void onProviderEnabled(String provider){}
    @Override public void onProviderDisabled(String provider){message="GPS unavailable";}
    @Override public void onStatusChanged(String provider,int status,Bundle extras){}
    private final Runnable tick=new Runnable(){public void run(){
        long t=System.currentTimeMillis();
        if(!started)return;
        if(t>=expiry){message="Sharing expired";stopSelf();return;}
        if(!androidx.core.app.NotificationManagerCompat.from(SwadTrackingService.this).areNotificationsEnabled()){
            message="Tracking notifications disabled";stopSelf();return;
        }
        if(!sending&&latest!=null&&latest.getTime()>lastObserved&&latest.getTime()>=t-MAX_AGE&&latest.getTime()<=t+15000&&t>=nextAttempt&&t-lastAttempt>=10000){
            final Location fix=new Location(latest);final String url=endpoint,token=credential,id=share;final long oid=order,v=version;
            sending=true;lastAttempt=t;
            NETWORK.execute(()->{
                int code=0;
                try {
                    JSONObject packet=new JSONObject().put("order_id",oid).put("share_id",id).put("lat",fix.getLatitude()).put("lng",fix.getLongitude()).put("accuracy",fix.getAccuracy()).put("observed_at",fix.getTime());
                    code=post(url+"/tracking/native/sample",token,packet);
                }catch(Exception ignored){}
                final int result=code;
                handler.post(()->{
                    if(!started||v!=version)return;sending=false;
                    if(result==401||result==403||result==404||result==409){message="Delivery or sharing session ended";stopSelf();return;}
                    if(result>=200&&result<300){lastObserved=fix.getTime();lastSent=System.currentTimeMillis();message="Sharing active";failures=0;nextAttempt=0;}
                    else if(result==422){lastObserved=fix.getTime();message="Waiting for a fresh GPS fix";}
                    else{message="Connection interrupted; waiting to reconnect";failures=Math.min(failures+1,5);nextAttempt=System.currentTimeMillis()+Math.min(60000,2000L<<failures);}
                });
            });
        }
        handler.postDelayed(this,3000);
    }};
    private static int post(String url,String token,JSONObject body)throws Exception {
        HttpURLConnection conn=(HttpURLConnection)new URL(url).openConnection();
        try{
            conn.setInstanceFollowRedirects(false);conn.setConnectTimeout(8000);conn.setReadTimeout(8000);conn.setRequestMethod("POST");
            conn.setRequestProperty("Authorization","Bearer "+token);conn.setRequestProperty("Content-Type","application/json");conn.setDoOutput(true);
            try(OutputStream out=conn.getOutputStream()){out.write(body.toString().getBytes(StandardCharsets.UTF_8));}
            return conn.getResponseCode();
        }finally{conn.disconnect();}
    }
    private void finishSession(){
        version++;started=false;handler.removeCallbacks(tick);
        if(manager!=null)try{manager.removeUpdates(this);}catch(Exception ignored){}
        latest=null;visibleOrder=0;lastSent=0;final String url=endpoint,token=credential;credential=null;share=null;
        if(url!=null&&token!=null)NETWORK.execute(()->{try{post(url+"/tracking/native/stop",token,new JSONObject());}catch(Exception ignored){}});
    }
    @Override public void onDestroy(){finishSession();stopForeground(true);super.onDestroy();}
    @Override public void onTaskRemoved(Intent rootIntent){stopSelf();super.onTaskRemoved(rootIntent);}
}
