"""Scoring-only counterfactuals. Keep all local coordinates and offsets here."""

from collections import Counter, defaultdict
from itertools import product

import cv2
import numpy as np
from scipy.spatial import cKDTree

import score
import tum
from optics import keyview

SIZE = 0.16
# Minimum level FlightGuard translation envelope, over all yaw angles.
# A second check uses the larger recovery footprint.
RADIUS = np.hypot(0.14, 0.14)
HULL = np.array([RADIUS, 0.06, RADIUS]) + 0.08
RECOVERY = np.full(3, np.linalg.norm([0.14, 0.06, 0.14]) + 0.08)
CAUSES = (
    "drift",
    "thin",
    "moved",
    "edge_mix",
    "pair_depth",
    "corner",
    "dark",
    "ambiguous_return",
    "unexplained",
)
BANDS = ("under15", "15_25", "25_40", "over40")


def quant(a, factor=1):
    if not len(a):
        return []
    return (np.quantile(a, score.LEVELS) * factor).round(3).tolist()


def comparisons(raw, original, alternate, mask):
    limit = raw[:, 0]
    est = raw[:, 1:4]
    p, q, ok = original
    mask = mask & ok
    err = np.linalg.norm(est - p, axis=1)
    excess = np.maximum(0, err - limit)
    result = {
        "scored": int(mask.sum()),
        "over": int((mask & (err > limit)).sum()),
        "over_pct": round(float(100 * (mask & (err > limit)).sum() / mask.sum()), 3)
        if mask.any()
        else None,
        "error_cm": quant(err[mask], 100),
        "limit_cm": quant(limit[mask], 100),
        "ratio_pct": quant(err[mask] / limit[mask], 100),
        "excess_cm": quant(excess[mask & (excess > 0)], 100),
    }
    if alternate is None:
        return result
    r, s, good = alternate
    both = mask & good
    old = excess[both]
    other = np.linalg.norm(est[both] - r[both], axis=1)
    new = np.maximum(other - limit[both], 0)
    # Actual change in the scalar bound violation. A difference of
    # the same size orthogonal to the residual need not explain any of it.
    delta = np.linalg.norm(p[both] - r[both], axis=1)
    removed = np.maximum(old - new, 0)
    result["paired"] = {
        "scored": len(old),
        "missing": int(mask.sum() - len(old)),
        "phone_over": int(sum(old > 0)),
        "refined_over": int(sum(new > 0)),
        "resolved": int(sum((old > 0) & (new == 0))),
        "persisted": int(sum((old > 0) & (new > 0))),
        "introduced": int(sum((old == 0) & (new > 0))),
        "missing_phone_over": int(sum(mask & ~good & (excess > 0))),
        "phone_cm": quant(err[both], 100),
        "refined_cm": quant(other, 100),
        "refined_ratio_pct": quant(other / limit[both], 100),
        "reference_cm": quant(delta, 100),
        "reference_deg": quant(np.degrees((q[both].inv() * s[both]).magnitude()))
        if len(old)
        else [],
        "reference_on_excess_cm": quant(delta[old > 0], 100),
        "phone_excess_cm": round(float(old.sum() * 100), 3),
        "refined_excess_cm": round(float(new.sum() * 100), 3),
        "removed_cm": round(float(removed.sum() * 100), 3),
        "added_cm": round(float(np.maximum(new - old, 0).sum() * 100), 3),
        "removed_pct": round(float(100 * removed.sum() / old.sum()), 3)
        if old.sum()
        else None,
        "upper_pct": round(float(100 * np.minimum(old, delta).sum() / old.sum()), 3)
        if old.sum()
        else None,
    }
    return result


def position(rec, mono, raw):
    keys = np.stack([np.frombuffer(k, "<f8", 4) for k in rec.keys[mono]])
    ids = rec.sample
    locked = np.isfinite(raw[:, 0])
    results = {}
    for arrival in (False, True):
        proxy = rec.arrival if arrival else rec.pose
        original = getattr(rec, "phone_arrival" if arrival else "phone_pose", proxy)
        original = tuple(a[ids] for a in original)
        alt = tuple(a[ids] for a in proxy) if getattr(rec, "refined", False) else None
        times = rec.times[ids] + (tum.LAG if arrival else 0)
        last = np.searchsorted(keys[:, 0], times, side="right") - 1
        age = times - keys[last, 0]
        if np.any(last < 0):
            raise ValueError("no preceding scan")
        gap = cKDTree(keys[:, 1:]).query(original[0])[0]

        def group(values, edges, labels, original=original, alt=alt):
            bucket = np.searchsorted(edges, values, side="right")
            return {
                label: comparisons(raw, original, alt, locked & (bucket == i))
                for i, label in enumerate(labels)
            }

        results["arrival" if arrival else "exposure"] = {
            "all": comparisons(raw, original, alt, locked),
            "age_s": group(
                age, [1, 3, 10, 30], ["under1", "1_3", "3_10", "10_30", "over30"]
            ),
            "nearest_cm": group(
                gap,
                [0.25, 0.5, 1, 2],
                ["under25", "25_50", "50_100", "100_200", "over200"],
            ),
        }
    return results


