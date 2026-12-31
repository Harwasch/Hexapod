import DroneExplore
import DroneKit
import DroneSimulated
import Foundation

/// The simulator alone has exposure truth. Neither the guard nor the planner
/// can select the observation source or see a rejected exposure.
protocol SimTracking {
  var pictures: Int { get }
  var visual: Int { get }
  var coarse: Int { get }
  mutating func estimate(_ state: SimulationState) -> PoseEstimate
}

/// For reproducing a failure in a unit test. Never selected by a reporting run.
struct StandIn: SimTracking {
  let survey: Bool
  var pictures = 0, visual = 0, coarse = 0
  private var exposure = -Double.infinity
  init(survey: Bool) { self.survey = survey }
  mutating func estimate(_ state: SimulationState) -> PoseEstimate {
    let pose = state.estimate(survey: survey)
    if let v = state.video, v.time > exposure {
      exposure = v.time
      pictures += 1
      if pose.usableLock { visual += 1 }
    }
    return pose
  }
}

struct Observation {
  let time, delay: Double
  let camera: Pose
  let velocity: P
  let glare: Bool
  var codecLoss = 0.0
  var encoded = false
  var aided = false

  var valid: Bool {
    time.isFinite && time >= 0 && (0...0.5).contains(delay)
      && (0...1).contains(codecLoss) && velocity.norm < 100 && camera.position.norm < 1000
      && abs((camera.rotation * camera.rotation).sum() - 1) < 1e-5
  }
}

struct Evidence {
  static let names = [
    "anchors", "spread", "range", "distance", "turn", "transverse", "rotationShare",
    "blur", "light", "texture", "delay", "codecLoss", "gap", "newRoom", "age", "glare", "encoded",
    "pitchRate", "aided",
  ]
  var field = LandmarkField()
  var previous: Observation?
  var lastGood: Double?
  var first: Double?
  var pending: DepthView?

  init(world: SimulatedWorld) {
    for frame in world.spinScan(rgb: false).keyframes {
      field.observe(frame.depth, picture: frame.picture)
    }
  }

  /// Same causal features in the replay, validation and closed loop. In
  /// particular, never use C's post-update landmark or confidence columns.
  mutating func features(_ frame: Observation, world: SimulatedWorld) -> [Double]? {
    guard frame.valid, frame.time > (previous?.time ?? -.infinity) else { return nil }
    let dt = frame.time - (previous?.time ?? frame.time)
    let camera = frame.camera
    let axis = camera.rotate(P(0, 0, -1))
    let yaw = atan2(axis.x, -axis.z)
    let pitch = asin(max(-1, min(1, axis.y)))
    let lateral = frame.velocity.cross(axis).norm
    let turn =
      previous.map {
        2 * acos(min(1, abs(($0.camera.rotation * camera.rotation).sum()))) / max(0.001, dt)
      } ?? 0
    let pitchRate =
      previous.map {
        let old = $0.camera.rotate(P(0, 0, -1))
        return abs(pitch - asin(min(1, max(-1, old.y)))) / max(0.001, dt)
      } ?? 0
    let sample = world.render(camera: camera, width: 32, height: 18, time: frame.time, rgb: false)
    let depth = sample.depth
    let lens = depth.lens
    let dx = camera.rotate(P(1, 0, 0))
    let dy = camera.rotate(P(0, -1, 0))
    let support = field.visible(
      from: camera.position, yaw: yaw, pitch: pitch, lens: lens,
      include: {
        point in
        let v = point - camera.position
        let z = (v * axis).sum()
        guard z > 0 else { return false }
        let u = lens.cx + lens.fx * (v * dx).sum() / z
        let y = lens.cy + lens.fy * (v * dy).sum() / z
        guard (0..<1).contains(u), (0..<1).contains(y) else { return false }
        let measured = Double(depth.metres[Int(y * 18) * 32 + Int(u * 32)])
        return measured > 0 && abs(measured - z) < 0.08 * z + 0.05
      })
    let luma = sample.picture.luma
    var brightness = 0
    var edges = 0
    var candidate = depth
    for i in luma.indices {
      let v = Int(luma[i])
      brightness += v
      if i >= 32, i % 32 > 0, min(abs(v - Int(luma[i - 1])), abs(v - Int(luma[i - 32]))) >= 8 {
        edges += 1
      } else {
        candidate.metres[i] = 0
      }
    }
    let light = frame.glare ? 1 : Double(brightness) / Double(255 * luma.count)
    let texture = Double(edges) / Double(luma.count) * (1 - frame.codecLoss)
    candidate.texture = frame.glare ? 0 : 1 - frame.codecLoss
    pending = candidate
    first = first ?? frame.time
    let age = frame.time - (first ?? frame.time)
    let gap = lastGood.map { frame.time - $0 } ?? (age + 1)
    let range = max(0.25, support.range)
    let flow = lateral / range
    let blur = (turn + flow) * lens.fx * 480 / (30 + 90 * light)
    let beyond = world.doorway.map { camera.position.z < $0.z } ?? false
    let distance = (camera.position - world.launch.position).norm
    previous = frame
    // Link delays are measured in milliseconds. Do not split a tree on
    // floating point jitter between nominally identical frame intervals.
    func seconds(_ d: Double) -> Double { (d * 1000).rounded() / 1000 }
    return [
      Double(support.count), Double(support.cells), support.range, distance, turn, lateral,
      turn / (turn + flow + 0.001), blur, light, texture, seconds(frame.delay), frame.codecLoss,
      seconds(gap),
      beyond ? 1 : 0, seconds(age), frame.glare ? 1 : 0, frame.encoded ? 1 : 0, pitchRate,
      frame.aided ? 1 : 0,
    ]
  }

