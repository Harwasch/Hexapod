import Capture
import Foundation
import Testing

@testable import RecorderSupport

@Test func generateRealWriterBundles() async throws {
  let root = try URL(
    fileURLWithPath: #require(ProcessInfo.processInfo.environment["SWIFT_BUNDLE_OUT"]))
  for seconds in [1, 18, 48] {
    for details in [false, true] {
      let name = "\(seconds)s-" + (details ? "details" : "control")
      let directory = root.appendingPathComponent(name)
      if FileManager.default.fileExists(atPath: directory.path) {
        try FileManager.default.removeItem(at: directory)
      }
      let archive = root.appendingPathComponent(name + ".hexcap")
      if FileManager.default.fileExists(atPath: archive.path) {
        try FileManager.default.removeItem(at: archive)
      }
      let disk = try await RecordingDiskWriter.create(
        directory: directory, device: "Linux synthetic test")
      let writer = BackgroundWriter<RecordingPacket>(capacity: 4) { try await disk.write($0) }
      var cadence = CaptureCadence()
      var count = 0
      for tick in 0..<(seconds * 60) {
        let time = 10_000 + Double(tick) / 60
        guard cadence.admit(time) else { continue }
        var files: [RecordedFile] = []
        func depth(_ prefix: String) throws -> DepthReference {
          let stem = String(format: "%@_%08d", prefix, count)
          if seconds == 1 {
            let ref = DepthReference(file: stem + DepthCodec.depth.suffix,
              confidence: stem + DepthCodec.confidence.suffix, width: 2, height: 1)
            let z = try [Float(4).nextUp, 2].withUnsafeBytes {
              try DepthCodec.depth.encode($0, width: 2, height: 1, rowBytes: 8)
            }
            let mask = try [UInt8(2), 1].withUnsafeBytes {
              try DepthCodec.confidence.encode($0, width: 2, height: 1, rowBytes: 2)
            }
            files.append(.init(name: ref.file, data: z))
            files.append(.init(name: ref.confidence, data: mask))
            return ref
          }
          files.append(.init(name: stem + ".f16", data: Data([0, 60, 0, 64])))
          files.append(.init(name: stem + ".u8", data: Data([2, 2])))
          return DepthReference(file: stem + ".f16", confidence: stem + ".u8", width: 2, height: 1)
        }
        let raw = try depth("depth")
        let smooth = try seconds == 1 ? nil : depth("smooth")
        let frame = CaptureFrame(
          index: count, timestamp: time - 10_000,
          transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
          intrinsics: [32, 0, 16, 0, 32, 16, 0, 0, 1],
          imageWidth: 32, imageHeight: 32, trackingState: "normal",
          depth: raw, smoothedDepth: smooth)
        // Accelerate logical time without turning disk speed into artificial capture drops.
        while !writer.submit(.frame(frame, files)) {
          try #require(!writer.hasFailed)
          await Task.yield()
        }
        count += 1
      }
      let fix = CaptureLocation(
        timestamp: 1_800_000_000, latitude: 37, longitude: -122,
        altitudeM: 100, horizontalAccuracyM: 5, verticalAccuracyM: 10)
      while !writer.submit(.location(fix)) {
        try #require(!writer.hasFailed)
        await Task.yield()
      }
      try await writer.close()
      #expect(count == seconds * 15)
      #expect(writer.outstanding == 0)
      #expect(
        !FileManager.default.fileExists(
          atPath: directory.appendingPathComponent("manifest.json").path))
      // read_bundle never decodes RGB: AVFoundation is replaced only at this boundary.
      try Data("synthetic finalized video; not codec validation".utf8).write(
        to: directory.appendingPathComponent("rgb.mov"))
      if details {
        try await disk.writeDetails(
          CaptureDetails(siteName: "Synthetic Linux test", siteID: nil, duration: Double(seconds)))
      }
      try await disk.finish()
      try CaptureArchive.write(bundle: directory, to: archive)
      let manifest = try CaptureArchive.readManifest(from: archive)
      #expect(manifest.frameCount == count)
      #expect(manifest.depthFrameCount == count && manifest.smoothedDepthFrameCount == (seconds == 1 ? 0 : count))
      let lines = try Data(contentsOf: directory.appendingPathComponent("frames.jsonl")).split(
        separator: 10)
      #expect(lines.count == count)
      print("GENERATED \(name): frames=\(count), inventory=\(manifest.files.count)")
    }
  }
}

@Test func generateAreaArchive() throws {
  let root = try URL(fileURLWithPath: #require(ProcessInfo.processInfo.environment["SWIFT_BUNDLE_OUT"]))
  let directory = root.appendingPathComponent("area")
  let bundle = try CaptureBundleWriter(directory: directory, device: "Simulated area")
  let jpeg = try Data(contentsOf: root.appendingPathComponent("sample.jpg"))
  var members: [Member] = []
  for i in 0..<11 {
    let member = Member(file: String(format: "area_%08d.bin", i), path: "images/\(i).HEIC", bytes: 1)
    try Data([UInt8(i)]).write(to: directory.appendingPathComponent(member.file))
    members.append(member)
    let frame = CaptureFrame(index: i, timestamp: Double(i),
      transform: [1,0,0,Double(i)/10, 0,1,0,0, 0,0,1,0, 0,0,0,1],
      intrinsics: [32,0,16, 0,32,16, 0,0,1], imageWidth: 32, imageHeight: 32, trackingState: "normal")
    try bundle.appendArea(frame, original: member.file, jpeg: jpeg)
  }
  try JSONEncoder().encode(AreaIndex(members: members)).write(to: directory.appendingPathComponent("area.json"))
  try Data("{}\n".utf8).write(to: directory.appendingPathComponent("session.jsonl"))
  try Data().write(to: directory.appendingPathComponent("session.bin"))
  let manifest = try bundle.finish(model: true, video: false)
  #expect(manifest.enoughViews && manifest.engine == "area")
  try CaptureArchive.write(bundle: directory, to: root.appendingPathComponent("area.hexcap"))
}

private struct Member: Encodable {
  let file: String
  let path: String
  let bytes: Int
}

private struct AreaIndex: Encodable {
  let version = 1
  let members: [Member]
}
