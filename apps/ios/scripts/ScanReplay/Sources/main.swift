// swift run -c release ScanReplay /path/to/bundle
// swift run -c release ScanReplay --room  (temporary, synthetic frames.jsonl + HXDP planes)
import Capture
import Foundation
import LiveSplat

typealias V = SIMD3<Float>
func dot(_ a: V, _ b: V) -> Float { a.x * b.x + a.y * b.y + a.z * b.z }
func cross(_ a: V, _ b: V) -> V {
  V(a.y*b.z - a.z*b.y, a.z*b.x - a.x*b.z, a.x*b.y - a.y*b.x)
}

// Previous video rule from 7088dc08a. Freeze the first accepted tangent frame.
// The distance ramp reached the minimum bin weight (0.5) at 2 m.
struct Legacy {
  let point: V
  var axis: V?
  var last = -Double.infinity
  var bins: UInt8 = 0
  var clear: Bool { bins & 1 != 0 && (bins >> 1).nonzeroBitCount >= 3 }

  mutating func observe(_ p: V, _ n: V, _ camera: ScanDepth, _ smear: Float) {
    let offset = camera.origin - p
    let distance = sqrt(dot(offset, offset))
    guard !clear, camera.time > last, distance > 0, distance < 2.5, smear < 3,
      dot(n, n) > 0 else { return }
    let ray = offset / distance
    let unit = (dot(ray, n) < 0 ? -n : n) / sqrt(dot(n, n))
    let normal = axis ?? unit
    let cosine = dot(ray, normal)
    guard min(cosine, dot(ray, unit)) >= 0.5 else { return }
    axis = normal
    last = camera.time
    guard distance <= 2 else { return }
    if cosine >= cos(25 * Float.pi / 180) { bins |= 1; return }
    let u = cross(abs(normal.y) < 0.95 ? [0,1,0] : [0,0,-1], normal)
    let angle = atan2(Double(dot(ray, cross(normal, u))), Double(dot(ray, u)))
    let sector = (Int(floor(angle * 3 / .pi)) + 6) % 6
    bins |= 2 << sector
  }
}

struct Result {
  let time: Double
  let seen, old, new: Int
}

func replay(_ folder: URL, report: (Result) -> Void) throws {
  let directory = folder.resolvingSymlinksInPath()
  func read(_ name: String) throws -> Data {
    let file = directory.appendingPathComponent(name).resolvingSymlinksInPath()
    guard file.deletingLastPathComponent().path == directory.path,
      name == file.lastPathComponent else { throw CaptureError.invalidFile }
    return try Data(contentsOf: file)
  }
  let log = try read("frames.jsonl")
  let decoder = JSONDecoder()
  var previous: ScanDepth?
  var map = ScanCoverage()
  var seen: [ScanCoverage.Key: Legacy] = [:]
  var last = -Double.infinity, admitted = -Double.infinity, printed = -Double.infinity
  func sample() {
    report(Result(time: last, seen: seen.count, old: seen.values.count { $0.clear },
      new: seen.values.count { map.opacity(at: $0.point, time: last) == 0 }))
    printed = last
  }
  for (index, line) in log.split(separator: 10).enumerated() {
    let frame = try decoder.decode(CaptureFrame.self, from: line)
    let m = frame.transform.map(Float.init), k = frame.intrinsics.map(Float.init)
    guard frame.index == index, frame.timestamp > last, m.count == 16, k.count == 9,
      m.allSatisfy(\.isFinite), k.allSatisfy(\.isFinite), k[0] > 0, k[4] > 0, frame.imageWidth > 0, frame.imageHeight > 0
    else { throw CaptureError.invalidFrame }
    last = frame.timestamp
    guard frame.trackingState == "normal" else { previous = nil; continue }
    let view = ScanDepth(x: [m[0],m[4],m[8]], y: [m[1],m[5],m[9]], z: [m[2],m[6],m[10]],
      origin: [m[3],m[7],m[11]], time: last, focal: [k[0],k[4]], principal: [k[2],k[5]],
      imageSize: [Float(frame.imageWidth),Float(frame.imageHeight)], shutter: frame.exposureDurationS ?? 0)
    defer { previous = view }
    guard last - admitted >= 1.0 / 12, let plane = frame.depth else { continue }
    admitted = last
    let w = plane.width, h = plane.height
    let depth = try DepthCodec.metres(read(plane.file), width: w, height: h, name: plane.file)
    let mask = try DepthCodec.mask(read(plane.confidence), width: w, height: h, name: plane.confidence)
    guard mask.allSatisfy({ $0 <= 2 }) else { throw CaptureError.invalidFrame }
    view.samples(width: w, height: h, previous: previous, depth: { depth[$1*w+$0] },
      confidence: { mask[$1*w+$0] }) { point, normal, blur, interior in
        guard dot(point, point) < 1e12 else { return }
        let p = point / 0.05
        let key = ScanCoverage.Key(Int32(floor(p.x)), Int32(floor(p.y)), Int32(floor(p.z)))
        seen[key, default: Legacy(point: point)].observe(point, normal, view, blur)
        map.observe(point: point, normal: normal, camera: view.origin, time: last, blurPixels: blur, interior: interior)
      }
    if last - printed >= 1 { sample() }
  }
  guard !seen.isEmpty else { throw CaptureError.incomplete }
  if last != printed { sample() }
}

func run() throws {
  guard CommandLine.arguments.count == 2 else {
    print("Usage: ScanReplay --room | folder-containing-frames.jsonl")
    throw CaptureError.invalidFile
  }
  let path = CommandLine.arguments[1]
  print(" seconds   seen (5 cm)     old     new")
  func printRow(_ row: Result) {
    let percent = 100 / Double(max(1, row.seen))
    print(String(format: "%8.2f %13d %6.1f%% %6.1f%%", row.time, row.seen,
      Double(row.old) * percent, Double(row.new) * percent))
  }
  if path == "--room" {
    let room = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: room, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: room) }
    try makeRoom(room)
    try replay(room, report: printRow)
  } else {
    let root = URL(fileURLWithPath: path, isDirectory: true)
    let nested = root.appendingPathComponent("bundle", isDirectory: true)
    let direct = FileManager.default.fileExists(atPath: root.appendingPathComponent("frames.jsonl").path)
    try replay(direct ? root : nested, report: printRow)
  }
}
do {
  try run()
} catch {
  FileHandle.standardError.write(Data("Replay failed: \(error)\n".utf8))
  exit(1)
}
