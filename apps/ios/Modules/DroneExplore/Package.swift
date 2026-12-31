// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "DroneExplore",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "DroneExplore", targets: ["DroneExplore"])],
  dependencies: [.package(path: "../DroneKit"), .package(path: "../DroneMission")],
  targets: [
    .target(name: "DroneExplore", dependencies: ["DroneKit", "DroneMission"]),
    .testTarget(name: "DroneExploreTests", dependencies: [
      "DroneExplore", .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
  ])
