import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func aSingleEmptySearchIsNotCompletion() {
  var search = StationSearch()
  #expect(!search.widened)
  let result9 = search.missed(at: 7)
  #expect(!result9)
  #expect(!search.ready(at: 8))
  #expect(!search.ready(at: .nan))
  #expect(search.ready(at: 10))
  #expect(search.widened)
  let result14 = search.missed(at: 37)
  #expect(!result14)  // Time without pictures does not buy retries.
  for i in 1...5 {
    let result15 = search.missed(at: 37 + Double(i * 3))
    #expect(!result15)
  }
  let result16 = search.missed(at: 55)
  #expect(result16)
}
