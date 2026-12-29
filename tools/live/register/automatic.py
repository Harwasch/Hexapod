"""Camera localization against the place's metric T2 phone keyframes."""

from dataclasses import dataclass

import cv2
import numpy as np
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from scipy.special import bdtrc  # type: ignore[import-untyped]

from buildup.geometry import Frame
from register.adjust import bundle, camera_matrix, linearize, project
from register.diagnostics import record
from register.diagnostics import support as record_support
from register.markers import CODES
from register.mesh import axes
from register.solve import errors, gray, interior, lift
from register.surface import Patches, reliable, tangents
from register.xfeat import WideXFeat, XFeat, mutual

# Rectified C210 prior shared with sim/tapo. Also try square-pixel lenses.
SIZE = (640, 360)
FX, FY = np.array(SIZE) / (2 * np.tan(np.deg2rad([83.0, 45.0]) / 2))


def preview(image: np.ndarray) -> np.ndarray:
    """Preserve the sensor aspect ratio, including portrait browser captures."""
    h, w = image.shape[:2]
    scale = 640 / max(w, h)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA) if size != (w, h) else image


def lens(fx: float, fy: float, size: tuple[int, int]) -> np.ndarray:
    return np.array([[fx, 0, (size[0] - 1) / 2], [0, fy, (size[1] - 1) / 2], [0, 0, 1.0]])


def allowed_pixels(luma: np.ndarray) -> np.ndarray | None:
    """Exclude verification markers and their borders from all matching."""
    corners, _, _ = cv2.aruco.ArucoDetector(CODES).detectMarkers(luma)
    if not corners:
        return None
    mask = np.full_like(luma, 255)
    for quad in corners:
        cv2.fillConvexPoly(mask, quad.astype(np.int32), 0)
    return cv2.erode(mask, np.ones((21, 21), np.uint8))


def camera_mask(luma: np.ndarray, tapo: bool) -> np.ndarray | None:
    allowed = allowed_pixels(luma)
    if not tapo:
        return allowed
    if allowed is None:
        allowed = np.full_like(luma, 255)
    # The timestamp changes even on a stationary scene. Include a margin for patch search.
    h, w = luma.shape
    band = round(h * 0.12)
    allowed[:band, : round(w * 0.38)] = 0
    allowed[-band:, : round(w * 0.16)] = 0
    return allowed


def significant(xyz: np.ndarray, xy: np.ndarray, mask: np.ndarray, area: int) -> bool:
    """Screen accidental support under an independent uniform clutter model.

    Count a location only once in either domain. Charge six matches to fitting
    11 parameters, allow clutter concentrated in the minimum 4% hull, then
    correct for up to a million hypotheses. This screen alone cannot rule out
    repeated structure. Keep the independent patch and geometry checks.
    """
    if mask.sum() < 16:
        return False
    cells = len(np.unique(np.floor(xy[mask] / 8), axis=0))
    landmarks = len(np.unique(np.floor(xyz[mask] / 0.04), axis=0))
    independent = min(cells, landmarks)
    probability = min(1.0, np.pi * 2**2 / (0.04 * area))
    tail = bdtrc(independent - 7, len(mask) - 6, probability) * 1e6 if independent >= 16 else 1
    accepted = independent >= 16 and bool(tail < 1e-6)
    record(
        "count",
        groups=independent,
        minimum=16,
        success=int(accepted),
        score=-np.log10(max(1e-300, tail)),
    )
    return accepted


@dataclass(frozen=True)
class Strategy:
    tapo: bool = False
    chance: bool = False
    pool: bool = False
    learned: XFeat | None = None
    lens_prior: bool = False
    visits: tuple[int, ...] = ()


