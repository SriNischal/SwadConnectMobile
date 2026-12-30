import UIKit
import Capacitor
import CoreLocation
import UserNotifications
#if canImport(FirebaseCore) && canImport(FirebaseMessaging)
import FirebaseCore
import FirebaseMessaging
#endif

@UIApplicationMain
class AppDelegate: UIResponder, UIApplicationDelegate, UNUserNotificationCenterDelegate {

    var window: UIWindow?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        // Override point for customization after application launch.
        #if canImport(FirebaseCore) && canImport(FirebaseMessaging)
        if Bundle.main.path(forResource: "GoogleService-Info", ofType: "plist") != nil { FirebaseApp.configure(); UNUserNotificationCenter.current().delegate = self }
        #endif
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        #if canImport(FirebaseCore) && canImport(FirebaseMessaging)
        if FirebaseApp.app() != nil { Messaging.messaging().apnsToken = deviceToken }
        #endif
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        if #available(iOS 14.0, *) { completionHandler([.banner,.sound]) }
        else { completionHandler([.alert,.sound]) }
    }
    func applicationWillResignActive(_ application: UIApplication) {
        // Sent when the application is about to move from active to inactive state. This can occur for certain types of temporary interruptions (such as an incoming phone call or SMS message) or when the user quits the application and it begins the transition to the background state.
        // Use this method to pause ongoing tasks, disable timers, and invalidate graphics rendering callbacks. Games should use this method to pause the game.
    }

    func applicationDidEnterBackground(_ application: UIApplication) {
        // Use this method to release shared resources, save user data, invalidate timers, and store enough application state information to restore your application to its current state in case it is terminated later.
        // If your application supports background execution, this method is called instead of applicationWillTerminate: when the user quits.
    }

    func applicationWillEnterForeground(_ application: UIApplication) {
        // Called as part of the transition from the background to the active state; here you can undo many of the changes made on entering the background.
    }

    func applicationDidBecomeActive(_ application: UIApplication) {
        // Restart any tasks that were paused (or not yet started) while the application was inactive. If the application was previously in the background, optionally refresh the user interface.
    }

    func applicationWillTerminate(_ application: UIApplication) {
        SwadDeliveryTracker.shared.stop()
        // Called when the application is about to terminate. Save data if appropriate. See also applicationDidEnterBackground:.
    }

    func application(_ app: UIApplication, open url: URL, options: [UIApplication.OpenURLOptionsKey: Any] = [:]) -> Bool {
        // Called when the app was launched with a url. Feel free to add additional processing here,
        // but if you want the App API to support tracking app url opens, make sure to keep this call
        return ApplicationDelegateProxy.shared.application(app, open: url, options: options)
    }

    func application(_ application: UIApplication, continue userActivity: NSUserActivity, restorationHandler: @escaping ([UIUserActivityRestoring]?) -> Void) -> Bool {
        // Called when the app was launched with an activity, including Universal Links.
        // Feel free to add additional processing here, but if you want the App API to support
        // tracking app url opens, make sure to keep this call
        return ApplicationDelegateProxy.shared.application(application, continue: userActivity, restorationHandler: restorationHandler)
    }

}

@objc(SwadBridgeViewController)
class SwadBridgeViewController: CAPBridgeViewController {
    override func capacitorDidLoad() { bridge?.registerPluginInstance(SwadNativePushPlugin()); bridge?.registerPluginInstance(SwadBackgroundTrackingPlugin()) }
}

