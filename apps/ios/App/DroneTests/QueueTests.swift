import Foundation
import Testing

@testable import DroneSupport

private actor TestTransfer: UnmeteredTransport {
  let file = UUID()
  let id = UUID()
  let proof: RecordingProof
  init(_ proof: RecordingProof) { self.proof = proof }
  private(set) var puts = 0, apiCalls = 0
  private var connected = false
  func setWifi() { connected = true }
  func wifi() -> Bool { connected }
  func api(_ method: String, path: String, body: Data) throws -> Data {
    apiCalls += 1
    if path.hasSuffix("/match") {
      struct Reply: Encodable {
        let captureId: UUID
        let clips: [Alignment]
      }
      return try JSONEncoder().encode(Reply(captureId: id, clips: [proof.align()]))
    }
    if path.hasSuffix("/parts") {
      let value = try JSONDecoder().decode([String: Int].self, from: body)
      let n = try #require(value["firstPartNumber"])
      return Data(
        """
        {"partSize":5242880,"partsTotal":2,"parts":[{"partNumber":\(n),"url":"https://example.org/\(n)"}]}
        """.utf8)
    }
    let status = path.hasSuffix("/complete") ? "complete" : "pending"
    return Data(
      """
      {"id":"\(file)","bytes":5242881,"status":"\(status)","uploadId":"1"}
      """.utf8)
  }
  func put(_ file: URL, to url: URL) throws -> String {
    puts += 1
    #expect(try Data(contentsOf: file).count == (puts == 1 ? 5_242_880 : 1))
    if puts == 1 { connected = false }
    return "part\(puts)"
  }
}

@Test func noMeteredFallbackAndResume() async throws {
  let proof = RecordingProof(
    sha256: String(repeating: "1", count: 64), leg: 0, ptsUs: [0, 40000, 80000],
    logUs: [10, 40010, 80010], anchors: [[0, 0], [1, 1], [2, 2]])
  let wire = TestTransfer(proof)
  let queue = DroneArchiveQueue(transport: wire, scene: UUID(), sensor: UUID(), scan: UUID())
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try fm.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? fm.removeItem(at: root) }
  try Data(repeating: 1, count: 5_242_881).write(to: root.appendingPathComponent("capture.hexcap"))
  await #expect(throws: DroneImportError.self) {
    try await queue.upload(directory: root, proofs: [proof])
  }
  #expect(await wire.apiCalls == 0)
  await wire.setWifi()
  await #expect(throws: DroneImportError.self) {
    try await queue.upload(directory: root, proofs: [proof])
  }
  #expect(await wire.puts == 1)
  await wire.setWifi()
  try await queue.upload(directory: root, proofs: [proof])
  try await queue.upload(directory: root, proofs: [proof])
  #expect(await wire.puts == 2)
}
