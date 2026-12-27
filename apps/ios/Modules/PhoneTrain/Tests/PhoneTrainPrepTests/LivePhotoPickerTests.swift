import Foundation
import PhoneTrain
import Testing

private func view(_ x: Double, turn: Double = 0) -> [Double] {
  let a = turn * .pi / 180
  return [cos(a),0,sin(a),x, 0,1,0,0, -sin(a),0,cos(a),0, 0,0,0,1]
}

@Test func livePhotosNeedStrictPeaksAndNoveltyAgainstEveryPriorPick() {
  var picker = LivePhotoPicker<Int>()
  var picks = [Int]()
  for (group, pose) in [view(0), view(0.01), view(0.2), view(0), view(0, turn: 6),
                        view(0.4), view(0.6), []].enumerated() {
    let scores: [Double] = group == 5 ? [1, 2, 3, 3, 1] :
      group == 6 ? [0.01, 0.02, 0.03, 0.02, 0.01] : [1, 2, 4, 3, 1]
    for (i, score) in scores.enumerated() {
      if let winner = picker.offer(group * 10 + i, time: Double(group * 2) + Double(i)/15,
        transform: pose, score: score) { picks.append(winner) }
    }
  }
  #expect(picks == [2, 22, 42])
}

@Test func livePhotoBudgetScalesWithDurationAndDoesNotFillStationaryScans() {
  for stationary in [false, true] {
    var picker = LivePhotoPicker<Int>()
    var picks = [Int]()
    for i in 0..<(240 * 15) {
      if let winner = picker.offer(i, time: Double(i)/15,
        transform: view(stationary ? 0 : Double(i) * 0.02),
        score: i % 5 == 2 ? 3 : 1) { picks.append(winner) }
    }
    #expect(picks.allSatisfy { $0 % 5 == 2 })
    #expect(stationary ? picks.count == 1 : (198...202).contains(picks.count))
    if !stationary { #expect((98...102).contains(picks.filter { $0 < 120 * 15 }.count)) }
  }
}

@Test func pickerRefillsAtTheLinkRateWithoutExceedingTheViewBudget() {
  var picker = LivePhotoPicker<Int>()
  var picks = [0, 0]
  for i in 0..<(120 * 15) {
    let minute = i / 900
    if picker.offer(i, time: Double(i) / 15, transform: view(Double(i) * 0.02),
      score: i % 5 == 2 ? 3 : 1, maxRate: minute == 0 ? 0.5 : 5) != nil {
      picks[minute] += 1
    }
  }
  #expect((29...31).contains(picks[0]))
  #expect((49...51).contains(picks[1]))
}
