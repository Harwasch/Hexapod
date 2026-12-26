// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "LiveSplat",
  platforms: [.iOS("26.0"), .macOS(.v15)],
  products: [.library(name: "LiveSplat", targets: ["LiveSplat"])],
  dependencies: [.package(path: "../Capture")],
  targets: [
    .target(name: "LiveSplat", dependencies: ["Capture"], resources: [.process("Shaders")]),
    .testTarget(name: "LiveSplatTests", dependencies: ["LiveSplat"]),
  ]
)
