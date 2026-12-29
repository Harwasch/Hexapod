import Capture
import Foundation
import LiveSplat

/// The overlay never consumes anchors. Independently replay the journal to check
/// fixed world positions across actual geometry replacements, including vertices
/// that disappear. Mesh events use device time, not journal write time.
final class MeshAudit {
  private struct Record: Decodable {
    let version: Int
    let event: Event
  }
  private struct Event: Decodable {
    struct Frame: Decodable { let index: Int, time: Double }
    struct Pose: Decodable {
      let x, y, z, origin: V
      func world(_ p: V) -> V { origin + (x * p.x + y * p.y + z * p.z) }
    }
    struct Anchors: Decodable {
      let time: Double, changed: [UUID: Pose], removed: [UUID]
    }
    struct Mesh: Decodable {
      struct Span: Decodable { let offset, bytes: Int }
      let time: Double, anchor: UUID, ply: Span
    }
    let frame: Frame?
    let anchors: Anchors?
    let mesh: Mesh?
    var time: Double? { anchors?.time ?? mesh?.time }
  }

  private let binary: Data
  private var events: ArraySlice<Event> = []
  private var poses: [UUID: Event.Pose] = [:]
  private var geometry: [UUID: ScanMesh] = [:]
  private let firstFrame: Double
  private var cleared: [ScanCoverage.Key: V] = [:]
  private(set) var snapshots = 0, revisions = 0, checks = 0
  private(set) var affected = Set<ScanCoverage.Key>()

  init(log: Data, binary: Data) throws {
    self.binary = binary
    guard log.last == 10 else { throw CaptureError.incomplete }
    var start: Double?
    let decoder = JSONDecoder()
    for line in log.split(separator: 10) {
      let record = try decoder.decode(Record.self, from: line)
      guard record.version == 1 else { throw CaptureError.unsupported }
      let event = record.event
      if let frame = event.frame, frame.index == 0 { start = frame.time }
      if let time = event.time {
        guard time >= (events.last?.time ?? -.infinity) else { throw CaptureError.invalidFrame }
        events.append(event)
      }
    }
    guard let start, !events.isEmpty else { throw CaptureError.incomplete }
    firstFrame = start
  }

  private func apply(_ event: Event) throws {
    if let anchors = event.anchors {
      for id in anchors.removed {
        poses[id] = nil
        geometry[id] = nil
      }
      poses.merge(anchors.changed) { _, next in next }
    }
    guard let mesh = event.mesh else { return }
    let id = mesh.anchor, span = mesh.ply
    guard let pose = poses[id], span.offset >= 0, span.bytes > 0,
      span.bytes <= binary.count - span.offset else { throw CaptureError.invalidFile }
    let next = try ScanMesh(data: binary.subdata(in: span.offset..<(span.offset + span.bytes)))
    snapshots += 1
    if let old = geometry.updateValue(next, forKey: id), old != next {
      revisions += 1
      for vertex in old.vertices {
        let point = pose.world(vertex)
        guard dot(point, point) < 1e12 else { throw CaptureError.invalidFrame }
        let key = ScanCoverage.key(point)
        if cleared[key] != nil { affected.insert(key) }
      }
    }
  }

  enum Failure: Error { case regressed, noRevisionsOverClearSurface }

  func advance(time: Double, map: ScanCoverage,
    seen: [ScanCoverage.Key: Visibility], final: Bool = false) throws
  {
    let cutoff = firstFrame + time
    if !final, (events.first?.time ?? .infinity) > cutoff { return }
    var lastCheck = time
    while let eventTime = events.first?.time, eventTime <= cutoff || final {
      let at = eventTime - firstFrame
      lastCheck = max(lastCheck, at)
      for (key, cell) in seen where map.opacity(at: cell.point, time: at) == 0 {
        cleared[key] = cell.point
      }
      while events.first?.time == eventTime { try apply(events.removeFirst()) }
      try verify(map, time: at)
    }
    if final {
      try verify(map, time: lastCheck)
      guard !affected.isEmpty else { throw Failure.noRevisionsOverClearSurface }
    }
  }

  private func verify(_ map: ScanCoverage, time: Double) throws {
    for point in cleared.values {
      guard map.opacity(at: point, time: time) == 0 else { throw Failure.regressed }
      checks += 1
    }
  }
}
