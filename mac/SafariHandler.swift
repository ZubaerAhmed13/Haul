// The Safari extension inside Haul.app. Safari does not let web extensions reach a program on this
// Mac themselves, so this small part passes their messages on to Haul, and to nothing else.
import Foundation
import SafariServices

@objc(HaulSafariHandler)
final class HaulSafariHandler: NSObject, NSExtensionRequestHandling {
    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config)
    }()

    func beginRequest(with context: NSExtensionContext) {
        let item = context.inputItems.first as? NSExtensionItem
        let message = item?.userInfo?[SFExtensionMessageKey] as? [String: Any] ?? [:]
        let reply = { (answer: [String: Any]) in
            let response = NSExtensionItem()
            response.userInfo = [SFExtensionMessageKey: answer]
            context.completeRequest(returningItems: [response], completionHandler: nil)
        }
        guard let text = message["url"] as? String, let url = URL(string: text), url.scheme == "http",
              url.host == "127.0.0.1", let port = url.port, (47653...47662).contains(port), url.user == nil else {
            return reply(["error": "Not allowed"])
        }
        var request = URLRequest(url: url, timeoutInterval: min(120, (message["wait"] as? Double ?? 15000) / 1000))
        request.httpMethod = message["method"] as? String == "POST" ? "POST" : "GET"
        for name in ["X-Token", "X-Haul-Extension"] {
            request.setValue((message["headers"] as? [String: String])?[name], forHTTPHeaderField: name)
        }
        request.httpBody = (message["body"] as? String)?.data(using: .utf8)
        Self.session.dataTask(with: request) { data, response, error in
            guard let status = (response as? HTTPURLResponse)?.statusCode, let data = data else {
                return reply(["error": error?.localizedDescription ?? "No answer"])
            }
            reply(["status": status, "text": String(decoding: data, as: UTF8.self)])
        }.resume()
    }
}
