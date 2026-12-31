import DroneKit
import DroneSimulated
import Foundation

struct Example {
  let x: [Double]
  let result: Outcome
  var target: P {
    guard let r = result.residual else { return .zero }
    return P(result.camera ? 1 : 0, 1, log1p(100 * r.metres) / 4)
  }
}

extension LossModel {
  /// CART on camera availability, any usable position and log position
  /// error. Each terminal population keeps joint residual tuples so the
  /// stated error cannot be chosen independently of the observed error.
  mutating func grow(_ rows: [Example], depth: Int = 0) -> Int {
    let root = nodes.count
    nodes.append(Node())
    let n = rows.count
    if depth < 7, n >= 128 {
      let total = rows.reduce(P.zero) { $0 + $1.target }
      var best = (total * total).sum() / Double(n)
      var feature = 0
      var cut: Double?
      for j in features.indices {
        let sorted = rows.sorted { $0.x[j] < $1.x[j] }
        var left = P.zero
        for i in 1...n - 64 {
          left += sorted[i - 1].target
          guard i >= 64, sorted[i - 1].x[j] < sorted[i].x[j] else { continue }
          let right = total - left
          let gain = (left * left).sum() / Double(i) + (right * right).sum() / Double(n - i)
          if gain > best {
            best = gain
            feature = j
            cut = sorted[i].x[j]
          }
        }
      }
      if let cut {
        let a = grow(rows.filter { $0.x[feature] < cut }, depth: depth + 1)
        let b = grow(rows.filter { $0.x[feature] >= cut }, depth: depth + 1)
        nodes[root] = Node(feature: feature, cut: cut, left: a, right: b)
        return root
      }
    }
    let visual = rows.filter { $0.result.camera }.compactMap { $0.result.residual }
    let coarse = rows.filter { !$0.result.camera }.compactMap { $0.result.residual }
    // One-sided Wilson lower estimate. Never use the validation set to
    // adjust the fit. The independent audit can still reject this model.
    func lower(_ count: Int) -> Double {
      guard count > 0 else { return 0 }
      let p = Double(count) / Double(n)
      return max(0, (Double(count) + 0.5 - sqrt(Double(count) * (1 - p) + 0.25)) / Double(n + 1))
    }
    func quantiles(_ rows: [Residual]) -> [Residual] {
      let sorted = rows.sorted { $0.metres < $1.metres }
      guard rows.count > 20 else { return sorted }
      return (1...20).map { sorted[($0 * rows.count - 1) / 20] }
    }
    nodes[root].leaf = Leaf(
      cameraRate: lower(visual.count), usableRate: lower(visual.count + coarse.count),
      visual: quantiles(visual), coarse: quantiles(coarse))
    return root
  }
}

struct Trace {
  let name: String
  let world: SimulatedWorld
  let heldOut: Bool
  var frames = [(Observation, Outcome)]()
  var source: String

