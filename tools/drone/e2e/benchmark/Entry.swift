import Foundation

@main struct Comparison {
  static func main() async throws {
    let args = CommandLine.arguments
    guard let seed = UInt64(ProcessInfo.processInfo.environment["SORTIE_SEED"] ?? "2") else {
      exit(2)
    }
    #if SORTIE_GROUND_STUDY && !SORTIE_NO_GROUND
      if args[1] == "ground" {
        try GroundStudy.run(args[2], python: args[3], script: args[4])
        return
      }
    #endif
    let site = try Site(args[2], seed: seed)
    if args[1] == "survey" {
      try await survey(site, directory: args[3], python: args[4], script: args[5])
    } else if args[1] == "control" {
      try await control(site, scenario: site.passage, input: args[3], without: args[4])
    } else {
      try await LossFlight(site, directory: args[3], python: args[4], script: args[5]).run()
    }
  }
}
