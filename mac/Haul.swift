// The Mac window around Haul. It starts the Python part inside the app,
// shows its interface, and stops it again when you quit.
import Cocoa
import Network
import SafariServices
import CryptoKit
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var web: WKWebView!
    private var server: Process?
    private var quitting = false
    private var tries = 0
    private var port = 0
    private var key = ""
    private var signIn: SignInWindow?
    private var browser: BrowserWindow?
    private var netAllowed = false
    private var ready = false
    private var waitingLink: String?
    private var gate = 0, gateKey = ""

    private var data: URL {
        if let custom = ProcessInfo.processInfo.environment["HAUL_DATA"] { return URL(fileURLWithPath: custom) }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Haul")
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        NSApp.servicesProvider = self
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()  // keeps the interface apart from the sign-ins
        config.userContentController.add(self, name: "haul")
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 720),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Haul"
        window.minSize = NSSize(width: 520, height: 420)
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("Main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        findServer { port, key in
            if let port = port { self.show(port, key) } else { self.startServer() }
        }
    }

    // MARK: the Python part

    private func startServer() {
        let resources = Bundle.main.resourceURL!
        let p = Process()
        p.executableURL = resources.appendingPathComponent("python/bin/python3")
        p.arguments = ["-s", resources.appendingPathComponent("app/app.py").path]
        var env = ProcessInfo.processInfo.environment
        for key in ["PYTHONPATH", "PYTHONHOME"] { env.removeValue(forKey: key) }
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["HAUL_NO_WINDOW"] = "1"
        env["HAUL_CHILD"] = "1"
        p.environment = env
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        p.terminationHandler = { _ in
            DispatchQueue.main.async {
                if self.quitting { return }
                self.quitting = true
                NSApp.terminate(nil)  // "Quit Haul" in the settings was used
            }
        }
        do { try p.run() } catch { return fail(error.localizedDescription) }
        server = p
        waitForServer()
    }

    private func waitForServer() {
        findServer { port, key in
            if let port = port { return self.show(port, key) }
            self.tries += 1
            if self.tries > 240 { return self.fail("The download part did not start.") }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForServer() }
        }
    }

    private func findServer(_ done: @escaping (Int?, String) -> Void) {
        guard let raw = try? Data(contentsOf: data.appendingPathComponent("port.json")),
              let json = try? JSONSerialization.jsonObject(with: raw) as? [String: Any],
              let port = json["port"] as? Int, let key = json["token"] as? String, let gate = json["gate"] as? Int, let gateKey = json["gatekey"] as? String,
              let url = URL(string: "http://127.0.0.1:\(port)/ping") else { return done(nil, "") }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 2
        URLSession(configuration: config).dataTask(with: url) { body, _, _ in
            let answer = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                (self.gate, self.gateKey) = (gate, gateKey)
                done(answer?["app"] as? String == "haul" ? port : nil, key)
            }
        }.resume()
    }

    private func show(_ port: Int, _ key: String) {
        (self.port, self.key) = (port, key)
        // From macOS 14 on, every website in Haul's windows goes out through Haul's gate, also when signing in.
        if guardLine(.default(), gate, gateKey) {
            web.configuration.userContentController.addUserScript(WKUserScript(source: "window.haulGated = true", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/#key=\(key)")!))
    }

    private func fail(_ reason: String) {
        let alert = NSAlert()
        alert.messageText = "Haul could not start"
        alert.informativeText = reason + " Restart your Mac and try again. If that does not help, download Haul again."
        alert.runModal()
        quitting = true
        NSApp.terminate(nil)
    }

    // MARK: closing. Downloads go on while the window is closed.

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        guard let p = server, p.isRunning else { return }
        p.terminate()  // saves the positions of running downloads
        let limit = Date().addingTimeInterval(8)
        while p.isRunning && Date() < limit { usleep(50_000) }
    }

    // MARK: haul:// links from the browser extension and the bookmark

    func application(_ application: NSApplication, open urls: [URL]) {
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        for url in urls where url.scheme?.lowercased() == "haul" {
            let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
            if let link = items?.first(where: { $0.name == "url" })?.value, link.hasPrefix("http") { waitingLink = link }
        }
        passLink()
    }

    /// "Download with Haul" in the Services menu of Safari and every other app.
    @objc func downloadWithHaul(_ board: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString>) {
        let text = board.string(forType: .URL) ?? (board.readObjects(forClasses: [NSURL.self]) as? [URL])?.first?.absoluteString ?? board.string(forType: .string) ?? ""
        guard let found = text.range(of: "https?://[^\\s<>\"]+", options: .regularExpression) else { error.pointee = "There is no link in this selection."; return }
        waitingLink = String(text[found])
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        passLink()
    }

    private func passLink() {
        guard ready, let link = waitingLink, let json = try? JSONSerialization.data(withJSONObject: [link]),
              let text = String(data: json, encoding: .utf8) else { return }
        waitingLink = nil
        web.evaluateJavaScript("haulOpen(\(text)[0]); 0", completionHandler: nil)
    }

    private func openBrowser() {
        let app = Bundle.main.resourceURL!.appendingPathComponent("app")
        browser = BrowserWindow(app: app, address: "http://127.0.0.1:\(port)", key: key, gate: gate, gateKey: gateKey) { self.browser = nil }
    }

    private func showSafariSettings() {
        SFSafariApplication.showPreferencesForExtension(withIdentifier: "io.github.zubaerahmed13.haul.safari") { error in
            guard error != nil else { return }
            DispatchQueue.main.async {
                self.web.evaluateJavaScript("toast('Safari does not show Haul yet. Do steps 1 and 2 first, then click again.'); 0", completionHandler: nil)
            }
        }
    }

    // MARK: signing in to websites

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        // Only Haul's own page may ask for this.
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.host == "127.0.0.1",
              message.frameInfo.securityOrigin.port == port,
              let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        let file = data.appendingPathComponent("cookies.txt")
        if action == "net" {
            netAllowed = body["ok"] as? Bool ?? false
            if !netAllowed {  // the VPN dropped: these windows would use the normal line
                signIn?.close()
                if #available(macOS 14.0, *) {} else if let open = browser {  // here nothing else would hold the pages back
                    open.close()
                    web.evaluateJavaScript("toast('Your VPN is off, so the browser was closed.'); 0", completionHandler: nil)
                }
            }
            return
        }
        if action == "front" {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        if action == "safari" { return showSafariSettings() }
        if action == "share-settings" {
            if let url = URL(string: "x-apple.systempreferences:com.apple.ExtensionsPreferences?extensionPointIdentifier=com.apple.share-services") { NSWorkspace.shared.open(url) }
            return
        }
        guard netAllowed || action == "signout" else { return }
        if action == "browse" {
            if browser == nil { openBrowser() }
            browser?.show()
        } else if action == "signout" {
            SignInWindow.signOut(file) { self.web.evaluateJavaScript("refresh()", completionHandler: nil) }
        } else if action == "signin", let site = body["site"] as? String,
                  site.range(of: "^[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)+$", options: .regularExpression) != nil {
            signIn?.close()
            signIn = SignInWindow(site: site, file: file, gate: gate, gateKey: gateKey) { saved in
                self.signIn = nil
                self.window.makeKeyAndOrderFront(nil)
                if saved { self.web.evaluateJavaScript("haulSignedIn()", completionHandler: nil) }
            }
        }
    }

    // MARK: web view

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        decisionHandler((url?.host == "127.0.0.1" && url?.port == port) || url?.scheme == "about" ? .allow : .cancel)
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
            self.ready = true
            self.passLink()
        }
        if let file = ProcessInfo.processInfo.environment["HAUL_TEST_SCRIPT"], let out = ProcessInfo.processInfo.environment["HAUL_TEST_OUT"],
           let script = try? String(contentsOfFile: file, encoding: .utf8) {
            openBrowser()
            browser?.show()
            browser?.test(script, URL(fileURLWithPath: out))
        }
        // Used by the automatic test: save a picture of the window's content.
        guard let path = ProcessInfo.processInfo.environment["HAUL_SNAPSHOT"] else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
            web.takeSnapshot(with: nil) { image, _ in
                if let tiff = image?.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) {
                    try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
                }
            }
        }
    }

    func webView(_ web: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
        completionHandler()
    }

    func webView(_ web: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ web: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        completionHandler(alert.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    // MARK: menu. Without an Edit menu, Command-V would not work.

    private func buildMenu() {
        let bar = NSMenu()
        func add(_ title: String, _ items: [(String, Selector?, String)]) {
            let menu = NSMenu(title: title)
            for (name, action, key) in items {
                if name == "-" { menu.addItem(.separator()) } else { menu.addItem(withTitle: name, action: action, keyEquivalent: key) }
            }
            let holder = NSMenuItem()
            holder.submenu = menu
            bar.addItem(holder)
        }
        add("Haul", [("About Haul", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""), ("-", nil, ""),
                     ("Hide Haul", #selector(NSApplication.hide(_:)), "h"), ("-", nil, ""),
                     ("Quit Haul", #selector(NSApplication.terminate(_:)), "q")])
        add("Edit", [("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"), ("-", nil, ""),
                     ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
                     ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        add("Window", [("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
                       ("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = bar
    }
}

/// A small browser window in which you sign in yourself. Haul keeps only the cookies the site sets.
final class SignInWindow: NSObject, NSWindowDelegate, WKUIDelegate, WKHTTPCookieStoreObserver {
    private static let proof: Set<String> = ["sessionid", "c_user", "auth_token", "reddit_session"]
    private let window: NSWindow
    private let web: WKWebView
    private let site: String
    private let file: URL
    private let done: (Bool) -> Void
    private var before: Set<String>?
    private var finishing = false

    private var voucher: Voucher?

    init(site: String, file: URL, gate: Int, gateKey: String, done: @escaping (Bool) -> Void) {
        self.site = site
        self.file = file
        self.done = done
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "Version/18.6 Safari/605.1.15"
        closeSideDoors(config)
        web = WKWebView(frame: .zero, configuration: config)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 720),
                          styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        super.init()
        window.title = "Sign in to \(site), then close this window"
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.delegate = self
        web.uiDelegate = self
        window.center()
        let store = web.configuration.websiteDataStore.httpCookieStore
        store.getAllCookies { cookies in
            self.before = Set(self.proofs(in: cookies))
            store.add(self)
            self.window.makeKeyAndOrderFront(nil)
            let go = { [weak self] in _ = self?.web.load(URLRequest(url: URL(string: "https://www.\(site)/")!)) }
            guard #available(macOS 14.0, *), gate > 0 else { return go() }
            self.voucher = Voucher(self.web.configuration.websiteDataStore, gateKey)
            self.voucher?.ask { [weak self] ok in
                if ok { return go() }
                self?.web.loadHTMLString("<body style='font:16px system-ui;margin:40px'>Haul could not make sure that this window uses the protected way out, so nothing was opened. Quit Haul completely and open it again.", baseURL: nil)
            }
        }
    }

    func close() { window.close() }

    private func proofs(in cookies: [HTTPCookie]) -> [String] {
        cookies.filter { Self.proof.contains($0.name) && $0.domain.hasSuffix(site) }.map { $0.name + $0.value }
    }

    // As soon as the site hands out a new sign-in, the window closes by itself.
    func cookiesDidChange(in store: WKHTTPCookieStore) {
        store.getAllCookies { cookies in
            guard !self.finishing, let before = self.before, !Set(self.proofs(in: cookies)).subtracting(before).isEmpty else { return }
            self.finishing = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { self.window.close() }
        }
    }

    // "Continue with ..." buttons open a second window; show it in this one.
    func webView(_ web: WKWebView, createWebViewWith config: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        web.load(action.request)
        return nil
    }

    func windowWillClose(_ note: Notification) {
        let store = web.configuration.websiteDataStore.httpCookieStore
        store.remove(self)
        store.getAllCookies { cookies in
            Self.write(cookies, to: self.file)
            self.done(cookies.contains { $0.domain.hasSuffix(self.site) })
        }
    }

    /// The cookies.txt format that the download engines read. Only this user may open the file.
    static func write(_ cookies: [HTTPCookie], to file: URL) {
        var text = "# Netscape HTTP Cookie File\n"
        for c in cookies where !(c.name + c.value + c.path).contains(where: { $0 == "\t" || $0.isNewline }) {
            let wide = c.domain.hasPrefix(".")
            text += [(c.isHTTPOnly ? "#HttpOnly_" : "") + c.domain, wide ? "TRUE" : "FALSE", c.path, c.isSecure ? "TRUE" : "FALSE",
                     String(Int(c.expiresDate?.timeIntervalSince1970 ?? 0)), c.name, c.value].joined(separator: "\t") + "\n"
        }
        // Haul picks this file up within a second, encrypts it and deletes it. It must never see half of one.
        let part = file.appendingPathExtension("part")
        try? FileManager.default.removeItem(at: part)
        FileManager.default.createFile(atPath: part.path, contents: text.data(using: .utf8), attributes: [.posixPermissions: 0o600])
        rename(part.path, file.path)
    }

    static func signOut(_ file: URL, then: @escaping () -> Void) {
        try? FileManager.default.removeItem(at: file)
        try? FileManager.default.removeItem(at: file.deletingPathExtension().appendingPathExtension("enc"))
        WKWebsiteDataStore.default().removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast, completionHandler: then)
    }
}

/// Sends the websites of this store through Haul's gate, which only lets them out through your VPN or Tor if you chose that.
@discardableResult
func guardLine(_ store: WKWebsiteDataStore, _ gate: Int, _ key: String) -> Bool {
    guard #available(macOS 14.0, *), gate > 0, let port = NWEndpoint.Port(rawValue: UInt16(gate)) else { return false }
    var way = ProxyConfiguration(httpCONNECTProxy: .hostPort(host: "127.0.0.1", port: port))
    way.applyCredential(username: "haul", password: key)
    way.allowFailover = false
    store.proxyConfigurations = [way]
    return true
}

/// Makes sure that the websites of a store really leave through the gate. WebKit can ignore the setting without a word, so
/// Haul asks for a page that only the gate can give. No website opens before it has arrived.
/// (This Mac's own addresses never go through the gate. macOS keeps that traffic inside the computer.)
final class Voucher: NSObject, WKNavigationDelegate {
    private let web: WKWebView, key: String
    private var word = "", waiting: [(Bool) -> Void] = [], good = Date.distantPast

    init(_ store: WKWebsiteDataStore, _ key: String) {
        self.key = key
        let config = WKWebViewConfiguration()
        config.websiteDataStore = store
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 50, height: 50), configuration: config)
        super.init()
        web.navigationDelegate = self
    }

    func ask(_ then: @escaping (Bool) -> Void) {
        if Date().timeIntervalSince(good) < 3 { return then(true) }
        waiting.append(then)
        if waiting.count > 1 { return }
        let mine = UUID().uuidString
        word = mine
        web.load(URLRequest(url: URL(string: "http://check.haul.invalid/\(mine)")!, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 8))
        DispatchQueue.main.asyncAfter(deadline: .now() + 10) { [weak self] in if self?.word == mine { self?.end(false) } }
    }

    private func end(_ ok: Bool) {
        if ok { good = Date() }
        word = ""
        let all = waiting
        waiting = []
        all.forEach { $0(ok) }
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        let word = self.word
        guard !word.isEmpty else { return }
        let right = HMAC<SHA256>.authenticationCode(for: Data(word.utf8), using: SymmetricKey(data: Data(key.utf8))).map { String(format: "%02x", $0) }.joined()
        web.evaluateJavaScript("document.title") { [weak self] title, _ in if self?.word == word { self?.end(title as? String == right) } }
    }
    func webView(_ web: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { if !word.isEmpty { end(false) } }
    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { if !word.isEmpty { end(false) } }
}

/// Parts of WebKit that talk to the internet without asking the store's settings.
func closeSideDoors(_ config: WKWebViewConfiguration) {
    let list = NSSelectorFromString("_features"), set = NSSelectorFromString("_setEnabled:forFeature:")
    guard (WKPreferences.self as AnyObject).responds(to: list), config.preferences.responds(to: set),
          let features = (WKPreferences.self as AnyObject).perform(list)?.takeUnretainedValue() as? [NSObject] else { return }
    let off: Set<String> = ["WebTransportEnabled", "DNSPrefetchingEnabled", "LinkDNSPrefetchEnabled", "WebAuthenticationEnabled", "WebAuthenticationASEnabled", "PeerConnectionEnabled"]
    typealias Switch = @convention(c) (AnyObject, Selector, Bool, AnyObject) -> Void
    let turn = unsafeBitCast(config.preferences.method(for: set), to: Switch.self)
    for f in features where f.responds(to: NSSelectorFromString("key")) && off.contains(f.value(forKey: "key") as? String ?? "") { turn(config.preferences, set, false, f) }
}

/// A web page whose right-click menu can hand things to Haul.
final class PageView: WKWebView {
    var extras: () -> [NSMenuItem] = { [] }
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        super.willOpenMenu(menu, with: event)
        for item in menu.items where ["WKMenuItemIdentifierDownloadImage", "WKMenuItemIdentifierDownloadLinkedFile", "WKMenuItemIdentifierDownloadMedia",
                                      "WKMenuItemIdentifierOpenLinkInNewWindow", "WKMenuItemIdentifierOpenImageInNewWindow"].contains(item.identifier?.rawValue ?? "") {
            menu.removeItem(item)
        }
        let mine = extras()
        for (n, item) in mine.enumerated() { menu.insertItem(item, at: n) }
        if !mine.isEmpty { menu.insertItem(.separator(), at: mine.count) }
    }
}

/// The lower part of the window belongs to the web page, the rest to the bar.
final class Frame: NSView {
    var arrange: () -> Void = {}
    override var isFlipped: Bool { true }
    override func layout() { super.layout(); arrange() }
}

/// Haul's browser. The bar, the tabs and the choices are a page of Haul itself (app/browser.html);
/// this part shows the websites below it and tells that page what happens in them.
final class BrowserWindow: NSObject, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler, WKDownloadDelegate {
    private final class Tab {
        let id: String, web: PageView, secret: Bool
        var frames: [WKFrameInfo] = []  // embedded players
        var watch: [NSKeyValueObservation] = []
        var link = "", picture = ""
        init(_ id: String, _ web: PageView, _ secret: Bool) { (self.id, self.web, self.secret) = (id, web, secret) }
    }
    // Video calls in a page could tell your real address in spite of a VPN. A browser for downloading does not need them.
    private static let noCalls = "for (const k of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport']) try { Object.defineProperty(window, k, { value: undefined }) } catch {}"
    private static let spot = """
        addEventListener('contextmenu', e => { const p = e.composedPath(), a = p.find(n => n.tagName === 'A' && n.href), i = p.find(n => n.tagName === 'IMG');
        webkit.messageHandlers.spot.postMessage({ link: a ? String(a.href) : '', picture: i ? String(i.currentSrc || i.src) : '' }) }, true)
        """
    private static let agent = "Version/18.6 Safari/605.1.15"
    private let window: NSWindow
    private let frame = Frame()
    private let shell: WKWebView
    private let address: String, gate: Int, gateKey: String, gone: () -> Void
    private let hook: String
    private var tabs: [Tab] = []
    private var shown: Tab?
    private var secretStore: WKWebsiteDataStore?
    private var vouchers: [ObjectIdentifier: Voucher] = [:]
    private var rules: WKContentRuleList?, nothing: WKContentRuleList?, open = true  // "nothing" blocks every page while the VPN is off
    private var strict = false, ads = true, top: CGFloat = 88, right: CGFloat = 0, left: CGFloat = 0, popups = 0
    private var inputAt: TimeInterval = 0
    private var pressedAt: NSEvent?, presses: Any?
    private var keys: Any?
    private let testing = ProcessInfo.processInfo.environment["HAUL_TEST_SCRIPT"] != nil

    init(app: URL, address: String, key: String, gate: Int, gateKey: String, gone: @escaping () -> Void) {
        (self.address, self.gate, self.gateKey, self.gone) = (address, gate, gateKey, gone)
        hook = (try? String(contentsOf: app.appendingPathComponent("grab.js"), encoding: .utf8)) ?? ""
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()  // Haul's own page lives apart from the websites
        config.applicationNameForUserAgent = Self.agent
        shell = WKWebView(frame: .zero, configuration: config)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        super.init()
        config.userContentController.add(self, name: "chrome")
        shell.navigationDelegate = self
        frame.addSubview(shell)
        frame.arrange = { [weak self] in self?.arrange() }
        window.title = "Haul"
        window.titlebarAppearsTransparent = true  // the tabs are up there
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 780, height: 500)
        presses = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .leftMouseUp, .otherMouseDown]) { [weak self] event in
            if event.window === self?.window {
                if event.type == .leftMouseDown { self?.pressedAt = event }
                self?.inputAt = event.timestamp
            }
            return event
        }
        window.contentView = frame
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("Browser")
        keys = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            self?.inputAt = event.timestamp
            return self?.pressed(event) == true ? nil : event
        }
        let hosts = ((try? String(contentsOf: app.appendingPathComponent("ads.txt"), encoding: .utf8)) ?? "").split(whereSeparator: \.isWhitespace)
        let list = hosts.map { host -> [String: Any] in
            ["trigger": ["url-filter": "^https?://([^/:]+\\.)?" + host.replacingOccurrences(of: ".", with: "\\.") + "[/:]", "load-type": ["third-party"]], "action": ["type": "block"]]
        }
        if let raw = try? JSONSerialization.data(withJSONObject: list), let text = String(data: raw, encoding: .utf8) {
            WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "haul-ads", encodedContentRuleList: text) { [weak self] done, error in
                if let error = error { NSLog("Haul: %@", error.localizedDescription) }
                self?.rules = done
                self?.applyAds()
            }
        }
        WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "haul-nothing", encodedContentRuleList: #"[{"trigger":{"url-filter":".*"},"action":{"type":"block"}}]"#) { [weak self] done, _ in
            self?.nothing = done
            self?.applyAds()
        }
        shell.load(URLRequest(url: URL(string: "\(address)/browser#key=\(key)")!))
    }

    /// Goes on only if this tab's traffic is known to arrive at the gate.
    private func sure(_ t: Tab, _ then: @escaping (Tab) -> Void) {
        guard #available(macOS 14.0, *), gate > 0 else { return then(t) }  // older systems have no gate for windows
        let store = t.web.configuration.websiteDataStore, id = ObjectIdentifier(store)
        if vouchers[id] == nil { vouchers[id] = Voucher(store, gateKey) }
        vouchers[id]!.ask { [weak self, weak t] ok in
            guard let self = self, let t = t, self.tabs.contains(where: { $0 === t }) else { return }
            if ok { return then(t) }
            self.tell(["ev": "fail", "tab": t.id, "text": "Haul could not make sure that this tab uses the protected way out, so nothing was opened. Quit Haul completely and open it again."])
        }
    }

    func show() {
        window.makeKeyAndOrderFront(nil)
        if shown == nil { window.makeFirstResponder(shell) }
    }

    func close() { window.close() }

    func windowWillClose(_ note: Notification) {
        if let keys = keys { NSEvent.removeMonitor(keys) }
        if let presses = presses { NSEvent.removeMonitor(presses) }
        (keys, presses) = (nil, nil)
        tabs.forEach { drop($0) }
        shell.configuration.userContentController.removeAllScriptMessageHandlers()
        shell.stopLoading()
        shell.loadHTMLString("", baseURL: nil)
        gone()
    }

    private func tell(_ message: [String: Any]) {
        guard let raw = try? JSONSerialization.data(withJSONObject: message), let text = String(data: raw, encoding: .utf8) else { return }
        shell.evaluateJavaScript("window.fromNative && fromNative(\(text)); 0", completionHandler: nil)
    }

    private func arrange() {
        shell.frame = frame.bounds
        shown?.web.frame = NSRect(x: left, y: top, width: max(50, frame.bounds.width - left - right), height: max(50, frame.bounds.height - top))
        lights()
    }

    /// The three round buttons sit in the middle of the row with the tabs.
    private func lights() {
        guard !window.styleMask.contains(.fullScreen), let close = window.standardWindowButton(.closeButton), let row = close.superview, let box = row.superview else { return }
        let height: CGFloat = 42
        box.frame = NSRect(x: 0, y: window.frame.height - height, width: window.frame.width, height: height)
        for (n, kind) in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].enumerated() {
            guard let b = window.standardWindowButton(kind) else { continue }
            b.setFrameOrigin(NSPoint(x: 18 + CGFloat(n) * 20, y: (height - b.frame.height) / 2))
        }
    }

    func windowDidEnterFullScreen(_ note: Notification) { tell(["ev": "window", "full": true]) }
    func windowDidExitFullScreen(_ note: Notification) { tell(["ev": "window", "full": false]); lights() }

    private func isWeb(_ url: URL?) -> Bool { ["http", "https"].contains(url?.scheme?.lowercased() ?? "") }
    private func tab(of web: WKWebView?) -> Tab? { tabs.first { $0.web === web } }

    // MARK: what the bar and the pages say

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let m = message.body as? [String: Any] else { return }
        if message.name == "chrome" {
            guard message.webView === shell, message.frameInfo.isMainFrame, address == "http://\(message.frameInfo.securityOrigin.host):\(message.frameInfo.securityOrigin.port)" else { return }
            return act(m)
        }
        guard let t = tab(of: message.webView) else { return }
        if message.name == "spot" {
            (t.link, t.picture) = (m["link"] as? String ?? "", m["picture"] as? String ?? "")
        } else if m["hello"] != nil {
            if !message.frameInfo.isMainFrame, t.frames.count < 40 { t.frames.append(message.frameInfo) }
        } else if let url = m["url"] as? String, url.count < 6001, isWeb(URL(string: url)) {
            // A page can report anything, so this is only ever a suggestion in the list.
            tell(["ev": "found", "tab": t.id, "url": url, "kind": m["kind"] as? String ?? "", "ref": String((m["ref"] as? String ?? "").prefix(4000))])
        }
    }

    private func act(_ m: [String: Any]) {
        let t = tabs.first { $0.id == m["tab"] as? String }
        let text = m["text"] as? String ?? ""
        switch m["do"] as? String ?? "" {
        case "open": make(m["tab"] as? String ?? "", secret: m["priv"] as? Bool ?? false)
        case "go":
            guard let t = t else { return }
            guard let url = URL(string: m["url"] as? String ?? ""), isWeb(url) else { return tell(["ev": "fail", "tab": t.id, "text": "This is not a valid address."]) }
            sure(t) { $0.web.load(URLRequest(url: url)) }
            window.makeFirstResponder(t.web)
        case "back": if let t = t { sure(t) { $0.web.goBack() } }
        case "forward": if let t = t { sure(t) { $0.web.goForward() } }
        case "reload": if let t = t { sure(t) { $0.web.reload() } }
        case "stop": t?.web.stopLoading()
        case "close": if let t = t { drop(t) }
        case "zoom": t?.web.pageZoom = m["by"] as? Double ?? 1
        case "place":
            (top, right) = (CGFloat(m["top"] as? Double ?? 88), CGFloat(m["right"] as? Double ?? 0))
            left = CGFloat(m["left"] as? Double ?? 0)
            shown = t
            for x in tabs { x.web.isHidden = x !== t }
            arrange()
        case "run":  // code of Haul in the page, kept apart from the page's own code
            let id = m["id"] as? String ?? "", code = m["code"] as? String ?? ""
            guard let t = t else { return tell(["ev": "ran", "id": id, "list": []]) }
            var answers: [Any] = [], waiting = 1
            let end = { [weak self] (r: Result<Any, Error>) in
                if case .success(let v) = r, v is String || v is NSNumber { answers.append(v) }
                waiting -= 1
                if waiting == 0 { self?.tell(["ev": "ran", "id": id, "list": answers]) }
            }
            let inside = m["frames"] as? Bool == true ? t.frames : []
            waiting += inside.count
            t.web.evaluateJavaScript(code, in: nil, in: .defaultClient, completionHandler: end)
            for f in inside { t.web.evaluateJavaScript(code, in: f, in: .defaultClient, completionHandler: end) }
        case "shot":
            let id = m["id"] as? String ?? ""
            guard let t = t else { return tell(["ev": "shot", "id": id, "data": ""]) }
            t.web.takeSnapshot(with: nil) { [weak self] image, _ in
                var data = ""
                if let tiff = image?.tiffRepresentation, let jpeg = NSBitmapImageRep(data: tiff)?.representation(using: .jpeg, properties: [.compressionFactor: 0.82]) { data = "data:image/jpeg;base64," + jpeg.base64EncodedString() }
                self?.tell(["ev": "shot", "id": id, "data": data])
            }
        case "strict":
            strict = m["on"] as? Bool ?? false
            tabs.forEach { $0.web.configuration.preferences.isFraudulentWebsiteWarningEnabled = !strict }
        case "find":
            guard let t = t else { return }
            if text.isEmpty { t.web.evaluateJavaScript("getSelection().removeAllRanges(); 0", completionHandler: nil); return }
            let look = WKFindConfiguration()
            look.backwards = m["back"] as? Bool ?? false
            let next = m["next"] as? Bool ?? false
            t.web.evaluateJavaScript(next ? "0" : "getSelection().rangeCount && getSelection().collapseToStart(); 0") { _, _ in t.web.find(text, configuration: look) { _ in } }
        case "cookies":
            let id = m["id"] as? String ?? "", site = m["site"] as? String ?? "?"
            guard let t = t else { return tell(["ev": "cookies", "id": id, "list": []]) }
            t.web.configuration.websiteDataStore.httpCookieStore.getAllCookies { all in
                let mine = all.filter { ("." + $0.domain.drop { $0 == "." }).hasSuffix("." + site) }
                self.tell(["ev": "cookies", "id": id, "list": mine.map { ["name": $0.name, "value": $0.value, "domain": $0.domain, "path": $0.path, "secure": $0.isSecure,
                                                                          "httpOnly": $0.isHTTPOnly, "until": Int($0.expiresDate?.timeIntervalSince1970 ?? 0)] as [String: Any] }])
            }
        case "forget":
            guard let t = t, let site = m["site"] as? String, !site.isEmpty else { return }
            let store = t.web.configuration.websiteDataStore, all = WKWebsiteDataStore.allWebsiteDataTypes()
            store.httpCookieStore.getAllCookies { cookies in
                for c in cookies where ("." + c.domain.drop { $0 == "." }).hasSuffix("." + site) { store.httpCookieStore.delete(c) }
                store.fetchDataRecords(ofTypes: all) { records in store.removeData(ofTypes: all, for: records.filter { $0.displayName == site }) { t.web.reload() } }
            }
        case "window":
            switch m["what"] as? String ?? "" {
            case "drag": if let e = pressedAt, NSEvent.pressedMouseButtons & 1 == 1 { window.performDrag(with: e) }
            case "zoom": window.performZoom(nil)
            case "color": if let c = m["rgb"] as? [Double], c.count == 3 {
                window.backgroundColor = NSColor(srgbRed: CGFloat(c[0] / 255), green: CGFloat(c[1] / 255), blue: CGFloat(c[2] / 255), alpha: 1)
                window.appearance = NSAppearance(named: c[0] + c[1] + c[2] < 380 ? .darkAqua : .aqua)
            }
            case "press":  // only for the automatic test: a real click, to see that the title bar does not swallow it
                guard testing, let x = m["x"] as? Double, let y = m["y"] as? Double else { return }
                for kind in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                    if let e = NSEvent.mouseEvent(with: kind, location: NSPoint(x: x, y: Double(frame.bounds.height) - y), modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                                  windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1) { window.sendEvent(e) }
                }
            default: break
            }
        case "net": open = m["ok"] as? Bool ?? false; applyAds()
        case "ads": ads = m["on"] as? Bool ?? true; applyAds()
        case "clear": WKWebsiteDataStore.default().removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {}
        case "copy": NSPasteboard.general.clearContents(); NSPasteboard.general.setString(text, forType: .string)
        case "title": window.title = text
        default: break
        }
    }

    private func applyAds() {
        for t in tabs {
            let c = t.web.configuration.userContentController
            c.removeAllContentRuleLists()
            if !open, let nothing = nothing { c.add(nothing) }
            if ads, let rules = rules { c.add(rules) }
        }
    }

    private func pressed(_ e: NSEvent) -> Bool {
        guard e.window === window else { return false }
        let mods = e.modifierFlags.intersection([.command, .option, .control])
        if mods == .control, e.keyCode == 48 { tell(["ev": "key", "k": "Tab", "shift": e.modifierFlags.contains(.shift)]); return true }
        guard mods == .command, let k = e.charactersIgnoringModifiers?.lowercased(), k.count == 1, "tnwlfrdyj+=-0123456789[]".contains(k) else { return false }
        if "tnlf".contains(k) { window.makeFirstResponder(shell) }
        tell(["ev": "key", "k": k, "shift": e.modifierFlags.contains(.shift)])
        return true
    }

    // MARK: tabs

    private func make(_ id: String, secret: Bool) {
        let config = WKWebViewConfiguration()
        if secret {
            if secretStore == nil {
                secretStore = .nonPersistent()
                guardLine(secretStore!, gate, gateKey)
            }
            config.websiteDataStore = secretStore!
        }
        config.applicationNameForUserAgent = Self.agent
        config.mediaTypesRequiringUserActionForPlayback = .all
        config.preferences.javaScriptCanOpenWindowsAutomatically = false  // no pop-ups you did not ask for
        config.preferences.isFraudulentWebsiteWarningEnabled = !strict  // macOS asks about dangerous pages on its own line
        if #available(macOS 12.3, *) { config.preferences.isElementFullscreenEnabled = true }
        let c = config.userContentController
        c.addUserScript(WKUserScript(source: Self.noCalls, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        c.addUserScript(WKUserScript(source: hook, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        c.addUserScript(WKUserScript(source: Self.spot, injectionTime: .atDocumentStart, forMainFrameOnly: false, in: .defaultClient))
        c.add(self, name: "found")
        c.add(self, contentWorld: .defaultClient, name: "spot")
        if ads, let rules = rules { c.add(rules) }
        if !open, let nothing = nothing { c.add(nothing) }
        closeSideDoors(config)
        adopt(PageView(frame: .zero, configuration: config), id, secret)
    }

    private func adopt(_ web: PageView, _ id: String, _ secret: Bool) {
        let t = Tab(id, web, secret)
        web.uiDelegate = self
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = true
        web.allowsMagnification = true
        web.isHidden = true
        web.extras = { [weak self, weak t] in
            guard let self = self, let t = t else { return [] }
            var out: [NSMenuItem] = []
            func add(_ title: String, _ what: String, _ url: String) {
                let item = NSMenuItem(title: title, action: #selector(BrowserWindow.chosen(_:)), keyEquivalent: "")
                (item.target, item.representedObject) = (self, ["ev": "link", "tab": t.id, "what": what, "url": url])
                out.append(item)
            }
            if self.isWeb(URL(string: t.link)) { add("Download Link with Haul", "download", t.link); add("Open in New Tab", "open", t.link) }
            if self.isWeb(URL(string: t.picture)) { add("Download Picture with Haul", "picture", t.picture) }
            return out
        }
        let report: (Any, Any) -> Void = { [weak self, weak t] _, _ in if let t = t { self?.report(t) } }
        t.watch = [web.observe(\.url) { report($0, $1) }, web.observe(\.title) { report($0, $1) }, web.observe(\.canGoBack) { report($0, $1) }, web.observe(\.canGoForward) { report($0, $1) }]
        tabs.append(t)
        frame.addSubview(web)
    }

    @objc private func chosen(_ item: NSMenuItem) { if let m = item.representedObject as? [String: Any] { tell(m) } }

    private func report(_ t: Tab, loading: Bool? = nil) {
        var m: [String: Any] = ["ev": "page", "tab": t.id, "back": t.web.canGoBack, "forward": t.web.canGoForward, "title": t.web.title ?? ""]
        if let url = t.web.url, isWeb(url) { m["url"] = url.absoluteString }
        if let loading = loading { m["loading"] = loading }
        tell(m)
    }

    private func drop(_ t: Tab) {
        t.watch = []
        t.web.stopLoading()
        (t.web.uiDelegate, t.web.navigationDelegate) = (nil, nil)
        t.web.removeFromSuperview()
        tabs.removeAll { $0 === t }
        if shown === t { shown = nil }
        if !tabs.contains(where: { $0.secret }) { if let s = secretStore { vouchers[ObjectIdentifier(s)] = nil }; secretStore = nil }  // now the sites have forgotten you
    }

    // MARK: pages

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url, scheme = url?.scheme?.lowercased() ?? ""
        if web === shell { return decisionHandler(url?.absoluteString.hasPrefix(address + "/") == true || scheme == "about" ? .allow : .cancel) }
        guard let t = tab(of: web), let url = url else { return decisionHandler(.cancel) }
        if scheme == "magnet" {
            tell(["ev": "link", "tab": t.id, "what": "download", "url": url.absoluteString])
            return decisionHandler(.cancel)
        }
        guard ["http", "https", "about", "blob", "data"].contains(scheme) else {
            if action.navigationType == .linkActivated { tell(["ev": "say", "tab": t.id, "text": "This link wants to open another app. Haul stays here."]) }
            return decisionHandler(.cancel)
        }
        if action.shouldPerformDownload {
            guard isWeb(url) else { return decisionHandler(.download) }
            tell(["ev": "file", "tab": t.id, "url": url.absoluteString, "name": url.lastPathComponent])
            return decisionHandler(.cancel)
        }
        if action.targetFrame?.isMainFrame == true, isWeb(url) { t.frames = []; tell(["ev": "start", "tab": t.id]) }
        decisionHandler(.allow)
    }

    func webView(_ web: WKWebView, decidePolicyFor answer: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (answer.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased() ?? ""
        guard web !== shell, let t = tab(of: web), !answer.canShowMIMEType || disposition.hasPrefix("attachment") else { return decisionHandler(.allow) }
        guard let url = answer.response.url, isWeb(url) else { return decisionHandler(.download) }
        tell(["ev": "file", "tab": t.id, "url": url.absoluteString, "name": answer.response.suggestedFilename ?? "", "size": max(0, answer.response.expectedContentLength), "alone": !isWeb(web.backForwardList.currentItem?.url)])
        decisionHandler(.cancel)
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) { if let t = tab(of: web) { report(t, loading: false) } }
    func webView(_ web: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed(web, error) }
    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failed(web, error) }
    func webViewWebContentProcessDidTerminate(_ web: WKWebView) {
        if let t = tab(of: web) { tell(["ev": "fail", "tab": t.id, "text": "This page stopped working."]) }
    }

    private func failed(_ web: WKWebView, _ error: Error) {
        guard let t = tab(of: web) else { return }
        let e = error as NSError
        if e.code == NSURLErrorCancelled || (e.domain == "WebKitErrorDomain" && [102, 204].contains(e.code)) { return report(t, loading: false) }
        tell(["ev": "fail", "tab": t.id, "text": e.localizedDescription])
    }

    // "Continue with ..." buttons need a real second window; it becomes a tab.
    func webView(_ web: WKWebView, createWebViewWith config: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        // Haul's own code in a page (translating, looking for the video) counts as a click there. Only a real one may open a window.
        guard let from = tab(of: web), tabs.count < 60, ProcessInfo.processInfo.systemUptime - inputAt < 4 else { return nil }
        popups += 1
        let fresh = PageView(frame: .zero, configuration: config), id = "n\(popups)"
        adopt(fresh, id, from.secret)
        tell(["ev": "opened", "tab": id, "from": from.id, "url": action.request.url?.absoluteString ?? ""])
        return fresh
    }

    func webViewDidClose(_ web: WKWebView) {
        guard let t = tab(of: web) else { return }
        tell(["ev": "closed", "tab": t.id])
        drop(t)
    }

    func webView(_ web: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }

    func webView(_ web: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        ask(frame, message, cancel: false) { _ in completionHandler() }
    }

    func webView(_ web: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        ask(frame, message, cancel: true, then: completionHandler)
    }

    private func ask(_ from: WKFrameInfo, _ message: String, cancel: Bool, then: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "\(from.securityOrigin.host) says"
        alert.informativeText = String(message.prefix(1000))
        alert.addButton(withTitle: "OK")
        if cancel { alert.addButton(withTitle: "Cancel") }
        alert.beginSheetModal(for: window) { then($0 == .alertFirstButtonReturn) }
    }

    func webView(_ web: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    // MARK: files that a page makes itself. Everything else goes to Haul.

    func webView(_ web: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ web: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename name: String, completionHandler: @escaping (URL?) -> Void) {
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0], parts = (name as NSString)
        var target = folder.appendingPathComponent(name), n = 2
        while FileManager.default.fileExists(atPath: target.path) {
            target = folder.appendingPathComponent("\(parts.deletingPathExtension) (\(n))" + (parts.pathExtension.isEmpty ? "" : ".\(parts.pathExtension)"))
            n += 1
        }
        made[ObjectIdentifier(download)] = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        // The same mark that Safari sets, so that macOS checks the file before it is opened.
        if var file = made.removeValue(forKey: ObjectIdentifier(download)) {
            var mark = URLResourceValues()
            mark.quarantineProperties = [kLSQuarantineAgentNameKey as String: "Haul", kLSQuarantineTypeKey as String: kLSQuarantineTypeWebDownload as String]
            try? file.setResourceValues(mark)
        }
        if let t = shown { tell(["ev": "say", "tab": t.id, "text": "Saved in your Downloads folder."]) }
    }
    private var made: [ObjectIdentifier: URL] = [:]

    /// Used by the automatic test: runs a script in the bar and writes down its answer and a picture of the bar.
    func test(_ script: String, _ out: URL) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) {
            self.shell.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
                var text = ""
                switch result {
                case .success(let value): text = value as? String ?? "\(value)"
                case .failure(let error): text = "\(error)"
                }
                self.shell.takeSnapshot(with: nil) { image, _ in
                    if let tiff = image?.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) {
                        try? rep.representation(using: .png, properties: [:])?.write(to: out.deletingPathExtension().appendingPathExtension("png"))
                    }
                    try? text.data(using: .utf8)?.write(to: out)
                }
            }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
