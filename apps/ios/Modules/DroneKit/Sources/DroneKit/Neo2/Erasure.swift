// Two parity rows over little-endian 32-bit words, as measured by smichea (see THIRD_PARTY_NOTICES).
// P = sum(d_i), Q = sum(2^i d_i) in GF(2^32). Only known erasures are repaired.
enum Erasure {
  private static func multiply(_ x: UInt32, _ y: UInt32) -> UInt32 {
    var (a, b, result) = (x, y, UInt32(0))
    while b != 0 {
      if b & 1 != 0 { result ^= a }
      b >>= 1
      a = a << 1 ^ (a >> 31 == 0 ? 0 : 0x400007)
    }
    return result
  }

  private static func inverse(_ x: UInt32) -> UInt32 {
    var power = x
    var result: UInt32 = 1
    for _ in 1..<32 {
      power = multiply(power, power)
      result = multiply(result, power)
    }
    return result
  }

  static func repair(_ k: Int, _ shards: [Int: Bytes]) -> [Int: Bytes]? {
    guard (1...62).contains(k), shards.count >= k, let size = shards.first?.value.count,
      (4...1452).contains(size), size % 4 == 0,
      shards.allSatisfy({ (0..<(k == 1 ? 2 : k + 2)).contains($0.key) && $0.value.count == size })
    else { return nil }
    let missing = (0..<k).filter { shards[$0] == nil }
    guard let first = missing.first else { return [:] }
    var weights: [UInt32] = [1]
    for _ in 1..<k { weights.append(multiply(weights.last ?? 1, 2)) }
    let a = weights[first]
    let two = missing.count == 2
    let factor = inverse(two ? a ^ weights[missing[1]] : a)
    var x: Bytes = []
    var y: Bytes = []
    for i in stride(from: 0, to: size, by: 4) {
      var p = shards[k]?.dword(i) ?? 0
      var q = shards[k + 1]?.dword(i) ?? 0
      for (index, shard) in shards where index < k {
        p ^= shard.dword(i)
        q ^= multiply(shard.dword(i), weights[index])
      }
      if two {
        let second = multiply(q ^ multiply(a, p), factor)
        x.put(p ^ second)
        y.put(second)
      } else {
        x.put(shards[k] == nil ? multiply(q, factor) : p)
      }
    }
    return two ? [first: x, missing[1]: y] : [first: x]
  }
}
