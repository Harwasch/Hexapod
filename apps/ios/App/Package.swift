// swift-tools-version: 6.0
#if canImport(PackageDescription)
  import PackageDescription
  let package = Package(
    name: "AppSupport",
    platforms: [.iOS("26.0"), .macOS(.v15)],
    products: [
      .library(name: "AppSupport", targets: ["AppSupport"]),
      // For the simulator in tools/drone/e2e, which flies the app's own loop.
      .library(name: "DroneSupport", targets: ["DroneSupport"]),
    ],
    dependencies: [
      .package(path: "../Modules/Networking"), .package(path: "../Modules/DroneKit"),
      .package(path: "../Modules/DroneTrack"), .package(path: "../Modules/DroneMission"), .package(path: "../Modules/DroneExplore"),
      .package(path: "../Modules/LiveLink"), .package(path: "../Modules/EntitySchema"),
      .package(path: "../Modules/Capture"), .package(path: "../Modules/Voice"),
      .package(path: "../Modules/Router"), .package(path: "../Modules/Perception"),
      .package(path: "../Modules/ARAnswer"), .package(path: "../Modules/Cloud"),
      .package(path: "../Modules/Globe"), .package(path: "../Modules/LiveSplat"),
      .package(path: "../Modules/Upload"), .package(path: "../Modules/PhoneTrain"),
    ],
    targets: [
      .target(
        name: "DroneSupport",
        dependencies: [
          "DroneKit", .product(name: "DroneSimulated", package: "DroneKit"), "DroneExplore",
          "DroneTrack", "DroneMission",
          "Capture", "LiveSplat", "LiveLink", "Upload",
        ],
        path: "Drone", exclude: ["Apple"]),
      .testTarget(
        name: "DroneSupportTests", dependencies: ["DroneSupport", "DroneKit", "DroneMission", "Capture", "LiveSplat"],
        path: "DroneTests"),
      .target(
        name: "AppSupport",
        dependencies: [
          "Capture", "Voice", "Router", "Perception", "ARAnswer", "Cloud", "Globe", "LiveSplat",
          "Upload", "EntitySchema", "PhoneTrain", "LiveLink", "Networking",
        ],
        path: "Support"),
      .testTarget(
        name: "AppSupportTests", dependencies: ["AppSupport", "Capture", "LiveSplat", "Networking", "LiveLink"], path: "Tests"),
    ])
#endif
