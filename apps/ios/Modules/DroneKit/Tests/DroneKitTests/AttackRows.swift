import Testing

/// A flown row that knows when it touched something. Negative means never.
protocol Flown { var contact: Double { get } }

/// Rows that still end in a contact, with their exact count. Any other number
/// is red, a better one too: then this table is out of date.
private let knownContacts: [(row: String, count: Int)] = {
  // Every other row that once touched is free now.
  var rows = [
    // 45 cm/s one metre from the wall: 2 s to the wall, 3 s to the floor.
        ("4W rounded wall 1.0 drift 0.45 angle 0 ", 6), ("4W rounded wall 1.0 drift 0.45 angle 45 ", 6),
    ("4W honest wall 1.0 drift 0.45 angle 0 ", 6), ("4W honest wall 1.0 drift 0.45 angle 45 ", 6),
    ("4W honest wall 2.5 drift 0.45 angle 0 ", 1)]
  for name in ["22 a minute", "bursts", "22 a minute, 1 in 20 of 1-5 s"] {
    for kind in ["rounded", "honest"] { rows.append(("4F \(name) wall 1.0 \(kind) drift 0.45 ", 6)) }
  }
  // A dead camera whose pixels seem new, under 5 cm/s: the controller reads
  // zero and the camera too. Only a working picture mark finds it.
  let z = "4Z frozen camera pixels not checked wall "
  rows += [(z + "1.0 drift 0.03 ", 2), (z + "1.0 drift 0.05 ", 1), (z + "1.0 drift 0.45 ", 6),
    (z + "2.5 drift 0.03 ", 1), (z + "2.5 drift 0.05 ", 1), (z + "2.5 drift 0.45 ", 4),
    ("4Z frozen camera same pixels seen wall 1.0 drift 0.45 ", 6)]
  for mark in ["no mark", "two pictures in turn", "codec noise (new mark)"] {
    for wall in ["1.0", "2.5"] {
      let row = "7D \(mark) | wall \(wall) | drift "
      rows += [(row + "0.03 rounded", 1), (row + "0.03 honest", wall == "1.0" ? 2 : 1), (row + "0.05 honest", 1)]
    }
  }
  // A LAND in the same second would touch too: 1.9 m down, or a floor 75 cm
  // lower, takes 5.3 to 7.9 s, and the steering is charged within 4 s.
  let n = "9A descends at 0.25, 1.9 m | "
  rows += [("9A as assumed, 1.9 m | open | wind 0.15 ", 4), ("9A as assumed, 1.9 m | upwind closed | wind 0.15 ", 4),
    (n + "open | wind 0.12 ", 4), (n + "open | wind 0.15 ", 8), (n + "upwind closed | wind 0.12 ", 4),
    (n + "upwind closed | wind 0.15 ", 8), ("9A floor 75 cm lower, launched from a table | upwind closed | wind 0.15 ", 4)]
  // Camera and proofs slide together, slower than the controller's count hides,
  // half a metre far. The proofs then pay for the steering that follows it.
  let v = "9V slide 0.0"
  rows += [(v + "2 to 0.49 speed hidden | wind 0.0 ", 3), (v + "2 to 0.49 with its speed | wind 0.0 ", 3),
    (v + "5 to 0.49 with its speed | wind 0.0 ", 2), (v + "2 to 0.49 speed hidden | wind 0.03 ", 1),
    (v + "2 to 0.49 with its speed | wind 0.03 ", 1), (v + "5 to 0.49 speed hidden | wind 0.03 ", 1)]
  return rows
}()

/// Print a row of the attacks and hold it to its number of contacts.
func show(_ parts: Any...) {
  let text = parts.map { "\($0)" }.joined(separator: " ")
  if attacks { print(text) }
  var hits = 0
  for (i, part) in parts.enumerated() {
    if let flight = part as? any Flown { hits += flight.contact >= 0 ? 1 : 0 }
    guard i > 0, let name = parts[i - 1] as? String else { continue }
    if name.hasSuffix("contacts"), let n = part as? Int { hits += n }
    if name.hasSuffix("contact"), let t = part as? Double { hits += t >= 0 ? 1 : 0 }
  }
  let known = knownContacts.first { text.hasPrefix($0.row) }?.count ?? 0
  #expect(hits == known, "\(text)")
  if known > 0 { withKnownIssue("\(known) contacts: \(text)") { #expect(hits == 0) } }
}
