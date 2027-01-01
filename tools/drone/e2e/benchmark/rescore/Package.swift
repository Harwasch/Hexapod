// swift-tools-version: 6.2
import PackageDescription

let package = Package(
  name: "Replay",
  targets: [
    .target(name: "DroneKit"),
    .target(name: "DroneSimulated", dependencies: ["DroneKit"]),
    .executableTarget(name: "Replay", dependencies: ["DroneKit", "DroneSimulated"]),
  ])
