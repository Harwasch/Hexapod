# Hex for iPhone

Generate the project with XcodeGen from `apps/ios` using `xcodegen generate`.
Open `Hex.xcodeproj` in Xcode 26.2 or later in the 26 series, select your team
and run Hex on a LiDAR iPhone with iOS 26. `HEX_BUNDLE_ID` defaults to
`com.harwasch.hex`. Override it with your registered identifier.

The camera dock switches between Splat and Model. In Settings the triangle
selects guided stills (default) and the viewfinder selects Apple area capture.
Availability depends on the device. Both feed a local USDZ queue. Cloud
refinement needs a separate confirmation. See the [milestone 4 notes](MILESTONE4.md)
for storage, the worker rollout order, visible text and Apple SDK constraints.

Run [all Linux package suites on HWGeekom](TESTING.md) before any push.
Dispatch the **iOS** workflow manually for simulator validation. After Linux
bundles the globe, two package test shards start alongside the unsigned app
build. By default they run tests that require Apple frameworks or iOS. Set `full_package_tests=true`
for all package suites or `clean_build=true` to bypass cache restores.
The shards retain per-package logs and summaries. The app job builds
the UI runner with the app, retains its raw log and reports every `error:` line.
The UI job runs those products on a simulator.
See [testing](TESTING.md#ios-workflow-and-package-timing) for the smoke and
full UI suites, shard selection and timings. New dispatches cancel older runs
on the same ref.

Set `testflight=true` and `bundle_id` to archive and upload on one runner after
both shards and UI tests pass. Configure `ASC_KEY_ID`,
`ASC_ISSUER_ID`, `ASC_KEY_P8` (the complete PEM key) and `APPLE_TEAM_ID` as
[repository secrets](../../docs/DEPLOYMENT.md#iphone-app--testflight-optional). Missing
secrets skip upload with a notice. The API key needs access to certificates,
identifiers and profiles and permission to upload builds; configure the app record,
bundle identifier and signing access in the Apple account first. Xcode uses
automatic provisioning and signing. No private key is committed or uploaded as an
artifact. Xcode Cloud runs `ci_scripts/ci_post_clone.sh` after checkout; configure
its workflow to use this script directory.

Run `python3 -m unittest discover -s .github/scripts -p 'test_ios*.py'` with
PyYAML installed to check the workflow's test gate, upload placement and cleanup.
With PyYAML and jsonschema installed, run
`python3 -m unittest discover -s apps/ios/ci_scripts -v` for schema, signing and cleanup checks.

The manifests retain tools version 6.0 and spell the iOS minimum as `.iOS("26.0")`:
`.iOS(.v26)` requires PackageDescription 6.2 even with a Swift 6.2 compiler.
EntitySchema defines session-world positions and extents in metres (Y up), optional
WGS84 latitude/longitude/ellipsoid altitude, bundle-relative per-keyframe masks,
JSON-valued attributes and module/model provenance. Its Codable types transport
data; ingestion must validate against `Modules/EntitySchema/schema/entity.schema.json`.
The committed fixture covers every JSON value kind and an integer beyond Double's
exact range.

Unverified on Linux: XcodeGen generation and all Apple-framework compilation,
camera permission and session lifecycle, supported-device checks, touch and
VoiceOver behavior, signing/provisioning, Xcode Cloud discovery, and TestFlight
upload. These require Xcode and/or an eligible physical iPhone and Apple account;
the dispatch workflow has not been run. No capture, voice recognition or rendering
pipeline beyond the AR camera is implemented in M0.
