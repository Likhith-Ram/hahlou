import CallKit
import Foundation

/// Offline Call Directory App Extension reading sorted E.164 Int64 caller
/// identification & block entries written to the shared App Group container.
class HahlouCallDirectoryHandler: CXCallDirectoryProvider {
  private static let appGroupId = "group.com.hahlou.app"
  private static let directoryFileName = "hahlou_call_directory.json"

  override func beginRequest(with context: CXCallDirectoryExtensionContext) {
    context.delegate = self

    guard let containerUrl = FileManager.default.containerURL(
      forSecurityApplicationGroupIdentifier: Self.appGroupId
    ) else {
      context.completeRequest()
      return
    }

    let fileUrl = containerUrl.appendingPathComponent(Self.directoryFileName)
    guard
      let data = try? Data(contentsOf: fileUrl),
      let rawEntries = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]]
    else {
      context.completeRequest()
      return
    }

    var parsed: [(Int64, String, String)] = []
    for item in rawEntries {
      guard let phoneStr = item["phoneE164"] as? String else { continue }
      let digits = phoneStr.filter { $0.isNumber }
      guard let num = Int64(digits), num > 0 else { continue }
      let action = (item["action"] as? String) ?? "allow"
      let label = (item["label"] as? String) ?? "Hahlou Caller"
      parsed.append((num, action, label))
    }

    parsed.sort { $0.0 < $1.0 }
    var lastPhone: Int64 = -1
    for (num, action, label) in parsed {
      if num == lastPhone { continue }
      lastPhone = num
      if action == "block" {
        context.addBlockingEntry(withNextSequentialPhoneNumber: num)
      } else {
        context.addIdentificationEntry(withNextSequentialPhoneNumber: num, label: label)
      }
    }

    context.completeRequest()
  }
}

extension HahlouCallDirectoryHandler: CXCallDirectoryExtensionContextDelegate {
  func requestFailed(for extensionContext: CXCallDirectoryExtensionContext, withError error: Error) {
    NSLog("[HahlouCallDirectory] Request failed: %@", error.localizedDescription)
  }
}
