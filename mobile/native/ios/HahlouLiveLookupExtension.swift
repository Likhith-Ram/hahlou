import Foundation

#if canImport(IdentityLookup)
import IdentityLookup

/// iOS 18+ Live Caller ID Lookup (OHTTP + Privacy Pass + PIR) extension
/// template for privacy-preserving real-time caller reputation queries.
@available(iOS 18.0, *)
@available(iOSApplicationExtension 18.0, *)
class HahlouLiveLookupExtension: LiveCallerIDLookupExtension {
  func context(for phoneNumber: String) async throws -> LiveCallerIDLookupExtensionContext {
    // Configure service URLs to point to Hahlou's OHTTP/PIR gateway in EAS production builds.
    let serviceURL = URL(string: "https://api.hahlou.app/v2/telecom/pir")!
    let tokenIssuerURL = URL(string: "https://api.hahlou.app/v2/telecom/privacy-pass")!
    return LiveCallerIDLookupExtensionContext(
      serviceURL: serviceURL,
      tokenIssuerURL: tokenIssuerURL,
      userTierToken: Data()
    )
  }
}
#endif
