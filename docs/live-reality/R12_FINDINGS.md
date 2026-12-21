# R12 findings

## Server/web

Local checkout based on `eeb0a79eb`, 2026-12-21. Evidence below uses the R12 line numbers unless marked **before**. No production queries, changes or device captures. The production topology and warm API timing came from Harrison.

### Ranked causes

1. **Historical scans were deliberately kept separate.** `apps/api/alembic/versions/0043_places.py:16–37` adds a nullable centre, copies each scene into its own visit and leaves the centre empty. `docs/DECISIONS/0024-lasting-places.md:14–19` confirms that decision. A centreless target cannot pass `ST_DWithin`. This explains legacy behaviour directly. Count affected rows and check linked capture metadata in production to learn how many can be recovered.
2. **The automatic matcher can exit before looking at images.** `apps/api/app/api/v1/places.py:121–145` requires incoming frames, a fix, a compatible phone and ownership scope, and another centre within 150 m. The phone also rejects fixes over 150 m accuracy or 30 seconds old and requires authorization (`apps/ios/App/SharedSessionRecorder.swift:95–108`). The device accuracy limit and server distance limit are separate. In the starting checkout, `apps/ios/App/RoomPublisher.swift:128–157` can send an explicit new-place choice or a target as a match choice. `places.py:210–220` skips matching for new and rejects a choice outside the shortlist. Check the device's permission, fix age, accuracy, preference, frame count and actual request fields. Missing location indoors is plausible but unconfirmed.
3. **GPS alone cannot merge rooms.** `apps/api/app/api/v1/places.py:84–119` requires current keyframe revisions joined to decodable RGB-D preview bytes. Old photos, splats or empty rooms may lack these. Up to 12 reference views per candidate are decoded again. `apps/api/app/services/relocalize.py:107–116,128–151` requires at least 210 inliers, fraction ≥0.46, RMS ≤17.5 mm and spread ≥0.5 m for an automatic match. `places.py:216–228` requires exactly one automatic candidate or asks for confirmation when candidates exist. Inspect baseline counts, candidate counts and fit statistics on real walks. No thresholds changed.
4. **Several controls really had no saved data path.** Before R12, `apps/web/src/scene/layers/mesh.ts:15` only accepted room packets and `stage.ts:88` suppressed those when tiles arrived. `layers/cameras.ts:52–87` drew dots for saved poses. `layers/live.ts:125` handled movers while `RoomView.tsx:281` left video independent of Live. `layers/agent.ts:194,267` only recognized agent sublayers and showed an object count when empty. Check room track subscriptions, received mesh/pose counts and scene-service capacity to distinguish absent publishers or workers from these renderer defects. Two supervised scenes is a possible capacity limit, with no evidence here of saturation.
5. **Cold database wake remains plausible.** Harrison measured a warm API near 0.2 s and running Fly machines. `apps/api/app/db.py:60` already used pool pre-ping. A health probe cannot keep Neon awake. Confirm Neon compute state and compare post-idle checkout, lock, match, grant and device room-join timestamps. The 10-minute token lifetime in `apps/api/app/api/v1/scenes.py:593–612` concerns joining or rejoining. Minting is local. No evidence links expiry to initial admission.

### Local timing

One cold process and immediate repeat on this machine, one OpenBLAS thread, synthetic 640×360 JPEG with an 80×60 constant-depth grid from `apps/api/tests/test_places.py:20–32`. These component samples exclude network time. No timing threshold was tuned.

| Operation                                    | First ms | Repeat ms |
| -------------------------------------------- | -------: | --------: |
| OpenCV import                                |    44.56 |    cached |
| Remaining API import after OpenCV            |  2194.23 |    cached |
| Phone check, one synthetic 200k-round hash   |    16.88 |     17.08 |
| Mint grant                                   |     0.19 |      0.32 |
| JPEG thumbnail                               |     3.40 |      3.15 |
| View decode, depth lift and SIFT             |    38.35 |     26.59 |
| One identical view pair, solve including ICP |     6.69 |      6.51 |

OpenCV, SciPy, Pillow and LiveKit were already module imports (`apps/api/app/services/relocalize.py:8–15`, `apps/api/app/api/v1/scenes.py:21`). SIFT is created per frame at `relocalize.py:82`. There is no downloaded model. Authentication checks every configured hash (`app/services/phone_key.py:41–60`). Admission locks the scan, checks the rolling budget, then may decode and solve twice across provisional and final requests (`places.py:195–215,329–405`). A suggestion also decodes a thumbnail.

Standalone PostgreSQL 16.10 with PostGIS 3.5.0, first and repeat EXPLAIN ANALYZE planning plus execution times in ms, gave 1.588 / 0.003 for SELECT 1, 0.234 / 0.005 for an uncontended advisory lock and 47.493 / 0.024 for a constant-point ST_DWithin expression including conversion and planning. This omits table scans and client round trips. Docker is absent and sandbox socket calls return EPERM, including PostgreSQL Unix sockets. Pool checkout latency, end-to-end admission, MinIO, Neon wake and actual phone-to-room time remain unmeasured.

R12 warms JPEG, SIFT and the pooled PostGIS connection once at LiveKit-enabled startup (`apps/api/app/main.py:115–136`). A dropped connection on the first lock retries once after rollback (`places.py:32–44`). Later writes are never replayed. Fly now checks the same process-only handler at `/healthz` (`fly.toml:174`, `apps/api/app/main.py:364`, `apps/api/app/api/v1/system.py:44`). The old liveness route remains available.

