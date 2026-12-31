import Testing

@Test func opticalDepth() {
  let v = Room.view(Room.pose(), 0, width: 240)
  #expect(v.depth.metres[67 * 240 + 120] == 4)
  #expect(v.depth.metres[67 * 240 + 170] == 2.2)
  #expect(Set(v.picture.luma).count > 100)
}
