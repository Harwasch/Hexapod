// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "ScanSim",
  platforms: [.macOS(.v15)],
  dependencies: [
    .package(path: "../../../apps/ios/Modules/DroneKit"),
    .package(path: "../../../apps/ios/Modules/DroneExplore"),
    .package(path: "../../../apps/ios/Modules/DroneTrack"),
  ],
  targets: [
    .executableTarget(
      name: "ScanSim",
      dependencies: [
        "DroneKit", "DroneExplore", .product(name: "DroneSimulated", package: "DroneKit"),
      ]),
    .testTarget(name: "ScanSimTests", dependencies: ["ScanSim", "DroneTrack"]),
  ])
