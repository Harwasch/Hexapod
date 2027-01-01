// swift-tools-version: 6.2
import PackageDescription

let modules = "../../../apps/ios/Modules/"
let package = Package(
  name: "Sortie",
  dependencies: ["DroneKit", "DroneTrack", "DroneExplore", "DroneMission", "Capture", "LiveSplat"].map {
    .package(path: modules + $0)
  } + [.package(path: "../../../apps/ios/App")],
  targets: [
    .target(name: "COptics"),
    .executableTarget(name: "Sortie", dependencies: [
      "COptics", "DroneKit", "DroneTrack", "DroneExplore", "DroneMission", "Capture", "LiveSplat",
      .product(name: "DroneSupport", package: "App"),
      .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
    // The app's own flight loop in the same simulated world. Shares the harness's files by link.
    .target(name: "CPhoneTime"),
    .executableTarget(name: "PhoneFlight", dependencies: [
      "COptics", "CPhoneTime", "DroneKit", "DroneTrack", "DroneExplore", "DroneMission", "Capture",
      .product(name: "DroneSupport", package: "App"),
      .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
    .testTarget(name: "SortieTests", dependencies: ["Sortie"]),
  ], cxxLanguageStandard: .cxx17)
