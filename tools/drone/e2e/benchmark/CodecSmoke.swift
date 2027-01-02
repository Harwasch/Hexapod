import Foundation
#if os(Linux)
  import Glibc
#endif

// swiftc Sources/Sortie/Codec.swift benchmark/CodecSmoke.swift -o "$OUT/check"
// timeout 180 "$OUT/check" "$PYTHON" "$PWD/codec.py"
@main struct CodecSmoke {
  static func main() throws {
    let args = CommandLine.arguments
    var fallback = 0
    for _ in 0..<200 {
      let codec = try Codec("-", args[1], args[2])
      try codec.finish()
      #if os(Linux)
        var info = siginfo_t()
        let pid = id_t(codec.child.processIdentifier)
        precondition(waitid(P_PID, pid, &info, WEXITED | WNOWAIT | WNOHANG) == -1 && errno == ECHILD)
      #endif
      if codec.child.isRunning { fallback += 1 }
      else { precondition(codec.child.terminationStatus == 0) }
    }
    print("200 clean codec finishes, Foundation still running at return", fallback)
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: dir) }
    let script = dir.appendingPathComponent("child.py")
    try Data("raise SystemExit(7)".utf8).write(to: script)
    do {
      try Codec("-", args[1], script.path).finish(within: .seconds(5))
      fatalError("Nonzero status lost")
    } catch Codec.Exit.failed(7) {}
    try Data("import time; time.sleep(60)".utf8).write(to: script)
    let clock = ContinuousClock()
    let start = clock.now
    do {
      try Codec("-", args[1], script.path).finish(within: .milliseconds(200))
      fatalError("Hanging child succeeded")
    } catch Codec.Exit.timedOut {}
    precondition(start.duration(to: clock.now) < .seconds(5))
    print("Nonzero exit and stuck child detected")
  }
}
