import PhoneTrainPrep

public enum LivePhotoPlan {
  public static let seconds = 240.0
  public static let targetRate = Double(PrepConfig().maximumKeyframes) / seconds
  public static let minimum = PrepConfig().minimumKeyframes
}

/// Online counterpart of Keyframes.select. Keep only one possible peak's camera
/// buffer while its two right neighbours arrive. History holds numbers only.
public struct LivePhotoPicker<Sample: Sendable>: Sendable {
  private let config = PrepConfig()
  private var poses: [[Double]] = []
  private var neighbours = 0
  private var scores: [Double] = []
  private var lastTime: Double?
  private var credits = 1.0
  private var peak: (sample: Sample, pose: [Double], score: Double, remaining: Int)?

  public init() {}

  public mutating func offer(
    _ sample: Sample, time: Double, transform: [Double], score: Double, maxRate: Double = .infinity
  ) -> Sample? {
    guard time.isFinite, score.isFinite, score >= 0, poses.count < 350 else { return nil }
    // A two-view burst allowance, refilled at the target for a four-minute walk.
    // Never spend a long pause's entire allowance on the first moving second.
    let elapsed = time - (lastTime ?? time)
    guard elapsed >= 0 else { return nil }
    lastTime = time
    credits = min(2, credits + elapsed * min(maxRate, LivePhotoPlan.targetRate))
    if elapsed > 0.25 {
      peak = nil
      neighbours = 0
    }
    defer {
      neighbours = min(2, neighbours + 1)
      scores.append(score)
      if scores.count > 61 { scores.removeFirst() }
    }
    if let candidate = peak {
      if score >= candidate.score {
        peak = nil
      } else if candidate.remaining > 1 {
        peak?.remaining -= 1
        return nil
      } else {
        peak = nil
        guard let pose = try? Pose.corrected(candidate.pose, config: config),
          poses.allSatisfy({
            let delta = Pose.distance($0, pose)
            return delta.metres >= config.keyframeTranslation || delta.degrees >= config.keyframeRotation
          })
        else { return nil }
        poses.append(pose)
        credits -= 1
        return candidate.sample
      }
    }
    if credits >= 1, neighbours == 2, scores.suffix(2).allSatisfy({ score > $0 }),
      score >= scores.sorted()[scores.count / 2] * config.blurMedianFraction {
      peak = (sample, transform, score, 2)
    }
    return nil
  }
}
