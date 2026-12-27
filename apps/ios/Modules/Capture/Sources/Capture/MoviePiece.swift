import Foundation

/// Transport ranges only. The inventory always names a single finished movie.
public struct MoviePiece: Sendable {
  public static let size: UInt64 = 4 << 20
  public static let lag: UInt64 = 8 << 20
  public let offset: UInt64
  public let bytes: UInt64
  public var name: String { String(format: "rgb.mov.part_%08llu", offset / Self.size) }

  public static func readyCount(length: UInt64) -> UInt64 {
    length > lag ? (length - lag) / size : 0
  }

  public init(index: UInt64, length: UInt64) {
    offset = index * Self.size
    bytes = min(Self.size, length - offset)
  }

  public func read(from file: FileHandle) throws -> Data {
    try file.seek(toOffset: offset)
    guard let data = try file.read(upToCount: Int(bytes)), data.count == Int(bytes) else {
      throw CaptureError.incomplete
    }
    return data
  }
}

extension CaptureArchive {
  public struct Member: Sendable {
    public let name: String
    public let source: BundleFile
    public let offset: UInt64
    public let bytes: UInt64
  }

  /// Both archive writers use the same range map, including after a relaunch.
  public static func members(
    _ manifest: CaptureManifest, splitMovie: Bool,
    including: (String) -> Bool
  ) throws -> [Member] {
    var result: [Member] = []
    var seen: Set<String> = ["manifest.json"]
    for file in manifest.files {
      guard seen.insert(file.path).inserted, CaptureBundleWriter.safeName(file.path),
        !file.path.hasPrefix("rgb.mov.part_"), file.bytes < 8_589_934_592
      else {
        throw CaptureError.invalidFile
      }
      if splitMovie && file.path == "rgb.mov" {
        guard file.sha256 != nil, file.bytes > 0 else { throw CaptureError.invalidFile }
        for index in 0...((file.bytes - 1) / MoviePiece.size) {
          let part = MoviePiece(index: index, length: file.bytes)
          if including(part.name) {
            result.append(
              Member(name: part.name, source: file, offset: part.offset, bytes: part.bytes))
          }
        }
      } else if including(file.path) {
        result.append(Member(name: file.path, source: file, offset: 0, bytes: file.bytes))
      } else if file.sha256 == nil {
        throw CaptureError.invalidFile
      }
    }
    return result
  }
}
