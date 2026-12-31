// swift-tools-version: 6.2
import PackageDescription

// Staged by compare.py. Branch input supplies source files only.
let package = Package(
  name: "Comparison",
  targets: [
    .target(name: "DroneKit"),
    .target(name: "DroneSimulated", dependencies: ["DroneKit"]),
    .target(name: "DroneMission", dependencies: ["DroneKit"]),
    .target(name: "DroneExplore", dependencies: ["DroneKit", "DroneMission"]),
    .target(name: "CTracking"),
    .target(name: "DroneTrack", dependencies: ["CTracking", "DroneKit"]),
    .target(name: "COptics"),
    .executableTarget(name: "Compare", dependencies: [
      "COptics", "DroneSimulated", "DroneKit", "DroneExplore", "DroneTrack",
    ]),
  ],
  cxxLanguageStandard: .cxx17)