@objc(SwadNativePushPlugin)
public class SwadNativePushPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SwadNativePushPlugin"
    public let jsName = "SwadNativePush"
    public let pluginMethods = [CAPPluginMethod(name:"getToken",returnType:CAPPluginReturnPromise),CAPPluginMethod(name:"deleteToken",returnType:CAPPluginReturnPromise)]
    @objc func getToken(_ call: CAPPluginCall) {
        #if canImport(FirebaseCore) && canImport(FirebaseMessaging)
        guard FirebaseApp.app() != nil else { call.reject("Firebase configuration missing."); return }
        let finish: (Bool) -> Void = { granted in
            guard granted else { call.reject("Notification permission denied or disabled."); return }
            DispatchQueue.main.async {
                UIApplication.shared.registerForRemoteNotifications()
                self.waitForAPNS(call,20)
            }
        }
        if call.getBool("prompt") == true {
            UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.badge,.sound]) { ok,_ in finish(ok) }
        } else {
            UNUserNotificationCenter.current().getNotificationSettings { settings in finish(settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional) }
        }
        #else
        call.reject("This iOS build does not include Firebase Messaging.")
        #endif
    }
    #if canImport(FirebaseCore) && canImport(FirebaseMessaging)
    private func waitForAPNS(_ call: CAPPluginCall,_ remaining: Int) {
        if Messaging.messaging().apnsToken != nil {
            Messaging.messaging().token { token,error in
                if let token=token,error == nil { call.resolve(["token":token]) }
                else { call.reject("Firebase registration failed.") }
            }
        } else if remaining > 0 {
            DispatchQueue.main.asyncAfter(deadline:.now()+0.5) { self.waitForAPNS(call,remaining-1) }
        } else { call.reject("APNs registration unavailable. Check push capability and provisioning.") }
    }
    #endif
    @objc func deleteToken(_ call: CAPPluginCall) {
        #if canImport(FirebaseCore) && canImport(FirebaseMessaging)
        if FirebaseApp.app() != nil {
            Messaging.messaging().deleteToken { error in if error == nil { call.resolve() } else { call.reject("Unable to delete Firebase registration.") } }
            return
        }
        #endif
        call.resolve()
    }
}

// Active-delivery tracking only. No session token, GPS history or automatic relaunch.
@objc(SwadBackgroundTrackingPlugin)
public class SwadBackgroundTrackingPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SwadBackgroundTrackingPlugin"
    public let jsName = "SwadBackgroundTracking"
    public let pluginMethods = ["prepare","start","stop","status"].map { CAPPluginMethod(name:$0,returnType:CAPPluginReturnPromise) }
    private let tracker = SwadDeliveryTracker.shared
    @objc func prepare(_ call: CAPPluginCall) { DispatchQueue.main.async { self.tracker.prepare(call) } }
    @objc func start(_ call: CAPPluginCall) { DispatchQueue.main.async { self.tracker.start(call) } }
    @objc func stop(_ call: CAPPluginCall) { DispatchQueue.main.async { self.tracker.stop(); call.resolve() } }
    @objc func status(_ call: CAPPluginCall) { DispatchQueue.main.async { call.resolve(self.tracker.status()) } }
}

