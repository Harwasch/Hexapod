import CTracking
@_spi(RegisteredGround) import DroneKit
import Foundation

/// One per spin frame and sortie. A new inbound reference must have
/// independent depth and match the original spin or climb.
public struct LandingCheck: Sendable {
  private let spin, approach: [SpinScan.Keyframe]
  private let pad: SpinPad?
  private let home: SIMD3<Double>
  private var references = GroundReferences()
  private var history = LandingHistory()
  private var sortie: Double?

  /// hardRangeLimit is an independently established cap on multiplicative
  /// spin noise. Leave it absent for a sensor reporting only a sigma.
  public init(scan: SpinScan, hardRangeLimit: Double? = nil) {
    home = scan.launch.position
    let frames = scan.keyframes.filter { $0.depth.camera.isDownward }
    spin = frames
    approach = scan.keyframes.filter { $0.depth.camera.canSeeGround && !$0.depth.camera.isDownward }
    pad = hardRangeLimit.flatMap { SpinPad(frames: frames, home: scan.launch.position, limit: $0) }
  }

  public mutating func learn(_ frame: CameraFrame, depth: DepthView, pose: PoseEstimate,
    telemetry: Telemetry, since start: Double)
  {
    guard sortie != start, !references.entries.contains(where: { $0.depth == nil && $0.picture.time >= start }),
      telemetry.flight == .takingOff, (0...4).contains(frame.time - start),
      abs(frame.time - telemetry.receivedAt) <= 0.15, pose.time == frame.time,
      pose.preciseCameraLock(), let p = pose.body?.position,
      hypot(p.x - home.x, p.z - home.z) + pose.positionBound(age: 0) <= 0.15,
      depth.time == frame.time, depth.camera == pose.camera, depth.camera.isDownward,
      let bound = depth.positionBound, bound >= pose.positionBound(age: 0), bound <= 0.05,
      (0...0.05).contains(depth.relativeError), frame.lens.calibrated, depth.lens.calibrated
    else { return }
    references.insert(.init(picture: frame, depth: depth))
  }

  /// The spin already measured support. A hover need not produce stereo
  /// depth. Freeze the first stopped, downward picture before any approach.
  @discardableResult
  public mutating func learnClimb(_ frame: CameraFrame, pose: PoseEstimate,
    telemetry: Telemetry, since start: Double) -> Bool
  {
    guard sortie != start, start >= 0, (0...8).contains(frame.time - start),
      telemetry.flight == .takingOff || telemetry.flight == .flying,
      abs(frame.time - telemetry.receivedAt) <= 0.15, pose.time == frame.time,
      pose.preciseCameraLock(), let camera = pose.camera, camera.isDownward,
      let p = pose.body?.position, let v = pose.velocity, (v * v).sum() <= 0.01,
      let y = pad?.height(at: home), (2.0...2.25).contains(camera.position.y - y),
      frame.lens.calibrated, frame.lens.checked(frame.width, frame.height, count: frame.luma.count) != nil
    else { return false }
    let bound = pose.positionBound(age: 0)
    guard bound <= 0.05, hypot(p.x - home.x, p.z - home.z) + bound <= 0.15,
      !references.entries.contains(where: { $0.depth == nil && $0.picture.time >= start })
    else { return false }
    references.insert(.init(picture: frame, camera: camera, bound: bound, depth: nil, verified: nil))
    return true
  }

  public struct Assessment: Sendable {
    public enum Status: String, Sendable {
      case unavailable, noReference, outOfView, unknownShaft, blocked, uncertainDepth
      case unmatched, changedOrPoorQuality, comparisonFailed, waitingForRepeat, vetoed, matched
    }
    public let status: Status
    public let minimumHeight: Double?
    public let view: LandingView?
    public let coverage: LandingCoverage?
    public fileprivate(set) var proofSince: Double?
    public fileprivate(set) var twiceSeen = 0
    fileprivate var match: GroundMatch?
    var registered: Bool { match != nil }
    fileprivate(set) var searchRejection: Int32 = 0
    fileprivate(set) var firstVeto: Int32 = 0

