// The Mac window around Haul. It starts the Python part inside the app,
// shows its interface, and stops it again when you quit.
import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private var window: NSWindow!
    private var web: WKWebView!
    private var server: Process?
    private var quitting = false
    private var tries = 0

    private var data: URL {
        if let custom = ProcessInfo.processInfo.environment["HAUL_DATA"] { return URL(fileURLWithPath: custom) }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Haul")
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        web = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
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
        findServer { port in
            if let port = port { self.show(port) } else { self.startServer() }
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
        findServer { port in
            if let port = port { return self.show(port) }
            self.tries += 1
            if self.tries > 240 { return self.fail("The download part did not start.") }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForServer() }
        }
    }

    private func findServer(_ done: @escaping (Int?) -> Void) {
        guard let raw = try? Data(contentsOf: data.appendingPathComponent("port.json")),
              let json = try? JSONSerialization.jsonObject(with: raw) as? [String: Any],
              let port = json["port"] as? Int, let url = URL(string: "http://127.0.0.1:\(port)/ping") else { return done(nil) }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 2
        URLSession(configuration: config).dataTask(with: url) { body, _, _ in
            let answer = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async { done(answer?["app"] as? String == "haul" ? port : nil) }
        }.resume()
    }

    private func show(_ port: Int) {
        web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/")!))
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

    // MARK: web view

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        decisionHandler(url?.host == "127.0.0.1" || url?.scheme == "about" ? .allow : .cancel)
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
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

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
