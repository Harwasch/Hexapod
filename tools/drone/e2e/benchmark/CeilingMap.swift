// Harness-only adapter joined after Explorer.swift in the temporary Linux
// comparison target. The survey is file-private. No app target links this.
extension DroneExplorer {
  func ceilingObservation(_ view: DepthView, clear: [Key], hits: Set<Key>) {
    // Retain the normal photographic sightings, landmarks and ground support.
    // Independently apply full-resolution visibility to the shared volume.
    survey?.observe(view)
    for k in clear { survey?.volume.mark(k, solid: false) }
    for k in hits where survey?.volume.state(k) != .solid {
      survey?.volume.mark(k, solid: true)
    }
  }
}
