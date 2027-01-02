import Foundation
#if os(Linux)
  import Glibc
#endif

final class Codec {
  let child = Process(), send = Pipe(), receive = Pipe()
  let original: FileHandle?
  let colour: Bool
  init(_ directory: String, _ python: String, _ script: String, colour: Bool = false) throws {
    self.colour = colour
    if directory == "-" {
      original = nil
    } else {
      let path = directory + "/raw.gray"
      guard FileManager.default.createFile(atPath: path, contents: nil) else {
        throw CocoaError(.fileWriteUnknown)
      }
      original = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
    }
    child.executableURL = URL(fileURLWithPath: python)
    child.arguments = [script, directory] + (colour ? ["--ground-rgb"] : [])
    child.standardInput = send
    child.standardOutput = receive
    try child.run()
  }

  enum Exit: Error { case timedOut, failed(Int32) }

  func finish() throws {
    do {
      try finish(within: .seconds(15))
    } catch Exit.timedOut {
      FileHandle.standardError.write(Data("NO RESULT: codec did not finish within 15 s\n".utf8))
      exit(124)  // same incomplete status as the runner's outer timeout
    }
  }

  func finish(within limit: Duration) throws {
    try original?.close()
    try send.fileHandleForWriting.close()
    let deadline = ContinuousClock.now.advanced(by: limit)
    #if os(Linux)
      // Leave the exit status for Foundation. It can also win the race
      // and reap the child before our first call.
      let pid = child.processIdentifier
      var info = siginfo_t()
      while true {
        let result = waitid(P_PID, id_t(pid), &info, WEXITED | WNOWAIT | WNOHANG)
        if result == 0 {
          if info.si_signo != 0 { break }
        } else if errno == ECHILD {
          break
        } else if errno != EINTR {
          throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        if ContinuousClock.now >= deadline {
          if child.isRunning { _ = kill(pid, SIGKILL) }
          throw Exit.timedOut
        }
        Thread.sleep(forTimeInterval: 0.005)
      }
      // The kernel has confirmed exit. A lost CFSocket notification
      // can still leave isRunning true forever. Give Foundation time to
      // collect its status normally, then collect it here only if still
      // available. ECHILD means Foundation has taken responsibility.
      if info.si_signo != 0 {
        let handoff = min(deadline, ContinuousClock.now.advanced(by: .milliseconds(100)))
        while child.isRunning && ContinuousClock.now < handoff {
          Thread.sleep(forTimeInterval: 0.005)
        }
        while child.isRunning {
          var status: Int32 = 0
          let reaped = waitpid(pid, &status, WNOHANG)
          if reaped == pid {
            if status == 0 { return }
            let signal = status & 127
            throw Exit.failed(signal == 0 ? (status >> 8) & 255 : signal)
          }
          if reaped == 0 || errno == ECHILD { break }
          if errno != EINTR { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
          if ContinuousClock.now >= deadline { throw Exit.timedOut }
        }
      }
    #endif
    // Status is only defined after Foundation records termination. Bound
    // this second wait too, even if its socket thread never runs again.
    while child.isRunning {
      if ContinuousClock.now >= deadline {
        #if !os(Linux)
          child.terminate()
        #endif
        throw Exit.timedOut
      }
      Thread.sleep(forTimeInterval: 0.005)
    }
    guard child.terminationStatus == 0 else { throw Exit.failed(child.terminationStatus) }
  }
}
