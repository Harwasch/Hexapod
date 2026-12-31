// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "DroneKit",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "DroneKit", targets: ["DroneKit"]),
    .library(name: "DroneSimulated", targets: ["DroneSimulated"])],
  targets: [
    .target(name: "DroneKit"),
    .target(name: "DroneSimulated", dependencies: ["DroneKit"], path: "Sources/Simulated"),
    .executableTarget(name: "ControllerPackets", dependencies: ["DroneKit", "DroneSimulated"]),
    .testTarget(name: "DroneSimulatedTests", dependencies: ["DroneSimulated"]),
    .testTarget(name: "DroneKitTests", dependencies: ["DroneKit"]),
  ])