def local_hull(free, side=HULL):
    """Union of complete minimal voxel boxes, allowing continuous translation."""
    span = np.ceil(2 * side / SIZE).astype(int)
    if len(free) < np.prod(span):
        return set()
    shifts = list(product(*(range(x) for x in span)))
    # Sparse erosion then dilation. Unknown space cannot be used.
    bases = set(free)
    for x, y, z in reversed(shifts):
        bases = {(i, j, k) for i, j, k in bases if (i + x, j + y, k + z) in free}
        if not bases:
            break
    return {(i + x, j + y, k + z) for i, j, k in bases for x, y, z in shifts}


def core(z, dirs, p, q):
    sel = np.flatnonzero(z > 0)
    xyz = p + q.apply(dirs[sel]) * (z[sel, None] / 5000.0)
    idx = np.floor(xyz / SIZE)
    keep = (abs(xyz - (idx + 0.5) * SIZE) < 0.06).all(1)
    return score.cell_id(idx[keep]), sel[keep], xyz[keep]


def by_exposure(rec, pose, dirs):
    p, q, ok = pose
    times = getattr(rec, "all_depth", None)
    if times is None:
        times = tum.cadence(rec.times)[::2]
    for i in times:
        if ok[i]:
            yield i, core(rec.truth[0, i], dirs, p[i], q[i])


def solid_set(rec, pose, dirs):
    surfaces, seen = set(), set()
    for _, (codes, _, _) in by_exposure(rec, pose, dirs):
        votes = set(np.unique(codes).tolist())
        surfaces.update(votes & seen)
        seen.update(votes)
    return surfaces


def evidence(rec, pose, dirs, targets):
    hits = defaultdict(dict)
    if not targets:
        return hits
    wanted = np.array(sorted(targets))
    for i, (codes, ix, xyz) in by_exposure(rec, pose, dirs):
        for j in np.flatnonzero(np.isin(codes, wanted)):
            hits[codes[j]].setdefault(i, []).append((ix[j], xyz[j]))
    return hits


def edge_maps(z):
    # Separate missing support from a measured discontinuity.
    valid = z > 0
    hi = cv2.dilate(z, np.ones((3, 3), "u1"))
    lo = cv2.erode(np.where(valid, z, np.float32(1000)), np.ones((3, 3), "u1"))
    edge = valid & (hi - lo > np.maximum(0.10, 0.05 * lo))

    def distance(mask):
        if not mask.any():
            return np.full(mask.shape, np.inf)
        return cv2.distanceTransform(
            (~mask).astype("u1"), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )

    near = cv2.erode(np.where(valid, z, np.float32(1000)), np.ones((7, 7), "u1"))
    far = cv2.dilate(z, np.ones((7, 7), "u1"))
    return (
        distance(edge),
        distance(~valid),
        valid & (near < z - 0.10) & (far > z + 0.10),
    )


def project(points, origin, rotation, lens, shape):
    local = (points - origin) @ rotation
    h, w = shape
    xy = np.floor(
        (local[:, :2] / np.maximum(0.001, local[:, 2:]) * lens[:2] + lens[2:]) * [w, h]
    ).astype(int)
    x, y = xy.T
    ok = (local[:, 2] > 0) & (x >= 0) & (x < w) & (y >= 0) & (y < h)
    return x, y, local[:, 2], ok


