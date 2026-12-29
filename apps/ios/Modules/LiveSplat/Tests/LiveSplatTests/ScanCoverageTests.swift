import Foundation
import Testing
@testable import LiveSplat

private let front = SIMD3<Float>(0, 0, 1)

@Test func oneLookFadesOnceEvenAcrossDuplicateSamplesAndLongAbsences() {
  var map = ScanCoverage()
  let p = SIMD3<Float>(-0.001, 0.04, 0.01)
  #expect(ScanCoverage.key(p) == [-1, 0, 0])
  for i in 0...3 {
    let t = Double(i) / 10
    for _ in 0..<50 {
      map.observe(point: p, normal: i % 2 == 0 ? front : -front, camera: p + front * 4,
        time: t, blurPixels: 2)
    }
    #expect(map.clearedCount == (i == 3 ? 1 : 0))
    #expect(map.opacity(at: p, time: t) == 1)
  }
  let split = SIMD3<Float>(-0.025, 0.05, 0.02)
  #expect(map.opacity(at: split, time: 0.425) == 0.5)
  #expect(map.opacity(at: split, time: 0.55) == 0)
  map.observe(point: split, normal: .zero, camera: front, time: 600, blurPixels: 50)
  #expect(map.opacity(at: split, time: 600) == 0)
  #expect(map.opacity(at: -split, time: 600) == 1)
  #expect(map.fraction == 1)
}

@Test func rangeIncidenceAndSmearGateTheLook() {
  func result(distance: Float = 2, degrees: Float = 0, blur: Float = 0) -> Double {
    var map = ScanCoverage()
    let angle = degrees * .pi / 180
    for i in 0...8 {
      map.observe(point: .zero, normal: [sin(angle), 0, cos(angle)], camera: front * distance,
        time: Double(i) / 10, blurPixels: blur)
    }
    #expect(map.seenCount == 1)
    return map.fraction
  }
  #expect(result(distance: 4.5, degrees: 79, blur: 3.99) == 1)
  #expect(result(distance: 4.51) == 0)
  #expect(result(degrees: 81) == 0)
  #expect(result(blur: 4) == 0)
  #expect(result(blur: .nan) == 0)
}

@Test func rehashKeepsEarlierClearsAndTheirTimes() {
  var map = ScanCoverage()
  for i in -500...500 {
    let p = SIMD3<Float>(Float(i), 0, 0)
    for j in 0...4 {
      map.observe(point: p, normal: front, camera: p + front, time: 1000000 + Double(i) + Double(j) / 10,
        blurPixels: j == 0 ? .infinity : 0)
    }
  }
  #expect(map.clearedCount == 1001)
  #expect(map.slots.count >= 2002)
  for i in -500...500 {
    let key = ScanCoverage.key([Float(i), 0, 0])
    var slot = Int(UInt32(bitPattern: key.x) &* 73856093) & (map.slots.count - 1)
    while map.slots[slot].w != 0 && map.slots[slot].x != key.x {
      slot = (slot + 1) & (map.slots.count - 1)
    }
    #expect(Float(bitPattern: UInt32(bitPattern: map.slots[slot].w)) == Float(Double(i + 500) + 0.3))
  }
}

@Test func depthEdgesUseOnlyNeighboursOnTheSameSurface() {
  let view = ScanDepth(x: [1,0,0], y: [0,1,0], z: front, origin: .zero,
    time: 1, focal: [10,10], principal: [4,4], imageSize: [8,8], shutter: 0)
  var count = 0
  view.samples(width: 8, height: 8, previous: nil, depth: { x, _ in x < 4 ? 1 : 3 },
    confidence: { _, _ in 1 }) { _, normal, blur, _ in
      count += 1
      #expect(normal.x == 0 && normal.y == 0 && normal.z > 0)
      #expect(blur == .infinity)
    }
  #expect(count == 16)
  view.samples(width: 8, height: 8, previous: nil, depth: { _, _ in 2 },
    confidence: { x, y in x == 4 && y == 4 ? 2 : 0 }) { _, normal, _, _ in
      #expect(normal == .zero)
    }
}

@Test func smearUsesPoseMotionAndCurrentCalibrationAsOnThePhone() {
  func camera(_ time: Double, _ x: Float, focal: Float) -> ScanDepth {
    ScanDepth(x: [1,0,0], y: [0,1,0], z: front, origin: [x,0,0],
      time: time, focal: [focal,focal], principal: [500,500],
      imageSize: [1000,1000], shutter: 1.0 / 250)
  }
  let previous = camera(0, 0, focal: 980)
  let p = SIMD3<Float>(0.5, 0, -2)
  #expect(camera(0.125, 0, focal: 1000).blur(p, uv: [750,500], previous: previous) == 0)
  // 125 pixels in 1/8 second is four pixels during this exposure.
  #expect(camera(0.125, 0.25, focal: 1000).blur(p, uv: [625,500], previous: previous) == 4)
}

@Test func separatedVisitsAddOnlyQualifyingFrameTime() {
  var map = ScanCoverage()
  func hit(_ t: Double, blur: Float = 1, interior: Bool = true) {
    map.observe(point: .zero, normal: front, camera: front, time: t, blurPixels: blur, interior: interior)
  }
  // Only the last 1/16 s of each visit qualifies. Different pixels in
  // the same frame cannot pool sharpness and interior status.
  for visit in [0.0, 10, 60, 120] {
    hit(visit, blur: .infinity)
    hit(visit, interior: false)
    hit(visit + 0.0625, blur: 4)
    #expect(map.clearedCount == 0)
    hit(visit + 0.0625)
    hit(visit + 0.0625)
    #expect(map.clearedCount == (visit == 120 ? 1 : 0))
  }
  #expect(map.opacity(at: .zero, time: 120.1875) == 0.5)
  #expect(map.opacity(at: .zero, time: 120.3125) == 0)
}

@Test func aPauseCannotEarnAWholeLookAndOtherCellsSetTheFrameClock() {
  var map = ScanCoverage()
  func hit(_ t: Double, _ p: SIMD3<Float> = .zero) {
    map.observe(point: p, normal: front, camera: p + front, time: t, blurPixels: 1)
  }
  hit(0, front)
  hit(100)
  hit(100)
  hit(199.9375, front)
  hit(200)
  hit(199.5)
  #expect(map.clearedCount == 0)
  hit(200.0625)
  #expect(map.clearedCount == 1)
  #expect(map.opacity(at: .zero, time: 201) == 0)
  #expect(map.opacity(at: front, time: 201) == 1)
}