    fileprivate init(_ status: Status, _ height: Double? = nil, _ view: LandingView? = nil,
      coverage: LandingCoverage? = nil) {
      self.coverage = coverage
      self.status = status
      self.minimumHeight = height
      self.view = view
    }
  }

  /// Whole-flight entry. Retain the time of the oldest required second
  /// sighting separately. The guard still checks the live exposure stamp.
  public mutating func observe(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    telemetry: Telemetry, profile: DroneProfile, map: any FreeSpace, since start: Double,
    depth: DepthView? = nil) -> Assessment
  {
    if sortie != start { history = LandingHistory(); sortie = start }
    var item = assess(frame, pose: pose, now: now, telemetry: telemetry, profile: profile,
      map: map, since: start)
    let changed = item.status == .changedOrPoorQuality || item.status == .comparisonFailed
      || item.status == .blocked || item.status == .unmatched
    let proof = history.record(frame, now: now, area: item.view?.surface, changed: changed,
      match: item.match)
    guard let view = item.view else { return item }
    if proof.since == nil {
      let match = item.match
      item = Assessment(proof.vetoed ? .vetoed : .waitingForRepeat, item.minimumHeight,
        coverage: item.coverage)
      item.match = match
    } else if let d = depth, d.time == frame.time, d.camera == pose.camera,
      let bound = d.positionBound, bound >= pose.positionBound(age: 0), bound <= 0.05,
      (0.5...2.1).contains(d.camera.position.y - view.surface.centre.y),
      telemetry.flight == .flying, !d.camera.isDownward,
      let measured = Self.measure(d, centre: view.surface.centre, width: view.surface.halfWidth,
        top: view.surface.clearThrough, source: .depth(d.time)),
      measured.error + measured.relief <= 0.05 {
      let original: Bool
      switch view.surface.source {
      case .spin: original = true
      case .depth(let stamp):
        original = references.entries.contains { $0.verified == nil && $0.picture.time == stamp }
      }
      if original {
        references.insert(.init(picture: frame, depth: d), verified: view.surface)
      }
    }
    item.twiceSeen = proof.twice
    item.proofSince = proof.since
    return item
  }

