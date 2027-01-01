// swift-tools-version: 6.2
import PackageDescription

// Staged by compare.py. Branch input supplies source files only.
let package = Package(
  name: "Comparison",
  targets: [
    .systemLibrary(name: "CZlib"),
    .target(name: "Capture", dependencies: ["CZlib"]),
    .target(name: "DroneKit"),
    .target(name: "LiveSplat", dependencies: ["Capture"], resources: [.process("Shaders")]),
    .target(name: "DroneSupport", dependencies: ["Capture", "DroneKit", "LiveSplat", "DroneTrack"]),
    .target(name: "DroneSimulated", dependencies: ["DroneKit"]),
    .target(name: "DroneMission", dependencies: ["DroneKit"]),
    .target(name: "DroneExplore", dependencies: ["DroneKit", "DroneMission"]),
    .target(name: "CTracking"),
    .target(name: "DroneTrack", dependencies: ["CTracking", "DroneKit"]),
    .target(name: "COptics"),
    .executableTarget(name: "Compare", dependencies: [
      "DroneSupport", "Capture", "DroneMission", "COptics", "DroneSimulated", "DroneKit", "DroneExplore", "DroneTrack",
    ]),
  ],
  cxxLanguageStandard: .cxx17)