def temporal_change(rec, pose, lens, hit, representative, opened):
    # Require two views of a patch in each state, close to the same
    # camera pose. This is a scene-change signature, not object identity.
    p, q, ok = pose
    first = min(hit)
    if rec.times[first] <= opened or len(hit) < 2:
        return False
    ids = np.flatnonzero(
        ok
        & (np.linalg.norm(p - p[first], axis=1) < 0.12)
        & (rec.times >= opened)
        & (rec.times <= rec.times[first] + 1.0)
    )
    if len(ids) < 4:
        return False
    ids = ids[(q[first].inv() * q[ids]).magnitude() < np.radians(10)]
    fg = bg = 0
    for i in ids:
        x, y, z, in_view = project(
            representative[None], p[i], (q[i] * tum.FLIP).as_matrix(), lens, (36, 64)
        )
        if not in_view[0] or not (0 < x[0] < 63 and 0 < y[0] < 35):
            continue
        grid = rec.truth[0, i].reshape(36, 64)
        patch = grid[y[0] - 1 : y[0] + 2, x[0] - 1 : x[0] + 2] / 5000.0
        if i in hit and (abs(patch - z[0]) < 0.07).sum() >= 6:
            fg += 1
        if rec.times[i] < rec.times[first] - 0.15 and (patch > z[0] + 0.18).sum() >= 6:
            bg += 1
    return fg >= 2 and bg >= 2


def classify(features):
    flags = {
        "drift": features["shifted"] >= 2 and features["retained"] == 0,
        "thin": features["thin_views"] >= 2,
        "moved": features["change"],
        "edge_mix": features["mixed"],
        "pair_depth": features["pair_over"],
        "corner": features["outside"] and features["miss"] >= 0.03,
        "dark": features["dark_views"] >= 2,
        "ambiguous_return": features["through"] >= 2 and features["hole"] >= 1,
    }
    return next((k for k in CAUSES[:-1] if flags[k]), "unexplained"), flags


def ray_geometry(center, origin, ray, points):
    length = np.linalg.norm(ray, axis=1)
    unit = ray / length[:, None]
    offset = center - origin
    along = unit @ offset
    # First intersection with a face beyond the centre crossing.
    with np.errstate(divide="ignore", invalid="ignore"):
        exit_at = np.min(
            np.where(unit == 0, np.inf, (offset + np.sign(unit) * SIZE / 2) / unit),
            axis=1,
        )
    # Compute in small chunks for a repeatedly observed surface.
    miss = np.full(len(ray), np.inf)
    for start in range(0, len(points), 64):
        delta = points[start : start + 64] - origin
        site = np.clip(unit @ delta.T, 0, length[:, None])
        dist = np.linalg.norm(
            delta[None, :, :] - site[:, :, None] * unit[:, None, :], axis=2
        )
        miss = np.minimum(miss, dist.min(1))
    return length, along, length - exit_at, miss


def hit_features(rec, view_hits):
    thin = dark = 0
    for i, values in view_hits.items():
        cols = np.array([j for j, _ in values])
        if hasattr(rec, "labels"):
            narrow = np.any(rec.labels[i, cols] == 3)
            levels = rec.luma[i, cols]
        else:
            x, y = tum.grid_xy(False)
            levels = rec.raw[i, y[cols], x[cols]]
            grid = rec.truth[0, i].reshape(36, 64) / 5000.0
            # Kinect has no semantic labels. Require farther support on
            # both sides within the same 15 cm total width as the phone.
            f = tum.lens(rec.seq, False)[:2] * [64, 36]
            narrow = False
            for j in cols:
                v, u = divmod(j, 64)
                z = grid[v, u]
                for a, b, fx in ((1, 0, f[0]), (0, 1, f[1])):
                    for step in range(1, int(0.075 * fx / z) + 1):
                        if not (
                            step * a <= u < 64 - step * a
                            and step * b <= v < 36 - step * b
                        ):
                            break
                        if (
                            min(
                                grid[v - step * b, u - step * a],
                                grid[v + step * b, u + step * a],
                            )
                            > z + 0.10
                        ):
                            narrow = True
        thin += int(narrow)
        dark += int(np.median(levels) < 32)
    return thin, dark