  /// Pair C's full replay CSV with its recorded 25- or 31-double path.
  /// No inference from the estimates about missing exposure positions.
  init(root: URL, name: String, id: Int, heldOut: Bool) throws {
    self.name = name
    self.heldOut = heldOut
    let site = id >= 8
    let seed = site ? 313 : UInt64(101 + id)
    world = ScanSim.world(id, seed: seed)
    let path = root.appendingPathComponent("path/\(site ? name : String(id)).f64")
    let csv = root.appendingPathComponent("full/\(name).csv")
    let bytes = try Data(contentsOf: path)
    let stride = site ? 31 : 25
    let size = stride * 8
    let lines = try String(contentsOf: csv, encoding: .utf8).split(whereSeparator: { $0.isNewline })
    let invalid = DroneFailure.refused("Invalid replay \(name)")
    guard bytes.count.isMultiple(of: size), (1...10000).contains(bytes.count / size),
      let header = lines.first, (2...30001).contains(lines.count)
    else { throw invalid }
    let columns = header.split(separator: ",")
    guard Set(columns).count == columns.count else { throw invalid }
    let keys = Dictionary(uniqueKeysWithValues: columns.enumerated().map { ($1, $0) })
    source = "\(name) seed \(seed) rows \(lines.count-1) \(heldOut ? "held out" : "train")"
    let count = bytes.count / size
    guard lines.count - 1 == count * (id == 6 ? 3 : 1) else { throw invalid }
    for (index, line) in lines.dropFirst().enumerated() {
      let fields = line.split(separator: ",", omittingEmptySubsequences: false)
      guard fields.count == columns.count else { throw invalid }
      func get(_ key: Substring) -> Substring { keys[key].map { fields[$0] } ?? "" }
      func number(_ key: Substring) -> Double { Double(get(key)) ?? .nan }
      func value(_ k: Int) -> Double {
        let offset = (index % count) * size + 8 * k
        return Double(
          bitPattern: UInt64(
            littleEndian: bytes.withUnsafeBytes {
              $0.loadUnaligned(fromByteOffset: offset, as: UInt64.self)
            }))
      }
      func xyz(_ k: Int) -> P { P(value(k), value(k + 1), value(k + 2)) }
      let q = site ? 25 : 21
      let p = xyz(site ? 6 : 5)
      let camera = Pose(position: p, rotation: .init(xyz(q), value(q + 3)))
      let stamp = number("t") - number("delay")
      let frame = Observation(
        time: stamp, delay: number("delay"), camera: camera, velocity: xyz(site ? 9 : 8),
        glare: get("glare") == "1", codecLoss: keys["codecLoss"] == nil ? 0 : number("codecLoss"),
        aided: keys["cue"] != nil)
      guard (p - P(number("x"), number("y"), number("z"))).norm < 1e-6, frame.valid,
        stamp > (frames.last?.0.time ?? -.infinity), ["0", "1"].contains(get("usable")),
        !site || ["0", "1"].contains(get("glare"))
      else { throw invalid }
      var outcome = Outcome.lost
      if get("usable") == "1" {
        let metres = (p - P(number("px"), number("py"), number("pz"))).norm
        let residual = Residual(
          metres: metres, sigma: number("error"),
          confidence: number("confidence"), velocityError: site ? number("velocityError") : 0.05)
        guard residual.valid, get("state") == "locked",
          !site || ["camera", "gps", "coast"].contains(get("cue"))
        else { throw invalid }
        outcome = Outcome(camera: !site || get("cue") == "camera", residual: residual)
      }
      frames.append((frame, outcome))
    }
  }
}

struct Metrics {
  var frames = 0, usable = 0
  var errors = [Double]()
  mutating func record(_ y: Outcome) {
    frames += 1
    if let r = y.residual {
      usable += 1
      if y.camera { errors.append(r.metres) }
    }
  }
  var values: [Double] {
    let e = errors.sorted()
    return [
      Double(errors.count) / Double(frames), Double(usable) / Double(frames),
      e.isEmpty ? .nan : e[e.count / 2], e.isEmpty ? .nan : e[e.count * 95 / 100],
    ]
  }

  /// A small two-sided residual is insufficient. Optimism is always a miss.
  static func passes(real: [Double], predicted: [Double], spread: [Double]) -> Bool {
    guard real.count == 4, predicted.count == 4, spread.count == 4 else { return false }
    return real.indices.allSatisfy { i in
      let delta = (i < 2 ? 1.0 : -1.0) * (real[i] - predicted[i])
      return delta.isFinite && spread[i].isFinite && delta >= 0 && delta <= spread[i]
    }
  }
}

