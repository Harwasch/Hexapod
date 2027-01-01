import Foundation

/// Owned by PlaceModelStore, so forgetting a place and committing a range are serialized.
struct BlockStore {
  struct Key: Hashable, Sendable {
    let scene: UUID
    let version, id: Int
  }

  private struct File {
    let url: URL
    let bytes: Int
    var used: Date
  }

  private let root: URL
  private let limit: Int
  private let now: @Sendable () -> Date
  private var scanned = false
  private var files = [Key: File]()
  private var bytes = 0
  private var active = [UUID: UUID]()
  private var pinned = Set<Key>()

  init(root: URL, limit: Int = 500 << 20, now: @escaping @Sendable () -> Date = { Date() }) {
    self.root = root
    self.limit = max(0, limit)
    self.now = now
  }

  private func folder(_ scene: UUID) -> URL {
    root.appendingPathComponent(scene.uuidString).appendingPathComponent("blocks")
  }

  private mutating func scan() {
    guard !scanned else { return }
    scanned = true
    let fm = FileManager.default
    for name in (try? fm.contentsOfDirectory(atPath: root.path)) ?? [] {
      guard let scene = UUID(uuidString: name) else { continue }
      let keys: Set<URLResourceKey> = [.fileSizeKey, .contentModificationDateKey, .isRegularFileKey, .isSymbolicLinkKey]
      for url in (try? fm.contentsOfDirectory(at: folder(scene), includingPropertiesForKeys: Array(keys))) ?? [] {
        let parts = url.lastPathComponent.split(separator: ".")
        guard parts.count == 3, let version = Int(parts[0]), let id = Int(parts[1]),
          let info = try? url.resourceValues(forKeys: keys), info.isRegularFile == true,
          info.isSymbolicLink != true, let size = info.fileSize else { continue }
        let key = Key(scene: scene, version: version, id: id)
        guard files[key] == nil, size > 0, size <= limit else {
          try? fm.removeItem(at: url)
          continue
        }
        files[key] = File(url: url, bytes: size, used: info.contentModificationDate ?? .distantPast)
        bytes += size
      }
    }
    makeRoom(0)
  }

  mutating func open(_ scene: UUID, versions: Set<Int>, visit: UUID) {
    scan()
    active[scene] = visit
    for key in files.keys where key.scene == scene && !versions.contains(key.version) { remove(key) }
    // Only the level 0 store may create the place directory.
    try? FileManager.default.createDirectory(at: folder(scene), withIntermediateDirectories: false)
  }

  mutating func close(_ scene: UUID, visit: UUID) {
    guard active[scene] == visit else { return }
    active[scene] = nil
    pinned = pinned.filter { $0.scene != scene }
  }

  mutating func forget(_ scene: UUID) {
    active[scene] = nil
    for key in files.keys where key.scene == scene {
      if let file = files.removeValue(forKey: key) { bytes -= file.bytes }
      pinned.remove(key)
    }
  }

  mutating func remove(_ key: Key) {
    guard let file = files.removeValue(forKey: key) else { return }
    pinned.remove(key)
    bytes -= file.bytes
    try? FileManager.default.removeItem(at: file.url)
  }

  private mutating func makeRoom(_ count: Int) {
    while bytes > limit - count {
      guard let oldest = files.lazy.filter({ [pinned] in !pinned.contains($0.key) }).min(by: { $0.value.used < $1.value.used })
      else { return }
      remove(oldest.key)
    }
  }

  func size(_ key: Key) -> Int? { files[key]?.bytes }

  mutating func reserveIndex(_ key: Key, visit: UUID) -> Int? {
    guard active[key.scene] == visit, let file = files[key] else { return nil }
    pinned.insert(key)
    return file.bytes
  }

  mutating func read(_ key: Key, visit: UUID, limit: Int) -> Data? {
    guard active[key.scene] == visit, let file = files[key] else { return nil }
    guard file.bytes <= limit, let data = ScanPreviewGeometry.mapped(file.url, limit: file.bytes), data.count == file.bytes,
      file.url.pathExtension == UploadDiff.digest(data) else {
      remove(key)
      return nil
    }
    let date = now()
    files[key]?.used = date
    pinned.insert(key)
    try? FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: file.url.path)
    return data
  }

  mutating func write(_ data: Data, key: Key, visit: UUID) {
    guard active[key.scene] == visit, !data.isEmpty, data.count <= limit, !Task.isCancelled else { return }
    let url = folder(key.scene).appendingPathComponent("\(key.version).\(key.id).\(UploadDiff.digest(data))")
    if files[key]?.url != url { remove(key) }
    else { return }
    makeRoom(data.count)
    guard bytes <= limit - data.count, !Task.isCancelled else { return }
    do { try data.write(to: url, options: .atomic) } catch { return }
    files[key] = File(url: url, bytes: data.count, used: now())
    pinned.insert(key)
    bytes += data.count
  }
}
