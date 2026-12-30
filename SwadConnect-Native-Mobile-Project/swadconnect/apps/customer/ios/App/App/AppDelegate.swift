import UIKit
import Capacitor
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

// Dedicated external browser handoff. Payment credentials remain in the provider.
@objc(SwadPaymentBrowserPlugin)
public class SwadPaymentBrowserPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SwadPaymentBrowserPlugin"
    public let jsName = "SwadPaymentBrowser"
    public let pluginMethods: [CAPPluginMethod] = [CAPPluginMethod(name: "open", returnType: CAPPluginReturnPromise)]
    @objc func open(_ call: CAPPluginCall) {
        guard let value = call.getString("url"), let parts = URLComponents(string: value),
              parts.scheme == "https", parts.host != nil, parts.user == nil, parts.password == nil,
              parts.path == "/api/v1/payments/mobile-checkout", parts.query == nil,
              let fragment = parts.fragment, fragment.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil,
              let url = parts.url else { call.reject("Invalid secure checkout URL"); return }
        DispatchQueue.main.async {
            UIApplication.shared.open(url, options: [:]) { success in
                if success { call.resolve() } else { call.reject("Unable to open a secure browser") }
            }
        }
    }
}
@objc(SwadBridgeViewController)
class SwadBridgeViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(SwadPaymentBrowserPlugin())
        bridge?.registerPluginInstance(SwadNativePushPlugin())
    }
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