class CellAudit:
    """One per split. Never passed to the tracker, nor written to disk."""

    def __init__(self, rec, reference):
        self.rec = rec
        self.phone = getattr(rec, "phone_pose", rec.pose)
        self.paired = getattr(rec, "refined", False)
        self.private = hasattr(rec, "directions")
        self.dirs = rec.directions if self.private else score.rays(rec.seq, False)
        self.lens = rec.flight if self.private else tum.lens(rec.seq, False)
        self.ref = reference
        self.base = solid_set(rec, self.phone, self.dirs) if self.paired else reference
        self.targets = self.base | reference
        self.cache = {}
        self.maps = {}

    def scan(self, mono):
        rec = self.rec
        self.mono = mono
        self.keys = [keyview(k) for k in rec.keys[mono]]
        self.times = [float(np.frombuffer(k, "<f8", 1)[0]) for k in rec.keys[mono]]
        self.index = {t: i for i, t in enumerate(self.times)}
        self.origins = np.array([k[0] for k in self.keys])
        self.cal = rec.intrinsics(True)[1]

    def opening(self, center, points, view, votes):
        rec = self.rec
        stamp, _, ids = view
        k = self.index[stamp]
        p, q, _, z = self.keys[k]
        y, x = np.divmod(ids, 640)
        zray = z[y, x]
        uv = ((np.c_[x + 0.5, y + 0.5] / [640, 480]) - self.cal[2:]) / self.cal[:2]
        rays = q.apply(np.c_[uv, np.ones(len(ids))]) * zray[:, None]
        length, along, past, miss = ray_geometry(center, p, rays, points)
        angle = np.degrees(np.arctan(np.linalg.norm(uv, axis=1)))
        # Use the ray passing closest to any disputed return. Report the
        # within-view extrema too, rather than treating copies as new cells.
        chosen = miss.argmin()
        ref = rec.sensor[k] if self.private else keyview(rec.keys[False][k])[3]
        if k not in self.maps:
            self.maps[k] = edge_maps(ref)
        edge, hole, mixed = self.maps[k]
        if self.private:
            h, w = ref.shape
            # Exact nearest-neighbour indices of the phone sidecar.
            src = cv2.resize(
                np.arange(h * w, dtype="f").reshape(h, w),
                (640, 360),
                interpolation=cv2.INTER_NEAREST_EXACT,
            )
            inside = (y >= 60) & (y < 420)
            if not inside.all() and not self.mono:
                raise ValueError("depth in letterbox")
            sy, sx = np.divmod(src[np.clip(y - 60, 0, 359), x].astype(int), w)
        else:
            sx, sy = x, y
        if self.private and not self.mono and not np.array_equal(ref[sy, sx], zray):
            raise ValueError("confidence provenance")
        fx = self.lens[0] * ref.shape[1]
        edge_px = edge[sy, sx]
        measured = ref[sy, sx]
        if self.private:
            edge_px[~inside] = np.inf
            measured[~inside] = 0
        agree = through = hole_count = occluded = 0
        site = np.median(points, axis=0)
        for time, _, _ in votes:
            j = self.index[time]
            a, r, _, grid = keyview(rec.keys[False][j])
            # Project into the actual sensor pose even for drifted TUM pairs.
            x1, y1, zz, inside = project(
                site[None], a, r.as_matrix(), self.cal, grid.shape
            )
            if not inside[0]:
                continue
            d = grid[y1[0], x1[0]]
            if d <= 0:
                hole_count += 1
            elif abs(zz[0] - d) <= 0.05:
                agree += 1
            elif d > zz[0]:
                through += 1
            else:
                occluded += 1

        def finite(x):
            return float(x) if np.isfinite(x) else None

        metrics = {
            "release_rays": len(ids),
            "range_cm": 100 * length[chosen],
            "cell_range_cm": 100 * along[chosen],
            "off_axis_deg": angle[chosen],
            "elevation_deg": np.degrees(
                np.arcsin(np.clip(rays[chosen, 1] / length[chosen], -1, 1))
            ),
            "miss_cm": 100 * miss.min(),
            "past_exit_cm": 100 * past[chosen],
            "minimum_past_exit_cm": 100 * past.min(),
            "maximum_past_exit_cm": 100 * past.max(),
            "edge_px": finite(edge_px[chosen]),
            "nearest_edge_px": finite(edge_px.min()),
            "edge_at_cell_cm": finite(100 * edge_px[chosen] * along[chosen] / fx),
            "hole_px": finite(hole[sy, sx][chosen]),
            "agree_views": agree,
            "occluded_views": occluded,
            "background_views": through,
            "hole_views": hole_count,
        }
        source = (k,)
        if self.mono:
            other = rec.partners[k].ravel()[ids].astype(int)
            if np.any(other < 0) or np.any(other == k):
                raise ValueError("missing triangulation source")
            # Only use this tuple to count shared evidence locally. In
            # particular, rays from opposite ends can share the same pair.
            source = tuple(sorted((k, int(other[chosen]))))
            gap = np.linalg.norm(self.origins[other] - p, axis=1)
            metrics.update(
                pair_baseline_cm=100 * gap[chosen],
                pair_delta_s=abs(stamp - self.times[other[chosen]]),
                pair_count=len(np.unique(other)),
                pair_signed_s=self.times[other[chosen]] - stamp,
            )
        features = {
            "through": through,
            "hole": hole_count,
            "miss": miss.min(),
            "mixed": not self.mono and bool(np.any((edge_px <= 2) & mixed[sy, sx])),
            "pair_over": self.mono
            and bool(
                np.any(
                    (measured > 0) & (measured + 0.10 < zray) & (measured * 1.1 < zray)
                )
            ),
        }
        return metrics, features, source

    def describe(self, cell, hits, other, trace, alternate):
        code = int(score.cell_id(cell)[0])
        votes = trace["votes"][code]
        (view,) = [row for row in votes if row[1]]
        stamp = view[0]
        center = (np.array(cell) + 0.5) * SIZE
        points = np.array([point for group in hits.values() for _, point in group])
        site = np.median(points, axis=0)
        metrics, features, source = self.opening(center, points, view, votes)
        pose = self.rec.pose if alternate else self.phone
        times = self.rec.times[sorted(hits)]
        later = times[times > stamp]
        metrics.update(
            views=len(votes),
            rays=sum(len(row[2]) for row in votes),
            solid_exposures=len(hits),
            later_solid_exposures=len(later),
            first_signed_s=times[0] - stamp,
            first_later_s=later[0] - stamp if len(later) else None,
            second_later_s=later[1] - stamp if len(later) > 1 else None,
            center_offset_cm=100 * np.median(np.linalg.norm(points - center, axis=1)),
            inside_cm=100 * np.max(0.08 - np.max(abs(points - center), axis=1)),
        )
        shifted = shared = 0
        displacements = []
        if self.paired and not alternate:
            p, q, ok = self.rec.pose
            for i, items in hits.items():
                if not ok[i]:
                    continue
                shared += 1
                idx = np.array([col for col, _ in items])
                change = p[i] + q[i].apply(self.dirs[idx]) * (
                    self.rec.truth[0, i, idx, None] / 5000
                )
                disp = np.linalg.norm(
                    change - np.array([point for _, point in items]), axis=1
                )
                displacements.extend(disp)
                if (np.max(abs(change - center), axis=1) > 0.08).all() and np.median(
                    disp
                ) >= 0.03:
                    shifted += 1
            metrics.update(
                common_solid_exposures=shared,
                shifted_exposures=shifted,
                reprojection_shift_cm=100 * np.median(displacements)
                if displacements
                else None,
            )
        thin, dark = hit_features(self.rec, hits)
        features.update(
            thin_views=thin,
            dark_views=dark,
            shifted=shifted,
            retained=len(other),
            outside=np.min(np.linalg.norm(points - center, axis=1)) > 0.04,
            change=temporal_change(self.rec, pose, self.lens, hits, site, stamp),
        )
        cause, flags = classify(features)
        return metrics, cause, flags, stamp, shared, source

    def summarize(self, bad, hits, other, trace, alternate, known, hull):
        summary = {
            "count": len(bad),
            "near": 0,
            "far": 0,
            "no_known_solid": 0,
            "hull": 0,
            "far_hull": 0,
            "later_two": 0,
            "only_earlier": 0,
            "opened_in_prefix": 0,
            "opened_in_blocks": 0,
            "reopened": 0,
            "single_view": 0,
            "edge_within_two": 0,
            "near_hole": 0,
            "no_projected_agreement": 0,
            "confidence_2_rays": 0,
            "later_partner": 0,
            "behind": 0,
            "confidence_2": 0,
            "confidence_unavailable": 0,
            "stereo_baseline": dict.fromkeys(BANDS, 0),
            "cause": dict.fromkeys(CAUSES, 0),
            "far_cause": dict.fromkeys(CAUSES, 0),
            "hull_cause": dict.fromkeys(CAUSES, 0),
            "fits": dict.fromkeys(CAUSES[:-1], 0),
            "still_wrong": 0,
            "cleared_on_common": 0,
            "insufficient_common": 0,
            "refined_only": 0,
        }
        sources = Counter()
        by_metric = defaultdict(list)
        for cell, code in bad.items():
            m, cause, flags, t, shared, source = self.describe(
                cell, hits[code], other.get(code, {}), trace, alternate
            )
            sources[source] += 1
            summary["cause"][cause] += 1
            for name, v in flags.items():
                summary["fits"][name] += int(v)
            if self.paired:
                if code in other and len(other[code]) >= 2:
                    summary["still_wrong"] += 1
                elif alternate:
                    summary["refined_only"] += 1
                elif shared >= 2:
                    summary["cleared_on_common"] += 1
                else:
                    summary["insufficient_common"] += 1
            if known is None:
                summary["no_known_solid"] += 1
                far = True
            else:
                distance = known.query(cell, p=np.inf)[0]
                m["nearest_known_cells"] = distance
                far = distance > 1
            summary["far" if far else "near"] += 1
            summary["hull"] += int(cell in hull)
            summary["far_hull"] += int(far and cell in hull)
            summary["hull_cause"][cause] += int(cell in hull)
            summary["far_cause"][cause] += int(far)
            summary["opened_in_prefix" if t < 3 else "opened_in_blocks"] += 1
            summary["reopened"] += int(
                len(trace["votes"][code]) >= 3 and trace["votes"][code][2][1]
            )
            summary["later_two"] += int(m["later_solid_exposures"] >= 2)
            summary["only_earlier"] += int(m["later_solid_exposures"] == 0)
            summary["behind"] += int(m["past_exit_cm"] > 0)
            summary["single_view"] += int(m["views"] == 1)
            summary["edge_within_two"] += int(
                m["nearest_edge_px"] is not None and m["nearest_edge_px"] <= 2
            )
            summary["near_hole"] += int(m["hole_px"] is not None and m["hole_px"] <= 2)
            summary["no_projected_agreement"] += int(m["agree_views"] == 0)
            if self.private and not self.mono:
                summary["confidence_2_rays"] += m["release_rays"]
            if self.mono:
                summary["later_partner"] += int(m["pair_signed_s"] > 0)
                band = np.searchsorted(
                    [15, 25, 40], m["pair_baseline_cm"], side="right"
                )
                summary["stereo_baseline"][BANDS[band]] += 1
            summary[
                "confidence_2"
                if self.private and not self.mono
                else "confidence_unavailable"
            ] += 1
            for name, value in m.items():
                if value is not None:
                    by_metric[name].append(value)
        summary["opening_sources"] = len(sources)
        summary["cells_per_source"] = quant(list(sources.values()))
        summary["quantiles"] = {
            name: quant(values) for name, values in by_metric.items()
        }
        summary["samples"] = {name: len(values) for name, values in by_metric.items()}
        return summary

    def scan_summary(self, mono, initial, trace):
        self.scan(mono)
        codes = score.cell_id(list(initial))
        targets = {
            cell: int(code)
            for cell, code in zip(initial, codes, strict=True)
            if code in self.targets
        }
        base = {cell: c for cell, c in targets.items() if c in self.base}
        alt = {cell: c for cell, c in targets.items() if c in self.ref}
        hits = evidence(self.rec, self.phone, self.dirs, set(targets.values()))
        other = (
            evidence(self.rec, self.rec.pose, self.dirs, set(targets.values()))
            if self.paired
            else {}
        )
        blocked = trace["blocked"]
        known = cKDTree(list(blocked)) if blocked else None
        hull = local_hull(initial)
        recovery = local_hull(initial, RECOVERY)
        # Offline price of a one-voxel buffer. No change to actual votes.
        buffered = initial
        if known is not None and initial:
            cells = list(initial)
            distances = known.query(cells, p=np.inf)[0]
            buffered = {k for k, d in zip(cells, distances, strict=True) if d > 1}
        result = {
            "buffer_cost": len(initial) - len(buffered),
            "buffer_hull": len(local_hull(buffered)),
            "free": len(initial),
            "two_view_cost": int(sum(trace["support"][code] == 1 for code in codes)),
            "known": len(blocked),
            "hull": len(hull),
            "original": self.summarize(base, hits, other, trace, False, known, hull),
        }
        result["original"]["recovery_hull"] = len(base.keys() & recovery)
        if self.paired:
            result["refined"] = self.summarize(
                alt, other, hits, trace, True, known, hull
            )
            result["refined"]["recovery_hull"] = len(alt.keys() & recovery)
        return result

    def measure(self, mono, out, trace):
        raw, _, free, _ = out
        initial = set(map(tuple, free[free[:, 3] > 0, :3]))
        if mono not in self.cache:
            self.cache[mono] = initial, self.scan_summary(mono, initial, trace)
        saved, summary = self.cache[mono]
        if saved != initial:
            raise ValueError("non-repeatable scan")
        flight = set(score.cell_id(free[free[:, 3] == 0, :3]))
        return {
            "scan": summary,
            "flight_only_wrong": len(flight & self.base),
            "flight_only_reference_wrong": len(flight & self.ref),
            "position": position(self.rec, mono, raw),
        }
