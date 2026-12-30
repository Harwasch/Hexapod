// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "DroneKit",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "DroneKit", targets: ["DroneKit"])],
  targets: [
    .target(name: "DroneKit"),
    .testTarget(name: "DroneKitTests", dependencies: ["DroneKit"]),
  ])
