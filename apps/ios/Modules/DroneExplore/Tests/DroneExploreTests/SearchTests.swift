import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func aSingleEmptySearchIsNotCompletion() {
  var search = StationSearch()
  #expect(!search.widened)
  #expect(!search.missed(at: 7))
  #expect(!search.ready(at: 8))
  #expect(!search.ready(at: .nan))
  #expect(search.ready(at: 10))
  #expect(search.widened)
  #expect(!search.missed(at: 37))  // Time without pictures does not buy retries.
  for i in 1...5 { #expect(!search.missed(at: 37 + Double(i * 3))) }
  #expect(search.missed(at: 55))
}

