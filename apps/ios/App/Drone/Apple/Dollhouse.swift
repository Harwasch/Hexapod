#if os(iOS) && canImport(MetalKit)
  import MetalKit
  import SwiftUI

  struct DroneDollhouse: UIViewRepresentable {
    let points: [DronePoint]
    let revision: Int
    let camera: RoomViewpoint
    var greyed = false

    func makeUIView(context: Context) -> Renderer {
      Renderer(frame: .zero, device: MTLCreateSystemDefaultDevice())
    }
    func updateUIView(_ view: Renderer, context: Context) {
      view.update(points, revision: revision, camera: camera, greyed: greyed)
    }

    final class Renderer: MTKView {
      private var state: MTLRenderPipelineState?
      private var depth: MTLDepthStencilState?
      private var queue: MTLCommandQueue?
      private var cloud: MTLBuffer?
      private var count = 0
      private var revision: Int?
      private var camera: RoomViewpoint?
      private var greyed = false
      private static let shader = """
        #include <metal_stdlib>
        using namespace metal;
        struct Point { float4 position, color, normal; };
        struct Pixel { float4 pos [[position]]; float size [[point_size]]; float4 tint; };
        vertex Pixel project(device const Point* points [[buffer(0)]], constant float4* u [[buffer(1)]],
          uint i [[vertex_id]]) {
          float4 view = u[0], rot = u[1], origin = u[2], flags = u[3];
          float4 raw = points[i].position;
          float3 p = raw.xyz-origin.xyz;
          float x = p.x*rot.x-p.z*rot.y, z = p.z*rot.x+p.x*rot.y;
          float y = p.y*rot.z-z*rot.w, d = z*rot.z+p.y*rot.w;
          bool perspective = flags.y > 0;
          float k = perspective ? view.z/max(.15f,-d) : view.z;
          float2 xy = float2(x*k+flags.z, y*k-view.w)*2/view.xy;
          float3 n = points[i].normal.xyz;
          bool away = dot(n,n) < .25f || (n.z*rot.x+n.x*rot.y)*rot.z+n.y*rot.w < -.05f;
          if ((!perspective && (raw.w<0 || away)) || (perspective && d>-.15)) xy.x = 5;
          bool pending = raw.w>flags.x, edge = pending && raw.w<flags.x+.032;
          float4 sample = points[i].color;
          float grey = 30.f/255.f + dot(sample.rgb,float3(.13));
          float3 tint = edge && sample.w<.23 ? float3(235,230,214)/255.f : float3(grey);
          float span = edge ? 1.f : max(1.5f,k*(perspective ? .05f : .038f));
          float3 color = pending ? tint : sample.rgb;
          if (flags.w > 0) color = float3(dot(color, float3(.15f,.35f,.12f)));
          return {float4(xy,.5f-d*.004f,1),ceil(span*origin.w),float4(color,1)};
        }
        fragment float4 paint(Pixel in [[stage_in]]) { return in.tint; }
        """

      override init(frame: CGRect, device: MTLDevice?) {
        super.init(frame: frame, device: device)
        isOpaque = false
        backgroundColor = .clear
        isPaused = true
        enableSetNeedsDisplay = true
        clearColor = MTLClearColorMake(0, 0, 0, 0)
        depthStencilPixelFormat = .depth32Float
        guard let device, let lib = try? device.makeLibrary(source: Self.shader, options: nil)
        else { return }
        let pipeline = MTLRenderPipelineDescriptor()
        pipeline.vertexFunction = lib.makeFunction(name: "project")
        pipeline.fragmentFunction = lib.makeFunction(name: "paint")
        pipeline.colorAttachments[0].pixelFormat = colorPixelFormat
        pipeline.depthAttachmentPixelFormat = depthStencilPixelFormat
        state = try? device.makeRenderPipelineState(descriptor: pipeline)
        let test = MTLDepthStencilDescriptor()
        test.depthCompareFunction = .less
        test.isDepthWriteEnabled = true
        depth = device.makeDepthStencilState(descriptor: test)
        queue = device.makeCommandQueue()
      }
      required init(coder: NSCoder) { fatalError("Programmatic view") }

      func update(_ points: [DronePoint], revision: Int, camera: RoomViewpoint, greyed: Bool) {
        self.greyed = greyed
        self.camera = camera
        if revision != self.revision {
          self.revision = revision
          count = points.count
          cloud = points.withUnsafeBytes { bytes in
            guard let base = bytes.baseAddress, !bytes.isEmpty else { return nil }
            return device?.makeBuffer(bytes: base, length: bytes.count, options: .storageModeShared)
          }
        }
        setNeedsDisplay()
      }

      override func draw(_ rect: CGRect) {
        guard let c = camera, c.size.width > 0, c.size.height > 0, let cloud, let state, let depth,
          let pass = currentRenderPassDescriptor, let drawable = currentDrawable,
          let command = queue?.makeCommandBuffer(),
          let render = command.makeRenderCommandEncoder(descriptor: pass)
        else { return }
        let centre = c.eye ?? c.centre
        let offset = c.eye == nil ? c.originY - c.size.height / 2 : 0
        let uniform: [SIMD4<Float>] = [
          SIMD4(Float(c.size.width), Float(c.size.height), Float(c.sampleScale), Float(offset)),
          SIMD4(Float(cos(c.yaw)), Float(sin(c.yaw)), Float(cos(c.tilt)), Float(sin(c.tilt))),
          SIMD4(Float(centre.x), Float(centre.y), Float(centre.z), Float(contentScaleFactor)),
          SIMD4(
            Float(c.fraction), c.eye == nil ? 0 : 1, Float(c.size.width * (c.anchor.x - 0.5)),
            greyed ? 1 : 0),
        ]
        render.setRenderPipelineState(state)
        render.setDepthStencilState(depth)
        render.setVertexBuffer(cloud, offset: 0, index: 0)
        uniform.withUnsafeBytes {
          render.setVertexBytes($0.baseAddress!, length: $0.count, index: 1)
        }
        render.drawPrimitives(type: .point, vertexStart: 0, vertexCount: count)
        render.endEncoding()
        command.present(drawable)
        command.commit()
      }
    }
  }
#endif
