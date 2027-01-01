import Foundation

/// A requested envelope, never an observation of free space. All dimensions
/// are metres above the aircraft origin. The cap is the hull at the last centre.
public struct LaunchColumn: Equatable, Sendable {
  public let pad: SIMD3<Double>
  public let halfWidth, top, rise: Double
  public init?(pad: SIMD3<Double>, halfWidth: Double, top: Double, rise: Double) {
    guard (pad*pad).sum().isFinite, (0.1...3).contains(halfWidth),
      (0.1...3).contains(rise), top > rise, top <= 5 else { return nil }
    self.pad = pad
    self.halfWidth = halfWidth
    self.top = top
    self.rise = rise
  }

  /// Pure containment predicate. Caller independently verifies start, phase,
  /// identity, freshness, support, sensor health, obstructions and stopping.
  public func containsClimb(from a: SIMD3<Double>, to b: SIMD3<Double>, half h: SIMD3<Double>) -> Bool {
    let d = b-a
    guard d.x == 0, d.z == 0, d.y > 0, (h*h).sum().isFinite,
      h.min() > 0, (a-pad).y >= -0.04, (b-pad).y <= rise else { return false }
    let p = a-pad
    return abs(p.x)+h.x <= halfWidth && abs(p.z)+h.z <= halfWidth && (b-pad).y+h.y <= top
  }

  /// Pad-relative 16 cm inspection bins, clipping at each outer face.
  /// These identifiers deliberately have no conversion to the flight map.
  public var targets: [SIMD3<Double>] {
    let n = Int(ceil(2*halfWidth/0.16))
    let m = Int(ceil(top/0.16))
    var points = [SIMD3<Double>]()
    for i in 0..<n {
      for j in 0..<n {
        let x = halfWidth * ((Double(i)+0.5)*2/Double(n)-1)
        let z = halfWidth * ((Double(j)+0.5)*2/Double(n)-1)
        for k in 0..<m {
          points.append([x,top*(Double(k)+0.5)/Double(m),z])
        }
      }
    }
    return points
  }
}

public struct LaunchReviewContext: Equatable, Sendable {
  public var aircraft, phone, mission, start, tracking: UUID
  public var column: LaunchColumn
  public init(aircraft: UUID, phone: UUID, mission: UUID, start: UUID, tracking: UUID, column: LaunchColumn) {
    self.aircraft = aircraft
    self.phone = phone
    self.mission = mission
    self.start = start
    self.tracking = tracking
    self.column = column
  }
}

public enum LaunchInvalidation: CaseIterable, Sendable {
  case padMoved, trackingLost, touched, missionChanged, person, objection, landing, timeout, motion
}

/// Only a record of the person's response. No public constructor, serialization
/// or restoration. Confine inspection, receipt and consumption to one executor.
public final class LaunchResponse {
  public let context: LaunchReviewContext
  public let confirmedAt, expires: Double
  public private(set) var withdrawn = false
  fileprivate init(_ context: LaunchReviewContext, time: Double, expires: Double) {
    self.context = context
    confirmedAt = time
    self.expires = expires
  }
  fileprivate func withdraw() { withdrawn = true }
  public private(set) var attempted = false

  /// Retire the response on the guard's serial executor even if the
  /// corresponding start subsequently fails. No flight decision here.
  public func recordAttempt() { attempted = true }
}

/// Guard seam. Implement once at the aircraft, never once per phone or guard
/// preview. Consume atomically on one actual start and retire even on failure.
/// No implementation is installed by the app.
public protocol LaunchReviewConsumer: AnyObject {
  func take(_ response: LaunchResponse, current: LaunchReviewContext, at time: Double) -> Bool
  func end()
}

public final class LaunchInspection {
  public enum State: Equatable { case inspect, stepBack, confirm, waiting, blocked, restart }
  public let context: LaunchReviewContext
  public let points: [SIMD3<Double>]
  public private(set) var passed = Set<Int>()
  public private(set) var viewed = Set<Int>()
  public private(set) var path = [SIMD3<Double>]()
  public private(set) var reason: LaunchInvalidation?
  public var missing: [Int] { points.indices.filter { !passed.contains($0) && !viewed.contains($0) } }
  private var first: Double?
  private var last = -Double.infinity
  private var good = 0
  private var outside = false
  private var response: LaunchResponse?
  private let radius: SIMD3<Double>
  public init(_ context: LaunchReviewContext) {
    self.context = context
    let c = context.column
    points = c.targets
    let w = c.halfWidth/ceil(2*c.halfWidth/0.16)
    radius = [w,c.top/(2*ceil(c.top/0.16)),w]
  }

  public func invalidate(_ event: LaunchInvalidation) {
    if reason == nil { reason = event }
    response?.withdraw()
  }

  /// Pad-relative optical centre, including a bound for its position on
  /// the phone. Count the device centre only. Never assume a hand size.
  /// visible requires an unobstructed, locally exposed view of the target.
  /// Missing or uncertain visibility must return false.
  public func observe(time: Double, phone: SIMD3<Double>, error: Double?,
    sharpAndLit: Bool, objection: Bool, visible: (SIMD3<Double>) -> Bool) {
    if objection { invalidate(.objection); return }
    guard reason == nil else { return }
    guard let e = error, (0...0.04).contains(e), time.isFinite, (phone*phone).sum().isFinite
    else { invalidate(.trackingLost); return }
    if let prev = path.last {
      let dt = time-last
      let v = phone-prev
      guard dt > 0, dt <= 0.30, (v*v).sum() <= pow(1.1*dt+0.004,2) else {
        invalidate(.motion)
        return
      }
    } else {
      guard hypot(phone.x,phone.z)+e < 0.20 else { invalidate(.padMoved); return }
      first = time
    }
    guard let first, time-first <= 18, path.count < 1200 else { invalidate(.timeout); return }
    last = time
    path.append(phone)
    outside = max(abs(phone.x),abs(phone.z)) > context.column.halfWidth+0.085+e
    if response != nil {
      if !outside { invalidate(.person) }
      return
    }
    if sharpAndLit { good += 1 }
    for i in points.indices where !passed.contains(i) {
      let d = points[i]-phone
      if abs(d.x)+e <= radius.x && abs(d.y)+e <= radius.y && abs(d.z)+e <= radius.z {
        passed.insert(i)
        viewed.remove(i)
      } else if sharpAndLit && !viewed.contains(i) && (d*d).sum() <= pow(1.75-e,2)
        && visible(points[i]) {
        viewed.insert(i)
      }
    }
  }

  public func state(at time: Double) -> State {
    if let reason { return reason == .objection || reason == .person ? .blocked : .restart }
    guard let first else { return .inspect }
    if !time.isFinite || time < last || time-first > 18 || time-last >= 3 {
      invalidate(.timeout)
      return .restart
    }
    if let response {
      if time >= response.expires { invalidate(.timeout); return .restart }
      return .waiting
    }
    guard good*4 >= path.count*3, good >= 12, passed.count+viewed.count == points.count,
      path.contains(where: { $0.y < 0.42 }), path.contains(where: { $0.y >= 0.74 })
    else { return .inspect }
    return outside ? .confirm : .stepBack
  }

  public func confirm(_ current: LaunchReviewContext, at time: Double) -> LaunchResponse? {
    guard current == context else { invalidate(.missionChanged); return nil }
    guard state(at:time) == .confirm, let first else { return nil }
    let answer = LaunchResponse(context,time:time,expires:min(first+18,last+3))
    response = answer
    return answer
  }
}
