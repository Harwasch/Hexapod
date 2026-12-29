import AVFoundation
import SwiftUI
import Vision
import VisionKit

/// Only Hex URLs leave this scanner. Approval always requires another tap.
@MainActor struct PairScanner: UIViewControllerRepresentable {
  let onScan: (PairingLink.Destination) -> Void
  let rejected: () -> Void
  let unavailable: () -> Void

  func makeCoordinator() -> Coordinator { Coordinator(onScan, rejected: rejected) }

  func makeUIViewController(context: Context) -> DataScannerViewController {
    let scanner = DataScannerViewController(
      recognizedDataTypes: [.barcode(symbologies: [.qr])],
      recognizesMultipleItems: false, isGuidanceEnabled: false, isHighlightingEnabled: true)
    scanner.delegate = context.coordinator
    let coordinator = context.coordinator
    coordinator.start = Task { @MainActor [weak scanner] in
      let allowed = await AVCaptureDevice.requestAccess(for: .video)
      guard !Task.isCancelled, let scanner else { return }
      guard allowed, DataScannerViewController.isAvailable else { unavailable(); return }
      do { try scanner.startScanning() } catch { unavailable() }
    }
    return scanner
  }

  func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {}

  static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
    coordinator.start?.cancel()
    scanner.stopScanning()
  }

  @MainActor final class Coordinator: NSObject, DataScannerViewControllerDelegate {
    var start: Task<Void, Never>?
    private var receive: ((PairingLink.Destination) -> Void)?
    private let rejected: () -> Void
    init(_ receive: @escaping (PairingLink.Destination) -> Void, rejected: @escaping () -> Void) {
      self.receive = receive
      self.rejected = rejected
    }

    func dataScanner(_ dataScanner: DataScannerViewController, didAdd addedItems: [RecognizedItem],
      allItems: [RecognizedItem]) {
      for item in addedItems {
        guard case .barcode(let barcode) = item, let receive else { continue }
        guard case .accepted(let destination) = PairingLink.Scan(barcode.payloadStringValue) else {
          rejected()
          continue
        }
        self.receive = nil
        dataScanner.stopScanning()
        receive(destination)
        return
      }
    }
  }
}
