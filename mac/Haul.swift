// The Mac window around Haul. It starts the Python part inside the app,
// shows its interface, and stops it again when you quit.
import Cocoa
import SafariServices
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var web: WKWebView!
    private var server: Process?
    private var quitting = false
    private var tries = 0
    private var port = 0
    private var signIn: SignInWindow?
    private var browser: BrowserWindow?
    private var netAllowed = false
    private var ready = false
    private var waitingLink: String?

    private var data: URL {
        if let custom = ProcessInfo.processInfo.environment["HAUL_DATA"] { return URL(fileURLWithPath: custom) }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Haul")
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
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
              let port = json["port"] as? Int, let key = json["token"] as? String,
              let url = URL(string: "http://127.0.0.1:\(port)/ping") else { return done(nil, "") }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 2
        URLSession(configuration: config).dataTask(with: url) { body, _, _ in
            let answer = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async { done(answer?["app"] as? String == "haul" ? port : nil, key) }
        }.resume()
    }

    private func show(_ port: Int, _ key: String) {
        self.port = port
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

    private func passLink() {
        guard ready, let link = waitingLink, let json = try? JSONSerialization.data(withJSONObject: [link]),
              let text = String(data: json, encoding: .utf8) else { return }
        waitingLink = nil
        web.evaluateJavaScript("haulOpen(\(text)[0]); 0", completionHandler: nil)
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
                browser?.block()
            }
            return
        }
        if action == "front" {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        if action == "safari" { return showSafariSettings() }
        guard netAllowed || action == "signout" else { return }
        if action == "browse" {
            if browser == nil {
                browser = BrowserWindow(hook: Bundle.main.resourceURL!.appendingPathComponent("app/grab.js"), file: file) { pick in
                    guard let json = try? JSONSerialization.data(withJSONObject: pick), let text = String(data: json, encoding: .utf8) else { return }
                    self.window.makeKeyAndOrderFront(nil)
                    self.web.evaluateJavaScript("haulGrab(\(text)); 0", completionHandler: nil)
                }
            }
            browser?.show()
        } else if action == "signout" {
            SignInWindow.signOut(file) { self.web.evaluateJavaScript("refresh()", completionHandler: nil) }
        } else if action == "signin", let site = body["site"] as? String,
                  site.range(of: "^[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)+$", options: .regularExpression) != nil {
            signIn?.close()
            signIn = SignInWindow(site: site, file: file) { saved in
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
        if let page = ProcessInfo.processInfo.environment["HAUL_TEST_PAGE"], let out = ProcessInfo.processInfo.environment["HAUL_TEST_OUT"] {
            browser = BrowserWindow(hook: Bundle.main.resourceURL!.appendingPathComponent("app/grab.js"), file: data.appendingPathComponent("cookies.txt")) { _ in }
            browser?.test(page) { found in
                try? JSONSerialization.data(withJSONObject: found).write(to: URL(fileURLWithPath: out))
            }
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

    init(site: String, file: URL, done: @escaping (Bool) -> Void) {
        self.site = site
        self.file = file
        self.done = done
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "Version/18.6 Safari/605.1.15"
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
            self.web.load(URLRequest(url: URL(string: "https://www.\(site)/")!))
            self.window.makeKeyAndOrderFront(nil)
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

/// A plain browser that notices which videos a page loads and offers them for download.
final class BrowserWindow: NSObject, NSTextFieldDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private struct Found { let url, kind, ref, title, agent: String }
    private let window: NSWindow
    private let web: WKWebView
    private let file: URL
    private let pick: ([String: Any]) -> Void
    private let address = NSTextField()
    private let download = NSButton(title: "Download", target: nil, action: nil)
    private var found: [Found] = []
    private var watch: [NSKeyValueObservation] = []
    private var blocked = false

    init(hook: URL, file: URL, pick: @escaping ([String: Any]) -> Void) {
        self.file = file
        self.pick = pick
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "Version/18.6 Safari/605.1.15"
        config.mediaTypesRequiringUserActionForPlayback = .all
        if let code = try? String(contentsOf: hook, encoding: .utf8) {
            config.userContentController.addUserScript(WKUserScript(source: code, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        }
        web = WKWebView(frame: .zero, configuration: config)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 760),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        super.init()
        config.userContentController.add(self, name: "found")
        web.uiDelegate = self
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = true
        window.title = "Browse"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 560, height: 400)
        window.setFrameAutosaveName("Browse")

        func button(_ symbol: String, _ label: String, _ action: Selector, _ target: AnyObject) -> NSButton {
            let b = NSButton(image: NSImage(systemSymbolName: symbol, accessibilityDescription: label)!, target: target, action: action)
            b.bezelStyle = .rounded
            b.toolTip = label
            return b
        }
        address.placeholderString = "Search or enter an address"
        address.delegate = self
        address.font = .systemFont(ofSize: 13)
        address.setContentHuggingPriority(.defaultLow, for: .horizontal)
        address.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        address.cell?.isScrollable = true
        download.bezelStyle = .rounded
        download.target = self
        download.action = #selector(showFound)
        let bar = NSStackView(views: [button("chevron.left", "Back", #selector(WKWebView.goBack(_:)), web),
                                      button("chevron.right", "Forward", #selector(WKWebView.goForward(_:)), web),
                                      button("arrow.clockwise", "Reload", #selector(WKWebView.reload(_:)), web), address, download])
        bar.edgeInsets = NSEdgeInsets(top: 8, left: 10, bottom: 8, right: 10)
        let content = NSView()
        for view in [bar, web] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            content.addSubview(view)
            view.leadingAnchor.constraint(equalTo: content.leadingAnchor).isActive = true
            view.trailingAnchor.constraint(equalTo: content.trailingAnchor).isActive = true
        }
        bar.topAnchor.constraint(equalTo: content.topAnchor).isActive = true
        web.topAnchor.constraint(equalTo: bar.bottomAnchor).isActive = true
        web.bottomAnchor.constraint(equalTo: content.bottomAnchor).isActive = true
        window.contentView = content
        window.center()
        watch = [
            web.observe(\.url) { [weak self] web, _ in
                guard let self = self, let url = web.url, url.scheme != "about" else { return }
                if self.address.currentEditor() == nil { self.address.stringValue = url.absoluteString }
            },
            web.observe(\.title) { [weak self] web, _ in self?.window.title = web.title.flatMap { $0.isEmpty ? nil : $0 } ?? "Browse" },
        ]
        refresh()
    }

    func show() {
        blocked = false
        window.makeKeyAndOrderFront(nil)
        if web.url == nil || web.url?.scheme == "about" { window.makeFirstResponder(address) }
    }

    func block() {
        blocked = true
        web.stopLoading()
        web.loadHTMLString("<body style='font:16px system-ui;padding:3em'><h2>Your VPN is off</h2><p>This page was closed so that nothing goes over your normal line. Connect your VPN, then click Browse again.", baseURL: nil)
    }

    func open(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !blocked else { return }
        var target = URL(string: t.contains("://") ? t : "https://" + t)
        if t.contains(" ") || !t.contains(".") || target?.host == nil {
            var search = URLComponents(string: "https://duckduckgo.com/")!
            search.queryItems = [URLQueryItem(name: "q", value: t)]
            target = search.url
        }
        if let url = target, ["http", "https"].contains(url.scheme?.lowercased() ?? "") { web.load(URLRequest(url: url)) }
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        guard selector == #selector(NSResponder.insertNewline(_:)) else { return false }
        open(address.stringValue)
        window.makeFirstResponder(web)
        return true
    }

    // Everything a page reports is only shown in the menu; nothing downloads without a click.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let m = message.body as? [String: Any], let url = m["url"] as? String, url.count < 6001,
              let scheme = URL(string: url)?.scheme, ["http", "https"].contains(scheme) else { return }
        let text = { (key: String) in String((m[key] as? String ?? "").prefix(key == "ref" ? 4000 : 400)) }
        if found.contains(where: { $0.url == url }) { return }
        if found.count >= 60 { found.removeFirst() }
        found.append(Found(url: url, kind: text("kind"), ref: text("ref"), title: text("title"), agent: text("agent")))
        refresh()
    }

    private func refresh() {
        download.title = found.isEmpty ? "Download" : "Download (\(found.count) found)"
    }

    @objc private func showFound() {
        let menu = NSMenu()
        func add(_ title: String, _ address: String?) {
            let item = NSMenuItem(title: title, action: #selector(choose(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = address
            menu.addItem(item)
        }
        add("This page or post", nil)
        menu.addItem(.separator())
        if found.isEmpty {
            menu.addItem(withTitle: "No video seen yet. Press play in the page, then look here again.", action: nil, keyEquivalent: "")
        }
        // Adaptive streams hold every quality, so they come first.
        let order = ["m3u8": 0, "mpd": 1]
        for (_, f) in found.enumerated().sorted(by: { (order[$0.element.kind] ?? 2, $0.offset) < (order[$1.element.kind] ?? 2, $1.offset) }) {
            let u = URL(string: f.url)
            let what = order[f.kind] == nil ? "File" : "Stream, all qualities"
            add("\(what): \(u?.lastPathComponent.prefix(50) ?? "video") from \(u?.host ?? "")", f.url)
        }
        menu.popUp(positioning: nil, at: NSPoint(x: 0, y: download.bounds.height + 4), in: download)
    }

    @objc private func choose(_ item: NSMenuItem) {
        let chosen = found.first { $0.url == item.representedObject as? String }
        web.configuration.websiteDataStore.httpCookieStore.getAllCookies { cookies in
            SignInWindow.write(cookies, to: self.file)
            if chosen == nil {
                if let url = self.web.url, url.scheme != "about" { self.pick(["page": true, "url": url.absoluteString]) }
            } else if let f = chosen {
                self.pick(["url": f.url, "ref": f.ref, "title": self.web.title.flatMap { $0.isEmpty ? nil : $0 } ?? f.title, "agent": f.agent])
            }
        }
    }

    func webView(_ web: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        found = []
        refresh()
    }

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let scheme = action.request.url?.scheme?.lowercased() ?? ""
        decisionHandler(["http", "https", "about", "blob", "data"].contains(scheme) && !(blocked && scheme.hasPrefix("http")) ? .allow : .cancel)
    }

    // Links that open a new tab stay here; advertising pop-ups are dropped.
    func webView(_ web: WKWebView, createWebViewWith config: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if action.navigationType == .linkActivated { web.load(action.request) }
        return nil
    }

    /// Used by the automatic test.
    func test(_ page: String, _ done: @escaping ([[String: String]]) -> Void) {
        show()
        open(page)
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
            self.web.evaluateJavaScript("document.querySelectorAll('video').forEach(v => { v.muted = true; v.play() }); 0", completionHandler: nil)
            DispatchQueue.main.asyncAfter(deadline: .now() + 4) { done(self.found.map { ["url": $0.url, "kind": $0.kind, "ref": $0.ref] }) }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
