# Build 42 scan interruptions

The phone showed a red document icon. No new capture reached the API. Neither observation identifies the cause. Line references below use the pre-fix tree `4fcaafce8`.

## What could turn the badge red

- `CameraScreen.swift:172–181` checked a shared `failed` bit. With the camera ready, tap feedback (even “Hold still…”), local preview setup or renderer failure could show the document without stopping the writer (`CameraActions.swift:168–180,395–396,460–463`). Replay, fixture, Area and answer errors also shared it. Voice and camera availability had separate symbols.
- `SharedSessionRecorder.swift:104–168` reported failed startup (readiness or file setup), missing recorder state or failed drain/finalization through `onChange` and `onPhase` (`CameraActions.swift:251–265`). A thrown frame, depth, location, codec, journal or disk write closes `BackgroundWriter`. The 10 Hz poll stops capture and `close()` rethrows. Stop also checks still writes, finalized sample count and manifest completeness. Ordinary pressure drops a packet.
- Both AR interruption and fatal session failure stopped ingress (`ARCameraView.swift:100–120,290–300`). Coordinator teardown, scene inactivity, background or dismissal called `suspend()` → Stop. A short or broken archive could then fail. An interruption alone did not prove a writer error.

## Ranked hypotheses

1. **Camera pool pressure.** `ScanRecordingWorker.swift:139` offered every ARFrame. A queued frame and the consumer's frame survived awaits. `RoomPublisher.swift:262,296` also passed the camera buffer to [BufferCapturer](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Track/Capturers/BufferCapturer.swift). [VideoCapturer](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Track/Capturers/VideoCapturer.swift) wraps it in LKRTCCVPixelBuffer and dispatches asynchronously. Its busy check cannot release the app's references.
2. **Encoder pressure.** A second video track alongside 4K HEVC requested up to 1080p/30 and was replaced at every level change. The actual input was full-size. The negotiated codec and hardware use are unknown.
3. **Session interruption.** Teardown was certain if interrupted. LiveKit [prepares audio](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Core/Room.swift) and [automatic session management](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Audio/AudioSessionEngineObserver.swift) defaults on, but activation depends on engine state. No mic or remote subscriptions were requested.
4. **Extra memory.** Matching and publication each created a CI context. JPEG work was limited to the burst and two stills. Luma and retained frames were recurring costs.
5. **Match, location or network.** `SharedSessionRecorder.swift:85–100` launched a detached publisher after writer admission. `PlacePrompt.ask` suspended that task. Stop dismissed the prompt and the prompt could not cancel capture. Location errors were journaled. Failure to write an archive location is a disk error.

## Evidence to collect

Compare the same walk offline and connected. Correlate ARKit retention warnings, interruption and relocalization times, memory and thermal pressure, negotiated codec and writer errors with `session.jsonl` and its local `lifecycle.jsonl` continuation. The next successful scan's diagnostics carry the previous failure stage and codes. Only device logs can establish which event came first, whether the badge was incidental, or whether the process was killed. A killed process may leave no final error row.
