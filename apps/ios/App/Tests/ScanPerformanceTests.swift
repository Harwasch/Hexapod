import Capture
import Foundation
import LiveSplat
import XCTest

@testable import AppSupport

/// Discovered by the existing packages.py simulator CI job, as well as Linux swift test.
final class ScanPerformanceTests: XCTestCase {
  func testFiveMinuteAdmissionPerformance() {
    measure {
      var cadence = CaptureCadence()
      var recorded = 0
      let start = DispatchTime.now().uptimeNanoseconds
      for frame in 0..<18_000 {
        if cadence.admit(1000 + Double(frame) / 60) { recorded += 1 }
      }
      let mean = Double(DispatchTime.now().uptimeNanoseconds - start) / 18_000
      XCTAssertEqual(recorded, 4500)
      print("Capture admission mean ns/frame=\(mean)")
      #if os(iOS) && !targetEnvironment(simulator)
        XCTAssertLessThan(mean, 500_000)
      #endif
    }
  }
}

extension ScanPerformanceTests {
  func testBlockedMeshWorkerCannotBackpressureRecording() {
    measure {
      var mesh = MeshAdmission()
      var capture = CaptureCadence()
      var recorded = 0, offered = 0
      for i in 0..<18_000 {
        let t = 1000 + Double(i) / 60
        if capture.admit(t) { recorded += 1 }
        if mesh.admit(t) { offered += 1 }
        if i % 60 == 59 { mesh.complete() }
      }
      XCTAssertEqual(offered, 300)
      XCTAssertEqual(recorded, 4500)
    }
  }
}
