import Foundation

/// D supplies the platform transports. Open returns a fresh stream, finished on link loss.
/// Discover FFF0, subscribe to FFF4 before returning. Write one complete DUML message to FFF5
/// without response, splitting to the negotiated MTU in order. Never log payloads or credentials.
public protocol Neo2BLE: Sendable {
  func open() async throws -> AsyncStream<Data>
  func write(_ message: Data) async throws
  func close() async
}

/// Join only once. Connect a Wi-Fi-bound socket to the supplied peer, filtering other senders.
/// Deliver one datagram per element with a bounded queue. Close must also finish the stream.
public protocol Neo2UDP: Sendable {
  func join(ssid: String, passphrase: String) async throws
  func open(host: String, port: UInt16) async throws -> AsyncStream<Data>
  func send(_ datagram: Data) async throws
  func close() async
}
