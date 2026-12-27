import Foundation
import PhoneTrainPrep

public struct TrainingMemoryLimit: Error, CustomStringConvertible, Sendable {
  public let estimate: Int64
  public let available: UInt64
  public var description: String {
    "TrainingPlan estimate \(estimate) exceeds available memory budget"
  }
}

/// Initial measurement budgets, not measured duration promises. Quick targets
/// roughly two minutes; Best six to eight. Phone reports decide future defaults.
public struct PhoneTrainingConfig: Codable, Sendable, Equatable {
  public var iterations: Int32
  public var maxGaussians: Int
  public var shDegree: Int32
  public var numDownscales: Int32
  public var resolutionSchedule: Int32
  public var warmupLength: Int32
  public var gpuStepTimeoutSeconds: Double
  public var ssimWeight: Float
  public var seriousSleepMilliseconds: UInt64
  public var memoryBudgetFraction: Double
  // TODO-tune-from-benchmark: all Quick/Best product defaults live in this block.
  public static let quick = Self(
    iterations: 1_500, maxGaussians: 300_000, shDegree: 1,
    numDownscales: 1, resolutionSchedule: 750, warmupLength: 100, gpuStepTimeoutSeconds: 60,
    ssimWeight: 0.2,
    seriousSleepMilliseconds: 100, memoryBudgetFraction: 0.7)
  public static let best = Self(
    iterations: 5_000, maxGaussians: 800_000, shDegree: 2,
    // Quarter scale at 960x540 hits msplat's <400-tile chunked scratch path.
    // Keep the full-resolution transition at step 3000 and start at half scale.
    numDownscales: 1, resolutionSchedule: 3_000, warmupLength: 100, gpuStepTimeoutSeconds: 60,
    ssimWeight: 0.2,
    seriousSleepMilliseconds: 100, memoryBudgetFraction: 0.7)

  public func checkMemory(estimate: Int64, available: UInt64) throws {
    guard Double(estimate) < Double(available) * memoryBudgetFraction else {
      throw TrainingMemoryLimit(estimate: estimate, available: available)
    }
  }

  public func validate() throws {
    guard (2...1_000_000).contains(iterations), (0...4).contains(shDegree),
      iterations > shDegree, (0...4).contains(numDownscales),
      resolutionSchedule > (numDownscales > 0 ? 1 : 0),
      Int64(numDownscales) * Int64(resolutionSchedule) < Int64(iterations),
      (2...Int(Int32.max)).contains(maxGaussians), warmupLength >= 0,
      gpuStepTimeoutSeconds.isFinite, gpuStepTimeoutSeconds > 0,
      (0...1).contains(ssimWeight), memoryBudgetFraction.isFinite,
      memoryBudgetFraction > 0, memoryBudgetFraction <= 1,
      seriousSleepMilliseconds <= 60_000
    else { throw PrepError.invalid("Invalid training policy") }
  }

  /// Resolution stages as msplat's fixed-interval scheduler sees them: the factor at
  /// iteration i is 2^(numDownscales - i / S), with S the second stage's first iteration
  /// (TrainingPlan.swift nativeDownscaleFactor), so every later stage must start on a
  /// multiple of S. Call only after `validate()`.
  public func resolutionStages() -> [(iterations: ClosedRange<Int32>, downscaleFactor: Int32)] {
    (0...Int(numDownscales)).map { index in
      let level = Int32(index)
      let start = index == 0 ? 1 : level * resolutionSchedule
      let end =
        index == Int(numDownscales) ? iterations : (level + 1) * resolutionSchedule - 1
      return (start...end, Int32(1) << (Int(numDownscales) - index))
    }
  }

  public static func benchmark(maxGaussians: Int) -> Self {
    var config = quick
    config.iterations = 600
    config.maxGaussians = maxGaussians
    config.resolutionSchedule = 300
    return config
  }
}

public struct TrainSample: Codable, Sendable {
  public let step: Int
  public let wallSeconds: Double
  public let elapsedSeconds: Double
  public let completedMilliseconds: Float
  public let gpuMilliseconds: Float?
  public let loss: Float?
  /// Held-out PSNR is only available after evaluate(); never derive it from loss.
  public let psnr: Float?
  public let splatCount: Int
  public let etaSeconds: Double
  public let physicalFootprint: UInt64?
  public let availableMemory: UInt64
  public let thermalState: Int
}

public struct TrainProgress: Sendable {
  public let sample: TrainSample?
  public let message: String
  public let psnr: Float?
}

public struct TrainingCheckpoint: Codable, Sendable {
  public let capturePath: String
  public let prep: PrepConfig
  public let training: PhoneTrainingConfig
  public let step: Int
}

/// Optional product-only work, performed after a GPU step has completed. Hidden
/// benchmark callers never request a pose and retain their original workload.
public enum TrainingSnapshotPolicy {
  public static func preview(step: Int, requested: Bool, active: Bool, paused: Bool,
    cancelled: Bool, thermal: Int) -> Bool {
    requested && active && !paused && !cancelled && thermal < 3 && step > 0 && step % 40 == 0
  }
  public static func evaluate(step: Int, requested: Bool, active: Bool, paused: Bool,
    cancelled: Bool, thermal: Int) -> Bool {
    requested && active && !paused && !cancelled && thermal < 3 && step > 0 && step % 250 == 0
  }
}

/// ETA uses completed active step time; pauses and preview/evaluation work do not
/// inflate it. Extra preview work can make the displayed estimate optimistic.
public struct TrainingETA: Sendable {
  private var seconds = 0.0
  private var samples = 0
  public init() {}
  public mutating func record(stepSeconds: Double, remaining: Int) -> Double {
    guard stepSeconds.isFinite, stepSeconds >= 0 else { return 0 }
    seconds += stepSeconds
    samples += 1
    return seconds / Double(samples) * Double(max(0, remaining))
  }
}
