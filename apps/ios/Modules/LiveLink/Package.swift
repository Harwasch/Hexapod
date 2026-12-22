// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "LiveLink",
  platforms: [.iOS("26.0"), .macOS(.v13)],
  products: [.library(name: "LiveLink", targets: ["LiveLink"])],
  targets: [.target(name: "LiveLink"), .testTarget(name: "LiveLinkTests", dependencies: ["LiveLink"])]
)