**Warmth recommendations for review only.** Keep the API and LiveKit at minimum one machine with auto-stop off as measured (`fly.toml:168–170` for the API). Each consumes a full machine's running hours even idle. Keep one scene supervisor running during demos, since it has no inbound wake path. Extra capacity costs another running machine and needs coordinated assignments. Check the Neon endpoint's actual delay. The historical setting was five minutes (`docs/DEPLOYMENT.md:336–345`). Extend the suspend timeout beyond demo gaps or disable suspension during demo windows if the plan permits. Extra idle CU-hours equal the idle compute size in CU times the extra awake hours. Always-on at 0.25 CU would use about 180 CU-hours per 30-day month before scaling. Verify plan rates and budget before changing anything.

### Review and recovery

From `apps/api`, run `heavy uv run python -m app.scripts.merge_places --dry-run`. Omitting the flag also opens a read-only transaction. Review the IDs, skipped reasons and fit statistics. Only after review, `--apply` recomputes the plan in a serializable transaction. Run against a quiet database and retain the printed departure event IDs. No production execution here.

- `app/scripts/merge_places.py:30–128` uses the existing centre or a linked capture's rounded lat/lon with valid accuracy up to 150 m (`apps/ios/Modules/Upload/Sources/Upload/BundleUploader.swift:35–42`). It tests WGS84 distance and the actual visual solver. Only a stopped single-phone source with one strong compatible older target can move. No chains within a sweep. Missing fixes or baselines need manual evidence.
- `app/api/v1/places.py:428–524` keeps the source UUID, retired sensor, original previews and versions. It moves the visit with its original scan and capture IDs, registers a replacement sensor and copies transformed keyframes. Shared assets and mixed splats remain in the archive. The departure event stores the old scan, destination, replacement and copied versions. The index exposes visit counts and expandable archive links (`app/api/v1/scenes.py:190–217`, `apps/web/src/scene/SceneIndex.tsx:153–208`).
- Use `heavy uv run python -m app.scripts.merge_places --undo EVENT_UUID --apply` to reverse one move. Without `--apply` it only echoes the requested ID. Undo restores membership and the old transform and appends removals for the copies. Changed source heads, changed copied revisions and later moves block undo (`app/scripts/merge_places.py:135–204`). Review before downstream rebuilds. Derived assets built after a fold may need regeneration.
- The fixture in `tests/test_merge_places.py` covers visual ambiguity, distance, an in-memory transfer and reversal, plus a separate PostGIS integration case. Run that integration case and review the migration tool, API contract and Fly check with Claude before any production use.

### Phone and web contracts

`POST /api/v1/places/phone` and the existing scenes route accept an optional UUID `placeId`. Keep the same scan ID on retry. Phone credentials remain restricted to phone-owned rooms. Direct selection fixes membership without a prompt, including for a provisional burst followed by `/match`. A strong fit supplies the transform. Otherwise `explicit-unregistered` records an identity fallback, so coordinate alignment is unverified (`apps/api/app/api/v1/places.py:267–292,327–405`). The web Add entry shares the place URL and UUID without credentials. It requires the phone client to submit that UUID. There is no assumption of a registered iOS deep-link scheme.

The operator upload accepts JSON at `POST /api/v1/places/{place_id}/observations` with one to seven `keyframes`, each containing a seven-number place-frame `pose` and base64 T2KF `patch`. Ordinary unposed JPEGs lack depth and a camera transform. See `places.py:295–324` and `apps/web/src/scene/RoomView.tsx:130–175,323–335`.

- LiveKit delivers poses, mesh packets, video and worker state deltas. Snapshot recovery polls every two seconds (`apps/web/src/scene/room.ts:217–277,330–350`). Cameras batches frustums and time-ordered per-sensor trails (`layers/cameras.ts:70–114`). Live controls moving cameras and video, including replay.
- Mesh reads v1 `mesh` / `chunk` elements with a versioned binary add/update packet in preview bytes and a placement pose. Older scans fall back to triangulated measured depth when no chunks are available (`layers/mesh.ts:54–109`). This derives a depth surface from the frame. The original ARKit anchors may be unavailable.
- One agent slot per scene uses stable ID `agent:model`, layer `agent`, v1 conditional upsert/remove and the existing scene revision clock. Class `scene` carries JSON `parts` in place coordinates. For self-contained glTF, GLB or USD-family assets, use the file extension as class, the element pose and versioned `previewBase64` (existing 4,194,304-character cap). Legacy `agent/shell` and library instances remain supported. See `layers/agent.ts:13–36,205–240,261–265,339–344` and `apps/api/app/schemas/scene.py:121–127`.
- **Agent compatibility is partial.** Place/scan UUIDs and versioned T2KF frames preserve evidence, but moved copies get new sensor-prefixed IDs, room anchors are transient (`apps/web/src/scene/journal.ts:12–25`), and no automatic append-only ARKit chunk archive or held-out slice exists.

### Verification limits

The local sandbox blocks PostgreSQL client sockets, Vite loopback listening and Chromium's process socket initialization. The Playwright fixture checks isolated canvas changes, video dimensions, live mesh, camera and worker updates, and the agent empty state. Run `R12_SHOTS=1 E2E_PORT=56131 heavy pnpm --filter @twin/web exec playwright test scene-reconstruction.spec.ts` on a host that permits local sockets to write six screenshots under `docs/live-reality/r12-shots/`. No browser captures were produced here.
