import Foundation
import Testing

@testable import AppSupport

@Test func blockGLBChecksAllocationSizesBeforeCallingNativeCode() {
  func accepts(width: Int = 4, heap: Int = 68, count: Int = 3, levels: Int = 1, gpu: Double = 66,
    texture: String = "image/ktx2", tag: UInt8 = 0xa0, inflated: Int = 0) -> Bool {
    var head = Data("""
      {"buffers":[{"byteLength":188},{"byteLength":\(heap)}],
       "bufferViews":[{"buffer":1,"byteLength":36,"extensions":{"EXT_meshopt_compression":{
         "buffer":0,"byteLength":40,"byteStride":12,"mode":"ATTRIBUTES","count":\(count)}}},
         {"buffer":0,"byteOffset":40,"byteLength":24},{"buffer":0,"byteOffset":64,"byteLength":6},
         {"buffer":0,"byteOffset":72,"byteLength":116}],
       "images":[{"bufferView":3,"mimeType":"\(texture)"}],
       "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3"},
         {"bufferView":1,"componentType":5126,"count":3,"type":"VEC2"},
         {"bufferView":2,"componentType":5123,"count":3,"type":"SCALAR"}],
       "meshes":[{"primitives":[{"attributes":{"POSITION":0,"TEXCOORD_0":1},"indices":2}]}]}
      """.utf8)
    while head.count % 4 != 0 { head.append(32) }
    func words(_ values: [Int]) -> Data {
      values.map { UInt32(truncatingIfNeeded: $0).littleEndian }.withUnsafeBytes { Data($0) }
    }
    var bin = Data(count: 72)
    bin[0] = tag
    bin += Data([0xab, 75, 84, 88, 32, 50, 48, 0xbb, 13, 10, 26, 10])
    bin += words([0, 1, width, 4, 0, 0, 1, levels, 1])
    bin += Data(count: 32)
    bin += words([104, 0, 12, 0, inflated, 0])
    bin += Data(count: 12)
    let data = words([0x46546c67, 2, 28 + head.count + bin.count, head.count, 0x4e4f534a])
      + head + words([bin.count, 0x004e4942]) + bin
    let block = Block(id: 0, parent: -1, children: [], error: 0, box: .init(low: .zero, high: .one),
      geometry: gpu, pictures: [.init(width: 4, height: 4, kind: .ktx2)], start: 0, length: data.count)
    return block.accepts((Data([1]) + data).dropFirst())
  }
  #expect(accepts())
  #expect(!accepts(width: 8))
  #expect(!accepts(heap: .max))
  #expect(!accepts(count: .max))
  #expect(!accepts(levels: 30))
  #expect(!accepts(gpu: 65))
  #expect(!accepts(texture: "image/jpeg"))
  #expect(!accepts(tag: 0))
  #expect(!accepts(inflated: 49))
}
