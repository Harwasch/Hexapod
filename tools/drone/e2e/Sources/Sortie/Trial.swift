import Foundation

/// One immutable set per simulator process. The build stages this file into
/// DroneSimulated only. No guard, controller or tracker imports this model.
public enum Trial {
  public struct Record: Codable, Sendable {
    public let sha256: String
    public let overrides: [String: Double]
  }
  private struct Inputs: Decodable {
    let sha256: String
    let overrides, values: [String: Double]
  }
  private static let config: Inputs = {
    if let raw = ProcessInfo.processInfo.environment["SORTIE_INPUTS"] {
      return try! JSONDecoder().decode(Inputs.self, from: Data(raw.utf8))
    }
    // Native harness tests and older runners have no batch environment.
    let embedded = #"""
    DEFAULT_INPUTS
    """#
    if let staged = try? JSONDecoder().decode(Inputs.self, from: Data(embedded.utf8)) {
      return staged
    }
    struct Item: Decodable { let value: Double }
    let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .appendingPathComponent("../../../sim/assumptions.json")
    let rows = try! JSONDecoder().decode([String: Item].self, from: Data(contentsOf: url))
    return Inputs(sha256: "", overrides: [:], values: rows.mapValues(\.value))
  }()
  public static var record: Record { Record(sha256: config.sha256, overrides: config.overrides) }
  public static func value(_ key: String) -> Double { config.values[key]! }
  public static func int(_ key: String) -> Int { Int(value(key)) }
}
