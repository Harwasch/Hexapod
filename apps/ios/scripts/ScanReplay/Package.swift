// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "ScanReplay",
  platforms: [.macOS(.v15)],
  dependencies: [.package(path: "../../Modules/Capture"), .package(path: "../../Modules/LiveSplat")],
  targets: [
    .executableTarget(name: "ScanReplay", dependencies: ["Capture", "LiveSplat"], path: "Sources"),
    .testTarget(name: "ScanReplayTests", dependencies: ["ScanReplay", "LiveSplat", "Capture"], path: "Tests")
  ]
)
