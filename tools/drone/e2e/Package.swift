// swift-tools-version: 6.2
import PackageDescription

let modules = "../../../apps/ios/Modules/"
let package = Package(
  name: "Sortie",
  dependencies: ["DroneKit", "DroneTrack", "DroneExplore", "DroneMission"].map {
    .package(path: modules + $0)
  },
  targets: [
    .executableTarget(name: "Sortie", dependencies: [
      "DroneKit", "DroneTrack", "DroneExplore", "DroneMission",
      .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
    .testTarget(name: "SortieTests", dependencies: ["Sortie"]),
  ])
