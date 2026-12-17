import Combine
import UIKit
import UserNotifications
import WebKit

/// Owns the single WKWebView for the app lifetime. A fold, unfold, or rotation
/// re-lays out SwiftUI but must never recreate the web view, so the instance
/// lives here and the representable only hands it to UIKit.
final class WebModel: NSObject, ObservableObject {

    @Published private(set) var currentURL: URL? = nil
    @Published private(set) var servers: [String] = []
    @Published var address = ""
    @Published var showSettings = false
    @Published var showPanes = false
    @Published private(set) var panelOpen = false

    let webView: WKWebView

    private var notificationsRequested = false
    private var keyboardObservers: [NSObjectProtocol] = []

    private static let lastKey = "lunkagent.last"
    private static let serversKey = "lunkagent.servers"

    override init() {
        let configuration = WKWebViewConfiguration()
        configuration.allowsInlineMediaPlayback = true
        configuration.mediaTypesRequiringUserActionForPlayback = []

        let controller = WKUserContentController()
        controller.addUserScript(WKUserScript(source: LunkAgentJS.bootstrap,
                                              injectionTime: .atDocumentEnd,
                                              forMainFrameOnly: false))
        configuration.userContentController = controller

        webView = WKWebView(frame: .zero, configuration: configuration)

        super.init()

        webView.allowsBackForwardNavigationGestures = true
        webView.isOpaque = false
        webView.backgroundColor = .black
        webView.scrollView.backgroundColor = .black
        webView.scrollView.keyboardDismissMode = .interactive
        webView.navigationDelegate = self
        controller.add(self, name: "lunkNotify")

        let defaults = UserDefaults.standard
        servers = (defaults.stringArray(forKey: Self.serversKey) ?? [])
            .compactMap { LunkAgentJS.normalizeURL($0)?.absoluteString }
        let last = defaults.string(forKey: Self.lastKey)
        address = last ?? ""
        //Normalize the stored address too, or a saved 8787 keeps loading the
        //WebUI on every launch, whatever the setup screen would repair.
        currentURL = last.flatMap(LunkAgentJS.normalizeURL)
        if let fixed = currentURL?.absoluteString, fixed != last {
            address = fixed
            UserDefaults.standard.set(fixed, forKey: Self.lastKey)
        }

        let refresh = UIRefreshControl()
        refresh.tintColor = .lightGray
        refresh.addTarget(self, action: #selector(pullToRefresh), for: .valueChanged)
        webView.scrollView.refreshControl = refresh

        watchKeyboard()

        if let url = currentURL {
            webView.load(URLRequest(url: url))
        }
    }

    /// Returns true when the address parsed and a load started.
    @discardableResult
    func connect() -> Bool {
        guard let url = LunkAgentJS.normalizeURL(address) else { return false }
        let value = url.absoluteString
        address = value
        var list = servers.filter { $0 != value }
        list.insert(value, at: 0)
        servers = Array(list.prefix(8))
        UserDefaults.standard.set(servers, forKey: Self.serversKey)
        UserDefaults.standard.set(value, forKey: Self.lastKey)
        currentURL = url
        panelOpen = false
        requestNotificationsOnce()
        webView.load(URLRequest(url: url))
        return true
    }

    func select(_ server: String) {
        address = server
        connect()
    }

    func reload() {
        if webView.url == nil, let url = currentURL {
            webView.load(URLRequest(url: url))
        } else {
            webView.reload()
        }
    }

    @objc private func pullToRefresh() {
        reload()
    }

    /// Opens the panel when closed, closes it when open. The page is the
    /// source of truth, so a panel closed by a swipe does not desync the button.
    func togglePanel() {
        webView.evaluateJavaScript(LunkAgentJS.togglePanel) { [weak self] result, _ in
            guard let self else { return }
            if let open = result as? Bool {
                self.panelOpen = open
            } else {
                self.panelOpen.toggle()
            }
        }
    }

    /// Re-reads the panel state, for when the page changes it on its own.
    func syncPanel() {
        webView.evaluateJavaScript(LunkAgentJS.panelState) { [weak self] result, _ in
            guard let self, let open = result as? Bool else { return }
            self.panelOpen = open
        }
    }

    //MARK: Keyboard

    /// WKWebView does not move its content for the keyboard, so the composer
    /// ends up underneath it. Report the overlap and let the page pad itself.
    private func watchKeyboard() {
        let center = NotificationCenter.default
        let names: [Notification.Name] = [
            UIResponder.keyboardWillChangeFrameNotification,
            UIResponder.keyboardWillHideNotification,
        ]
        keyboardObservers = names.map { name in
            center.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
                self?.applyKeyboardInset(note)
            }
        }
    }

    private func applyKeyboardInset(_ note: Notification) {
        guard let window = webView.window else { return }
        var inset: CGFloat = 0
        if note.name != UIResponder.keyboardWillHideNotification,
           let frame = (note.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue)?.cgRectValue {
            let converted = window.convert(frame, from: nil)
            let overlap = max(0, window.bounds.maxY - converted.minY)
            inset = max(0, overlap - window.safeAreaInsets.bottom)
        }
        webView.evaluateJavaScript(LunkAgentJS.keyboardInset(Double(inset)), completionHandler: nil)
    }

    //MARK: Notifications

    private func requestNotificationsOnce() {
        guard !notificationsRequested else { return }
        notificationsRequested = true
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    private func postNotification(title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title.lowercased() == "attention" ? "LunkAgent needs attention" : title
        content.body = body
        content.sound = .default
        content.categoryIdentifier = NotificationRouter.category
        let request = UNNotificationRequest(identifier: UUID().uuidString,
                                            content: content,
                                            trigger: nil)
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
    }
}

extension WebModel: WKNavigationDelegate {

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let scheme = url.scheme?.lowercased() ?? ""
        if ["http", "https", "about", "data", "blob", "file"].contains(scheme) {
            // Keep the WebUI in the app, send every other host to Safari.
            if let host = url.host, let origin = currentURL?.host, host != origin {
                UIApplication.shared.open(url)
                decisionHandler(.cancel)
            } else {
                decisionHandler(.allow)
            }
            return
        }
        UIApplication.shared.open(url)
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        webView.scrollView.refreshControl?.endRefreshing()
        if let url = webView.url {
            currentURL = url
        }
        syncPanel()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        webView.scrollView.refreshControl?.endRefreshing()
    }

    func webView(_ webView: WKWebView,
                 didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        webView.scrollView.refreshControl?.endRefreshing()
    }
}

extension WebModel: WKScriptMessageHandler {

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.name == "lunkNotify",
              let payload = message.body as? [String: Any] else { return }
        let title = payload["title"] as? String ?? ""
        let body = payload["body"] as? String ?? ""
        guard !title.isEmpty || !body.isEmpty else { return }
        postNotification(title: title.isEmpty ? "LunkAgent" : title, body: body)
    }
}
