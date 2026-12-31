// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "DroneMission",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "DroneMission", targets: ["DroneMission"])],
  dependencies: [.package(path: "../DroneKit")],
  targets: [
    .target(name: "DroneMission", dependencies: ["DroneKit"]),
    .testTarget(name: "DroneMissionTests", dependencies: ["DroneMission"]),
  ])
