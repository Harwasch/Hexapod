// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "DroneTrack",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "DroneTrack", targets: ["DroneTrack"])],
  dependencies: [.package(path: "../DroneKit"), .package(path: "../DroneExplore")],
  targets: [
    .target(name: "CTracking"),
    .target(name: "DroneTrack", dependencies: ["DroneKit", "CTracking"]),
    .testTarget(
      name: "DroneTrackTests",
      dependencies: [
        "DroneTrack", "DroneKit", "DroneExplore",
        .product(name: "DroneSimulated", package: "DroneKit"),
      ]),
  ],
  cxxLanguageStandard: .cxx17)
