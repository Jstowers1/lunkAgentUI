import SwiftUI
import UserNotifications

@main
struct LunkAgentApp: App {
    @StateObject private var model: WebModel

    init() {
        // Build the model before the StateObject so the router and the view
        // share one instance. Reading a StateObject in init would make a
        // throwaway copy instead.
        let model = WebModel()
        _model = StateObject(wrappedValue: model)

        // Banners must show while the app is in the foreground, which is most
        // of the time for a wrapper.
        UNUserNotificationCenter.current().delegate = NotificationRouter.shared
        NotificationRouter.shared.model = model
        NotificationRouter.registerCategories()
    }

    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
                .preferredColorScheme(.dark)
        }
    }
}

final class NotificationRouter: NSObject, UNUserNotificationCenterDelegate {
    static let shared = NotificationRouter()

    /// Category carried by every notification, so the banner offers actions.
    static let category = "LUNKAGENT"

    static let openAction = "open"
    static let reloadAction = "reload"

    weak var model: WebModel?

    /// Registers the Open and Reload buttons once at launch.
    static func registerCategories() {
        let actions = [
            UNNotificationAction(identifier: openAction, title: "Open", options: [.foreground]),
            UNNotificationAction(identifier: reloadAction, title: "Reload", options: []),
        ]
        let group = UNNotificationCategory(identifier: category,
                                           actions: actions,
                                           intentIdentifiers: [],
                                           options: [])
        UNUserNotificationCenter.current().setNotificationCategories([group])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        // Open only needs the app foregrounded. Reload also refreshes the page.
        if response.actionIdentifier == Self.reloadAction {
            DispatchQueue.main.async { [weak self] in
                self?.model?.reload()
            }
        }
        completionHandler()
    }
}