private final class SwadNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
private final class SwadDeliveryTracker: NSObject, CLLocationManagerDelegate {
    static let shared = SwadDeliveryTracker()
    private let manager = CLLocationManager()
    private let session = URLSession(configuration:.ephemeral,delegate:SwadNoRedirect(),delegateQueue:nil)
    private var pendingPermission: CAPPluginCall?
    private var base: URL?
    private var credential: String?
    private var share = ""
    private var order = 0
    private var expires: Double = 0
    private var lastSent: Double = 0
    private var lastObserved: Double = 0
    private var lastAttempt: Double = 0
    private var retryAt: Double = 0
    private var failures = 0
    private var generation = 0
    private var inFlight = false
    private var message = "Not sharing"
    private var timer: Timer?
    private var latest: CLLocation?
    private override init() { super.init(); manager.delegate = self }
    private var millis: Double { Date().timeIntervalSince1970 * 1000 }
    private var allowed: Bool { let s=CLLocationManager.authorizationStatus(); return s == .authorizedWhenInUse || s == .authorizedAlways }
    func prepare(_ call: CAPPluginCall) {
        guard CLLocationManager.locationServicesEnabled() else { call.reject("Enable device location.");return }
        if allowed { call.resolve();return }
        guard CLLocationManager.authorizationStatus() == .notDetermined, pendingPermission == nil else { call.reject("Allow location in Settings.");return }
        pendingPermission=call;manager.requestWhenInUseAuthorization()
    }
    func locationManager(_ manager: CLLocationManager, didChangeAuthorization status: CLAuthorizationStatus) {
        if status == .notDetermined { return }
        if let call=pendingPermission { pendingPermission=nil; if allowed { call.resolve() } else { call.reject("Location permission denied.") } }
        if order>0 && !allowed { stop() }
    }
    func start(_ call: CAPPluginCall) {
        guard allowed,UIApplication.shared.applicationState == .active,
              let endpoint=call.getString("endpoint"),let url=URL(string:endpoint),url.scheme == "https",
              url.host != nil,url.user == nil,url.password == nil,url.query == nil,url.fragment == nil,url.path == "/api/v1",
              let token=call.getString("credential"),token.count>=32,
              let id=call.getString("shareId"),let oid=call.getInt("orderId"),oid>0,
              let expiry=call.getDouble("expiresAt"),expiry>millis else { call.reject("Background GPS needs a configured HTTPS backend and location permission.");return }
        stop()
        base=url;credential=token;share=id;order=oid;expires=expiry;message="Waiting for GPS"
        manager.desiredAccuracy=kCLLocationAccuracyBest;manager.distanceFilter=kCLDistanceFilterNone
        manager.activityType = .automotiveNavigation
        manager.allowsBackgroundLocationUpdates=true;manager.showsBackgroundLocationIndicator=true
        manager.pausesLocationUpdatesAutomatically=false;manager.startUpdatingLocation()
        timer=Timer.scheduledTimer(withTimeInterval:3,repeats:true){ [weak self] _ in self?.sendLatest() }
        call.resolve()
    }
    func status()->[String:Any] { ["active":order>0,"orderId":order,"lastSent":lastSent,"message":message] }
    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations:[CLLocation]) {
        if let fix=locations.last,fix.horizontalAccuracy>=0,fix.horizontalAccuracy<=5000 { latest=fix;sendLatest() }
    }
    func locationManager(_ manager: CLLocationManager, didFailWithError error:Error) {
        message="Waiting for GPS"
        if !allowed { stop() }
    }
    private func sendLatest() {
        guard order>0 else{return}
        if millis>=expires{stop();return}
        guard !inFlight,let fix=latest, let url=base,let token=credential else{return}
        let observed=fix.timestamp.timeIntervalSince1970*1000
        guard observed>lastObserved,observed>=millis-30000,observed<=millis+15000,millis-lastAttempt>=10000,millis>=retryAt else{return}
        let packet:[String:Any]=["order_id":order,"share_id":share,"lat":fix.coordinate.latitude,"lng":fix.coordinate.longitude,"accuracy":fix.horizontalAccuracy,"observed_at":Int64(observed)]
        let current=generation;lastAttempt=millis;inFlight=true
        post(url:url.appendingPathComponent("tracking").appendingPathComponent("native").appendingPathComponent("sample"),token:token,body:packet){ [weak self] code in
            DispatchQueue.main.async {
                guard let self=self,self.generation==current,self.order>0 else{return}
                self.inFlight=false
                if [401,403,404,409].contains(code){self.stop();return}
                if (200..<300).contains(code){self.lastObserved=observed;self.lastSent=self.millis;self.failures=0;self.retryAt=0;self.message="Sharing active"}
                else if code==422{self.lastObserved=observed;self.message="Waiting for fresh GPS"}
                else{self.failures=min(5,self.failures+1);self.retryAt=self.millis+min(60000,2000*pow(2,Double(self.failures)));self.message="Connection interrupted; waiting to reconnect"}
            }
        }
    }
    private func post(url:URL,token:String,body:[String:Any],completion:@escaping(Int)->Void){
        var request=URLRequest(url:url,timeoutInterval:15);request.httpMethod="POST"
        request.setValue("Bearer "+token,forHTTPHeaderField:"Authorization");request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.httpBody=try? JSONSerialization.data(withJSONObject:body)
        session.dataTask(with:request){ _,response,_ in completion((response as? HTTPURLResponse)?.statusCode ?? 0) }.resume()
    }
    func stop() {
        generation+=1;timer?.invalidate();timer=nil
        manager.stopUpdatingLocation();manager.allowsBackgroundLocationUpdates=false
        if let url=base,let token=credential { post(url:url.appendingPathComponent("tracking").appendingPathComponent("native").appendingPathComponent("stop"),token:token,body:[:]){ _ in } }
        order=0;credential=nil;base=nil;share="";latest=nil;lastSent=0;lastObserved=0;lastAttempt=0;retryAt=0;failures=0;inFlight=false;message="Not sharing"
    }
}