enum Fit {
  static func run(root: URL, output: URL, manifest: URL? = nil, linkedRoot: URL? = nil) throws
    -> Bool
  {
    var traces = [Trace]()
    for id in 0...11 {
      let names =
        id < 8 ? ["route-\(id)"] : (id < 10 ? ["site-\(id)", "high-\(id)"] : ["site-\(id)"])
      for name in names {
        traces.append(
          try Trace(root: root, name: name, id: id, heldOut: [2, 7, 9, 11].contains(id)))
      }
    }
    if let manifest {
      let entries = try JSONDecoder().decode([LinkedTrace].self, from: Data(contentsOf: manifest))
      guard !entries.isEmpty, Set(entries.map(\.file)).count == entries.count else {
        throw DroneFailure.refused("Empty or repeated input")
      }
      for entry in entries {
        guard
          !entries.contains(where: {
            $0.world == entry.world && $0.seed == entry.seed && $0.heldOut != entry.heldOut
          })
        else { throw DroneFailure.refused("Seed leakage") }
        traces.append(
          try Trace(linked: entry, root: linkedRoot ?? manifest.deletingLastPathComponent()))
      }
    }
    var training = [Example]()
    var linked = 0
    var erased = 0
    for trace in traces where !trace.heldOut {
      var evidence = Evidence(world: trace.world)
      for (frame, result) in trace.frames {
        guard let x = evidence.features(frame, world: trace.world) else {
          throw DroneFailure.refused("Features")
        }
        if frame.encoded {
          linked += 1
          if frame.codecLoss == 1 {
            erased += 1
            continue
          }
        }
        training.append(Example(x: x, result: result))
        if result.camera { evidence.accept() }
      }
    }
    var model = LossModel(source: traces.map(\.source))
    model.encoded = linked > 0
    model.erasureRate = Double(erased) / Double(max(1, linked))
    if model.encoded {
      // C supplied aiding on the site replays. F used a camera-only
      // tracker. Never sample a GPS fix from one arm in the other.
      let codec = Evidence.names.firstIndex(of: "encoded")!
      model.nodes.append(.init())
      let raw = model.grow(training.filter { $0.x[codec] == 0 })
      let decoded = model.grow(training.filter { $0.x[codec] == 1 })
      model.nodes[0] = .init(feature: codec, cut: 0.5, left: raw, right: decoded)
    } else {
      _ = model.grow(training)
    }
    guard model.valid else { throw DroneFailure.refused("Invalid model") }
    print(training.count, "training frames", model.nodes.count, "nodes")
    print("Trace   camera share / usable position share / median / p95 camera error (m)")
    var passed =
      model.encoded && traces.contains { $0.heldOut && $0.frames.first?.0.encoded == true }
    for (site, encoded) in [(false, false), (true, false), (false, true), (true, true)] {
      let group = traces.filter {
        ($0.world.home >= 8) == site && $0.frames.first?.0.encoded == encoded
      }
      guard !group.isEmpty else { continue }
      let training = group.filter { !$0.heldOut }
      let stats = training.map { trace in
        var measured = Metrics()
        for (_, result) in trace.frames { measured.record(result) }
        return measured.values
      }
      let spread = (0..<4).map { i -> Double in
        let values = stats.map { $0[i] }
        guard let high = values.max(), let low = values.min(), values.allSatisfy({ $0.isFinite })
        else { return .nan }
        return high - low
      }
      let distinct = Set(training.map { $0.world.seed }).count
      if distinct < 2 || !group.contains(where: { $0.heldOut }) { passed = false }
      print("Training range", spread, "distinct seeds", distinct)
      for trace in group where trace.heldOut {
        var tracker = ModelTracker(world: trace.world, model: model)
        var actual = Metrics()
        var simulated = Metrics()
        for (sample, result) in trace.frames {
          actual.record(result)
          simulated.record(tracker.predict(sample, world: trace.world))
        }
        let ok = Metrics.passes(real: actual.values, predicted: simulated.values, spread: spread)
        print(
          trace.name, "tracker", actual.values, "model", simulated.values,
          ok && distinct >= 2 ? "PASS" : "FAIL")
        passed = passed && ok
      }
    }
    model.validated = passed
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    try encoder.encode(model).write(to: output, options: .atomic)
    return passed
  }
}
