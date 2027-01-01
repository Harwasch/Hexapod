// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "RealReplay",
  targets: [
    .target(name: "DroneKit"),
    .target(name: "DroneMission", dependencies: ["DroneKit"]),
    .target(name: "CTracking"),
    .target(name: "DroneTrack", dependencies: ["DroneKit", "CTracking"]),
    .executableTarget(name: "Replay", dependencies: ["DroneTrack", "DroneKit", "DroneMission"]),
  ], cxxLanguageStandard: .cxx17)