def constrained_seed(
    xyz: np.ndarray, uv: np.ndarray, k: np.ndarray, p: np.ndarray, area: int
) -> np.ndarray | None:
    """RANSAC already holds K and distortion fixed. Grow weak support before freeing them."""
    for radius in (6, 4):
        keep = np.linalg.norm(project(xyz, p, k) - uv, axis=1) < radius
        if keep.sum() < 12:
            record("refineCount", radius=radius, inliers=int(keep.sum()), matches=len(keep))
            return None
        hull = cv2.contourArea(cv2.convexHull(uv[keep].astype(np.float32)))
        if (
            keep.sum() >= 16
            and hull >= 0.04 * area
            and np.linalg.eigvalsh(np.cov(xyz[keep].T))[0] >= 0.0025
        ):
            return p
        if radius == 4:
            gate = "count" if keep.sum() < 16 else "coverage" if hull < 0.04 * area else "spread"
            record_support(gate, xyz, uv, keep, area, radius=radius, success=0)
            return None
        # A small patch cannot constrain focal length versus distance. Try
        # pose only, with the other photos, at the rectified lens seed.
        ok, r, t = cv2.solvePnP(xyz[keep], uv[keep], k, None, p[:3].copy(), p[3:6].copy(), True)
        if not ok:
            record("refined", success=0)
            return None
        p = np.r_[r.ravel(), t.ravel(), np.zeros(5)]
    return None


def visit_agreement(visits: tuple[int, ...], group: np.ndarray, mask: np.ndarray) -> bool:
    """If two visits supply substantial patches, require two to corroborate."""
    if len(set(visits)) < 2:
        return True
    ids = np.asarray(visits)[group]
    possible = int((np.bincount(ids) >= 16).sum())
    confirmed = int((np.bincount(ids[mask]) >= 16).sum())
    accepted = confirmed >= min(2, possible)
    record("agreement", groups=confirmed, minimum=min(2, possible), success=int(accepted))
    return accepted


def pooled(groups: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray] | None:
    """Additional joint RANSAC seed. Do not double-count repeated burst points."""
    if len(groups) < 2:
        return None
    xyz, xy = (np.concatenate(items) for items in zip(*groups, strict=True))
    _, indices = np.unique(np.floor(xy / 3), axis=0, return_index=True)
    if len(indices) < 16 or np.all(indices < len(groups[0][0])):
        return None
    return xyz[indices], xy[indices]


