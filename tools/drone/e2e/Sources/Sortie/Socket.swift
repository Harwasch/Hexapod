#if os(Linux) && DEBUG
  import Foundation
  import Glibc
  @testable import DroneKit

  /// One connected loopback socket per channel. GATT notification chunks travel on a distinct port.
  actor Socket: Neo2BLE, Neo2UDP {
    var fd: Int32 = -1
    var task: Task<Void, Never>?

    func open() throws -> AsyncStream<Data> { try open(host: "127.0.0.1", port: 9004) }

    func open(host: String, port: UInt16) throws -> AsyncStream<Data> {
      guard host == "127.0.0.1", fd == -1 else { throw DroneFailure.refused("Loopback only") }
      fd = socket(AF_INET, Int32(SOCK_DGRAM.rawValue), 0)
      var address = sockaddr_in()
      address.sin_family = sa_family_t(AF_INET)
      address.sin_addr = in_addr(s_addr: in_addr_t(INADDR_LOOPBACK).bigEndian)
      address.sin_port = port.bigEndian
      let result = withUnsafePointer(to: &address) { pointer in
        pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
          Glibc.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
      }
      guard result == 0 else { throw DroneFailure.notConnected }
      let (stream, output) = AsyncStream.makeStream(
        of: Data.self, bufferingPolicy: .bufferingNewest(256))
      task = Task {
        var buffer = Bytes(repeating: 0, count: 2048)
        while !Task.isCancelled {
          let n = recv(fd, &buffer, 2048, Int32(MSG_DONTWAIT))
          if n > 0 {
            output.yield(Data(buffer.prefix(n)))
          } else {
            try? await Task.sleep(for: .milliseconds(2))
          }
        }
        output.finish()
      }
      return stream
    }

    func join(ssid: String, passphrase: String) throws {
      guard ssid == "Simulated", passphrase == "loopback" else { throw DroneFailure.notConnected }
    }

    func write(_ message: Data) throws { try send(message) }

    func send(_ data: Data, submission: Neo2Submission) throws {
      try submission.submit { try send(data) }
    }

    func send(_ data: Data) throws {
      let n = data.withUnsafeBytes { Glibc.send(fd, $0.baseAddress, $0.count, 0) }
      if n != data.count { throw DroneFailure.notConnected }
    }

    func close() {
      task?.cancel()
      if fd >= 0 {
        _ = Glibc.close(fd)
        fd = -1
      }
    }
  }

#endif
