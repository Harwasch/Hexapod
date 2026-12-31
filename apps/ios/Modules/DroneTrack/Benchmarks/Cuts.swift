import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Simulated, diagnostic windows only. Warm the map on departure, then
// drop the intervening footage. Preserve the actual elapsed time. No
// location, heading, or key from skipped footage enters the estimator.
private struct ExposureCut: Codable {
  var index: Int
  var time: Double
  var info: Telemetry
  var lens: Lens
  var truth: Pose
  var delivered: Bool
  var light: Double
}

extension Doorways {
  static func cuts(_ tracker: isolated DroneTracker, _ cache: String, _ out: String, _ mode: String)
    throws
  {
    let ranch = mode == "survey"
    let seed: UInt64 = ranch ? 1 : 105
    let world =
      try ranch
      ? SimulatedWorld(site: .property, seed: seed).launching(at: [20, 32.5])
      : SimulatedWorld(home: 1, seed: seed)
    var start = world
    if !ranch { start.closeDoor() }
    var spin = ninthSpin(start)
    spin.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    var samples = [ExposureCut]()
    var pixels = Data()
    for dir in [cache, out] {
      try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    }
    let json = URL(fileURLWithPath: cache + "/" + mode + ".json")
    let y = json.deletingPathExtension().appendingPathExtension("y")
    if FileManager.default.fileExists(atPath: json.path) {
      samples = try JSONDecoder().decode([ExposureCut].self, from: Data(contentsOf: json))
      pixels = try Data(contentsOf: y)
    } else {
      let route = SurveyRoute(world)
      var clock = ScriptClock(world, mode: .realistic)
      var hand: ScriptClock? = ScriptClock(world, mode: .realistic)
      var sensor = try VirtualCamera(seed: seed)
      let codec = try ranch ? Codec() : nil
      var rng = seed
      let windows = ranch ? [0..<200, 1700..<1900, 7000..<7200] : [0..<200]
      for segment in windows {
        for n in segment {
          let r = ranch ? route.sample(n, readings: &clock) : sample(world, n, 4, &hand)
          let v = world.render(camera: r.camera, time: r.time)
          var image = try sensor.expose(v, outdoor: world.wind != .zero).0
          var delivered = true
          if let codec {
            image = try codec.decode(image)
            let link = LinkBudget(bytes: codec.bytes, seed: &rng)
            image.time += Double(link.received) / 1000
            delivered = link.lost == 0
          }
          let mean = Double(image.luma.reduce(0) { $0 + Int($1) }) / Double(image.luma.count)
          pixels.append(contentsOf: image.luma)
          samples.append(
            .init(
              index: n, time: image.time, info: r.rawTelemetry, lens: image.lens, truth: r.camera,
              delivered: delivered, light: mean))
        }
      }
      try pixels.write(to: y)
      try JSONEncoder().encode(samples).write(to: json)
    }
    let size = 480 * 270
    guard size * samples.count == pixels.count else { throw DroneFailure.refused("Truncated clip") }
    var csv =
      "i,ok,error,bound,anchor,confidence,path,common,metric,baseline,tried,paired,failed,parallax,disagree,made,kept,surviving,recent,keys,key,evicted,controls,control,local,search,compared,candidates,support,fresh,visible,fixed,light,dy,angle,ms,revised,place,verified,frontier,chord,drift\n"
    var violations = 0
    var control: (at: P, residual: P)?
    var index = -1
    for (i, r) in samples.enumerated() where r.delivered {
      let f = CameraFrame(
        time: r.time, width: 480, height: 270, luma: Array(pixels[i * size..<(i + 1) * size]),
        lens: r.lens)
      let then = DispatchTime.now().uptimeNanoseconds
      let p = tracker.track(f, telemetry: r.info)
      _ = tracker.takeDepth()
      let ms = Double(DispatchTime.now().uptimeNanoseconds - then) / 1e6
      let a = tracker.audit!
      let b = tracker.mapStats!
      let error = ((p.body?.position ?? P(repeating: .nan)) - r.truth.position).norm
      let limit = p.positionBound(age: 0)
      if p.usableLock && !(error <= limit) { violations += 1 }
      if r.index - index > 2 { control = nil }
      index = r.index
      var chord = Double.nan
      var drift = Double.nan
      if p.usableLock, let body = p.body {
        let residual = body.position - r.truth.position
        if b.anchored != 0 {
          control = (r.truth.position, residual)
        } else if let origin = control {
          chord = (r.truth.position - origin.at).norm
          if chord > 0.5 { drift = (residual - origin.residual).norm / chord }
        }
      }
      // Only the scorer sees the true camera or receives visibility.
      let view = tracker.forecast(camera: r.truth, lens: f.lens)
      var dy = 0.0
      var angle = Double.infinity
      var score = Double.infinity
      for key in spin.keyframes {
        let c = key.depth.camera
        let theta = 2 * acos(min(1, abs((c.rotation * r.truth.rotation).sum())))
        let distance = (c.position - r.truth.position).norm + 1.5 * theta
        if distance < score {
          score = distance
          dy = r.truth.position.y - c.position.y
          angle = theta
        }
      }
      csv +=
        "\(r.index),\(p.usableLock ? 1:0),\(error),\(p.error*3),\(b.anchored),\(p.confidence),\(b.path),\(a.inherited),\(b.metric),"
      csv +=
        "\(a.baseline),\(a.tried),\(a.paired),\(a.failed),\(a.parallax),\(a.disagree),\(a.made),\(a.kept),\(a.surviving),"
      csv +=
        "\(a.recent),\(b.keyframes),\(a.archived),\(a.evicted),\(a.controls),\(a.controlSearch),\(a.localSearch),"
      csv +=
        "\(a.attempted),\(a.compared),\(a.candidates),\(a.support),\(a.fresh),\(view.landmarks.count),\(view.landmarks.filter{$0.fixed}.count),"
      csv +=
        "\(r.light),\(dy),\(angle),\(ms),\(a.revised),\(a.place),\(a.verified),\(a.frontier),\(chord),\(drift)\n"
    }
    try csv.write(toFile: out + "/" + mode + ".csv", atomically: true, encoding: .utf8)
    if violations > 0 { throw DroneFailure.refused("Overruns \(violations)") }
  }
}
