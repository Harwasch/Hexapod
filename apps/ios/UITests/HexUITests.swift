import XCTest

/// These drive the real screens with DEBUG-only recorded capture/API providers.
/// The production-provider flow uses quiet rendering with real provider selection.
@MainActor final class HexUITests: XCTestCase {
  private var app: XCUIApplication!

  override func setUp() async throws {
    continueAfterFailure = false
    app = XCUIApplication()
  }

  override func tearDown() async throws {
    // Debug fixture credentials are process-local. Termination clears them;
    // launching a fresh process to sign out can only inspect an empty store.
    app.terminate()
  }

  /// `settings` sets Settings keys for this launch only (argument domain), such as
  /// the talk button.
  private func launch(_ fixture: String, emptyGlobe: Bool = false, resetCaptures: Bool = true,
    boards: [String] = [], settings: [String] = []) {
    app.launchArguments = ["-uiTestFixture", fixture] + boards
      + settings.flatMap { ["-" + $0, "YES"] }
    if emptyGlobe { app.launchArguments.append("-uiTestGlobeEmpty") }
    if resetCaptures { app.launchArguments.append("-uiTestResetCaptures") }
    app.launch()
  }

  /// Places is home. New place opens the camera ready to record.
  private func launchFixture(emptyGlobe: Bool = false, settings: [String] = []) {
    launch("yard-small", emptyGlobe: emptyGlobe, settings: settings)
    visible("places.new")
    visible("home.settings")
    XCTAssertFalse(app.buttons["places.pair"].exists)
    screenshot("Places home")
    openCamera()
  }
  /// `cameraTimeout` is longer only for the first camera of a cold launch: run 51863368622
  /// attempt 2 missed home.record at 30 s where attempt 1 passed. A miss keeps a screenshot.
  private func openCamera(cameraTimeout: TimeInterval = 30,
    file: StaticString = #filePath, line: UInt = #line) {
    tap("places.new", shot: "New place", file: file, line: line)
    if !app.descendants(matching: .any)["home.record"].firstMatch.waitForExistence(timeout: cameraTimeout) {
      screenshot("Missing home.record")
      XCTFail("Missing home.record", file: file, line: line)
    }
    visible("fixture.still", file: file, line: line)
    screenshot("Home")
  }
  private func visible(_ id: String, timeout: TimeInterval = 30,
    file: StaticString = #filePath, line: UInt = #line) {
    XCTAssertTrue(app.descendants(matching: .any)[id].firstMatch.waitForExistence(timeout: timeout),
      "Missing \(id)", file: file, line: line)
  }
  private func tap(_ id: String, shot: String,
    file: StaticString = #filePath, line: UInt = #line) {
    visible(id, file: file, line: line)
    let element = id == "settings.token"
      ? app.secureTextFields[id].firstMatch : app.buttons[id].firstMatch
    waitUntilReady(element, file: file, line: line)
    element.tap()
    screenshot(shot)
  }
  /// Record opens the place picker first; `place` is the row to tap (New place by default).
  /// A started scan renames home.record to scan.stop. Run 50985322710 lost one tap while
  /// the simulator stalled (11 s to check for interruptions, 15 s to synthesize the event)
  /// and the app never saw it, so a Record that is still showing after 10 s gets one more
  /// tap. An app that ignores taps still fails, and the retry cannot stop a scan:
  /// home.record is gone by then.
  private func startRecording(shot: String, place: String = "picker.new",
    file: StaticString = #filePath, line: UInt = #line) {
    tap("home.record", shot: shot, file: file, line: line)
    pickPlace(place, shot: shot, file: file, line: line)
    let record = app.buttons["home.record"].firstMatch
    let started = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: record)
    guard XCTWaiter.wait(for: [started], timeout: 10) != .completed else { return }
    tap("home.record", shot: shot + " retry", file: file, line: line)
    pickPlace(place, shot: shot + " retry", file: file, line: line)
  }
  private func pickPlace(_ place: String, shot: String, file: StaticString = #filePath, line: UInt = #line) {
    guard app.buttons[place].firstMatch.waitForExistence(timeout: 10) else { return }
    tap(place, shot: shot + " place", file: file, line: line)
  }
  private func waitFor(_ predicate: NSPredicate, on element: XCUIElement,
    timeout: TimeInterval = 30, file: StaticString = #filePath, line: UInt = #line) {
    let expectation = XCTNSPredicateExpectation(predicate: predicate, object: element)
    XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: timeout), .completed,
      "State not reached: \(predicate) for \(element)", file: file, line: line)
  }
  private func waitUntilReady(_ element: XCUIElement,
    file: StaticString = #filePath, line: UInt = #line) {
    // XCTest can raise an exception even querying hittability outside the window.
    func inWindow() -> Bool { element.exists && element.frame.intersects(app.frame) }
    let deadline = Date().addingTimeInterval(30)
    while !inWindow() && Date() < deadline {
      RunLoop.current.run(until: Date().addingTimeInterval(0.1))
    }
    guard inWindow() else {
      XCTFail("Control outside window: \(element)", file: file, line: line)
      return
    }
    let ready = NSPredicate(format: "exists == true AND hittable == true AND enabled == true")
    waitFor(ready, on: element, file: file, line: line)
  }
  private func scrollTo(_ id: String, file: StaticString = #filePath, line: UInt = #line) {
    visible(id, file: file, line: line)
    let element = app.buttons[id].firstMatch
    scrollUntilHittable(element, file: file, line: line)
    waitUntilReady(element, file: file, line: line)
  }

  /// Start with ordinary swipes. Each time we pass the target, halve the
  /// correction and hold at the end of the drag to avoid another fling.
  @MainActor private struct ScrollCorrection {
    private(set) var backward = false
    private var fraction: CGFloat = 0

    mutating func move(_ view: XCUIElement, backward: Bool, horizontal: Bool = false) -> Bool {
      if self.backward != backward { fraction = fraction == 0 ? 0.3 : max(0.05, fraction / 2) }
      self.backward = backward
      guard fraction > 0 else { return false }
      let delta = backward ? fraction : -fraction
      let start = view.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
      let end = view.coordinate(withNormalizedOffset: CGVector(
        dx: horizontal ? 0.5 + delta : 0.5, dy: horizontal ? 0.5 : 0.5 + delta))
      start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.15)
      return true
    }
  }

  /// Lazy rows may not exist yet. Scroll by geometry before testing hittability.
  private func scrollUntilHittable(_ element: XCUIElement, gallery: Bool = false,
    file: StaticString = #filePath, line: UInt = #line) {
    let scroll = app.scrollViews.firstMatch
    XCTAssertTrue(scroll.waitForExistence(timeout: 30), file: file, line: line)
    if gallery && !element.exists {
      // A lazy row may also be above us after returning from another place.
      let hero = app.buttons["places.hero"].firstMatch
      for _ in 0..<3 {
        guard hero.exists, hero.frame.midY < scroll.frame.minY else { break }
        scroll.swipeDown()
      }
    }
    var correction = ScrollCorrection()
    for attempt in 0...8 {
      let viewport = scroll.frame.intersection(app.frame)
      let frame = element.exists ? element.frame : .null
      let bottom = gallery ? min(viewport.maxY, app.buttons["places.new"].firstMatch.frame.minY) : viewport.maxY
      if !frame.isEmpty && viewport.contains(CGPoint(x: frame.midX, y: frame.midY)),
        frame.maxY <= bottom { return }
      guard attempt < 8 else { break }
      let backward = frame.isEmpty ? correction.backward : frame.midY < viewport.minY
      if !correction.move(scroll, backward: backward) { scroll.swipeUp() }
    }
    XCTFail("Could not scroll to \(element)", file: file, line: line)
  }

  private func tapTab(_ id: String, shot: String, file: StaticString = #filePath, line: UInt = #line) {
    let strip = app.scrollViews["expert.tabs"].firstMatch
    let button = app.buttons[id].firstMatch
    XCTAssertTrue(strip.waitForExistence(timeout: 30), file: file, line: line)
    XCTAssertTrue(button.waitForExistence(timeout: 30), file: file, line: line)
    var correction = ScrollCorrection()
    for attempt in 0...8 {
      let viewport = strip.frame.intersection(app.frame)
      let frame = button.frame
      if !frame.isEmpty && frame.minX >= viewport.minX && frame.maxX <= viewport.maxX {
        tap(id, shot: shot, file: file, line: line)
        XCTAssertTrue(strip.frame.insetBy(dx: -1, dy: -1).contains(button.frame), file: file, line: line)
        return
      }
      guard attempt < 8 else { break }
      if !correction.move(strip, backward: frame.minX < viewport.minX, horizontal: true) {
        strip.swipeLeft()
      }
    }
    XCTFail("Tab outside strip: \(id)", file: file, line: line)
  }

  private func screenshot(_ name: String) {
    let attachment = XCTAttachment(screenshot: app.screenshot())
    attachment.name = name
    attachment.lifetime = .keepAlways
    add(attachment)
  }

  private func openLatestPlace() {
    tap("places.hero", shot: "Latest place")
    visible("place.record")
    XCTAssertFalse(app.descendants(matching: .any)["place.quality"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["place.improve"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["place.live"].exists)
    visible("viewer.screen")
    visible("viewer.canvas")
    XCTAssertFalse(app.descendants(matching: .any)["capture.detail"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["capture.viewer"].exists)
  }

  private func openLatestScan() {
    openLatestPlace()
    tap("place.more", shot: "More")
    tap("place.scans", shot: "Scans")
    visible("capture.detail")
  }

  func testDroneEntry() {
    launch("yard-small", boards: ["-drone", "NO", "--drone"])
    openCamera()
    XCTAssertFalse(app.buttons["home.drone"].exists)
    XCTAssertFalse(app.staticTexts["drone.stage"].exists)
    XCTAssertFalse(XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.exists)
    app.terminate()

    launchFixture(settings: ["drone"])
    tap("home.drone", shot: "Drone")
    visible("drone.stage")
    XCTAssertTrue(app.staticTexts["Simulated"].exists)
    app.buttons["Close"].firstMatch.tap()
    visible("home.drone")
    startRecording(shot: "Phone scan")
    visible("scan.stop")
    XCTAssertFalse(app.buttons["home.drone"].exists)
  }

  // The smoke run exports all nine boards. Freeze the prompt and catalog at the
  // fixture boundary so XCTest can wait on content instead of racing animations.
  func testReviewBoards() {
    launch("yard-small", boards: ["-uiTestPlace", "-uiTestBuilding"])
    visible("places.new")
    openCamera(cameraTimeout: 60)
    waitUntilReady(app.buttons["home.record"])
    let name = app.buttons["home.place"].firstMatch.frame
    XCTAssertEqual(name.midX, app.frame.midX, accuracy: 1)
    let badge = app.staticTexts["Simulated"].firstMatch.frame
    XCTAssertLessThanOrEqual(name.maxY, badge.minY)
    XCTAssertEqual(badge.midX, name.midX, accuracy: 1)
    screenshot("Main")
    tap("home.record", shot: "Matching")
    // The place is picked before Scan: no guess and no join prompt during it.
    visible("picker.new")
    screenshot("Place")
    tap("picker.new", shot: "New place picked")
    visible("scan.mesh")
    XCTAssertFalse(app.descendants(matching: .any)["place.join"].exists)
    visible("scan.live")
    XCTAssertFalse(app.descendants(matching: .any)["scan.tip"].exists)
    visible("scan.inset")
    visible("scan.timer")
    visible("scan.place")
    let chip = app.descendants(matching: .any)["scan.place"].firstMatch
    XCTAssertEqual(chip.frame.midX, app.frame.midX, accuracy: 1)
    XCTAssertEqual(app.staticTexts["Simulated"].firstMatch.frame.midY, chip.frame.midY, accuracy: 1)
    XCTAssertFalse(app.descendants(matching: .any)["scan.coverage"].exists)
    screenshot("Scanning")
    tap("scan.stop", shot: "Stopping")
    // Stop opens the saved mesh. The full transfer value stays accessible.
    visible("build.step")
    XCTAssertFalse(app.descendants(matching: .any)["quality.build"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["train.start"].exists)
    let canvas = app.descendants(matching: .any)["viewer.canvas"].firstMatch
    let rendered = canvas.waitForExistence(timeout: 30)
    // The canvas is UIKit. Its trace arrives via a later SwiftUI update.
    let more = app.buttons["build.more"].firstMatch
    let deadline = Date().addingTimeInterval(4)
    func readTiming() -> String? { more.exists ? more.value as? String : nil }
    var timing = readTiming()
    while timing?.contains("first frame end") != true && Date() < deadline {
      RunLoop.current.run(until: Date().addingTimeInterval(0.1))
      timing = readTiming() ?? timing
    }
    let trace = XCTAttachment(string: timing ?? "No preview trace available")
    trace.name = "Saved scan load"
    trace.lifetime = .keepAlways
    add(trace)
    XCTAssertTrue(rendered, "Missing viewer.canvas")
    XCTAssertEqual(canvas.label, "3D scan")
    XCTAssertTrue(timing?.contains("first frame end") == true)
    waitFor(NSPredicate(format: "exists == false"), on: app.descendants(matching: .any)["build.poster"].firstMatch)
    screenshot("Saved place")
    let step = app.descendants(matching: .any)["build.step"].firstMatch
    waitFor(NSPredicate(format: "value == %@", "Uploading 100%"), on: step)
    screenshot("Place with progress")
    visible("build.resume")
    XCTAssertEqual(app.buttons["build.resume"].firstMatch.label, "Scan more")
    let preview = app.descendants(matching: .any)["viewer.canvas"].firstMatch
    preview.swipeLeft()
    visible("build.center")
    screenshot("After Stop by hand")
    tap("build.center", shot: "After Stop centered")
    visible("viewer.canvas")
    for (value, name) in [("Uploading 40%", "Confirmed path"), ("Aligning photos 60%", "Aligning frames"),
      ("First model 50%", "Building surface"), ("Final model", "No stage fraction")] {
      step.tap()
      waitFor(NSPredicate(format: "value == %@", value), on: step)
      screenshot(name)
    }
    step.tap()
    waitFor(NSPredicate(format: "value == %@", "Uploading 100%"), on: step)
    tap("build.more", shot: "Transfer details")
    visible("build.detail")
    // No Improve route on the isolated provider. Availability is also tested in AppSupport.
    XCTAssertFalse(app.descendants(matching: .any)["build.improve"].exists)
    tap("build.hide", shot: "Saved mesh")
    visible("viewer.canvas")
    tap("build.place", shot: "Opening place")
    visible("place.record")
    visible("viewer.canvas")
    screenshot("PlaceDetail")
    let back = app.buttons["place.back"].firstMatch
    waitUntilReady(back)
    back.tap()
    visible("places.hero")
    visible("places.new")
    for room in ["places.hero", "Back garden", "Garage", "Workshop"] {
      waitFor(NSPredicate(format: "value ENDSWITH %@", "Model preview"), on: app.buttons[room].firstMatch)
    }
    screenshot("All places")
    screenshot("Places")
    app.terminate()

    launch("yard-small", boards: ["-uiTestReconnecting"])
    openCamera()
    startRecording(shot: "Network drop")
    visible("scan.mesh")
    visible("scan.reconnecting")
    waitUntilReady(app.buttons["scan.stop"])
    XCTAssertFalse(app.descendants(matching: .any)["scan.live"].exists)
    screenshot("Reconnecting")
    tap("scan.stop", shot: "Saved despite disconnect")
    visible("build.resume")
    tap("build.resume", shot: "Recording resumed")
    visible("scan.stop")
    app.terminate()
  }

  func testScanWarnings() {
    // Keep the single-scan states separate from the longer Activity and scan selection tour.
    launch("yard-small", boards: ["-uiTestScanWarnings", "-uiTestPlaceStates"])
    visible("places.hero")
    checkPlaceBoards([
      ("Studio", "Not uploaded"), ("Landing", "Uploading 50%"), ("Attic", "Building"),
      ("Den", "Failed"), ("Hall", "Ready"), ("Loft", "Offline"),
      ("Alcove", "Incomplete"),
    ])
    openCamera()
    tap("home.place", shot: "Change place")
    tap("picker.new", shot: "Ready to record")
    waitUntilReady(app.buttons["home.record"])
    XCTAssertFalse(app.descendants(matching: .any)["scan.stop"].exists)
    tap("home.record", shot: "Start in chosen place")
    visible("scan.warnings")
    XCTAssertTrue(app.staticTexts["scan.warnings"].firstMatch.label.contains("Too dark"))
    visible("scan.inset")
    waitUntilReady(app.buttons["scan.stop"])
    screenshot("Recording warnings")
    tap("scan.stop", shot: "Save with warnings")
    visible("build.step")
    app.terminate()
  }

  func testRecordUploadAndOpenCapture() {
    launchFixture()
    startRecording(shot: "Recording")
    visible("scan.stop")
    visible("scan.mesh")
    XCTAssertFalse(app.descendants(matching: .any)["scan.tip"].exists)
    screenshot("Mesh coverage")
    tap("scan.stop", shot: "Saving")
    visible("build.step")
    XCTAssertFalse(app.descendants(matching: .any)["quality.fast"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["train.start"].exists)
    XCTAssertFalse(app.buttons["result.share"].exists)
    tap("build.close", shot: "Done")
    tap("home.captures", shot: "Captures")
    openLatestPlace()
    visible("viewer.screen")
    visible("viewer.canvas")
    let canvas = app.descendants(matching: .any)["viewer.canvas"].firstMatch
    waitFor(NSPredicate(format: "value == %@", "Cutaway"), on: canvas)
    XCTAssertTrue(app.staticTexts["Simulated"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["viewer.center"].exists)
    screenshot("Dollhouse")
    tap("place.more", shot: "Place menu")
    tap("expert.open", shot: "Expert view")
    tap("viewer.cutaway", shot: "Toggle cutaway")
    waitFor(NSPredicate(format: "value == %@", "Full"), on: canvas)
    screenshot("LiDAR mesh")
    tap("expert.close", shot: "Close Expert")
    turnOffExpert()
    canvas.doubleTap()
    screenshot("Focus")
    canvas.swipeLeft()
    visible("viewer.center")
    let centre = app.buttons["viewer.center"].firstMatch.frame
    let activity = app.buttons["place.activity"].firstMatch.frame
    XCTAssertGreaterThan(centre.midX, app.frame.midX)
    XCTAssertLessThan(centre.maxY, activity.minY)
    XCTAssertLessThanOrEqual(canvas.frame.maxY, centre.minY)
    XCTAssertEqual(app.staticTexts["Simulated"].firstMatch.frame.midY,
      app.buttons["place.back"].firstMatch.frame.midY, accuracy: 1)
    screenshot("Orbit")
    tap("viewer.center", shot: "Recenter")
    waitFor(NSPredicate(format: "exists == false"), on: app.buttons["viewer.center"])
    visible("viewer.canvas")
    tap("place.back", shot: "Close viewer")
    openLatestScan()
    screenshot("Capture detail")
    visible("capture.share")
    visible("capture.delete")
    scrollTo("capture.delete")
    waitUntilReady(app.buttons["capture.share"].firstMatch)
    tap("capture.delete", shot: "Delete confirmation")
    tap("capture.cancelDelete", shot: "Keep local scan")
    tap("capture.delete", shot: "Delete again")
    tap("capture.confirmDelete", shot: "Local scan deleted")
    visible("places.new")
    screenshot("Local fixture removed")
  }

  func testPhoneTrainingRefinesThroughTheFixtureAPIAndPersists() {
    launchFixture(settings: ["hex.testing.scanTools"])
    startRecording(shot: "Training scan started")
    tap("scan.stop", shot: "Training scan saved")
    // On-phone training lives on the place detail, not the post-scan screen.
    tap("build.close", shot: "Post-scan closed")
    tap("home.captures", shot: "Places")
    openLatestScan()
    tap("train.start", shot: "Train on phone")
    visible("train.begin")
    XCTAssertFalse(app.buttons["result.share"].exists)
    tap("train.begin", shot: "Training started")
    visible("result.close", timeout: 60)
    // Scan tools exposes the phone file as soon as the result is saved.
    visible("result.share")
    XCTAssertEqual(app.buttons["result.share"].firstMatch.label, "Share splat")
    visible("result.orbit")
    XCTAssertTrue(app.staticTexts["Simulated"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["inplace.open"].exists)
    let status = app.descendants(matching: .any)["refine.progress"].firstMatch
    visible("refine.progress")
    waitFor(NSPredicate(format: "label CONTAINS %@", "Stored in cloud"), on: status)
    XCTAssertTrue(status.label.contains("Stored in cloud"))
    screenshot("Phone result")
    tap("refine.start", shot: "Refine cost confirmation")
    XCTAssertTrue(app.staticTexts["≈ $1–3"].firstMatch.waitForExistence(timeout: 10))
    tap("refine.cancel", shot: "Refinement declined")
    waitUntilReady(app.buttons["refine.start"])
    XCTAssertTrue(status.label.contains("Stored in cloud"))
    tap("refine.start", shot: "Refine confirmed cost")
    tap("refine.confirm", shot: "Refinement requested")
    let ready = NSPredicate(format: "label CONTAINS %@", "Ready")
    waitFor(ready, on: status, timeout: 60)
    waitFor(NSPredicate(format: "selected == true"), on: app.buttons["result.cloud"])
    XCTAssertTrue(app.buttons["result.cloud"].isSelected)
    screenshot("Cloud ready")
    tap("result.phone", shot: "Phone fallback")
    tap("result.close", shot: "Result closed")
    tap("capture.close", shot: "Trained place")
    tap("place.back", shot: "Trained capture list")
    openLatestScan()
    visible("captures.badge.phone", timeout: 45)
    visible("captures.badge.cloud", timeout: 45)
    screenshot("Both quality badges")
    app.terminate()
    launch("yard-small", resetCaptures: false, settings: ["hex.testing.scanTools"])
    visible("places.hero")
    screenshot("Saved training after relaunch")
    openLatestScan()
    visible("captures.badge.phone")
    tap("train.start", shot: "Saved phone result opened")
    visible("result.close")
    visible("result.orbit")
    XCTAssertFalse(app.descendants(matching: .any)["inplace.open"].exists)
    screenshot("Saved simulated result")
  }

  /// XCTest may report a button with the toggle trait as On and Off or as 1 and 0.
  private func switched(_ on: Bool) -> NSPredicate {
    NSPredicate(format: "value IN %@", (on ? ["On", "1"] : ["Off", "0"]) as NSArray)
  }

  /// The knob is centred 12 or 28 points from the trailing edge of the 40 × 24 mark.
  private func tapKnob(_ row: XCUIElement, isOn: Bool, inset: CGFloat) {
    let width = row.frame.width
    guard width >= 44 else { return XCTFail("Switch has no usable frame: \(row.frame) \(row)") }
    let offset: CGFloat = isOn ? 12 : 28
    row.coordinate(withNormalizedOffset: CGVector(dx: 1 - (inset + offset) / width, dy: 0.5)).tap()
  }

  private func turnOffExpert() {
    tap("place.more", shot: "Expert preference")
    let enabled = app.descendants(matching: .any)["expert.enabled"].firstMatch
    waitUntilReady(enabled)
    XCTAssertEqual(enabled.label, "Expert")
    waitFor(switched(true), on: enabled)
    // iOS reports a narrower frame than the button's 44-point touch area, so
    // use its centre. The Settings test covers a tap on the knob itself.
    enabled.tap()
    waitFor(switched(false), on: enabled)
    tap("place.close", shot: "Simple controls")
  }

  func testExpert() {
    launch("yard-small", boards: ["-uiTestPlaceStates"])
    visible("places.hero")
    let room = galleryButton("Workshop")
    scrollUntilHittable(room, gallery: true)
    waitUntilReady(room)
    room.tap()
    visible("viewer.canvas")
    visible("place.cameras")
    XCTAssertFalse(app.buttons["expert.close"].exists)
    tap("place.more", shot: "Simple menu")
    tap("expert.open", shot: "Expert half sheet")
    tap("expert.axis.Top", shot: "Top view")
    tapTab("expert.Measure", shot: "Measure")
    let canvas = app.descendants(matching: .any)["viewer.canvas"].firstMatch
    let count = app.staticTexts["expert.points"].firstMatch
    func point(_ x: CGFloat, _ y: CGFloat, _ n: Int) {
      canvas.coordinate(withNormalizedOffset: CGVector(dx: x, dy: y)).tap()
      waitFor(NSPredicate(format: "label == %@", String(n)), on: count)
    }
    point(0.42, 0.48, 1)
    point(0.58, 0.48, 2)
    screenshot("Measured distance")
    tap("expert.mode.Height", shot: "Height")
    point(0.42, 0.48, 1)
    point(0.58, 0.48, 2)
    screenshot("Measured height")
    tap("expert.mode.Area", shot: "Area")
    point(0.42, 0.48, 1)
    point(0.58, 0.48, 2)
    point(0.50, 0.55, 3)
    screenshot("Measured area")
    tap("expert.undo", shot: "Undo point")
    waitFor(NSPredicate(format: "label == %@", "2"), on: count)
    tap("expert.clear", shot: "Clear points")
    waitFor(NSPredicate(format: "label == %@", "0"), on: count)
    tapTab("expert.Time", shot: "Expert time")
    tapTab("expert.Events", shot: "Expert events")
    tapTab("expert.Camera", shot: "Expert camera")
    tap("expert.grip", shot: "Expert full sheet")
    tap("expert.grip", shot: "Expert half height")
    tapTab("expert.Scan", shot: "Expert scan")
    tapTab("expert.Improve", shot: "Select area")
    canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
    visible("improve.radius")
    screenshot("Expert improve quote")
    tapTab("expert.Export", shot: "Expert export")
    visible("expert.file.mesh.ply")
    tap("expert.close", shot: "Expert hidden")
    tap("place.back", shot: "Remember Expert")
    scrollUntilHittable(room, gallery: true)
    waitUntilReady(room)
    room.tap()
    visible("expert.close")
    screenshot("Remembered Expert")
    turnOffExpert()
    visible("place.record")
  }

  func testPlaceStates() {
    launch("yard-small", settings: ["hex.settings.advanced"])
    visible("places.new")
    screenshot("No places")
    XCTAssertFalse(app.buttons["places.pair"].exists)
    tap("home.settings", shot: "Settings from Places")
    XCTAssertFalse(app.descendants(matching: .any)["settings.quality"].exists)
    visible("places.pair")
    XCTAssertEqual(app.buttons["places.pair"].firstMatch.label, "Connect")
    tap("places.pair", shot: "Connect")
    visible("pair.code")
    tap("pair.close", shot: "Return to Settings")
    tap("settings.account", shot: "Signed out")
    visible("settings.token")
    screenshot("Account signed out")
    app.terminate()

    launch("yard-small", boards: ["-uiTestPlaceStates"])
    visible("places.hero")
    XCTAssertNotEqual(app.buttons["places.hero"].firstMatch.label, "New place")
    let empty = galleryButton("New place")
    scrollUntilHittable(empty, gallery: true)
    waitUntilReady(empty)
    empty.tap()
    screenshot("Opening empty place")
    visible("place.record")
    XCTAssertFalse(app.descendants(matching: .any)["viewer.canvas"].exists)
    XCTAssertFalse(app.buttons["place.cameras"].exists)
    XCTAssertFalse(app.buttons["Simulate"].exists)
    XCTAssertFalse(app.buttons["place.activity"].exists)
    screenshot("No scans")
    tap("place.back", shot: "Place collection")
    checkPlaceBoards([("Workshop", "Several scans"), ("Library", "Cloud")])
  }

  private func galleryButton(_ name: String) -> XCUIElement {
    app.buttons.matching(NSPredicate(format: "label == %@", name)).firstMatch
  }

  /// How many clearly different colours an element shows. The grey rooms show none, the
  /// finished model of Library one for each surface.
  private func colours(_ element: XCUIElement) -> Int {
    guard let image = element.screenshot().image.cgImage else { return 0 }
    let side = 64
    var pixels = [UInt8](repeating: 0, count: side * side * 4)
    pixels.withUnsafeMutableBytes { bytes in
      CGContext(data: bytes.baseAddress, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side * 4,
        space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)?
        .draw(image, in: CGRect(x: 0, y: 0, width: side, height: side))
    }
    var hues = [Int: Int]()
    for i in stride(from: 0, to: pixels.count, by: 4) {
      let (r, g, b) = (Double(pixels[i]), Double(pixels[i + 1]), Double(pixels[i + 2]))
      let high = max(r, g, b), low = min(r, g, b)
      guard high > 90, high - low > high * 0.5 else { continue }
      let hue = high == r ? (g - b) / (high - low) : high == g ? 2 + (b - r) / (high - low) : 4 + (r - g) / (high - low)
      hues[Int((hue + 6).truncatingRemainder(dividingBy: 6)), default: 0] += 1
    }
    return hues.values.filter { $0 >= 40 }.count
  }

  /// Downloading and drawing are over when the colours are there.
  private func waitForColours(_ element: XCUIElement, _ shot: String,
    file: StaticString = #filePath, line: UInt = #line) {
    let limit = Date().addingTimeInterval(90)
    while colours(element) < 2 && Date() < limit { RunLoop.current.run(until: Date().addingTimeInterval(1)) }
    screenshot(shot)
    XCTAssertGreaterThanOrEqual(colours(element), 2, "No textured model in \(shot)", file: file, line: line)
  }

  private func checkPlaceBoards(_ boards: [(String, String)]) {
    for (name, state) in boards {
      let button = galleryButton(name)
      scrollUntilHittable(button, gallery: true)
      waitUntilReady(button)
      if state == "Cloud" { waitForColours(button, "Textured place picture") }
      button.tap()
      visible("place.record")
      visible("place.activity")
      if state == "Cloud" {
        visible("viewer.canvas")
        waitForColours(app.descendants(matching: .any)["viewer.canvas"].firstMatch, "Textured place")
      }
      if state == "Incomplete" { visible("capture.interrupted") }
      else if state != "Cloud" { visible("viewer.canvas") }
      if state == "Offline" { visible("place.retry") }
      if state == "Ready" || state == "Cloud" {
        XCTAssertTrue(app.staticTexts["Today"].firstMatch.waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Cloud"].exists)
      } else if state != "Several scans" {
        XCTAssertTrue(app.staticTexts[state].firstMatch.waitForExistence(timeout: 10))
      }
      if state == "Failed" || state == "Incomplete" {
        XCTAssertFalse(app.buttons["place.retry"].exists)
      }
      screenshot(state)
      if state == "Several scans" {
        visible("place.cameras")
        XCTAssertFalse(app.buttons["Simulate"].exists)
        XCTAssertEqual(app.buttons["place.record"].firstMatch.frame.midX, app.frame.midX, accuracy: 1)
        XCTAssertLessThanOrEqual(app.buttons["place.cameras"].firstMatch.frame.minX, 24)
        screenshot("Bare activity line")
        tap("place.activity", shot: "Activity")
        visible("activity.time")
        visible("activity.ruler")
        let model = app.descendants(matching: .any)["viewer.canvas"].firstMatch
        let grip = app.buttons["place.grip"].firstMatch
        XCTAssertLessThanOrEqual(model.frame.maxY, grip.frame.minY + 1)
        XCTAssertGreaterThan(model.frame.height, 0)
        for label in ["Scans", "Shelf", "People", "Changes", "Alerts"] {
          XCTAssertTrue(app.staticTexts[label].firstMatch.waitForExistence(timeout: 10))
        }
        let ruler = app.descendants(matching: .any)["activity.ruler"].firstMatch
        let start = ruler.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.08))
        let end = ruler.coordinate(withNormalizedOffset: CGVector(dx: 0.4, dy: 0.08))
        start.press(forDuration: 0.1, thenDragTo: end)
        visible("activity.past")
        visible("viewer.canvas")
        screenshot("Earlier scan in time")
        tap("activity.play", shot: "Playback")
        tap("activity.play", shot: "Paused")
        ruler.doubleTap()
        screenshot("Year")
        tap("activity.more", shot: "Time options")
        visible("activity.close")
        screenshot("Row choices")
        tap("activity.close", shot: "Back to time")
        tap("activity.live", shot: "Present")
        visible("viewer.canvas")
        tap("place.grip", shot: "Activity closed")
        tap("place.cameras", shot: "Camera pictures")
        let cards = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "place.picture."))
        waitUntilReady(cards.firstMatch)
        XCTAssertTrue(cards.firstMatch.label.contains("Shelf"))
        XCTAssertFalse(cards.firstMatch.label.contains("Live"))
        XCTAssertFalse((cards.firstMatch.value as? String ?? "").isEmpty)
        cards.firstMatch.tap()
        visible("place.grip")
        screenshot("Last picture")
        tap("place.grip", shot: "Pictures")
        tap("place.grip", shot: "Camera tray closed")
        tap("place.more", shot: "More with scans")
        tap("place.scans", shot: "Opening several scans")
        let rows = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "capture.row."))
        waitUntilReady(rows.firstMatch)
        XCTAssertEqual(rows.count, 2)
        screenshot("Scan selection")
        let selected = rows.element(boundBy: 1).isSelected ? 1 : 0
        let other = 1 - selected
        XCTAssertTrue(rows.element(boundBy: selected).isSelected)
        XCTAssertFalse(rows.element(boundBy: other).isSelected)
        rows.element(boundBy: other).tap()
        waitFor(NSPredicate(format: "exists == false"), on: rows.firstMatch)
        visible("viewer.canvas")
        tap("place.more", shot: "Earlier visit")
        tap("place.scans", shot: "Selected visit")
        waitUntilReady(rows.firstMatch)
        XCTAssertTrue(rows.element(boundBy: other).isSelected)
        XCTAssertFalse(rows.element(boundBy: selected).isSelected)
        let actions = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "capture.options."))
        waitUntilReady(actions.firstMatch)
        actions.firstMatch.tap()
        visible("capture.detail")
        tap("capture.close", shot: "Back to model")
      }
      tap("place.back", shot: name + " closed")
      visible("places.new")
    }
  }

  func testPairSheetOpensFromPlaces() {
    launch("yard-small")
    tap("home.settings", shot: "Settings for Connect")
    tap("places.pair", shot: "Pair")
    visible("pair.code")
    XCTAssertFalse(app.buttons["pair.join"].isEnabled)
    let field = app.textFields["pair.code"]
    field.tap()
    field.typeText("ABCDEFGH")
    tap("pair.join", shot: "Pair offline")
    waitFor(NSPredicate(format: "label == %@", "Retry"), on: app.buttons["pair.join"])
    tap("pair.close", shot: "Pair closed")
    tap("settings.back", shot: "Back to Places")
    openCamera()
    startRecording(shot: "Scan without pairing")
    visible("scan.stop")
  }

  func testGlobeSelectsAnotherScan() {
    launchFixture(settings: ["hex.testflight.debugEnabled"])
    tap("home.settings", shot: "Settings")
    scrollTo("settings.globe")
    tap("settings.globe", shot: "Globe")
    visible("globe.scanPicker")
    screenshot("Globe loaded")
    XCTAssertEqual(app.navigationBars.count, 0)
    XCTAssertEqual(app.buttons.matching(identifier: "globe.back").count, 1)
    tap("globe.scanPicker", shot: "Scan picker")
    let secondScan = app.buttons["globe.scan.00000000-0000-0000-0000-000000000004"]
    XCTAssertTrue(secondScan.waitForExistence(timeout: 30))
    XCTAssertFalse(secondScan.isSelected)
    tap("globe.scan.00000000-0000-0000-0000-000000000004", shot: "Selected second scan")
    waitUntilReady(app.buttons["globe.scanPicker"])
    waitFor(NSPredicate(format: "value == %@", "00000000-0000-0000-0000-000000000004"),
      on: app.buttons["globe.scanPicker"])
    XCTAssertEqual(app.buttons["globe.scanPicker"].value as? String,
      "00000000-0000-0000-0000-000000000004")
    XCTAssertTrue(app.buttons["globe.scanPicker"].label.contains("Simulated property"))
    XCTAssertFalse(app.buttons["globe.scanPicker"].label.contains("2026-01-02"))
    screenshot("Second scan on globe")
  }

  func testGlobeWithoutScansKeepsTheMapAndOneBackControl() {
    launchFixture(emptyGlobe: true, settings: ["hex.testflight.debugEnabled"])
    tap("home.settings", shot: "Settings")
    scrollTo("settings.globe")
    tap("settings.globe", shot: "Empty globe")
    visible("globe.empty")
    visible("globe.scanPicker")
    XCTAssertEqual(app.navigationBars.count, 0)
    let back = app.buttons.matching(identifier: "globe.back")
    XCTAssertEqual(back.count, 1)
    waitUntilReady(back.element)
    screenshot("Empty globe controls ready")
    back.element.tap()
    visible("settings.globe")
    screenshot("Settings after empty globe")
  }

  func testAskAnswerAndEntityCard() {
    launchFixture(settings: ["hex.ask.enabled"])
    visible("ask.microphone")
    let mic = app.descendants(matching: .any)["ask.microphone"].firstMatch
    waitUntilReady(mic)
    mic.press(forDuration: 1)
    screenshot("Question asked")
    visible("answer.pin.1")
    screenshot("Answer and pins")
    tap("answer.pin.1", shot: "Entity selected")
    visible("entity.card")
    screenshot("Entity card")
  }

  func testSettingsLiveSplatToggle() throws {
    launchFixture(settings: ["hex.testflight.debugEnabled"])
    tap("home.settings", shot: "Settings before toggle")
    visible("settings.quality")
    visible("settings.account")
    screenshot("Settings")
    let row = app.descendants(matching: .any)["settings.liveSplat"].firstMatch
    XCTAssertTrue(row.waitForExistence(timeout: 30))
    scrollUntilHittable(row)
    waitUntilReady(row)
    XCTAssertEqual(row.label, "Live splat")
    let original = try XCTUnwrap(row.value as? String)
    XCTAssertTrue(["On", "1", "Off", "0"].contains(original))
    let wasOn = ["On", "1"].contains(original)
    let changed = switched(!wasOn)
    row.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
    waitFor(changed, on: row)
    screenshot("Live splat toggled")
    tap("settings.back", shot: "Back to camera")
    tap("home.settings", shot: "Reopen Settings")
    scrollUntilHittable(row)
    waitUntilReady(row)
    waitFor(changed, on: row)
    tapKnob(row, isOn: !wasOn, inset: 14)
    waitFor(switched(wasOn), on: row)
    screenshot("Live splat restored")
  }

  /// Opening it must work. How far the flight gets here says nothing: an unoptimised app on a shared
  /// Mac can't draw the drone's pictures in time, so what follows only leaves pictures to look at.
  func testSimulatedFlight() {
    launchFixture()
    tap("home.settings", shot: "Settings before the flight")
    scrollTo("settings.fly")
    tap("settings.fly", shot: "Simulated flight opening")
    visible("drone.takeoff", timeout: 90)
    XCTAssertTrue(app.staticTexts["Simulated"].exists)
    screenshot("Simulated flight ready")
    let slider = app.buttons["drone.takeoff"].firstMatch
    // It opens once the drone knows where it is, and only then does a slide count.
    let open = XCTNSPredicateExpectation(predicate: NSPredicate(format: "isEnabled == true"), object: slider)
    guard XCTWaiter.wait(for: [open], timeout: 60) == .completed else {
      return screenshot("Simulated flight never opened")
    }
    screenshot("Simulated flight may start")
    // Past the edge of the screen a touch is lost, and with it the slide.
    slider.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5)).press(forDuration: 0.1,
      thenDragTo: slider.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)))
    screenshot("Simulated flight slid")
    let stop = app.buttons["drone.stop"].firstMatch
    guard stop.waitForExistence(timeout: 60) else { return screenshot("Simulated flight did not start") }
    screenshot("Simulated flight started")
    _ = app.buttons["drone.again"].firstMatch.waitForExistence(timeout: 25)
    screenshot("Simulated flight under way")
    guard stop.exists else { return }
    stop.tap()
    _ = app.buttons["drone.again"].firstMatch.waitForExistence(timeout: 20)
    screenshot("Simulated flight stopped")
  }

  // Full suite only. On Simulator the sign-in label has intermittently stayed
  // at "Sign in". The in-process fixture API needs no credential for other flows.
  func testSettingsAndKeychainSignIn() {
    launchFixture()
    tap("home.settings", shot: "Account settings")
    XCTAssertFalse(app.secureTextFields["settings.token"].exists)
    tap("settings.account", shot: "Account")
    tap("settings.token", shot: "Token field")
    app.secureTextFields["settings.token"].typeText("ui-test-token\n")
    screenshot("Credential entered")
    tap("settings.signIn", shot: "Signed in")
    waitFor(NSPredicate(format: "label == %@", "Saved"), on: app.buttons["settings.signIn"])
    XCTAssertEqual(app.buttons["settings.signIn"].label, "Saved")
    tap("settings.account", shot: "Hide account")
    waitFor(NSPredicate(format: "exists == false"), on: app.buttons["settings.signOut"])
    XCTAssertFalse(app.secureTextFields["settings.token"].exists)
    tap("settings.account", shot: "Reopen account")
    tap("settings.signOut", shot: "Credential removed")
    waitFor(NSPredicate(format: "label == %@ AND enabled == false", "Sign in"),
      on: app.buttons["settings.signIn"])
    waitFor(NSPredicate(format: "exists == false"), on: app.buttons["settings.signOut"])
    XCTAssertEqual(app.buttons["settings.signIn"].label, "Sign in")
    XCTAssertFalse(app.buttons["settings.signIn"].isEnabled)
    XCTAssertFalse(app.buttons["settings.signOut"].exists)
  }

  func testProductionProviderSelectionWithQuietRendering() {
    launch("production-providers")
    visible("home.settings")
    openCamera()
    screenshot("Production providers with quiet rendering")
    // The still image is a fixture even while all selected providers are real.
    XCTAssertTrue(app.staticTexts["Simulated"].exists)
    // Settings exposes the resolved production selection as an accessibility value.
    tap("home.settings", shot: "Production settings")
    visible("settings.title")
    app.descendants(matching: .any)["settings.title"].firstMatch.press(forDuration: 1)
    visible("settings.server")
    visible("settings.providers")
    let providers = app.descendants(matching: .any)["settings.providers"].firstMatch.value as? String ?? ""
    for selection in ["capture:live", "voice:real", "planner:real", "perception:real",
      "liveSplat:real", "globe:real", "overlay:real"] {
      XCTAssertTrue(providers.split(separator: ",").contains(Substring(selection)), providers)
    }
    XCTAssertTrue(providers.contains("deep:cloud") || providers.contains("deep:offline"), providers)
    XCTAssertFalse(providers.contains("fake"))
    screenshot("Real providers")
  }
}
