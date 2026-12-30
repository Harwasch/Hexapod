#if os(iOS) && canImport(CoreBluetooth) && canImport(NetworkExtension)
  import CoreBluetooth
  import DroneKit
  import Foundation
  import Network
  import NetworkExtension

  @MainActor
  final class PhoneBLE: NSObject, Neo2BLE, @preconcurrency CBCentralManagerDelegate,
    @preconcurrency CBPeripheralDelegate
  {
    private let service = CBUUID(string: "FFF0")
    private let rx = CBUUID(string: "FFF4")
    private let tx = CBUUID(string: "FFF5")
    private var central: CBCentralManager?
    private var device: CBPeripheral?
    private var writer: CBCharacteristic?
    private var opening: CheckedContinuation<AsyncStream<Data>, Error>?
    private var output: AsyncStream<Data>.Continuation?
    private var writing: CheckedContinuation<Void, Error>?
    private var bytes = Data()
    private var deadline: Task<Void, Never>?

    func open() async throws -> AsyncStream<Data> {
      end()
      return try await withTaskCancellationHandler {
        try await withCheckedThrowingContinuation { continuation in
          opening = continuation
          central = CBCentralManager(delegate: self, queue: .main)
          timeout(after: 30)
        }
      } onCancel: {
        Task { await self.close() }
      }
    }

    private func timeout(after seconds: Int) {
      deadline?.cancel()
      deadline = Task { [weak self] in
        try? await Task.sleep(for: .seconds(seconds))
        if !Task.isCancelled { self?.end(.timedOut) }
      }
    }
    func close() async { end() }
    private func end(_ failure: DroneFailure = .notConnected) {
      deadline?.cancel()
      central?.stopScan()
      if let device {
        device.delegate = nil
        central?.cancelPeripheralConnection(device)
      }
      central?.delegate = nil
      central = nil
      device = nil
      writer = nil
      bytes.removeAll()
      writing?.resume(throwing: failure)
      writing = nil
      opening?.resume(throwing: failure)
      opening = nil
      output?.finish()
      output = nil
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
      guard central === self.central else { return }
      switch central.state {
      case .poweredOn: central.scanForPeripherals(withServices: [service])
      case .unknown, .resetting: break
      default: end()
      }
    }
    func centralManager(
      _ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
      advertisementData: [String: Any], rssi RSSI: NSNumber
    ) {
      guard central === self.central, device == nil else { return }
      central.stopScan()
      device = peripheral
      peripheral.delegate = self
      central.connect(peripheral)
    }
    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
      if device === peripheral { peripheral.discoverServices([service]) }
    }
    func centralManager(
      _ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral,
      error: Error?
    ) { if device === peripheral { end() } }
    func centralManager(
      _ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral,
      error: Error?
    ) { if device === peripheral { end() } }
    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
      guard peripheral === device else { return }
      guard error == nil, let s = peripheral.services?.first(where: { $0.uuid == service }) else {
        end()
        return
      }
      peripheral.discoverCharacteristics([rx, tx], for: s)
    }
    func peripheral(
      _ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService,
      error: Error?
    ) {
      guard peripheral === device else { return }
      guard error == nil, let chars = service.characteristics,
        let input = chars.first(where: { $0.uuid == rx && $0.properties.contains(.notify) }),
        let out = chars.first(where: {
          $0.uuid == tx && $0.properties.contains(.writeWithoutResponse)
        })
      else {
        end()
        return
      }
      writer = out
      peripheral.setNotifyValue(true, for: input)
    }
    func peripheral(
      _ peripheral: CBPeripheral, didUpdateNotificationStateFor c: CBCharacteristic,
      error: Error?
    ) {
      guard peripheral === device, c.uuid == rx else { return }
      guard error == nil, c.isNotifying else {
        end()
        return
      }
      guard let opening else { return }
      deadline?.cancel()
      let pair = AsyncStream<Data>.makeStream(bufferingPolicy: .bufferingNewest(64))
      output = pair.continuation
      self.opening = nil
      opening.resume(returning: pair.stream)
    }
    func peripheral(
      _ peripheral: CBPeripheral, didUpdateValueFor c: CBCharacteristic, error: Error?
    ) {
      guard peripheral === device, c.uuid == rx else { return }
      guard error == nil, let data = c.value else {
        end()
        return
      }
      if case .dropped = output?.yield(data) { end() }
    }
    func write(_ message: Data) async throws {
      guard output != nil, writing == nil, !message.isEmpty, message.count <= 1024 else {
        throw DroneFailure.notConnected
      }
      try await withCheckedThrowingContinuation { continuation in
        writing = continuation
        bytes = message
        timeout(after: 3)
        pump()
      }
    }
    func peripheralIsReady(toSendWriteWithoutResponse peripheral: CBPeripheral) {
      if peripheral === device { pump() }
    }
    private func pump() {
      guard let device, let writer, let writing else { return }
      let mtu = device.maximumWriteValueLength(for: .withoutResponse)
      guard mtu > 0 else {
        end()
        return
      }
      while device.canSendWriteWithoutResponse && !bytes.isEmpty {
        let chunk = bytes.prefix(mtu)
        device.writeValue(chunk, for: writer, type: .withoutResponse)
        bytes.removeFirst(chunk.count)
      }
      if bytes.isEmpty {
        deadline?.cancel()
        self.writing = nil
        writing.resume()
      }
    }
  }

  private struct WiFiSocket: DatagramSocket {
    let connection: NWConnection
    func enqueue(_ data: Data, done: @escaping @Sendable ((any Error)?) -> Void) {
      connection.send(content: data, completion: .contentProcessed { done($0) })
    }
    // cancel() would still send what is queued.
    func discard() { connection.forceCancel() }
  }

  actor PhoneUDP: Neo2UDP {
    private let link = DatagramLink()
    private var current: UInt64?
    private var stream: AsyncStream<Data>.Continuation?
    private let queue = DispatchQueue(label: "hex.drone.udp", qos: .userInteractive)
    func join(ssid: String, passphrase: String) async throws {
      guard (1...32).contains(ssid.utf8.count), (8...63).contains(passphrase.utf8.count) else {
        throw DroneFailure.refused("Invalid network")
      }
      let config = NEHotspotConfiguration(ssid: ssid, passphrase: passphrase, isWEP: false)
      config.joinOnce = true
      do { try await NEHotspotConfigurationManager.shared.apply(config) } catch let error as NSError
      {
        guard error.domain == NEHotspotConfigurationErrorDomain,
          error.code == NEHotspotConfigurationError.alreadyAssociated.rawValue
        else { throw error }
      }
    }

    /// Returns once the socket can send. Before that every packet would be refused.
    func open(host: String, port: UInt16) async throws -> AsyncStream<Data> {
      close()
      guard let port = NWEndpoint.Port(rawValue: port), port.rawValue != 0 else {
        throw DroneFailure.unsupported
      }
      let parameters = NWParameters.udp
      parameters.requiredInterfaceType = .wifi
      let socket = NWConnection(host: NWEndpoint.Host(host), port: port, using: parameters)
      let events = AsyncStream<Data>.makeStream(bufferingPolicy: .bufferingNewest(256))
      let start = AsyncStream<Bool>.makeStream(bufferingPolicy: .bufferingNewest(1))
      let id = link.attach(WiFiSocket(connection: socket))
      current = id
      stream = events.continuation
      socket.stateUpdateHandler = { [weak self, link] state in
        switch state {
        case .ready:
          link.ready(id, true)
          start.continuation.yield(true)
        case .failed, .cancelled:
          start.continuation.yield(false)
          Task { await self?.lost(id) }
        default: link.ready(id, false)
        }
      }
      // The path can go away while the state stays ready. A new socket is safer than a queue.
      socket.viabilityUpdateHandler = { [weak self, link] viable in
        guard !viable, link.ready(id, false) else { return }
        Task { await self?.lost(id) }
      }
      socket.start(queue: queue)
      let timeout = Task {
        try? await Task.sleep(for: .seconds(10))
        start.continuation.yield(false)
      }
      defer { timeout.cancel() }
      var ready = false
      for await value in start.stream {
        ready = value
        break
      }
      guard ready, current == id, !Task.isCancelled else {
        lost(id)
        throw DroneFailure.notConnected
      }
      Self.listen(socket, events.continuation)
      return events.stream
    }

    private nonisolated static func listen(
      _ socket: NWConnection, _ output: AsyncStream<Data>.Continuation
    ) {
      socket.receiveMessage { data, _, _, error in
        guard error == nil, let data else {
          socket.cancel()
          output.finish()
          return
        }
        if case .terminated = output.yield(data) {
          socket.cancel()
          return
        }
        listen(socket, output)
      }
    }

    func send(_ datagram: Data) async throws { try await link.send(datagram) }
    func send(_ datagram: Data, submission: Neo2Submission) async throws {
      try await link.send(datagram, submission: submission)
    }

    private func lost(_ id: UInt64) { if current == id { close() } }
    func close() {
      stream?.finish()
      stream = nil
      current = nil
      link.drop()
    }
  }
#endif