  /// Single-frame diagnostic. Use observe for consecutive flight evidence.
  /// A positive shaft query proves empty air. It supplies no texture and
  /// cannot replace the independent historic ranges or the live exposure.
  public func assess(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    telemetry: Telemetry, profile: DroneProfile, map: any FreeSpace, since start: Double)
    -> Assessment
  {
    let age = now - min(pose.time, telemetry.receivedAt)
    guard profile.simulated, frame.lens == profile.lens, pose.time == frame.time,
      start >= 0, frame.time >= start, telemetry.receivedAt <= now,
      (0...0.15).contains(age), pose.preciseCameraLock(age: age),
      let p = pose.body?.position, let camera = pose.camera, camera.canSeeGround,
      let brake = profile.fullStick?.braking
    else { return Assessment(.unavailable) }
    let r = (profile.halfExtents * profile.halfExtents).sum().squareRoot() + 0.08
      + pose.sweepBound(age: age, speed: 0, braking: brake, wind: profile.wind)
    guard (0.05...0.9).contains(r) else { return Assessment(.unavailable) }
    // A prior oblique spin view may have much less foreshortening
    // mismatch. Select it by geometry alone, before seeing residuals.
    let similar: [SpinScan.Keyframe] = camera.isDownward ? [] : approach.filter { key in
      let old = key.depth.camera
      let d = old.position - camera.position
      let dot = (old.rotation * camera.rotation).sum()
      return (d * d).sum() <= 0.04 && abs(dot) > 0.998
    }
    let target = camera.isDownward ? p : SIMD3(home.x, p.y, home.z)
    let prior = references.closest(to: camera, target: target, radius: r + 0.05,
      since: start, before: frame.time)
    func cost(_ q: Pose) -> Double {
      let d = q.position - camera.position
      return (d * d).sum() + 8 * (1 - abs((q.rotation * camera.rotation).sum()))
    }
    let original = (similar.isEmpty ? spin : similar).min {
      cost($0.depth.camera) < cost($1.depth.camera)
    }
    let flight = prior.map { item in
      item.verified == nil || cost(item.camera) <= (original.map { cost($0.depth.camera) } ?? .infinity)
    } ?? false
    let key: GroundReferences.Entry
    if flight, let prior { key = prior }
    else if let old = original, let bound = old.depth.positionBound {
      key = .init(picture: old.picture, camera: old.depth.camera, bound: bound,
        depth: old.depth, verified: nil)
    } else { return Assessment(.noReference) }
    let drift = key.bound
    guard (0...0.05).contains(drift) else { return Assessment(.noReference) }
    let width = r + 0.05 + drift
    let shaft = map.landingShaft(at: target, halfExtents: .init(repeating: width))
    let support = key.verified == nil ? pad : nil
    let y: Double
    if let height = support?.height(at: target) { y = height }
    else if case .clear(let height, _) = shaft { y = height }
    else if let support = map.ground(at: [target.x, target.z]) { y = support.height }
    else { return Assessment(shaft == .blocked ? .blocked : .unknownShaft) }
    let centre = SIMD3(target.x, y, target.z)
    var projection = pose
    var inspection = Inspection()
    func outcome(_ status: Assessment.Status, _ vertical: Double, _ view: LandingView? = nil)
      -> Assessment
    {
      let visibility = LandingVisibility(frame: frame, pose: projection, halfWidth: width,
        verticalError: vertical)
      let coverage = LandingCoverage(frame: frame, pose: projection, centre: centre,
        halfWidth: width, verticalError: vertical)
      var result = Assessment(status, visibility?.minimumHeight, view, coverage: coverage)
      result.match = inspection.match
      result.firstVeto = inspection.statistics.failure
      result.searchRejection = inspection.searchRejection
      return result
    }
    let provisional = drift + 0.10 + 0.04
    if case .blocked = shaft { return outcome(.blocked, provisional) }
    guard y.isFinite else { return Assessment(.uncertainDepth) }
    let measured = support?.surface(centre: centre, width: width, top: p.y + width)
    let single = support == nil ? key.depth.flatMap {
      Self.measure($0, centre: centre, width: width, top: p.y + width,
        source: flight ? .depth($0.time) : .spin)
    } : nil
    guard let surface = measured ?? single
    else { return outcome(.uncertainDepth, provisional) }
    var vertical = drift + surface.error + surface.relief + 0.04
    switch shaft {
    case .clear(let height, let seen):
      guard seen >= start, seen <= frame.time, abs(height - y) <= surface.error + surface.relief
      else { return outcome(.unknownShaft, vertical) }
    case .unknown:
      let distance = target.y - width - y - surface.error - surface.relief - drift
      guard distance > 0, map.freeTravel(from: target, along: [0, -1, 0],
        halfExtents: .init(repeating: width), limit: distance) == distance
      else { return outcome(.unknownShaft, vertical) }
    case .blocked: return outcome(.blocked, vertical)
    }
    inspection = Self.inspect(frame, pose: pose, now: now, entry: key, surface: surface,
      drift: drift, pad: measured == nil ? nil : support)
    if let aligned = inspection.aligned, let fit = inspection.match {
      projection.camera = aligned
      vertical += fit.error - 0.04
    }
    if inspection.statistics.failure == 2 { return outcome(.outOfView, vertical) }
    if inspection.statistics.failure == 3 { return outcome(.uncertainDepth, vertical) }
    guard inspection.statistics.right > 0 else { return outcome(.unmatched, vertical) }
    guard inspection.statistics.matched != 0 else { return outcome(.changedOrPoorQuality, vertical) }
    guard let view = inspection.view else { return outcome(.comparisonFailed, vertical) }
    if flight, let area = prior?.verified,
      abs(area.centre.y - y) > surface.error + area.error
    { return outcome(.uncertainDepth, vertical) }
    return outcome(.matched, vertical, view)
  }

  public static func compare(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    reference: SpinScan.Keyframe, surface: LandingSurface, drift: Double) -> LandingView?
  {
    inspect(frame, pose: pose, now: now, reference: reference, surface: surface, drift: drift).view
  }

