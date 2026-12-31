INSERT INTO access_log (owner_id, scene_id, credential, method, path)
VALUES (:accounts, :scenes, 'x', 'x', 'x');
INSERT INTO accounts (id, email)
VALUES (:accounts, 'test@example.com');
INSERT INTO audit_events (account_id, actor_kind, action)
VALUES (:accounts, 'person', 'x');
INSERT INTO bundle_segments (id, bundle_id, storage_key, bytes, members, status)
VALUES (:bundle_segments, :scene_scans, 'x', 1, '{}', 'not-started');
INSERT INTO deletion_receipts (id, owner_id, subject, subject_id, requested_at, backups_clear_at)
VALUES (:deletion_receipts, :accounts, 'x', gen_random_uuid(), now(), now());
INSERT INTO agent_credits (id, owner_id, source, reference, state, created_at)
VALUES (:agent_credits, :accounts, 'plan', 'x', 'available', now());
INSERT INTO people (id, principal_id, email, created_at)
VALUES (:people, 'x', 'test@example.com', now());
INSERT INTO sites (id, slug, name, boundary, centroid, owner_id)
VALUES (:sites, 'x', 'x', ST_GeomFromText('MULTIPOLYGON(((0 0,1 0,1 1,0 0)))',4326), ST_SetSRID(ST_MakePoint(0,0),4326), :accounts);
INSERT INTO invite_deliveries (id, account_id, sender_id, address_hash, sent_at)
VALUES (:invite_deliveries, :accounts, :people, 'x', now());
INSERT INTO memberships (account_id, person_id, role, joined_at)
VALUES (:accounts, :people, 'owner', now());
INSERT INTO organization_invites (id, account_id, email, role, invited_by, token_hash, expires_at)
VALUES (:organization_invites, :accounts, 'test@example.com', 'owner', :people, 'x', now());
INSERT INTO scan_requests (id, name, email, notes, owner_id)
VALUES (:scan_requests, 'x', 'test@example.com', 'x', :accounts);
INSERT INTO usage_events (owner_id, kind, at)
VALUES (:accounts, 'x', now());
INSERT INTO camera_bookmarks (id, site_id, name, longitude, latitude, height)
VALUES (:camera_bookmarks, :sites, 'x', 1, 1, 1);
INSERT INTO captures (id, slug, name, status, kind, owner_id)
VALUES (:captures, 'x', 'x', 'awaiting-files', 'video', :accounts);
INSERT INTO site_check_targets (id, site_id, label, role, lat, lon, height, height_datum, sigma_h_m, sigma_v_m, source)
VALUES (:site_check_targets, :sites, 'x', 'check', 1, 1, 1, 'ellipsoid-wgs84', 1, 1, 'x');
INSERT INTO site_frames (site_id, lat, lon, height, height_datum, epsg, source)
VALUES (:sites, 1, 1, 1, 'ellipsoid-wgs84', 32601, 'registration');
INSERT INTO ask_runs (id, request_hash, capture_id, state, events)
VALUES ('x', 'x', :captures, 'running', '{}');
INSERT INTO capture_devices (capture_id, device_hash)
VALUES (:captures, 'x');
INSERT INTO capture_files (id, capture_id, filename, storage_key, status)
VALUES (:capture_files, :captures, 'x', 'x', 'not-started');
INSERT INTO jobs (id, capture_id, recipe, recipe_version, status)
VALUES (:jobs, :captures, 'x', 'x', 'not-started');
INSERT INTO scan_entities (id, capture_id, world_anchor, entity)
VALUES (:scan_entities, :captures, ST_MakePoint(0,0,0), '{}');
INSERT INTO epochs (id, site_id, capture_id, ordinal, observed_at, observed_at_source, footprint, platform, status, join_method)
VALUES (:epochs, :sites, :captures, 1, now(), 'captured-at', ST_GeomFromText('MULTIPOLYGON(((0 0,1 0,1 1,0 0)))',4326), 'rtk-drone', 'published', 'explicit');
INSERT INTO job_steps (id, job_id, stage_id, ordinal, impl, status)
VALUES (:job_steps, :jobs, 'x', 1, 'x', 'not-started');
INSERT INTO photo_poses (job_id, capture_id, frame_us, frame_index, first, status)
VALUES (:jobs, :captures, 1, 1, false, 'x');
INSERT INTO scenes (id, name, created_at, version, owner_id)
VALUES (:scenes, 'x', now(), 1, :accounts);
INSERT INTO assets (site_id, id, name, representation, provider, source)
VALUES (:sites, :assets, 'x', 'gaussian-splat', 'cesium-ion', '{}');
INSERT INTO artifacts (id, job_step_id, kind, storage_key)
VALUES (:artifacts, :job_steps, 'frames', 'x');
INSERT INTO agent_consents (scene_id, at, enabled, actor_kind, source)
VALUES (:scenes, now(), false, 'x', 'x');
INSERT INTO agent_steps (scene_id, action, cost_cents, data)
VALUES (:scenes, 'x', 1, '{}');
INSERT INTO alert_checks (scene_id, day, checks)
VALUES (:scenes, current_date, 1);
INSERT INTO draw_views (id, scene_id, idempotency_key, request, camera, status, stage, created_at, deadline, reserved_micros, skipped, source_sensor_ids)
VALUES (:draw_views, :scenes, gen_random_uuid(), '{}', '{}', 'x', 'x', now(), now(), 1, '{}', '{}');
INSERT INTO phone_places (device_hash, scene_id, paired)
VALUES ('x', :scenes, false);
INSERT INTO place_keys (id, owner_id, scene_id, key_hash, label, scopes, expires_at)
VALUES (:place_keys, :accounts, :scenes, 'x', 'x', '{}', now());
INSERT INTO place_pairings (id, scene_id, code_hash, expires_at)
VALUES (:place_pairings, :scenes, 'x', now());
INSERT INTO place_shares (id, scene_id, account_id, email, role)
VALUES (:place_shares, :scenes, :accounts, 'test@example.com', 'editor');
INSERT INTO scene_alerts (id, scene_id, text, created_at)
VALUES (:scene_alerts, :scenes, 'x', now());
INSERT INTO scene_elements (scene_id, id, version, created_at, data)
VALUES (:scenes, 'x', 1, now(), '{}');
INSERT INTO scene_library (scene_id, kind, key, version, data)
VALUES (:scenes, 'x', 'x', 1, '{}');
INSERT INTO scene_previews (scene_id, version, content)
VALUES (:scenes, 1, 'x');
INSERT INTO scene_sensors (id, scene_id, name, kind, simulated, retired, calibration_version, registered_at)
VALUES (:scene_sensors, :scenes, 'x', 'x', false, false, 1, now());
INSERT INTO scene_versions (scene_id, version, created_at, op, effective_at)
VALUES (:scenes, 1, now(), 'x', now());
INSERT INTO sim_scenes (scene_id)
VALUES (:scenes);
INSERT INTO support_grants (id, owner_id, scene_id, reason, expires_at)
VALUES (:support_grants, :accounts, :scenes, 'x', now());
INSERT INTO tapo_bridges (scene_id, token_hash)
VALUES (:scenes, 'x');
INSERT INTO epoch_maps (id, epoch_id, asset_id, kind, format, version, url, cell_m, level, descriptor, summary)
VALUES (:epoch_maps, :epochs, :assets, 'confidence', 'x', 1, 'x', 1, 1, '{}', '{}');
INSERT INTO agent_runs (id, scene_id, owner_id, route, status, cap_microusd, created_at)
VALUES (:agent_runs, :scenes, :accounts, 'ours', 'queued', 1, now());
INSERT INTO share_sessions (session_hash, share_id)
VALUES ('x', :place_shares);
INSERT INTO placement_attempts (sensor_id, attempts)
VALUES (:scene_sensors, '{}');
INSERT INTO scene_events (id, scene_id, time, kind, element_refs, payload, version)
VALUES (:scene_events, :scenes, now(), 'x', '{}', '{}', 1);
INSERT INTO scene_scans (id, scene_id, started_at, capture_id)
VALUES (:scene_scans, :scenes, now(), :captures);
INSERT INTO sensor_calibrations (sensor_id, version, created_at, data)
VALUES (:scene_sensors, 1, now(), '{}');
INSERT INTO sensor_presence (sensor_id, started_at, ended_at)
VALUES (:scene_sensors, now(), now());
INSERT INTO agent_charges (id, scene_id, at, kind, provider, units, reserved_microusd, state)
VALUES (:agent_charges, :scenes, now(), 'model', 'x', '{}', 1, 'reserved');
INSERT INTO scene_scans (id, scene_id, started_at) VALUES (:other_scan, :scenes, now());
INSERT INTO place_links (id, scene_id, a_scan_id, b_scan_id, kind, transform, sigma_m, sigma_deg, created_at)
VALUES (:place_links, :scenes, :scene_scans, :other_scan, 'vision', '{}', 1, 1, now());
INSERT INTO scene_nudges (id, scene_id, scene_group, anchor_scan_id, pose, sigma_m, sigma_deg, batch_id, created_at)
VALUES (:scene_nudges, :scenes, gen_random_uuid(), :scene_scans, '{}', 1, 1, gen_random_uuid(), now());
INSERT INTO scene_placements (id, scene_id, batch_id, scan_id, reason, before, after, created_at)
VALUES (:scene_placements, :scenes, gen_random_uuid(), :scene_scans, 'x', '{}', '{}', now());
INSERT INTO signin_links(principal_id,person_id,subject,hosted) VALUES('test',:people,'test',true);
INSERT INTO signin_sessions VALUES('test','test',now(),now(),'primary');
INSERT INTO signin_policy(account_id) VALUES(:accounts);
INSERT INTO signin_recovery VALUES('test');
INSERT INTO signin_removed(account_id,person_id) VALUES(:accounts,:people);
INSERT INTO staff VALUES(:people,'support');
INSERT INTO consents(id,person_id,document,version,surface,at) VALUES(:consents,:people,'Recording','1','web',now());
INSERT INTO agent_permissions VALUES(:scenes,'modeling',:consents);
INSERT INTO run_permissions VALUES(:agent_runs,:consents);
INSERT INTO data_exports(id,person_id,account_id,state,created_at,parts)
VALUES(:data_exports,:people,:accounts,'Preparing',now(),'{}');
INSERT INTO account_erasures(account_id,person_id,subject,requested_at) VALUES(:accounts,:people,'test',now());
INSERT INTO deletion_notices(email,event,at) VALUES('test@example.com','requested',now());
INSERT INTO expired_principals VALUES('test',now());
