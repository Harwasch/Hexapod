# Hex iPhone redesign

The boards use a 390 × 844 pt canvas. The app uses device imagery and the UI tests replay yard-small. Simulated scenes carry one small **Simulated** tag. Inter, IBM Plex Mono Medium and Space Grotesk (titles and place names) ship with their OFL notices. The controls mix paths from the boards with native symbols and switches for platform accessibility.

| Board        | SwiftUI view                                                | Device behavior and differences                                                                                                                                                                                                                                              |
| ------------ | ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Main         | `CameraHost` → `CameraScreen`                               | The launch safeguard defers ARKit and old thumbnails until a tap. Record can start directly. Long-press the place chip to choose a site. Splat and Mesh select the capture mode.                                                                                             |
| Scanning     | `CameraScreen`, `AreaSurface`                               | LIVE requires published video. Guidance follows measured motion and coverage. Video counts committed frames. Mesh keeps its shutter and Area keeps cancel. Only an archive failure gets a red badge.                                                                         |
| Place        | `PlaceChoice`                                               | The match uses the saved place or site name when the server supplies only a thumbnail. Auto-join takes six seconds and waits for an explicit choice with VoiceOver.                                                                                                          |
| Reconnecting | `CameraScreen`                                              | A dim Wi-Fi or pause glyph distinguishes a room outage from AR interruption. Neither ends the local recording.                                                                                                                                                               |
| Quality      | `ScanQualitySheet`                                          | LiveLink prices take precedence. The 2, 8 and 25 minute estimates come from the boards. Resume starts another visit because the archive is sealed. Mesh uses its own upload and reconstruction flow.                                                                         |
| Building     | `BuildingScreen` via `CloudBuildScreen` or `TrainingScreen` | Cloud progress starts at zero until the catalog reports work. Remaining time uses the estimate or phone telemetry. Tap the phone preview to pause or resume. Closing cancels phone training and leaves cloud jobs running.                                                   |
| Places       | `CapturesScreen`, `PlaceTile`                               | The scene UUID groups visits. Unmatched scans each get a card. A site name or capture date fills in for unnamed places.                                                                                                                                                      |
| PlaceDetail  | `PlaceDetailScreen`, `ScanViewer`                           | The viewer uses available 3D data and a poster while reconstruction owns the renderer. Tap a visit for replay, recovery, sharing and deletion. Rescan requests the same scene subject to server matching.                                                                    |
| Settings     | `SettingsScreen`                                            | Fast and Keep improving off preserve the existing opt-in defaults. Live stream controls room video. Place matching and archive uploads remain separate. The extra group retains preview and model settings. Long-press the title for eligible debug and TestFlight controls. |

The smoke tests attach all nine board names in `testRecordUploadAndOpenCapture` and `testSettingsLiveSplatToggle`. The forced states require the Debug yard-small fixture. SwiftUI rendering and screenshot comparison require Xcode and the iOS simulator.

## Simple flow (2026-12)

Places is home: cards and **+** (New place opens the camera ready to record). A Place has Scan, a Live chip
(stream on or off) and two chips for the next scan's quality and Keep improving, remembered across places. Stop
saves locally first and builds with those chips; the quality sheet after every Stop is back with Settings ›
Quality after Stop. Moved to Settings, nothing deleted: Globe, the talk button (Voice), Scan mode (Splat/Mesh) and
Live splat. The pairing button on Places takes a typed code; the laptop's QR code (`hex://pair?code=…`) opens the
app from the Camera app. Either way the phone redeems it (`POST /places/pairing/redeem`) and records straight into
that place. A named place never shows the same-place prompt; without pairing, same-place matching stays the
fallback.
