import Foundation
import Testing
@testable import LiveSplat
@testable import ScanReplay

@Test func everyFrameMatchesTheFrozenColourRuleThroughTrackingLossAndRehashes() throws {
  var old = FrozenCoverage(), live = ScanCoverage()
  let points = (-150...150).map { V(Float($0) / 10, 0, -2) }
  for frame in 0...60 {
    let time = 1_000_000 + Double(frame) / 12 + (frame >= 25 ? 40 : 0)
    let camera = V(Float(frame) / 2 - 15, 0, 0)
    for (i, p) in points.enumerated() where abs(p.x - camera.x) < 5 {
      let n: V = i % 13 == 0 ? [0,1,0] : [0,0,1]
      let samples: [Float] = frame == 25 ? [.infinity] : [.nan, Float(i % 5), 1]
      for blur in samples {
        old.observe(point: p, normal: n, camera: camera, time: time, blurPixels: blur, interior: i % 11 != 0)
        live.observe(point: p, normal: n, camera: camera, time: time, blurPixels: blur, interior: i % 11 != 0)
      }
    }
    #expect(live.seenCount == old.seenCount)
    #expect(live.clearedCount == old.clearedCount)
    #expect(live.fraction == old.fraction)
    #expect(live.origin == old.origin && live.slots == old.slots)
    #expect(points.allSatisfy { live.opacity(at: $0, time: time) == old.opacity(at: $0, time: time) })
  }
  #expect(old.clearedCount > 100)
  let log = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: log) }
  try live.write(to: log)
  struct Row: Decodable { let key: ScanCoverage.Key, cleared: Double? }
  var rows: [ScanCoverage.Key: Double?] = [:]
  for line in try Data(contentsOf: log).split(separator: 10) {
    let fields = try #require(JSONSerialization.jsonObject(with: line) as? [String: Any])
    let row = try JSONDecoder().decode(Row.self, from: line)
    #expect(Set(fields.keys) == (row.cleared == nil ? ["key"] : ["key", "cleared"]))
    rows.updateValue(row.cleared, forKey: row.key)
  }
  #expect(rows == old.rows)
}

@Test func cellStorageAddsAtMostTwoVectorsPerLook() {
  let key = MemoryLayout<ScanCoverage.Key>.stride
  let before = FrozenCoverage.bytesPerLook, after = MemoryLayout<ScanCoverage.Look>.stride
  print("Coverage bytes per cell, key \(key), look \(before) → \(after)")
  #expect(after <= before + 2 * MemoryLayout<V>.stride)
}

@Test(arguments: TintScene.allCases)
func syntheticDepthWalkKeepsColourAndNeedsTranslation(_ scene: TintScene) throws {
  let row = try replayTint(scene, width: 80)
  #expect(row.seen > 0 && row.before == row.after)
  #expect(row.lean <= row.free && row.free <= row.after)
  #expect(row.uploads >= row.oldUploads && row.uploads <= scene.seconds * 12)
  switch scene {
  case .turn:
    #expect(row.after > 0 && row.free == 0 && row.seconds80 == nil)
  case .beyond:
    #expect(row.after == 0 && row.uploads == 0 && row.seconds80 == nil)
  case .far:
    #expect(row.lean == 0 && row.free > 0 && row.free == row.after)
    #expect(row.uploads > row.oldUploads)
  case .walk:
    #expect(row.free > 0 && row.seconds80 != nil)
    #expect(row.uploads < row.rawUploads)
  case .small:
    #expect(row.free > row.lean && row.lean > 0 && row.seconds80 != nil)
  }
}
