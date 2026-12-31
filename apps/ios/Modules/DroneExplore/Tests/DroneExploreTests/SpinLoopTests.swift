import Testing

@testable import DroneExplore

@Test func worseForecastShortensClosedLoopAndUnknownReturnRejectsIt() {
  let home = Point(0, 2, 0)
  var loop = SpinLoop()
  let goal = Flat(10, 0)
  #expect(SpinLoop.range(bound: .nan, rate: 0.03) == 0)
  #expect(SpinLoop.range(bound: 0.30, rate: 0.03) == 0)
  let budget = SpinLoop.range(bound: 0.06, rate: 0.03)
  #expect(budget > SpinLoop.range(bound: 0.14, rate: 0.03))
  #expect(loop.plan(at: home, home: home, toward: goal, bound: 0.06) { _, b in b != home }.isEmpty)
  let course = loop.plan(at: home, home: home, toward: goal, bound: 0.06) { _, _ in true }
  #expect(course.count == 3 && course.last == home.flat)
  let legs = zip([home.flat] + course, course)
  var total = 0.0
  for (a, b) in legs {
    let v = b - a
    total += (v * v).sum().squareRoot()
    loop.observe(Point(b.x, home.y, b.y), bound: 0.10)
  }
  #expect(total <= budget && total > 1)
  loop.finish()
  #expect(!loop.active)
  #expect(loop.plan(at: home, home: home, toward: goal, bound: 0.31) { _, _ in true }.isEmpty)
}
