import Foundation
import Testing

@testable import AppSupport

private func header(_ length: Int) -> Data {
  Data([84, 86, 66, 75, 1, 0, 0, 0] + (0..<4).map { UInt8((length >> (8 * $0)) & 255) })
}

private func pack(_ root: String, schema: String = "blocks/1") -> Data {
  let json = Data("""
    {"asset":{"extras":{"schema":"\(schema)"}},"root":\(root)}
    """.utf8)
  return header(json.count) + json
}

private func tile(box: String = "[3,-7,4.5,2,0,0,0,4,0,0,0,2.5]", error: String = "0",
  at: String = "[0,4]", gpu: String = "0", textures: String = "[]", children: [String] = []) -> String {
  let parts = children.isEmpty ? "" : ",\"children\":[\(children.joined(separator: ","))]"
  return """
    {"boundingVolume":{"box":\(box)},"geometricError":\(error),
     "content":{"extras":{"at":\(at),"gpuBytes":\(gpu),"textures":\(textures)}}\(parts)}
    """
}

/// The same 16 m floor as choose.test.ts, four bytes per block in breadth-first order.
func blockFloor(_ depth: Int = 4) throws -> [Block] {
  try BlockPack.readIndex(floorIndex(depth))
}

func floorIndex(_ depth: Int, rootGPU: Double? = nil) -> Data {
  func floorTile(_ depth: Int, _ id: Int, _ x: Double, _ z: Double, _ size: Double, _ error: Double) -> String {
    let h = size / 2
    let children = depth == 0 ? [] : (0..<4).map { i in
      floorTile(depth - 1, id * 4 + i + 1, x + Double(i % 2) * h, z + Double(i / 2) * h, h, error / 2)
    }
    let gpu = (id == 0 ? rootGPU : nil) ?? (512.0 * 512 * (4.0 / 3) + 1000)
    return tile(box: "[\(x + h),\(-(z + h)),0.05,\(h),0,0,0,\(h),0,0,0,0.05]",
      error: depth == 0 ? "0" : String(error), at: "[\(id * 4),4]",
      gpu: String(gpu), textures: #"[[512,512,"ktx2"]]"#, children: children)
  }
  return pack(floorTile(depth, 0, 0, 0, 16, 0.016))
}

@Test func blockPackReadsOnlyTheIndexAndTurnsBoxesToYUp() throws {
  let blocks = try blockFloor()
  #expect(blocks.count == 341)
  #expect(blocks[0].box.low == .zero)
  #expect(blocks[0].box.high == SIMD3(16, 0.1, 16))
  #expect(abs(blocks[0].geometry - 1000) < 1e-3)
  #expect(blocks[1].children == [5, 6, 7, 8])
  for block in blocks {
    #expect(block.parent < block.id)
    #expect(block.start == blocks[0].start + 4 * block.id)
    #expect(block.length == 4)
  }

  let file = pack(tile(error: "2", at: "[7,10]", gpu: "120", textures: #"[[3,4,"ktx2"],[3,4,"jpeg"]]"#,
    children: [tile(error: "3"), tile(error: "-2")]))
  let slice = (Data([1, 2, 3]) + file + Data([255])).dropFirst(3)
  #expect(slice.startIndex != 0)
  #expect(try BlockPack.indexEnd(slice.prefix(12)) == file.count)
  let parts = try BlockPack.readIndex(slice)
  let root = parts[0]
  #expect(root.start == file.count + 7)
  #expect(root.box.low == SIMD3(1, 2, 3))
  #expect(root.box.high == SIMD3(5, 7, 11))
  #expect(parts.map(\.error) == [2, 2, 0])
  #expect(root.geometry == 40)
  #expect(root.pictures.map { $0.bytes(compressed: true) } == [16, 64])
  #expect(root.pictures.map { $0.bytes(compressed: false) } == [64, 64])
  let rotated = try BlockPack.readIndex(pack(tile(box: "[1,2,3,1,-2,0,2,1,0,0,0,-4]")))
  #expect(rotated[0].box.low == SIMD3(-2, -1, -5))
  #expect(rotated[0].box.high == SIMD3(4, 7, 1))
}

@Test func blockPackRefusesBadHeadersAndShortIndexes() throws {
  let good = pack(tile())
  for length in [0, 4, 11, 12, 60, good.count - 1] {
    #expect(throws: (any Error).self) { try BlockPack.readIndex(good.prefix(length)) }
  }
  for i in [0, 4, 7] {
    var bad = good
    bad[i] += 1
    #expect(throws: (any Error).self) { try BlockPack.indexEnd(bad) }
  }
  #expect(try BlockPack.indexEnd(header(16 << 20)) == (16 << 20) + 12)
  #expect(throws: (any Error).self) { try BlockPack.indexEnd(header((16 << 20) + 1)) }
  #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(tile(), schema: "blocks/2")) }
  #expect(throws: (any Error).self) { try BlockPack.readIndex(pack("null")) }
}

@Test func blockPackRefusesBadNumbersAndCounts() {
  for at in ["[]", "[0]", "[0,1,2]", "[0,0]", "[-1,1]", "[0,-1]", "[1.5,1]", "[0,1e999]",
    "[9007199254740992,1]", "[\(Int.max),1]", "[0,\(Int.max)]", "[1,\(Int.max - 10)]",
    "[9223372036854775808,1]", "[0,4294967296]"] {
    #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(tile(at: at))) }
  }
  for value in ["NaN", "Infinity", #""NaN""#, "1e999", "-1e999"] {
    for bad in [tile(error: value), tile(gpu: value), tile(box: "[\(value),0,0,1,0,0,0,1,0,0,0,1]")] {
      #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(bad)) }
    }
  }
  let many = Array(repeating: #"[1,1,"ktx2"]"#, count: 65).joined(separator: ",")
  for textures in ["[\(many)]", #"[[0,1,"ktx2"]]"#, #"[[1,-1,"jpeg"]]"#, #"[[1,2,"png"]]"#,
    #"[[9223372036854775807,9,"ktx2"]]"#, #"[[2147483648,2147483648,"jpeg"]]"#, "[[1,2]]"] {
    #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(tile(textures: textures))) }
  }
  for bad in [tile(box: "[]"), tile(box: "[1e308,0,0,1e308,0,0,0,1,0,0,0,1]"),
    tile(gpu: "-1"), tile(gpu: "1e100"), tile(children: Array(repeating: tile(), count: 1000))] {
    #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(bad)) }
  }
}

@Test func blockPackBoundsDepthEvenInsideTheJSONDecoderLimit() throws {
  var root = tile()
  for _ in 0..<16 { root = tile(children: [root]) }
  #expect(try BlockPack.readIndex(pack(root)).count == 17)
  #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(tile(children: [root]))) }
  for _ in 0..<300 { root = tile(children: [root]) }
  #expect(throws: (any Error).self) { try BlockPack.readIndex(pack(root)) }
}