  mutating func accept() {
    guard let pending else { return }
    field.observe(pending)
    lastGood = previous?.time
    self.pending = nil
  }
}

struct Residual: Codable {
  let metres, sigma, confidence, velocityError: Double
  var valid: Bool {
    (0...100).contains(metres) && (0...100).contains(sigma) && confidence > 0.5
      && confidence <= 1 && (0...100).contains(velocityError)
  }
}

struct Outcome {
  var camera: Bool
  var residual: Residual?
  static var lost: Self { .init(camera: false, residual: nil) }
}

struct LossModel: Codable {
  struct Leaf: Codable {
    let cameraRate, usableRate: Double
    let visual, coarse: [Residual]
  }
  struct Node: Codable {
    var leaf: Leaf?
    var feature = 0, cut = 0.0, left = 0, right = 0
  }
  var features = Evidence.names
  var source = [String]()
  var nodes = [Node]()
  var validated = false
  var erasureRate = 0.0
  var encoded = false
  var valid: Bool {
    guard (0...1).contains(erasureRate), features == Evidence.names, !source.isEmpty,
      (1...1023).contains(nodes.count)
    else {
      return false
    }
    for (i, n) in nodes.enumerated() {
      if let l = n.leaf {
        guard (0...1).contains(l.usableRate), (0...l.usableRate).contains(l.cameraRate),
          l.cameraRate == 0 || !l.visual.isEmpty,
          l.usableRate == l.cameraRate || !l.coarse.isEmpty,
          (l.visual + l.coarse).allSatisfy({ $0.valid })
        else { return false }
      } else if !features.indices.contains(n.feature) || !n.cut.isFinite
        || !(i + 1..<nodes.count).contains(n.left) || !(i + 1..<nodes.count).contains(n.right)
      {
        return false
      }
    }
    return true
  }
  func leaf(_ values: [Double]) -> Leaf? {
    guard values.count == features.count, values.allSatisfy({ $0.isFinite }) else { return nil }
    var i = 0
    while nodes.indices.contains(i) {
      let n = nodes[i]
      if let leaf = n.leaf { return leaf }
      guard values.indices.contains(n.feature) else { return nil }
      let next = values[n.feature] < n.cut ? n.left : n.right
      guard next > i else { return nil }
      i = next
    }
    return nil
  }
}

struct ModelTracker: SimTracking {
  let model: LossModel
  var evidence: Evidence
  var noise: NoiseModel
  var link: NoiseModel
  var latest = PoseEstimate(time: 0, state: .searching)
  var percentile = 0.0
  var codecLoss = 0.0
  var pictures = 0, visual = 0, coarse = 0

  init(world: SimulatedWorld, model: LossModel) {
    self.model = model
    evidence = Evidence(world: world)
    noise = NoiseModel(seed: world.seed)
    link = NoiseModel(seed: world.seed ^ 0x334499)
  }

  mutating func predict(_ frame: Observation, world: SimulatedWorld) -> Outcome {
    guard let x = evidence.features(frame, world: world), let leaf = model.leaf(x) else {
      return .lost
    }
    pictures += 1
    let chance = (noise.random() + 1) / 2
    // Correlated bias. Refresh the empirical rank about once per second.
    let refresh = (noise.random() + 1) / 2
    let rank = (noise.random() + 1) / 2
    if pictures == 1 || refresh < 0.1 { percentile = rank }
    guard chance < leaf.usableRate * (1 - frame.codecLoss) else { return .lost }
    let camera = chance < leaf.cameraRate * (1 - frame.codecLoss)
    guard camera || frame.aided else { return .lost }
    let samples = camera ? leaf.visual : leaf.coarse
    guard !samples.isEmpty else { return .lost }
    let draw = samples[Int(percentile * Double(samples.count))]
    if camera {
      evidence.accept()
      visual += 1
    } else {
      coarse += 1
    }
    return Outcome(camera: camera, residual: draw)
  }

  mutating func estimate(_ state: SimulationState) -> PoseEstimate {
    guard let v = state.video, (0...0.5).contains(state.now - v.time) else {
      return .init(time: state.video?.time ?? state.now, state: .lost)
    }
    if v.time == evidence.previous?.time { return latest }
    let frame = Observation(
      time: v.time, delay: state.now - v.time, camera: v.camera, velocity: v.velocity,
      glare: v.glare,
      codecLoss: max(codecLoss, (link.random() + 1) / 2 < model.erasureRate ? 1 : 0),
      encoded: model.encoded, aided: !model.encoded)
    let fix = predict(frame, world: v.world)
    guard let r = fix.residual else {
      let lost = PoseEstimate(time: v.time, state: .lost)
      if v.time == evidence.previous?.time { latest = lost }
      return lost
    }
    let a = v.time * 0.23 + Double(v.world.seed % 1000)
    let direction = P(cos(a), 0.25 * sin(2 * a), sin(a))
    var offset = direction * (r.metres / direction.norm)
    if state.faults.contains(.wrongPose) { offset.x += 2 }
    if !fix.camera && state.faults.contains(.gpsJump) { offset += P(12, 0, -8) }
    var body = v.body
    var camera = v.camera
    body.position += offset
    camera.position += offset
    latest = PoseEstimate(
      time: v.time, state: .locked, body: body, camera: fix.camera ? camera : nil,
      velocity: state.measuredVelocity, error: r.sigma, confidence: r.confidence,
      source: fix.camera ? .camera : .gps,
      velocityError: r.velocityError)
    return latest
  }
}
