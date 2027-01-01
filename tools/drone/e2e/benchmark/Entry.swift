import Foundation

@main struct Comparison {
  static func main() async throws {
    let args = CommandLine.arguments
    guard let seed = UInt64(ProcessInfo.processInfo.environment["SORTIE_SEED"] ?? "2") else {
      exit(2)
    }
    if args[1] == "pack" {
      try Journey.pack(args[2], archive: args[3])
      return
    }
    let layout = ProcessInfo.processInfo.environment["SORTIE_LAYOUT"].flatMap(Int.init) ?? 1
    let site = try Site(args[2], seed: seed, layout: layout)
    if args[1] == "survey" {
      try await survey(site, directory: args[3], python: args[4], script: args[5])
    } else if args[1] == "control" {
      try await control(site, scenario: site.passage, input: args[3], without: args[4])
    } else {
      try await LossFlight(site.advising(args[3]), directory: args[3], python: args[4], script: args[5]).run()
    }
  }
}
