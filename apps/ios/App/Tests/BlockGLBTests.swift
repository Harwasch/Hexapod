import Foundation
import Testing

@testable import AppSupport

@Test func blockGLBChecksAllocationSizesBeforeCallingNativeCode() {
  func accepts(width: Int = 4, heap: Int = 68, count: Int = 3, levels: Int = 1, gpu: Double = 66,
    texture: String? = "image/ktx2", tag: UInt8 = 0xa0, inflated: Int = 0, extra: Bool = false, color: Bool = false,
    indexed: Bool = true, filter: String = "NONE", copies: Int = 1, sequence: [UInt8]? = nil) -> Bool {
    let mime = texture.map { ",\"mimeType\":\"\($0)\"" } ?? ""
    let normal = extra ? #","NORMAL":3"# : color ? #","COLOR_0":3"# : ""
    let attribute = extra ? #",{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3"}"#
      : color ? #",{"bufferView":0,"componentType":5123,"normalized":true,"count":3,"type":"VEC4"}"# : ""
    let index = indexed ? #","indices":2"# : ""
    let part = """
      {"attributes":{"POSITION":0,"TEXCOORD_0":1\(normal)}\(index)}
      """
    let primitives = Array(repeating: part, count: copies).joined(separator: ",")
    let indexView = sequence == nil ? #"{"buffer":0,"byteOffset":64,"byteLength":6}"# : """
      {"buffer":1,"byteOffset":36,"byteLength":6,"extensions":{"EXT_meshopt_compression":{
        "buffer":0,"byteOffset":64,"byteLength":6,"byteStride":2,"mode":"INDICES","count":3}}}
      """
    var head = Data("""
      {"extensionsUsed":["KHR_materials_unlit","VENDOR_optional"],"buffers":[{"byteLength":188},{"byteLength":\(heap)}],
       "bufferViews":[{"buffer":1,"byteLength":36,"extensions":{"EXT_meshopt_compression":{
         "buffer":0,"byteLength":40,"byteStride":12,"mode":"ATTRIBUTES","filter":"\(filter)","count":\(count)}}},
         {"buffer":0,"byteOffset":40,"byteLength":24},\(indexView),
         {"buffer":0,"byteOffset":72,"byteLength":116}],
       "images":[{"bufferView":3\(mime)}],
       "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3"},
         {"bufferView":1,"componentType":5126,"count":3,"type":"VEC2"},
         {"bufferView":2,"componentType":5123,"count":3,"type":"SCALAR"}\(attribute)],
       "meshes":[{"primitives":[\(primitives)]}]}
      """.utf8)
    while head.count % 4 != 0 { head.append(32) }
    func words(_ values: [Int]) -> Data {
      values.map { UInt32(truncatingIfNeeded: $0).littleEndian }.withUnsafeBytes { Data($0) }
    }
    var bin = Data(count: 72)
    bin[0] = tag
    if let sequence { bin.replaceSubrange(64..<70, with: sequence) }
    bin += Data([0xab, 75, 84, 88, 32, 50, 48, 0xbb, 13, 10, 26, 10])
    if texture == "image/jpeg" { bin.replaceSubrange(72..<75, with: [0xff, 0xd8, 0xff]) }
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
  #expect(accepts(texture: nil))
  #expect(accepts(filter: "EXPONENTIAL"))
  #expect(!accepts(filter: "QUATERNION"))
  #expect(accepts(gpu: 72, indexed: false))
  #expect(!accepts(gpu: 71, indexed: false))
  #expect(accepts(gpu: 132, copies: 2))
  #expect(!accepts(gpu: 131, copies: 2))
  #expect(accepts(gpu: 102, extra: true))
  #expect(!accepts(gpu: 101, extra: true))
  // A 16-bit color becomes four floats, so it costs 16 bytes a point instead of 8.
  #expect(accepts(gpu: 66 + 3 * 16, color: true))
  #expect(!accepts(gpu: 66 + 3 * 8, color: true))
  #expect(accepts(sequence: [0xd1, 0, 4, 4, 0, 0]))
  #expect(!accepts(sequence: [0xd1, 0, 4, 128, 128, 128]))
  #expect(!accepts(tag: 0))
  #expect(!accepts(inflated: 49))
}
