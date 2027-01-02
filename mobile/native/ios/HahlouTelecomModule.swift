import AVFoundation
import CallKit
import Foundation
import React

@objc(HahlouTelecom)
class HahlouTelecomModule: RCTEventEmitter, CXProviderDelegate {
  private static let appGroupId = "group.com.hahlou.app"
  private static let directoryFileName = "hahlou_call_directory.json"
  private static let callDirectoryExtId = "com.hahlou.app.CallDirectoryExtension"

  private var audioEngine: AVAudioEngine?
  private var callProvider: CXProvider?
  private var hasListeners = false

  override static func requiresMainQueueSetup() -> Bool {
    return false
  }

  override func supportedEvents() -> [String]! {
    return ["HahlouPcmChunk", "HahlouIncomingCall"]
  }

  override func startObserving() {
    hasListeners = true
  }

  override func stopObserving() {
    hasListeners = false
  }

  @objc
  func getRoleStatus(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    CXCallDirectoryManager.sharedInstance.getEnabledStatusForExtension(
      withIdentifier: Self.callDirectoryExtId
    ) { status, error in
      let enabled = (error == nil && status == .enabled)
      resolve([
        "callScreeningHeld": false,
        "defaultDialerHeld": false,
        "callDirectoryEnabled": enabled,
        "note": enabled
          ? "iOS Call Directory caller ID & block extension is enabled."
          : "Enable Hahlou in Settings > Phone > Call Blocking & Identification."
      ])
    }
  }

  @objc
  func syncCallDirectory(
    _ entries: [[String: Any]],
    resolver resolve: @escaping RCTPromiseResolveBlock,
    rejecter reject: @escaping RCTPromiseRejectBlock
  ) {
    guard let containerUrl = FileManager.default.containerURL(
      forSecurityApplicationGroupIdentifier: Self.appGroupId
    ) else {
      resolve(["synced": 0, "nativeApplied": false])
      return
    }
    let fileUrl = containerUrl.appendingPathComponent(Self.directoryFileName)
    do {
      let data = try JSONSerialization.data(withJSONObject: entries, options: [])
      try data.write(to: fileUrl, options: .atomic)
      CXCallDirectoryManager.sharedInstance.reloadExtension(
        withIdentifier: Self.callDirectoryExtId
      ) { err in
        resolve([
          "synced": entries.count,
          "nativeApplied": err == nil
        ])
      }
    } catch {
      reject("SYNC_ERROR", error.localizedDescription, error)
    }
  }

  @objc
  func startPcmStream(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    let session = AVAudioSession.sharedInstance()
    do {
      try session.setCategory(.playAndRecord, mode: .voiceChat, options: [.allowBluetooth])
      try session.setPreferredSampleRate(16_000)
      try session.setActive(true)

      let engine = AVAudioEngine()
      let inputNode = engine.inputNode
      let targetFormat = AVAudioFormat(
        commonFormat: .pcmFormatInt16,
        sampleRate: 16_000,
        channels: 1,
        interleaved: true
      )!
      let inputFormat = inputNode.outputFormat(forBus: 0)
      let converter = AVAudioConverter(from: inputFormat, to: targetFormat)

      inputNode.installTap(onBus: 0, bufferSize: 2048, format: inputFormat) { [weak self] buffer, _ in
        guard let self = self, self.hasListeners, let converter = converter else { return }
        let ratio = 16_000.0 / max(inputFormat.sampleRate, 1.0)
        let frameCap = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 64)
        guard let outBuf = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: frameCap) else { return }
        var error: NSError?
        var consumed = false
        converter.convert(to: outBuf, error: &error) { _, outStatus in
          if consumed {
            outStatus.pointee = .noDataNow
            return nil
          }
          consumed = true
          outStatus.pointee = .haveData
          return buffer
        }
        guard error == nil, let chData = outBuf.int16ChannelData else { return }
        let byteCount = Int(outBuf.frameLength) * MemoryLayout<Int16>.size
        let data = Data(bytes: chData[0], count: byteCount)
        self.sendEvent(withName: "HahlouPcmChunk", body: [
          "pcmBase64": data.base64EncodedString(),
          "sampleRate": 16_000
        ])
      }
      engine.prepare()
      try engine.start()
      self.audioEngine = engine
      resolve(true)
    } catch {
      reject("AUDIO_INIT_ERROR", error.localizedDescription, error)
    }
  }

  @objc
  func stopPcmStream(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    audioEngine?.inputNode.removeTap(onBus: 0)
    audioEngine?.stop()
    audioEngine = nil
    resolve(nil)
  }

  @objc
  func ensureCallKitProvider() {
    if callProvider != nil { return }
    let cfg = CXProviderConfiguration()
    cfg.supportsVideo = false
    cfg.maximumCallsPerCallGroup = 1
    cfg.supportedHandleTypes = [.phoneNumber]
    let provider = CXProvider(configuration: cfg)
    provider.setDelegate(self, queue: nil)
    callProvider = provider
  }

  func providerDidReset(_ provider: CXProvider) {}
}
