/// A failed quality gate or exhausted publication credit can leave a
/// partial numeric buffer. Never expose it as a zero-error measurement.
/// Keep the matching exposure available if it carries warning evidence.
func stereoGrid(_ depths: [Float], _ relative: Double, _ hints: UnsafePointer<Float>?) -> [Float]? {
  if relative > 0 { return depths }
  guard let hints, UnsafeBufferPointer(start: hints, count: depths.count).contains(where: { $0 > 0 })
  else { return nil }
  return .init(repeating: 0, count: depths.count)
}
