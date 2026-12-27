import Foundation
import LiveLink
import Synchronization

#if os(iOS)
  import Network
#endif

/// Shared by the AR delegate, the room callbacks and the segment actor.
/// Only scalar observations cross the lock, never I/O or a suspension.
final class ScanUplink: Sendable {
  let budget: Mutex<UplinkBudget>
  let pathSatisfied = Mutex(true)
  #if os(iOS)
    private let monitor = NWPathMonitor()
    deinit { monitor.cancel() }

    func monitorPath() {
      pathSatisfied.withLock { $0 = false }
      budget.withLock {
        $0.cellular = true  // fail closed until the first path arrives
        $0.allowCellular = UserDefaults.standard.bool(forKey: ScanPreferences.cellularUploads)
      }
      monitor.pathUpdateHandler = { [weak self] path in
        self?.budget.withLock {
          $0.cellular =
            path.status != .satisfied || path.usesInterfaceType(.cellular) || path.isExpensive
        }
        self?.pathSatisfied.withLock { $0 = path.status == .satisfied }
      }
      monitor.start(queue: DispatchQueue(label: "hex.scan.uplink"))
    }
  #endif

  init(now: @escaping @Sendable () -> ContinuousClock.Instant = { .now }) {
    budget = Mutex(UplinkBudget(now: now))
  }

  private let reliable = Mutex<[ContinuousClock.Instant]>([])

  func beginReliable() -> ContinuousClock.Instant {
    reliable.withLock {
      let start = ContinuousClock.now
      $0.append(start)
      return start
    }
  }

  func endReliable(_ start: ContinuousClock.Instant) {
    reliable.withLock {
      if let index = $0.firstIndex(of: start) { $0.remove(at: index) }
    }
    budget.withLock { $0.reliableWait(start.duration(to: .now)) }
  }

  func pressure(_ data: Data) {
    struct Pressure: Decodable {
      let lagMs: Double?
      let behindMs: Double?
      let seconds: Double?
    }
    guard let report = try? JSONDecoder().decode(Pressure.self, from: data),
      let delay = (report.lagMs ?? report.behindMs).map({ $0 / 1000 }) ?? report.seconds
    else { return }
    budget.withLock { $0.pressure(seconds: delay) }
  }

  var sendingReliable: Bool { reliable.withLock { !$0.isEmpty } }

  var plan: UplinkBudget.Plan {
    let oldest = reliable.withLock { $0.first }
    return budget.withLock { controller in
      #if os(iOS)
        let process = ProcessInfo.processInfo
        controller.lowPower = process.isLowPowerModeEnabled
        switch process.thermalState {
        case .nominal: controller.heat = .nominal
        case .fair: controller.heat = .fair
        case .serious: controller.heat = .serious
        case .critical: controller.heat = .critical
        @unknown default: controller.heat = .serious
        }
      #endif
      if let oldest { controller.reliableWait(oldest.duration(to: .now)) }
      return controller.plan()
    }
  }
}
