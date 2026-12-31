import Foundation

/// Audit the Cartesian product of seeds and batteries. A short or
/// overlapping shard must never masquerade as a successful campaign.
enum Summary {
  static func world(outdoor: Bool, seed: Int) -> Int {
    outdoor ? 8 + (seed - 1) % 4 : (seed - 1) % 8
  }

  static func run(_ args: [String]) throws -> Bool {
    guard args.count == 7, ["indoor", "outdoor"].contains(args[2]),
      let first = Int(args[3]), let last = Int(args[4]), let n = Int(args[6]),
      (1...99999).contains(first), (first...99999).contains(last),
      last - first < 1000, (1...64).contains(n)
    else { return false }
    let root = URL(fileURLWithPath: args[5], isDirectory: true)
    let outdoor = args[2] == "outdoor"
    let manager = FileManager.default
    var groups = [Int: [Result]]()
    var seen = Set<SIMD2<Int>>()
    var accepted = true
    var tracker: String?
    for shard in try manager.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
    where shard.lastPathComponent.hasPrefix(args[2] + "-") {
      for file in try manager.contentsOfDirectory(at: shard, includingPropertiesForKeys: nil)
      where file.lastPathComponent.hasPrefix("results-") && file.pathExtension == "json" {
        let results = try JSONDecoder().decode([Result].self, from: Data(contentsOf: file))
        for r in results where (UInt64(first)...UInt64(last)).contains(r.seed) {
          let seed = Int(r.seed)
          tracker = tracker ?? r.tracker
          guard r.tracker.hasPrefix("fit "), r.tracker == tracker, r.planner == "landmarks",
            r.fault == "none", r.home == world(outdoor: outdoor, seed: seed),
            (1...n).contains(r.battery), seen.insert(.init(seed, r.battery)).inserted
          else {
            print("Unexpected or duplicate result", file.path, seed, r.battery)
            accepted = false
            continue
          }
          groups[r.home, default: []].append(r)
        }
      }
    }
    for seed in first...last {
      for battery in 1...n where !seen.contains(.init(seed, battery)) {
        print("Missing seed", seed, "battery", battery)
        accepted = false
      }
    }
    print(
      "Simulated •", tracker ?? "missing model",
      "• world  flights  contacts  unlanded  far  first%  final%  coarse%  close%  faces5m%  wire-m  step-ms  RSS-KiB  min-views/min  max-settle-s"
    )
    for id in groups.keys.sorted() {
      let rows = groups[id]!
      let first = rows.filter { $0.battery == 1 }
      let last = rows.filter { $0.battery == n }
      let hits = rows.filter(\.contact).count
      let unlanded = rows.filter { !$0.landed }.count
      let far = rows.filter { $0.landingError > 1 }.count
      let target = id == 8 ? 0.30 : id == 9 ? 0.50 : 0.0
      let minimum = first.map(\.coverage).min() ?? 0
      let final = last.map(\.coverage).min() ?? 0
      let worst = rows.map(\.meanStepMS).max() ?? 0
      func pct(_ value: Double) -> String { String(format: "%.2f", 100 * value) }
      print(
        tracker ?? "missing model", id, rows.count, hits, unlanded, far, pct(minimum), pct(final),
        pct(last.map(\.coarse).min() ?? 0), pct(last.map(\.close).min() ?? 0),
        pct(last.map(\.facesAtFiveMetres).min() ?? 0),
        rows.map(\.invisibleWireMetres).max() ?? 0, String(format: "%.2f", worst),
        rows.map(\.peakRSSKiB).max() ?? 0,
        rows.compactMap(\.breakdown.viewsPerMinute).min().map { String(format: "%.2f", $0) } ?? "—",
        rows.compactMap(\.breakdown.settlingSeconds).max().map { String(format: "%.2f", $0) } ?? "—")
      if hits + unlanded + far > 0 || minimum < target || final < 0.90 { accepted = false }
    }
    print("Simulated flights", seen.count, "of", (last - first + 1) * n, accepted ? "PASS" : "FAIL")
    return accepted
  }
}