  // Bench instrumentation only. A small residual is never a substitute for
  // the failable DroneKit initializer, even when the shape is well known.
  struct Inspection {
    var view: LandingView?
    var statistics = DTGround()
    var searchRejection: Int32 = 0
    var match: GroundMatch?
    var aligned: Pose?
  }

  static func inspect(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    reference: SpinScan.Keyframe, surface s: LandingSurface, drift: Double,
    pad: SpinPad? = nil) -> Inspection
  {
    guard let bound = reference.depth.positionBound else { return Inspection() }
    return inspect(frame, pose: pose, now: now, entry: .init(picture: reference.picture,
      camera: reference.depth.camera, bound: bound, depth: reference.depth, verified: nil),
      surface: s, drift: drift, pad: pad)
  }

  static func inspect(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    entry: GroundReferences.Entry, surface s: LandingSurface, drift: Double,
    pad: SpinPad? = nil) -> Inspection
  {
    let old = entry.picture, bound = entry.bound
    let age = now - frame.time
    let window = pose.positionBound(age: age) + drift + 0.025
    guard (0...0.15).contains(age), pose.time == frame.time, pose.preciseCameraLock(age: age),
      let camera = pose.camera, camera.canSeeGround, entry.camera.canSeeGround,
      (s.centre * s.centre).sum() < 1e8,
      (0.15...3).contains(camera.position.y - s.centre.y),
      (0.15...3).contains(entry.camera.position.y - s.centre.y),
      (0.05...1).contains(s.halfWidth), (0...0.1).contains(s.relief), (0...0.05).contains(s.error),
      old.time >= 0, old.time < frame.time, old.luma != frame.luma,
      (0...0.05).contains(bound), drift >= bound, window <= 0.40,
      frame.lens.calibrated, old.lens.calibrated,
      let live = frame.lens.checked(frame.width, frame.height, count: frame.luma.count),
      let prior = old.lens.checked(old.width, old.height, count: old.luma.count)
    else { return Inspection() }
    var grid = prior
    if let d = entry.depth {
      guard d.time == old.time, (0...0.1).contains(d.relativeError), d.lens.calibrated,
        let lens = d.lens.checked(d.width, d.height, count: d.metres.count)
      else { return Inspection() }
      grid = lens
    } else if pad == nil { return Inspection() }
    if case .depth(let stamp) = s.source, stamp != old.time { return Inspection() }
    var pixels = [UInt8](repeating: 0, count: frame.luma.count)
    let c = DTVec(x: s.centre.x, y: s.centre.y, z: s.centre.z)
    let origin = pad?.origin ?? .zero
    let colour = frame.rgb?.count == frame.luma.count * 3 && old.rgb?.count == old.luma.count * 3
    var result = Inspection()
    let fit = dt_pad_search(live, camera.padPose, frame.luma, prior, entry.camera.padPose, old.luma,
      c, s.halfWidth, window)
    guard fit.error > 0 else {
      result.statistics.failure = 4
      result.searchRejection = fit.rejection
      return result
    }
    let q = fit.pose
    let aligned = Pose(position: [q.p.x, q.p.y, q.p.z], rotation: [q.x, q.y, q.z, q.w])
    result.aligned = aligned
    result.match = GroundMatch(time: old.time, error: fit.error, offset: aligned.position - camera.position,
      angle: fit.angle, scale: fit.scale)
    let uncertainty = drift + fit.error
    guard let region = LandingRaster(surface: s, drift: uncertainty, aligned: aligned, picture: frame)
    else {
      result.statistics.failure = 2
      return result
    }
    let stats = dt_ground(live, q, frame.luma, prior, entry.camera.padPose, old.luma,
      grid, entry.depth?.metres ?? [], bound, entry.depth?.relativeError ?? 0, c, s.halfWidth, s.relief + s.error + uncertainty,
      fit, region.edges,
      DTVec(x: origin.x, y: origin.y, z: origin.z), pad == nil ? 0 : Int32(SpinPad.side),
      SpinPad.step, pad?.intervals ?? [], &pixels, frame.rgb ?? [], old.rgb ?? [],
      colour ? 1 : 0)
    result.statistics = stats
    guard stats.matched != 0 else { return result }
    var registered = [UInt8?](repeating: nil, count: pixels.count)
    for y in Int(stats.top)...Int(stats.bottom) {
      for x in Int(region.edges[2 * y])...Int(region.edges[2 * y + 1]) {
        let i = y * frame.width + x
        registered[i] = pixels[i]
      }
    }
    result.view = LandingView(registered: s, drift: uncertainty, camera: camera,
      aligned: aligned, picture: frame, reference: registered)
    return result
  }

