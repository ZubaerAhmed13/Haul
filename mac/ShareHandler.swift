// "Haul" in the Share menu of Safari and other apps. It passes one address on to Haul, and does nothing else.
import Cocoa

@objc(HaulShare)
final class HaulShare: NSViewController {
    override func loadView() { view = NSView(frame: NSRect(x: 0, y: 0, width: 1, height: 1)) }

    override func viewDidLoad() {
        super.viewDidLoad()
        let parts = (extensionContext?.inputItems as? [NSExtensionItem] ?? []).flatMap { $0.attachments ?? [] }
        guard let part = parts.first(where: { $0.hasItemConformingToTypeIdentifier("public.url") }) else { return done() }
        part.loadItem(forTypeIdentifier: "public.url", options: nil) { item, _ in
            let url = item as? URL ?? (item as? Data).flatMap { URL(dataRepresentation: $0, relativeTo: nil) }
            DispatchQueue.main.async {
                if let url = url, ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                    var go = URLComponents()
                    (go.scheme, go.host) = ("haul", "add")
                    go.queryItems = [URLQueryItem(name: "url", value: url.absoluteString)]
                    go.percentEncodedQuery = go.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
                    if let link = go.url { NSWorkspace.shared.open(link) }
                }
                self.done()
            }
        }
    }

    private func done() { extensionContext?.completeRequest(returningItems: nil, completionHandler: nil) }
}
