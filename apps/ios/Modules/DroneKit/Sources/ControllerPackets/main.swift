import DroneKit
import DroneSimulated
import Foundation

// One isolated peer, one receiver. No sockets or flight commands.
struct Source: Decodable {
  let time, height, yaw, pitch, battery: Double
  let velocity: SIMD3<Double>
  let flight: Telemetry.Flight
}

guard CommandLine.arguments.count == 2, let seed = UInt64(CommandLine.arguments[1]) else {
  throw DroneFailure.unsupported
}
var readings = AircraftReadings(seed: seed)
let encoder = JSONEncoder()
while let line = readLine() {
  let s = try JSONDecoder().decode(Source.self, from: Data(line.utf8))
  let v = s.velocity
  let body = SIMD3(
    v.x * cos(s.yaw) + v.z * sin(s.yaw), v.y, -v.x * sin(s.yaw) + v.z * cos(s.yaw))
  let previous = readings.packet?.sequence
  _ = readings.sample(
    Telemetry(
      receivedAt: s.time, flight: s.flight, motorsOn: s.flight != .grounded,
      batteryPercent: s.battery, batteryCritical: s.battery <= 15,
      height: s.height, velocity: body, attitude: [0, s.yaw, 0], gimbalPitch: s.pitch))
  var data = try encoder.encode(previous == readings.packet?.sequence ? nil : readings.packet)
  data.append(10)
  try FileHandle.standardOutput.write(contentsOf: data)
}