  /// Direct support in every cell, including both edges. Never average
  /// the registration bound down with the number of rays.
  static func measure(_ d: DepthView, centre: SIMD3<Double>, width: Double, top: Double,
    source: LandingSurface.Source) -> LandingSurface?
  {
    guard let bound = d.positionBound, (0...0.05).contains(bound),
      d.camera.canSeeGround, d.lens.calibrated, (0...0.1).contains(d.relativeError),
      d.metres.count <= 65536, d.lens.checked(d.width, d.height, count: d.metres.count) != nil,
      (0.05...1).contains(width), top.isFinite else { return nil }
    let n = Int(ceil(2 * width / 0.08))
    let step = 2 * width / Double(n)
    var counts = [Int](repeating: 0, count: n * n)
    var sums = [Double](repeating: 0, count: n * n)
    var low = Double.infinity, high = -Double.infinity, error = 0.0
    for (i, value) in d.metres.enumerated() where value > 0 && value.isFinite {
      let x = ((Double(i % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
      let y = (d.lens.cy - (Double(i / d.width) + 0.5) / Double(d.height)) / d.lens.fy
      let ray = d.camera.padRotate([x, y, -1]) * Double(value)
      let a = d.camera.position + ray - centre
      guard abs(a.x) <= width, abs(a.z) <= width else { continue }
      let e = bound + 3 * d.relativeError * (ray * ray).sum().squareRoot()
      guard abs(a.y) + e <= 0.05 else { return nil }
      error = max(error, e)
      low = min(low, a.y)
      high = max(high, a.y)
      let col = min(n - 1, Int((a.x + width) / step))
      let row = min(n - 1, Int((a.z + width) / step))
      counts[row * n + col] += 1
      sums[row * n + col] += a.y
    }
    guard let minimum = counts.min(), minimum >= 2 else { return nil }
    let heights = zip(sums, counts).map { $0 / Double($1) }
    var slope = 0.0
    for i in heights.indices {
      let dx = heights[i % n == 0 ? i + 1 : i - 1] - heights[i]
      let dz = heights[i < n ? i + n : i - n] - heights[i]
      slope = max(slope, atan(hypot(dx, dz) / step))
    }
    guard slope <= 0.14, high - low + 2 * error <= 0.10 else { return nil }
    return LandingSurface(source: source, centre: centre, halfWidth: width, error: error,
      slope: slope, relief: high - low, clearThrough: top, minimumReturns: minimum)
  }
}

extension Pose {
  var padPose: DTPose {
    DTPose(p: DTVec(x: position.x, y: position.y, z: position.z),
      x: rotation.x, y: rotation.y, z: rotation.z, w: rotation.w)
  }
  var canSeeGround: Bool {
    (position * position).sum() < 1e8 && abs((rotation * rotation).sum() - 1) <= 1e-5
      && padRotate([0, 0, -1]).y < -0.70
  }
  var isDownward: Bool {
    (position * position).sum() < 1e8 && abs((rotation * rotation).sum() - 1) <= 1e-5 && padRotate([0, 0, -1]).y < -0.965
  }
  func padRotate(_ v: SIMD3<Double>) -> SIMD3<Double> {
    let q = rotation
    let u = SIMD3(q.x, q.y, q.z)
    func cross(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> SIMD3<Double> {
      [a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x]
    }
    return v + 2 * cross(u, v * q.w + cross(u, v))
  }
}
