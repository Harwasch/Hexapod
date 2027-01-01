/// Coded pictures on their way to the decoder. Each one builds on those before it, back to the last
/// key picture, so none may be left out in between. Only a new key picture makes the waiting ones
/// worthless. After a gap everything up to the next key picture is.
public struct PictureQueue: Sendable {
  /// Four seconds at 30 a second. A reader that slow is helped by the next key picture only.
  static let limit = 120
  private var waiting = [VideoUnit]()
  private var broken = true

  public init() {}

  public mutating func add(_ unit: VideoUnit) {
    if unit.keyframe {
      waiting.removeAll(keepingCapacity: true)
      broken = false
    } else if waiting.count >= Self.limit {
      clear()
    }
    if !broken { waiting.append(unit) }
  }
  /// A picture that should have come next is not coming.
  public mutating func skip() { broken = true }
  public mutating func clear() {
    waiting.removeAll()
    broken = true
  }
  public mutating func next() -> VideoUnit? { waiting.isEmpty ? nil : waiting.removeFirst() }
}
