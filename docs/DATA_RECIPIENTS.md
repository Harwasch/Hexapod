# Source references for the data inventory

The [inventory](DATA_INVENTORY.md) describes data and retention by recipient.
This index covers literal HTTP and WebSocket hosts and SDK indicators, including
imports, documentation links and local clients. A match alone does not imply a
transfer. Deployment names are grouped under the provider. Runtime endpoints,
redirects and dependencies still require configuration review.

| Host or client | Purpose | Source |
| --- | --- | --- |
| `*.chatgpt.site` | App traffic, preview or asset delivery | `apps/tapo-relay/player/rv-player.js` |
| `*.fly.dev` | App traffic, preview or asset delivery | `apps/api/app/seed/scans.py`, `apps/home/functions/request.js`, `apps/home/functions/video-link.js`, `apps/ios/ci_scripts/ui_tests.py`, `tools/captures/attach_sidecars.py`, `tools/captures/estimate_scale.py`, `tools/captures/fetch_capture.py`, `tools/captures/nwm_import.py`, `tools/live/hub/bridge.py`, `tools/live/register/verify.py` |
| `*.neon.tech` | Hosted session keys and login verification | `apps/api/app/config.py` |
| `*.pages.dev` | App traffic, preview or asset delivery | `apps/home/index.html`, `apps/home/src/site.js`, `apps/ios/Modules/Globe/Sources/Globe/GlobeOrigin.swift`, `apps/ios/Modules/Globe/Tests/GlobeTests/OriginTests.swift`, `apps/ios/ci_scripts/ui_tests.py`, `apps/web/src/scene/home.ts`, `apps/web/src/sites.ts` |
| `*.r2.dev` | Private and published assets, backups or storage benchmarks | `tools/captures/skin_variants.py` |
| `api.atlas.worldlabs.ai` | Founder Draw inputs, processing and cleanup | `tools/live/draw/atlas.py` |
| `api.cesium.com` | Mapping, imagery and area requests | `apps/api/app/api/v1/ion.py`, `apps/api/app/config.py`, `apps/web/index.html` |
| `api.gbif.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/open_data.py`, `apps/api/app/research/providers/taxonomy.py` |
| `api.machines.dev` | Hosted runtime, batch or GPU work and job control | `apps/api/app/services/worker_wake.py` |
| `api.polyhaven.com` | Fonts or public model and texture assets | `apps/web/scripts/fetch-sample-object.mjs` |
| `api.runpod.io` | Hosted runtime, batch or GPU work and job control | `apps/api/app/worlds/providers.py` |
| `api.stripe.com` | Payment setup or payment integration | `apps/home/functions/deposit.js` |
| `appleid.apple.com` | Platform sign-in and authorization revocation | `apps/api/app/services/sign_in_erasure.py` |
| `arxiv.org` | Reference, protocol, license or documentation link | `tools/pipeline/experiments/benchmark.py` |
| `assets.ion.cesium.com` | Mapping, imagery and area requests | `apps/web/index.html` |
| `basemap.nationalmap.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/seed/data.py` |
| `cesium.com` | Mapping, imagery and area requests | `apps/api/app/seed/data.py`, `apps/api/app/services/ion.py`, `apps/web/src/api/fallback.ts` |
| `claude.ai` | Reference, protocol, license or documentation link | `apps/web/landing.html`, `tools/agent-machine/image.py` |
| `cloud.google.com` | Reference, protocol, license or documentation link | `apps/api/app/seed/data.py` |
| `cloud.lambda.ai` | Hosted runtime, batch or GPU work and job control | `apps/api/app/worlds/providers.py` |
| `commons.wikimedia.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/archives.py` |
| `copernicus-dem-30m.s3.eu-central-1.amazonaws.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/terrain.py` |
| `creativecommons.org` | Reference, protocol, license or documentation link | `apps/api/app/analysis/worldcover.py`, `apps/api/app/research/providers/archives.py`, `apps/api/app/research/providers/ecology.py`, `apps/api/app/research/providers/open_data.py`, `apps/api/app/research/providers/taxonomy.py`, `apps/api/app/seed/data.py`, `apps/api/app/seed/demo_ranch.py`, `apps/web/scripts/fetch-sample-object.mjs`, `apps/web/src/api/fallback.ts`, `tools/captures/nwm_import.py`, `tools/pipeline/experiments/minnetonka.py` |
| `developer.chrome.com` | Reference, protocol, license or documentation link | `apps/tapo-relay/player/video-rtc.js` |
| `developer.mozilla.org` | Reference, protocol, license or documentation link | `apps/tapo-relay/player/video-rtc.js` |
| `developers.google.com` | Reference, protocol, license or documentation link | `apps/api/app/seed/data.py` |
| `developers.openai.com` | Reference, protocol, license or documentation link | `apps/api/app/services/agent_money.py`, `tools/agent-cloud/runner/money.py` |
| `docs.runpod.io` | Hosted runtime, batch or GPU work and job control | `apps/api/app/worlds/providers.py` |
| `download.pytorch.org` | Package, code, model or dataset downloads and links | `tools/bench/quality.sh`, `tools/captures/export_text_encoder.py`, `tools/captures/segment_models.py` |
| `e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/vegetation.py` |
| `earth-search.aws.element84.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/terrain.py`, `apps/api/app/analysis/vegetation.py` |
| `edit.sc.egov.usda.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/ecology.py` |
| `epqs.nationalmap.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/open_data.py`, `apps/web/src/features/land/surface/lenses/overviewBundle.ts` |
| `esa-worldcover.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/worldcover.py`, `apps/api/app/seed/data.py` |
| `esa-worldcover.s3.eu-central-1.amazonaws.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/worldcover.py` |
| `exiftool.org` | Reference, protocol, license or documentation link | `tools/pipeline/frame_meta.py` |
| `fonts.googleapis.com` | Fonts or public model and texture assets | `apps/ios/design/mockup/Captures.dc.html`, `apps/ios/design/mockup/Card.dc.html`, `apps/ios/design/mockup/Deep.dc.html`, `apps/ios/design/mockup/Fast.dc.html`, `apps/ios/design/mockup/Listening.dc.html`, `apps/ios/design/mockup/Main.dc.html`, `apps/ios/design/mockup/Scanning.dc.html`, `apps/ios/design/mockup/Upload.dc.html`, `apps/ios/design/redesign/Building.dc.html`, `apps/ios/design/redesign/Main.dc.html`, `apps/ios/design/redesign/Place.dc.html`, `apps/ios/design/redesign/PlaceDetail.dc.html`, `apps/ios/design/redesign/Places.dc.html`, `apps/ios/design/redesign/Quality.dc.html`, `apps/ios/design/redesign/Reconnecting.dc.html`, `apps/ios/design/redesign/Scanning.dc.html`, `apps/ios/design/redesign/Settings.dc.html` |
| `geodata.epa.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/ecology.py` |
| `github.com` | Package, code, model or dataset downloads and links | `apps/ios/Modules/PhoneTrain/Package.swift`, `apps/tapo-relay/player/video-stream.js`, `apps/web/src/worlds/core/catalog.ts`, `apps/worldops-bridge/local.sh`, `tools/captures/inpaint_models.py`, `tools/pipeline/experiments/minnetonka.py`, `tools/sim/scripts/stretch3.py` |
| `hazards.fema.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/us_land.py` |
| `hc-ping.com` | Operational errors and job health | `apps/api/app/observability.py` |
| `huggingface.co` | Package, code, model or dataset downloads and links | `tools/live/movers/detector.py`, `tools/pipeline/experiments/minnetonka.py` |
| `hydro.nationalmap.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/seed/data.py`, `apps/api/app/services/land_hydrography.py` |
| `js.stripe.com` | Payment setup or payment integration | `apps/home/src/checkout.js` |
| `modal.com` | Hosted runtime, batch or GPU work and job control | `apps/api/app/services/agent_money.py`, `tools/pipeline/modal_adapter.py` |
| `naipeuwest.blob.core.windows.net` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/dated_imagery.py` |
| `nominatim.openstreetmap.org` | Mapping, imagery and area requests | `apps/web/src/cesium/providers/geocoder.ts` |
| `opendatacommons.org` | Reference, protocol, license or documentation link | `apps/api/app/seed/data.py` |
| `operations.osmfoundation.org` | Mapping, imagery and area requests | `apps/api/app/seed/data.py`, `apps/web/src/api/fallback.ts` |
| `overpass-api.de` | Mapping, imagery and area requests | `apps/api/app/services/land_selection.py`, `apps/web/src/missions/osm.ts` |
| `planetarycomputer.microsoft.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/dated_imagery.py` |
| `platform.claude.com` | Reference, protocol, license or documentation link | `apps/api/app/services/agent_money.py`, `tools/agent-cloud/runner/money.py` |
| `polyhaven.com` | Fonts or public model and texture assets | `apps/web/scripts/fetch-sample-object.mjs` |
| `power.larc.nasa.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/solar.py`, `apps/api/app/research/providers/open_data.py`, `apps/web/src/features/land/surface/lenses/overviewBundle.ts` |
| `prd-tnm.s3.amazonaws.com` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/dem_3dep.py`, `apps/api/app/research/providers/archives.py`, `apps/api/app/services/usgs_topo_tiles.py` |
| `pubs.usgs.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/dated_imagery.py` |
| `pypi.org` | Package, code, model or dataset downloads and links | `tools/bench/quality.sh` |
| `registry.opendata.aws` | Reference, protocol, license or documentation link | `apps/api/app/analysis/terrain.py`, `apps/api/app/analysis/vegetation.py` |
| `repo-sam.inria.fr` | Package, code, model or dataset downloads and links | `tools/pipeline/experiments/benchmark.py` |
| `research.nvidia.com` | Reference, protocol, license or documentation link | `tools/captures/kaolin_rkpm.py` |
| `researchdata.tuwien.ac.at` | Package, code, model or dataset downloads and links | `tools/captures/nwm_import.py` |
| `rest.runpod.io` | Hosted runtime, batch or GPU work and job control | `apps/api/app/worlds/providers.py` |
| `rolldown.rs` | Reference, protocol, license or documentation link | `apps/web/vite.config.ts` |
| `sdk:APIClient` | App traffic, preview or asset delivery | `apps/ios/App/Support/PhoneHistory.swift`, `apps/ios/App/Support/PhoneReads.swift`, `apps/ios/App/Support/SceneHTTP.swift`, `apps/ios/App/Tests/SceneHTTPTests.swift`, `apps/ios/Modules/Globe/Sources/Globe/GlobeData.swift`, `apps/ios/Modules/Networking/Tests/NetworkingTests/NetworkingTests.swift` |
| `sdk:Anthropic` | Modeling and live-agent prompts, photos, tool results, alerts, land and research text | `apps/api/app/research/model.py`, `apps/api/app/research/search.py`, `apps/api/app/services/alerts.py`, `apps/api/app/services/land_selection.py`, `apps/api/app/services/planner.py`, `apps/api/app/services/vision.py` |
| `sdk:AsyncAnthropic` | Modeling and live-agent prompts, photos, tool results, alerts, land and research text | `apps/api/app/services/ask_reasoner.py`, `tools/agent-cloud/cloud.py` |
| `sdk:AsyncClient` | Configured Worlds image generation, vision and dialogue, plus HTTP service calls | `apps/api/app/worlds/characters.py`, `apps/api/app/worlds/intelligence.py`, `apps/api/app/worlds/vision.py`, `tools/agent-cloud/cloud.py` |
| `sdk:AsyncOpenAI` | Optional second modeling stage, image and text token estimates and generation | `tools/agent-cloud/cloud.py` |
| `sdk:IonClient` | Mapping, imagery and area requests | `apps/api/app/api/deps.py` |
| `sdk:LiveKit` | Room media and participant control | `apps/ios/App/RoomPublisher.swift` |
| `sdk:Modal` | Hosted runtime, batch or GPU work and job control | `apps/api/app/scripts/bench_live.py` |
| `sdk:PyJWKClient` | Hosted session keys and login verification | `apps/api/app/services/customer_auth.py`, `apps/api/app/services/identity.py` |
| `sdk:QueryClient` | Local schema, cache or test utility | `apps/web/src/admin/AdminApp.tsx`, `apps/web/src/app/providers.tsx`, `apps/web/src/dev/realSizeHarness.ts` |
| `sdk:Stripe` | Payment setup or payment integration | `apps/home/src/checkout.js` |
| `sdk:TestClient` | Local schema, cache or test utility | `apps/api/scripts/perf_routes.py` |
| `sdk:anthropic` | Modeling and live-agent prompts, photos, tool results, alerts, land and research text | `apps/api/app/research/model.py`, `apps/api/app/research/search.py`, `apps/api/app/services/alerts.py`, `apps/api/app/services/ask_reasoner.py`, `apps/api/app/services/land_selection.py`, `apps/api/app/services/planner.py`, `apps/api/app/services/vision.py`, `tools/agent-cloud/cloud.py`, `tools/agent-cloud/runner/calls.py`, `tools/agent-cloud/runner/loop.py`, `tools/agent-cloud/runner/providers.py` |
| `sdk:boto3` | Private and published assets, backups or storage benchmarks | `apps/api/app/services/db_backup.py`, `apps/api/app/storage/s3.py`, `tools/bench/upload_bench.py`, `tools/captures/attach_sidecars.py`, `tools/captures/skin_variants.py` |
| `sdk:claude_agent_sdk` | Modeling and live-agent prompts, photos, tool results, alerts, land and research text | `tools/live/agent/opus.py` |
| `sdk:livekit` | Room media and participant control | `apps/api/app/api/v1/scenes.py`, `apps/api/app/api/v1/tapo.py`, `apps/api/app/services/live_photos.py`, `tools/live/agent/room.py`, `tools/live/buildup/budget.py`, `tools/live/buildup/mesh.py`, `tools/live/buildup/places.py`, `tools/live/buildup/worker.py`, `tools/live/change/__main__.py`, `tools/live/change/worker.py`, `tools/live/draw/room.py`, `tools/live/hub/bridge.py`, `tools/live/hub/pump.py`, `tools/live/link.py`, `tools/live/refine.py`, `tools/live/register/streams.py`, `tools/live/register/verify.py`, `tools/live/scripts/prod_smoke.py`, `tools/live/vision/worker.py` |
| `sdk:livekit-client` | Room media and participant control | `apps/web/src/capture/session.ts`, `apps/web/src/scene/room.ts` |
| `sdk:modal` | Hosted runtime, batch or GPU work and job control | `apps/api/app/services/agent_machines.py`, `apps/api/app/services/build_dispatch.py`, `apps/api/app/services/mesh_repaint.py`, `tools/agent-cloud/cloud.py`, `tools/agent-cloud/runner/loop.py`, `tools/agent-cloud/runner/machine.py`, `tools/agent-cloud/runner/sandbox.py`, `tools/agent-machine/image.py`, `tools/analysis/modal_app.py`, `tools/captures/skin_variants.py`, `tools/captures/world_model_client.py`, `tools/live/agent/compute.py`, `tools/live/agent/modal_app.py`, `tools/live/draw/worldverse.py`, `tools/live/vision/bench.py`, `tools/live/vision/cold.py`, `tools/live/vision/worker.py`, `tools/pipeline/modal_adapter.py`, `tools/pipeline/providers.py` |
| `sdk:openai` | Optional second modeling stage, image and text token estimates and generation | `tools/agent-cloud/cloud.py`, `tools/agent-cloud/runner/calls.py`, `tools/agent-cloud/runner/loop.py`, `tools/agent-cloud/runner/providers.py` |
| `sdk:sentry_sdk` | Operational errors and job health | `apps/api/app/observability.py` |
| `sdk:smtplib` | Invitation, handover and deletion email | `apps/api/app/services/invite_mail.py` |
| `sdmdataaccess.sc.egov.usda.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/ecology.py`, `apps/api/app/research/providers/us_land.py`, `apps/web/src/features/land/surface/lenses/overviewBundle.ts` |
| `sentinels.copernicus.eu` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/vegetation.py` |
| `services.terrascope.be` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/seed/data.py` |
| `spacedata.copernicus.eu` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/terrain.py` |
| `techdocs.gbif.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/open_data.py`, `apps/api/app/research/providers/taxonomy.py`, `apps/web/src/features/land/surface/lenses/overviewBundle.ts` |
| `tile.googleapis.com` | Mapping, imagery and area requests | `apps/web/index.html` |
| `tile.openstreetmap.org` | Mapping, imagery and area requests | `apps/api/app/seed/data.py`, `apps/web/src/api/fallback.ts`, `apps/web/src/globe-embed/basemap.ts` |
| `tnmaccess.nationalmap.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/archives.py`, `apps/api/app/research/providers/dated_imagery.py` |
| `viewer.esa-worldcover.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/place.py` |
| `vite.dev` | Reference, protocol, license or documentation link | `apps/web/vite.config.ts` |
| `websoilsurvey.nrcs.usda.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/place.py` |
| `www.apache.org` | Reference, protocol, license or documentation link | `tools/captures/kaolin_rkpm.py` |
| `www.bing.com` | Mapping, imagery and area requests | `apps/api/app/seed/data.py`, `apps/web/src/api/fallback.ts` |
| `www.dji.com` | Reference, protocol, license or documentation link | `apps/web/src/missions/wpml.ts` |
| `www.epa.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/ecology.py` |
| `www.fema.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/us_land.py`, `apps/web/src/features/land/surface/lenses/overviewBundle.ts` |
| `www.gbif.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/open_data.py`, `apps/api/app/research/providers/taxonomy.py` |
| `www.mediawiki.org` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/research/providers/archives.py` |
| `www.opengis.net` | Local schema, cache or test utility | `apps/api/app/services/land_import.py`, `apps/web/src/missions/wpml.ts` |
| `www.openstreetmap.org` | Mapping, imagery and area requests | `apps/api/app/seed/data.py`, `apps/api/app/services/land_selection.py`, `apps/web/src/api/fallback.ts`, `apps/web/src/features/land/mappedFeature.ts` |
| `www.python.org` | Reference, protocol, license or documentation link | `apps/worldops-bridge/local.sh` |
| `www.sciencebase.gov` | Reference, protocol, license or documentation link | `apps/api/app/research/providers/archives.py`, `apps/api/app/research/providers/dated_imagery.py` |
| `www.usgs.gov` | Geographic search, imagery, terrain, coordinates or dataset reference | `apps/api/app/analysis/dem_3dep.py`, `apps/api/app/research/providers/archives.py`, `apps/api/app/research/providers/dated_imagery.py`, `apps/api/app/seed/data.py`, `apps/api/app/services/land_hydrography.py` |
| `www.w3.org` | Local schema, cache or test utility | `apps/web/src/cesium/RehearsalManager.ts`, `apps/web/src/cesium/changeOverlay.ts`, `apps/web/src/features/land/surface/LandOverlays.tsx`, `apps/web/src/landing/landing.css`, `apps/web/src/scene/pairing.ts` |