def sift(luma: np.ndarray, mask: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    detector = cv2.SIFT.create(nfeatures=1800, contrastThreshold=0.018)
    keys, desc = detector.detectAndCompute(luma, mask)
    return np.array([p.pt for p in keys]), desc


def features(rgb: np.ndarray, tapo: bool = False) -> tuple[np.ndarray, np.ndarray]:
    luma = gray(rgb) if rgb.ndim == 3 else rgb
    return sift(luma, camera_mask(luma, tapo))


@dataclass
class View:
    xyz: np.ndarray
    descriptors: np.ndarray
    patches: Patches | None = None
    # Optional one-to-one assignments from the offline LightGlue experiment.
    paired: np.ndarray | None = None


def compact(descriptors: np.ndarray) -> np.ndarray:
    """OpenCV SIFT bins are byte-valued floats. Keep unusual outputs exactly."""
    packed = descriptors.astype(np.uint8)
    return packed if np.array_equal(packed, descriptors) else descriptors


class ScanSift:
    """Share one SIFT extraction between standard and native-depth views."""

    def __init__(self) -> None:
        self.points: tuple[np.ndarray, np.ndarray] | None = None

    def select(self, luma: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if self.points is None:
            xy, desc = sift(luma, None)
            self.points = (xy, compact(desc) if len(xy) else np.empty((0, 128), np.uint8))
        xy, desc = self.points
        if not len(xy):
            return xy, desc
        # OpenCV filters the detected SIFT keypoints at the nearest mask pixel.
        x, y = (xy.astype(np.float32) + 0.5).astype(int).T
        keep = mask[y, x] != 0
        return xy[keep], desc[keep].astype(np.float32, copy=False)


def reference(
    frame: Frame,
    *,
    fixed: bool = True,
    learned: XFeat | None = None,
    robust_depth: bool = False,
    cached: ScanSift | None = None,
) -> View | None:
    h, w = frame.rgb.shape[:2]
    depth = cv2.resize(
        frame.depth.astype(np.float32) * 0.001, (w, h), interpolation=cv2.INTER_NEAREST_EXACT
    )
    fx, fy, cx, cy = frame.k * [w, h, w, h]
    k = np.array([[fx, 0, cx - 0.5], [0, fy, cy - 0.5], [0, 0, 1]])
    luma = gray(frame.rgb)
    mask = interior(depth)
    if robust_depth:
        mask &= cv2.resize(reliable(frame.depth), (w, h), interpolation=cv2.INTER_NEAREST_EXACT)
    allowed = allowed_pixels(luma)
    if allowed is not None:
        mask &= allowed
    if isinstance(learned, WideXFeat):
        xy, desc = learned.phone(luma, mask)
    else:
        xy, desc = cached.select(luma, mask) if cached else (learned or sift)(luma, mask)
    if len(xy) < 12:
        return None
    patches = Patches.prepare(frame, luma, mask, allowed) if fixed else None
    xyz = tangents(frame, xy)[:, 0] if robust_depth else lift(xy, depth, frame.pose, k)
    return View(xyz, desc, patches)


def refine(
    xyz: np.ndarray, xy: np.ndarray, k: np.ndarray, initial: np.ndarray, centre_sigma: float
) -> np.ndarray | None:
    params = initial
    # Weak radial and centre priors regularise the fit when most detail
    # lies near the optical axis. A reported centre is a stronger prior.
    sigma = np.array([0.2, 0.15, 0.04, centre_sigma, centre_sigma])
    limits = np.array([np.inf] * 6 + [0.4, 0.45, 0.2, 64, 64])
    for radius in (7, 3, 2):
        ok = np.linalg.norm(project(xyz, params, k) - xy, axis=1) < radius
        if ok.sum() < 12:
            record("refineCount", radius=radius, inliers=int(ok.sum()), matches=len(ok))
            return None

        def objective(p: np.ndarray, ok: np.ndarray = ok) -> np.ndarray:
            delta = project(xyz[ok], p, k) - xy[ok]
            return np.r_[delta.ravel(), p[6:] / sigma]

        def jacobian(p: np.ndarray, ok: np.ndarray = ok) -> np.ndarray:
            _, camera = linearize(xyz[ok], p, k)
            return np.vstack((camera, np.column_stack((np.zeros((5, 6)), np.diag(1 / sigma)))))

        solve = least_squares(
            objective,
            params,
            jac=jacobian,
            loss="soft_l1",
            f_scale=0.8,
            bounds=(-limits, limits),
            max_nfev=25,
        )
        params = solve.x
    # A clipped trial can mimic a pose change by moving the camera along
    # its viewing axis. Other focal seeds can still reach an interior fit.
    if not solve.success or solve.active_mask.any():
        record("refineLens", success=int(solve.success), clipped=int(solve.active_mask.any()))
        return None
    return params


def pose_of(p: np.ndarray) -> np.ndarray:
    rotation = cv2.Rodrigues(p[:3])[0].T
    return np.r_[-rotation @ p[3:6], Rotation.from_matrix(rotation * [1, -1, -1]).as_quat()]


def monotone(k: np.ndarray, p: np.ndarray, size: tuple[int, int]) -> bool:
    """A radial mapping must not fold before it reaches an image corner."""
    fitted = camera_matrix(k, p)
    centre = fitted[:2, 2]
    far = np.maximum(centre, np.subtract(size, centre)) / np.diag(fitted)[:2]
    k1, k2 = p[7:9]
    end = float(far @ far)
    # dr_distorted/dr = 1 + 3*k1*r² + 5*k2*r⁴
    x = min(end, max(0.0, -3 * k1 / (10 * k2))) if k2 > 0 else end
    return bool(1 + 3 * k1 * x + 5 * k2 * x * x > 0)


def corroborated(
    group: np.ndarray,
    mask: np.ndarray,
    centres: np.ndarray,
    k: np.ndarray,
    p: np.ndarray,
    size: tuple[int, int],
) -> bool:
    counts = np.bincount(group[mask], minlength=len(centres))
    supporting = centres[counts >= 16]
    if len(supporting) < 2:
        record("agreement", groups=len(supporting), minimum=30, success=0)
        return False
    if not monotone(k, p, size):
        record("bundleLens", success=0, k1=p[7], k2=p[8])
        return False
    baseline = np.linalg.norm(supporting[:, None] - supporting, axis=2)
    accepted = bool(baseline.max() >= 0.3)
    record(
        "agreement",
        groups=len(supporting),
        cm=100 * baseline.max(),
        minimum=30,
        success=int(accepted),
    )
    return accepted


def align(
    views: list[View],
    image: np.ndarray,
    allowed: np.ndarray | None,
    k: np.ndarray,
    p: np.ndarray,
    reported: bool,
    strict: bool = False,
    visits: tuple[int, ...] = (),
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    for _ in range(6 if strict else 3):
        matches = []
        centres = []
        sources = []
        for i, view in enumerate(views):
            patch = view.patches
            if patch is None:
                continue
            uv = project(patch.world.reshape(-1, 3), p, k).reshape(-1, 3, 2)
            # Points behind the sensor can also project inside the image.
            uv[(patch.world[:, 0] @ cv2.Rodrigues(p[:3])[0][2] + p[5]) <= 0.1] = 0
            match = patch.align(uv, image, allowed)
            if len(match[0]):
                matches.append(match)
                centres.append(patch.centre)
                if visits:
                    sources.append(visits[i])
        sizes = [len(m[0]) for m in matches]
        record("patchCount", matches=sum(sizes), groups=len(sizes))
        if sum(sizes) < 48:
            return None
        xyz = np.concatenate([m[0] for m in matches])
        xy = np.concatenate([m[1] for m in matches])
        group = np.repeat(np.arange(len(matches)), sizes)
        adjusted = bundle(
            xyz, xy, group, np.array(centres), k, p, 1.0 if reported else 10.0, strict=strict
        )
        if adjusted is None:
            return None
        cm, deg = errors(pose_of(p), pose_of(adjusted))
        record("stability", cm=cm, deg=deg)
        p = adjusted
        if cm < (0.1 if strict else 0.3) and deg < (0.02 if strict else 0.05):
            break
    # Check uncorrected reprojections so the per-view corrections cannot
    # hide a contradictory scan or create support on a single flat patch.
    mask = np.linalg.norm(project(xyz, p, k) - xy, axis=1) < 2
    record_support(
        "patch",
        xyz,
        xy,
        mask,
        image.size,
        cm=cm,
        deg=deg,
        minimum=0.6,
        behind=int(np.sum(xyz[mask] @ cv2.Rodrigues(p[:3])[0][2] + p[5] <= 0)),
    )
    if cm > 2 or deg > 0.5:
        record("stability", cm=cm, deg=deg, success=0)
        return None
    if mask.sum() < max(32, 0.6 * len(xy)):
        record("count" if mask.sum() < 32 else "ratio")
        return None
    if cv2.contourArea(cv2.convexHull(xy[mask].astype(np.float32))) < 0.04 * image.size:
        record("coverage")
        return None
    if np.linalg.eigvalsh(np.cov(xyz[mask].T))[0] < 0.0025:
        record("spread")
        return None
    if np.any(xyz[mask] @ cv2.Rodrigues(p[:3])[0][2] + p[5] <= 0):
        record("behind")
        return None
    if strict and (cm > 0.3 or deg > 0.05):
        record("stability", cm=cm, deg=deg, success=0)
        return None
    if strict and not corroborated(group, mask, np.array(centres), k, p, image.shape[1::-1]):
        return None
    if strict and not visit_agreement(tuple(sources), group, mask):
        return None
    return p, xyz, xy


def confirm(
    day: dict, p: np.ndarray, k: np.ndarray, xyz: np.ndarray, xy: np.ndarray
) -> np.ndarray | None:
    """A daylight calibration may refine an independent night fit, never replace it."""
    anchor = np.array(day["pose"])
    current = pose_of(p)
    cm, deg = errors(anchor, current)
    # Two solves within the target tolerances may be this far apart.
    record("agreement", cm=cm, deg=deg)
    if cm > 4 or deg > 1:
        return None
    # Interpolate camera centres in world coordinates and orientations on SO(3).
    night_rotation = Rotation.from_quat(current[3:])
    relative = Rotation.from_quat(anchor[3:]) * night_rotation.inv()
    midpoint = Rotation.from_rotvec(relative.as_rotvec() / 2) * night_rotation
    r = (midpoint.as_matrix() * [1, -1, -1]).T
    fixed = np.r_[cv2.Rodrigues(r)[0].ravel(), -r @ ((current[:3] + anchor[:3]) / 2)]
    # Fit the *night* focal length, centre and distortion at this pose. Keep
    # a weak prior on the independently observed night lens. Do not force
    # daylight intrinsics onto a camera with a movable IR-cut filter.
    before = np.linalg.norm(project(xyz, p, k) - xy, axis=1) < 2
    if before.sum() < 16:
        record("nightCount", inliers=int(before.sum()))
        return None
    sigma = np.array([0.02, 0.03, 0.01, 2.0, 2.0])

    def objective(lens_params: np.ndarray) -> np.ndarray:
        uv = project(xyz[before], np.r_[fixed, lens_params], k)
        return np.r_[(uv - xy[before]).ravel(), (lens_params - p[6:]) / sigma]

    def jacobian(lens_params: np.ndarray) -> np.ndarray:
        _, j = linearize(xyz[before], np.r_[fixed, lens_params], k)
        return np.vstack((j[:, 6:], np.diag(1 / sigma)))

    fit = least_squares(objective, p[6:], jac=jacobian, loss="soft_l1", f_scale=0.5, max_nfev=12)
    if not fit.success or np.any(abs(fit.x) >= [0.4, 0.45, 0.2, 64, 64]):
        record(
            "nightLens",
            success=int(fit.success),
            clipped=int(np.any(abs(fit.x) >= [0.4, 0.45, 0.2, 64, 64])),
        )
        return None
    updated = np.r_[fixed, fit.x]
    matrix = camera_matrix(k, updated)
    fx, fy, cx, cy = day["intrinsics"]
    record(
        "nightLens",
        zoom=float(np.max(abs(np.diag(matrix)[:2] / [fx, fy] - 1))),
        shift=float(np.linalg.norm(matrix[:2, 2] - [cx, cy])),
    )
    # A substantial zoom or optical-centre jump needs a new calibration.
    if (
        np.max(abs(np.diag(matrix)[:2] / [fx, fy] - 1)) > 0.08
        or np.linalg.norm(matrix[:2, 2] - [cx, cy]) > 6
    ):
        return None
    residual = np.linalg.norm(project(xyz[before], updated, k) - xy[before], axis=1)
    record(
        "nightResidual", median=float(np.median(residual)), fraction=float((residual < 2).mean())
    )
    if np.median(residual) > 1.25 or (residual < 2).mean() < 0.9:
        return None
    return updated


def locate(
    views: list[View],
    image: np.ndarray,
    prior: dict | None = None,
    reported: np.ndarray | None = None,
    temporal: tuple[np.ndarray, ...] = (),
    check_patches: bool = False,
    day_prior: dict | None = None,
    strategy: Strategy = Strategy(),
) -> dict:
    """Solve at a common analysis resolution. Frame notices use normalized K."""
    image = preview(image)
    h, w = image.shape[:2]
    size = (w, h)
    seeds = [lens(FX, FY, size)] if size == SIZE else [lens(460.0, 460.0, size)]
    if reported is not None:
        fx, fy, cx, cy = reported * [*size, *size]
        seeds.insert(0, np.array([[fx, 0, cx - 0.5], [0, fy, cy - 0.5], [0, 0, 1]]))
    seeds.extend(lens(f, f, size) for f in np.geomspace(180, 1200, 13))
    if reported is not None:
        for seed in seeds[1:]:
            seed[:2, 2] = seeds[0][:2, 2]
    result: dict = {
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "resolution": list(size),
        "intrinsics": [seeds[0][0, 0], seeds[0][1, 1], seeds[0][0, 2], seeds[0][1, 2]],
        "registration": "lost",
        "quality": 0.0,
        "inliers": 0,
        "residualPx": None,
        "method": "T2/SIFT/PnP-RANSAC/radial",
        "reason": "Need a phone depth scan",
    }
    if strategy.learned:
        result["method"] = result["method"].replace("SIFT", "XFeat")
    record("scan", usable=len(views), reported=int(reported is not None))
    if not views:
        return result
    luma = gray(image) if image.ndim == 3 else image
    allowed = camera_mask(luma, strategy.tapo)
    extract = strategy.learned or sift
    current, desc = extract(luma, allowed)
    result["reason"] = "Too little texture"
    record("texture", features=len(current))
    if len(current) < 16:
        return result
    result["reason"] = "Too few scan matches"
    observations = [(current, desc)] + [
        extract(frame, camera_mask(frame, strategy.tapo))
        for frame in (gray(f) if f.ndim == 3 else f for f in temporal)
    ]
    traditional = observations
    if strategy.learned and any(v.descriptors.shape[1] == 128 for v in views):
        traditional = [sift(luma, allowed)] + [features(frame, strategy.tapo) for frame in temporal]
    candidates = []
    for index, view in enumerate(views):
        world, descriptors = view.xyz, view.descriptors
        # One vote per phone landmark across the entire burst. Do not
        # multiply support by counting the same camera feature 30 times.
        points: dict[int, list[np.ndarray]] = {}
        learned = descriptors.shape[1] == 64
        source = observations if learned else traditional
        if view.paired is not None:
            points = {j: [point] for j, point in enumerate(view.paired)}
            source = []
        for uv, observed in source:
            if len(uv) < 16:
                continue
            if learned:
                matches = mutual(descriptors, observed)
            else:
                pairs = cv2.BFMatcher().knnMatch(descriptors, observed, k=2)
                matches = {
                    m.trainIdx: m.queryIdx for m, n in pairs if m.distance < 0.75 * n.distance
                }
            for i, j in matches.items():
                points.setdefault(j, []).append(uv[i])
        record(
            "photo",
            view=index,
            matches=len(points),
            groups=sum(len(v) > 1 for v in points.values()),
        )
        if len(points) >= (6 if strategy.pool else 16):
            matched = np.array(
                [row[0] if len(row) == 1 else np.median(row, axis=0) for row in points.values()]
            )
            candidates.append((world[list(points)], matched, index))
    best = 0.0
    if not candidates:
        return result
    result["reason"] = "Uncertain geometry"
    winner = None
    # Pool independent phone views after RANSAC has found a viable basin.
    # This gives the joint solve depth and edge coverage beyond the winning frame.
    cloud = np.concatenate([c[0] for c in candidates])
    pixels = np.concatenate([c[1] for c in candidates])
    ordered = sorted(candidates, key=lambda pair: -len(pair[0]))
    initial = [item for item in ordered[:3] if len(item[0]) >= 16]
    if strategy.pool:
        # A joint seed must come from a single scan visit. The final robust
        # fit and uncorrected patch check still see all retrieved visits.
        by_visit: dict[int, list[tuple[np.ndarray, np.ndarray]]] = {}
        for world, uv, i in ordered:
            visit = strategy.visits[i] if strategy.visits else 0
            by_visit.setdefault(visit, []).append((world, uv))
        pools = [pair for group in by_visit.values() if (pair := pooled(group)) is not None]
        if pools:
            initial.append((*max(pools, key=lambda pair: len(pair[0])), -1))
    unknown = strategy.tapo and strategy.lens_prior and reported is None
    for xyz, xy, index in initial:
        # A loose gate only for initialization. Never publish a coarse trial.
        trials = []
        for k in seeds:
            success, r, t, idx = cv2.solvePnPRansac(
                xyz,
                xy,
                k,
                None,
                iterationsCount=120,
                reprojectionError=6.0,
                confidence=0.995,
                flags=cv2.SOLVEPNP_EPNP,
            )
            record(
                "coarse",
                view=index,
                fx=k[0, 0],
                fy=k[1, 1],
                matches=len(xy),
                success=int(success and idx is not None and len(idx) >= 12),
                inliers=0 if idx is None else len(idx),
            )
            if not success or idx is None or len(idx) < 12:
                continue
            p = np.r_[r.ravel(), t.ravel(), np.zeros(5)]
            dist = np.linalg.norm(project(xyz, p, k) - xy, axis=1)
            trials.append((np.maximum(0, 6 - dist).sum(), k, p))
        if unknown and trials:
            # 75.2–120 degrees horizontal plus crop and radial headroom.
            # Prefer a plausible seed in a near tie, retain clear evidence
            # for a different lens. No prior is accepted as calibration.
            floor = 0.8 * max(t[0] for t in trials)
            trials.sort(
                key=lambda t: (not (t[0] >= floor and 0.28 * w <= t[1][0, 0] <= 0.75 * w), -t[0])
            )
        else:
            trials.sort(key=lambda t: -t[0])
        for _, k, p in trials[:2]:
            record("refined", view=index, fx=k[0, 0], fy=k[1, 1])
            if unknown:
                seed_pose = constrained_seed(cloud, pixels, k, p, w * h)
                if seed_pose is None:
                    continue
                p = seed_pose
            refined = refine(cloud, pixels, k, p, 1.0 if reported is not None else 5.0)
            if refined is None:
                continue
            p = refined
            dist = np.linalg.norm(project(xyz, p, k) - xy, axis=1)
            mask = dist < 2
            count = int(mask.sum())
            record_support(
                "count"
                if count < 16
                else "ratio"
                if not strategy.chance and count < 0.4 * len(xy)
                else "refined",
                xyz,
                xy,
                mask,
                w * h,
                minimum=0.4,
                success=1,
                view=index,
                rms=float(np.sqrt(np.mean(dist[mask] ** 2))) if count else 0,
            )
            if strategy.chance:
                if not significant(xyz, xy, mask, w * h):
                    continue
            elif count < 16 or count < 0.4 * len(xy):
                continue
            rms = float(np.sqrt(np.mean(dist[mask] ** 2)))
            rotation = cv2.Rodrigues(p[:3])[0].T
            area = cv2.contourArea(cv2.convexHull(xy[mask].astype(np.float32)))
            if rms > 1.5:
                record("rms", rms=rms)
                continue
            if area < 0.04 * np.prod(size):
                record("coverage")
                continue
            if np.linalg.eigvalsh(np.cov(xyz[mask].T))[0] < 0.0025:
                record("spread")
                continue
            if np.any((xyz[mask] @ rotation + p[3:6])[:, 2] <= 0):
                record("behind")
                continue
            # Compare every candidate on the same observations, regardless
            # of how many matches the seed view happened to contribute.
            residual = np.linalg.norm(project(cloud, p, k) - pixels, axis=1)
            score = float(np.maximum(0, 1 - (residual / 2) ** 2).sum())
            if score <= best:
                record("score", score=score, best=best)
                continue
            support = residual < 2
            count = int(support.sum())
            rms = float(np.sqrt(np.mean(residual[support] ** 2)))
            if rms > 1.5:
                record("rms", rms=rms)
                continue
            fitted = camera_matrix(k, p)
            cx, cy = fitted[:2, 2]
            if not (0 <= cx < w and 0 <= cy < h):
                record("centre", cx=cx, cy=cy)
                continue
            record(
                "winner",
                groups=sum(
                    int(group.any())
                    for group in np.split(
                        support, np.cumsum([len(c[0]) for c in candidates[:-1]], dtype=int)
                    )
                ),
                score=score,
                rms=rms,
                inliers=count,
                fx=fitted[0, 0],
                fy=fitted[1, 1],
                cx=cx,
                cy=cy,
                k1=p[7],
                k2=p[8],
            )
            best = score
            winner = k, p
    if winner is None:
        return result
    k, p = winner
    if strategy.tapo and not any(v.patches is not None for v in views):
        result["reason"] = "Uncertain patch geometry"
        return result
    if (strategy.tapo or check_patches or temporal) and any(v.patches is not None for v in views):
        # Only refine a stationary burst that passed independent sparse PnP.
        adjustment = align(
            views, luma, allowed, k, p, reported is not None, strategy.tapo, strategy.visits
        )
        if adjustment is None:
            result["reason"] = "Uncertain patch geometry"
            return result
        p, cloud, pixels = adjustment
    anchored = (
        day_prior is not None
        and day_prior.get("registration") == "registered"
        and day_prior.get("method") != "manual"
        and day_prior.get("resolution") == list(size)
    )
    if anchored:
        assert day_prior is not None
        checked = confirm(day_prior, p, k, cloud, pixels)
        if checked is None:
            result["reason"] = "Night view disagrees with daytime calibration"
            return result
        p = checked
    fitted = camera_matrix(k, p)
    cx, cy = fitted[:2, 2]
    residual = np.linalg.norm(project(cloud, p, k) - pixels, axis=1)
    support = residual < 2
    count = int(support.sum())
    record(
        "final",
        inliers=count,
        matches=len(cloud),
        fx=fitted[0, 0],
        fy=fitted[1, 1],
        cx=cx,
        cy=cy,
        k1=p[7],
        k2=p[8],
        anchored=int(anchored),
    )
    if strategy.tapo and not monotone(k, p, size):
        record("bundleLens", success=0, k1=p[7], k2=p[8])
        return result
    if count < 16 or not (0 <= cx < w and 0 <= cy < h):
        record("count" if count < 16 else "centre")
        return result
    rms = float(np.sqrt(np.mean(residual[support] ** 2)))
    record("rms", rms=rms, success=int(rms <= 1.5))
    if rms > 1.5:
        return result
    changed = False
    if prior and prior.get("registration") == "registered":
        old = prior["intrinsics"]
        old_k = lens(old[0], old[1], size)
        old_k[:2, 2] = old[2:]
        old_pose = np.array(prior["pose"])
        rot = axes(old_pose)
        prev = np.r_[
            cv2.Rodrigues(rot.T)[0].ravel(),
            -rot.T @ old_pose[:3],
            0.0,
            (prior.get("distortion") or [0.0, 0.0])[:2],
            0.0,
            0.0,
        ]
        delta = project(cloud[support], prev, old_k) - pixels[support]
        record("drift", median=float(np.median(np.linalg.norm(delta, axis=1))))
        changed = bool(np.median(np.linalg.norm(delta, axis=1)) > 2)
    result.update(
        pose=pose_of(p).tolist(),
        intrinsics=[fitted[0, 0], fitted[1, 1], cx, cy],
        distortion=[*p[7:9], 0.0, 0.0, 0.0],
        registration="registered",
        quality=count / len(cloud) / (1 + rms),
        inliers=count,
        residualPx=rms,
        reason=None,
        method=result["method"]
        + ("/confirmed" if anchored else "")
        + ("/drift" if changed else ""),
    )
    return result
