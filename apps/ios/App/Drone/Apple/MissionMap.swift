#if os(iOS) && canImport(SwiftUI)
  import SwiftUI

  // Display geometry only. No mission, telemetry, persistence or control dependencies.
  struct ReviewArea: Equatable, Identifiable {
    let name: String
    var bounds: SIMD4<Double>
    var avoid = false
    var id: String { name }
    init(_ name: String, _ bounds: SIMD4<Double>, avoid: Bool = false) {
      self.name = name
      self.bounds = bounds
      self.avoid = avoid
    }
    func ring(_ inset: Double = 0) -> [PlanPoint] {
      let a = bounds + SIMD4(inset, inset, -inset, -inset)
      return [PlanPoint(a.x, a.y), PlanPoint(a.z, a.y), PlanPoint(a.z, a.w), PlanPoint(a.x, a.w)]
    }
    var middle: PlanPoint { PlanPoint((bounds.x + bounds.z) / 2, (bounds.y + bounds.w) / 2) }
  }

  struct ReviewPlan: Equatable {
    let place: MissionPlace
    var areas: [ReviewArea]
    var height: Double
    var wiresChecked = false
    var nextBattery = false
    var source: String
    var batteries: Int {
      nextBattery
        ? 1
        : areas[0].name == "Grounds"
          ? 2 : areas.filter { !$0.avoid && $0.name != place.extra.name }.count
    }
    init(_ place: MissionPlace) {
      self.place = place
      height = place.limit
      source = place == .property ? "parcel" : place == .factory ? "plan" : "spin"
      switch place {
      case .property:
        areas = [
          ReviewArea("House", [-2.35, -0.06, 0.67, 1.52]),
          ReviewArea("West barn", [-2.25, -1.8, -0.32, -0.18]),
          ReviewArea("Wires", [-2.53, 1.77, 2.53, 2.39], avoid: true),
        ]
      case .factory:
        areas = [
          ReviewArea("Shelves", [-2.49, -1.49, -1.18, -0.14]),
          ReviewArea("Aisle", [-1.12, -1.49, -0.19, -0.14]),
          ReviewArea("Crane", [-2.5, -0.47, 2.5, -0.19], avoid: true),
        ]
      case .room:
        areas = [
          ReviewArea("Sofa", [-2.52, -1.57, -1.24, 1.64]),
          ReviewArea("Tables", [-1.16, -1.05, 0.65, 1.23]),
          ReviewArea("Plant", [1.38, 0.32, 2.55, 1.64], avoid: true),
        ]
      }
    }
    var boundary: ReviewArea { ReviewArea("Boundary", [-2.6, -place.depth, 2.6, place.depth]) }
    var margin: Double { place.error / place.units }
    var canOffer: Bool {
      let target = place.extra.bounds
      return !areas.contains { area in
        let a = area.bounds
        return a.x - margin < target.z && a.z + margin > target.x && a.y - margin < target.w
          && a.w + margin > target.y
      }
    }
    mutating func move(_ index: Int, _ edge: Int, to value: Double) {
      let axis = edge % 2
      let minimum = max(0.28, 2 * margin + 0.1)
      let bounds = areas[index].bounds
      let low = edge < 2 ? boundary.bounds[edge] : bounds[axis] + minimum
      let high = edge < 2 ? bounds[axis + 2] - minimum : boundary.bounds[edge]
      areas[index].bounds[edge] = min(high, max(low, value))
      if areas[index].avoid {
        let required = ReviewPlan(place).areas[2].bounds[edge]
        let proposed = areas[index].bounds[edge]
        areas[index].bounds[edge] = edge < 2 ? min(proposed, required) : max(proposed, required)
        wiresChecked = false
      }
    }
  }

  extension MissionPlace {
    var example: String {
      switch self {
      case .property: "Scan the house and west barn"
      case .factory: "Scan the northwest corner"
      case .room: "Scan the sofa and tables"
      }
    }
    var limit: Double { self == .property ? 18 : self == .factory ? 9 : 2.4 }
    var error: Double { self == .property ? 1.8 : self == .factory ? 1.2 : 0.08 }
    var cost: Int { self == .property ? 12 : self == .factory ? 9 : 6 }
    var extra: ReviewArea {
      switch self {
      case .property: ReviewArea("East barn", [0.29, -1.99, 2.13, -0.36])
      case .factory: ReviewArea("Presses", [0.28, -1.45, 2.48, -0.57])
      case .room: ReviewArea("Window", [0.19, -2.09, 2.41, -1.17])
      }
    }
    var home: PlanPoint {
      switch self {
      case .property: PlanPoint(0.16, 1.24)
      case .factory: PlanPoint(-0.14, 0.09)
      case .room: PlanPoint(0.48, 1.55)
      }
    }
    var picture: World {
      switch self {
      case .property: World(1.18, 0.43, -1.23)
      case .factory: World(1.3, 0.18, -0.9)
      case .room: World(1.46, 1, -1.75)
      }
    }
    func location(_ p: PlanPoint) -> World { World(p.x, p.y * slope, p.y) }
  }

  struct MissionSurface: View {
    let place: MissionPlace
    let camera: RoomViewpoint
    @State private var cloud = [DronePoint]()
    var body: some View {
      DroneDollhouse(points: cloud, revision: cloud.count, camera: camera)
        .frame(width: camera.size.width, height: camera.size.height)
        .task(id: place) {
          let site = place
          let points = await Task.detached { site.returns }.value
          if !Task.isCancelled { cloud = points }
        }.accessibilityHidden(true)
    }
  }

  struct MissionOutlineView: View {
    @Binding var plan: ReviewPlan
    var selected: Int
    var volume: Bool
    var editable: Bool
    var draw: Bool
    var walked: Double?
    @State private var start: Double?
    private var place: MissionPlace { plan.place }
    private let ink = Color(red: 245 / 255, green: 244 / 255, blue: 240 / 255)
    private let warm = Color(red: 1, green: 207 / 255, blue: 135 / 255)
    var body: some View {
      GeometryReader { proxy in
        let size = proxy.size
        let yaw = volume ? 0.49 : 0
        let span = 5.2 * cos(yaw) + place.depth * 2 * sin(yaw)
        let height = volume ? (place == .room ? 6.35 : 5.65) : place.depth * 2
        let scale = max(0, min((size.width - 46) / span, size.height / height))
        let camera = RoomViewpoint(
          size: size, sampleScale: scale, yaw: yaw, overhead: !volume, fraction: 1, pitch: 0.69,
          anchor: PlanPoint(
            0.5, 0.5 + (volume ? scale * (place == .room ? 1.08 : 0.42) / max(1, size.height) : 0)))
        ZStack {
          MissionSurface(place: place, camera: camera).colorMultiply(
            Color(white: editable ? 0.77 : 1))
          Canvas { context, _ in artwork(&context, camera) }
            .accessibilityElement()
            .accessibilityLabel(
              (volume ? "3D" : "Map") + ", H marks launch. "
                + plan.areas.map { ($0.avoid ? "Avoid " : "Scan ") + $0.name }.joined(
                  separator: ", "))
          if draw {
            Color.clear.contentShape(Rectangle()).gesture(
              DragGesture().onChanged { value in
                let a = position(value.startLocation, camera)
                let b = position(value.location, camera)
                for axis in 0..<2 {
                  plan.move(selected, axis, to: min(a[axis], b[axis]))
                  plan.move(selected, axis + 2, to: max(a[axis], b[axis]))
                }
              })
          }
          if editable {
            ForEach(0..<4, id: \.self) { i in handle(i, camera) }
          }
        }
      }
    }
    private func position(_ p: CGPoint, _ camera: RoomViewpoint) -> PlanPoint {
      let x = (p.x - camera.size.width / 2) / camera.sampleScale
      let y = (p.y - camera.originY) / camera.sampleScale
      let c = cos(camera.yaw)
      let s = sin(camera.yaw)
      let u = sin(camera.tilt)
      let z = (c * y - s * u * x) / (u - place.slope * cos(camera.tilt) * c)
      return PlanPoint((x + s * z) / c, z)
    }
    private func handle(_ i: Int, _ camera: RoomViewpoint) -> some View {
      let area = plan.areas[selected]
      let points = area.ring().map { camera.project(place.location($0)) }
      let a = points[i]
      let b = points[(i + 1) % 4]
      let j = (i + 1) % 4
      let distance = area.bounds[j] * place.units
      return Capsule().fill(ink).frame(width: 32, height: 7).shadow(radius: 3)
        .rotationEffect(.radians(atan2(b.y - a.y, b.x - a.x)))
        .frame(width: 44, height: 44).contentShape(Rectangle())
        .gesture(
          DragGesture(coordinateSpace: .global).onChanged { value in
            if start == nil { start = area.bounds[j] }
            let p = position(value.startLocation, camera)
            let q = position(value.location, camera)
            plan.move(selected, j, to: (start ?? area.bounds[j]) + q[j % 2] - p[j % 2])
          }.onEnded { _ in start = nil }
        )
        .accessibilityElement().accessibilityLabel(
          area.name + " " + ["north", "east", "south", "west"][i] + " edge"
        )
        .accessibilityValue("\(distance, format:.number.precision(.fractionLength(2))) metres")
        .accessibilityAdjustableAction { direction in
          plan.move(selected, j, to: area.bounds[j] + (direction == .increment ? 0.05 : -0.05))
        }
        .position(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
    }
    private func artwork(_ ctx: inout GraphicsContext, _ camera: RoomViewpoint) {
      func polygon(_ area: ReviewArea, _ inset: Double = 0, _ height: Double = 0) -> Path {
        let points = area.ring(inset).map {
          camera.project(height == 0 ? place.location($0) : World($0.x, height, $0.y))
        }
        return Path { p in
          p.addLines(points)
          p.closeSubpath()
        }
      }
      func pin(_ point: PlanPoint, _ text: String, _ color: Color, _ c: inout GraphicsContext) {
        let p = camera.project(place.location(point))
        let disk = Path(ellipseIn: CGRect(x: p.x - 12, y: p.y - 12, width: 24, height: 24))
        c.fill(disk, with: .color(.black.opacity(0.88)))
        c.stroke(disk, with: .color(color), lineWidth: 1.5)
        c.draw(
          Text(text).font(.custom("InstrumentSans-SemiBold", size: 15)).foregroundColor(color),
          at: p)
      }
      var border = polygon(plan.boundary)
      border.addPath(polygon(plan.boundary, plan.margin))
      ctx.fill(border, with: .color(ink.opacity(0.5)), style: FillStyle(eoFill: true))
      ctx.stroke(
        border, with: .color(ink.opacity(0.8)), style: StrokeStyle(lineWidth: 0.9, dash: [3, 3]))
      for (i, area) in plan.areas.enumerated() {
        let color = area.avoid ? warm : ink
        let outer = polygon(area)
        let inner = polygon(area, area.avoid ? -plan.margin : plan.margin)
        if let walked, !area.avoid {
          ctx.stroke(outer.trimmedPath(from: 0, to: walked), with: .color(ink), lineWidth: 3)
          continue
        }
        if volume {
          let height = plan.height / place.units
          let top = polygon(area, 0, height)
          ctx.fill(top, with: .color(color.opacity(0.08)))
          ctx.stroke(top, with: .color(color), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
          for corner in area.ring() {
            let p = place.location(corner)
            ctx.stroke(
              Path { $0.addLines([camera.project(p), camera.project(World(p.x, height, p.z))]) },
              with: .color(color.opacity(0.65)), lineWidth: 1)
          }
        }
        var band = outer
        band.addPath(inner)
        ctx.fill(band, with: .color(color.opacity(0.5)), style: FillStyle(eoFill: true))
        ctx.stroke(outer, with: .color(color), style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
        if area.avoid {
          var clipped = ctx
          clipped.clip(to: inner)
          let b = inner.boundingRect
          for x in stride(from: b.minX, to: b.maxX + b.height, by: 9) {
            let path = Path {
              $0.addLines([CGPoint(x: x, y: b.minY), CGPoint(x: x - b.height * 0.84, y: b.maxY)])
            }
            clipped.stroke(path, with: .color(warm.opacity(0.74)), lineWidth: 2.4)
          }
        } else {
          ctx.fill(inner, with: .color(ink.opacity(selected == i ? 0.21 : 0.1)))
        }
        ctx.stroke(inner, with: .color(color), lineWidth: selected == i ? 2.4 : 1.6)
        pin(area.middle, area.avoid ? "×" : String(i + 1), color, &ctx)
      }
      pin(place.home, "H", ink, &ctx)
    }
  }
#endif
