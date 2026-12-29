"""Joint camera and lens adjustment with uncertain phone poses and depth."""

import cv2
import numpy as np

from register.diagnostics import record


def camera_matrix(seed: np.ndarray, p: np.ndarray) -> np.ndarray:
    # Preserve pixel aspect ratio. Optimise log focal scale, two radial
    # coefficients and principal point offsets in pixels.
    k = seed.copy()
    k[:2, :2] *= np.exp(p[6])
    k[:2, 2] += p[9:11]
    return k


def linearize(xyz: np.ndarray, p: np.ndarray, seed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    matrix = camera_matrix(seed, p)
    uv, j = cv2.projectPoints(xyz, p[:3], p[3:6], matrix, np.r_[p[7:9], 0.0, 0.0])
    # Chain fx and fy into d/d(log scale), then order k1,k2,cx,cy.
    focal = j[:, 6:8] @ np.diag(matrix)[:2]
    return uv.reshape(-1, 2), np.column_stack((j[:, :6], focal, j[:, 10:12], j[:, 8:10]))


def project(xyz: np.ndarray, params: np.ndarray, seed: np.ndarray) -> np.ndarray:
    k = camera_matrix(seed, params)
    return cv2.projectPoints(xyz, params[:3], params[3:6], k, np.r_[params[7:9], 0.0, 0.0])[
        0
    ].reshape(-1, 2)


def bundle(
    xyz: np.ndarray,
    pixels: np.ndarray,
    group: np.ndarray,
    centres: np.ndarray,
    k: np.ndarray,
    initial: np.ndarray,
    centre_sigma: float,
    *,
    strict: bool = False,
) -> np.ndarray | None:
    """Robust Gauss-Newton with small nuisance corrections per phone view.

    Pose errors are shared by every point in a keyframe. Each view gets
    one translation and infinitesimal rotation, regularized at 5 mm and
    1 mrad. They are discarded after this solve. No scan data is rewritten.
    """
    sigma = np.r_[
        [np.inf] * 6,
        0.2,
        0.15,
        0.04,
        centre_sigma,
        centre_sigma,
        np.tile([0.005] * 3 + [0.001] * 3, len(centres)),
    ]
    precision = sigma**-2
    params = np.r_[initial, np.zeros(len(sigma) - 11)]
    lever = xyz - centres[group]
    direction = lever / np.maximum(np.linalg.norm(lever, axis=1, keepdims=True), 1e-6)
    rows = np.arange(len(xyz))[:, None]
    cols = 11 + group[:, None] * 6 + np.arange(6)
    j = np.zeros((len(xyz), 2, len(params)))
    for _ in range(6):
        uv, camera = linearize(xyz, params, k)
        j[:, :, :11] = camera.reshape(-1, 2, 11)
        # Translate in world coordinates, rotate around the phone's own centre.
        world = j[:, :, 3:6] @ cv2.Rodrigues(params[:3])[0]
        spin = np.cross(lever[:, None], world)
        j[rows, :, cols] = np.concatenate((world, spin), axis=2).transpose(0, 2, 1)
        diff = (uv - pixels + j[:, :, 11:] @ params[11:])[..., None]
        # A depth error moves the match along its projected phone ray.
        # Retain the perpendicular constraint even on a long baseline.
        along = 0.012 * (world @ direction[..., None])
        covariance = np.eye(2) * 0.25**2 + along @ along.transpose(0, 2, 1)
        weight = np.linalg.inv(covariance)
        distance2 = diff.transpose(0, 2, 1) @ weight @ diff
        weight /= 1 + distance2 / 9  # Cauchy loss at three standard deviations
        jt = j.reshape(-1, len(params)).T
        normal = jt @ (weight @ j).reshape(-1, len(params)) + np.diag(precision)
        gradient = jt @ (weight @ diff).ravel() + params * precision
        try:
            params -= np.linalg.solve(normal, gradient)
        except np.linalg.LinAlgError:
            record("bundleSingular")
            return None
        if not np.isfinite(params).all() or np.any(abs(params[6:11]) >= [0.4, 0.45, 0.2, 64, 64]):
            record("bundleLens", clipped=1)
            return None

    # Propagate the local normal matrix to the camera centre -R.T @ t.
    # This is a degeneracy check, not a claim of absolute field accuracy.
    r, dr = cv2.Rodrigues(params[:3])
    centre_j = np.column_stack((-(params[3:6] @ dr.reshape(3, 3, 3)).T, -r.T))
    try:
        cov = centre_j @ np.linalg.inv(normal)[:6, :6] @ centre_j.T
        # For wide mounts reserve three local standard deviations within 2 cm.
        limit = 0.02 / 3 if strict else 0.02
        variance = np.linalg.eigvalsh(cov)[-1]
        record(
            "bundleSpread",
            sigmaM=float(np.sqrt(max(0, variance))),
            success=int(variance <= limit**2),
        )
        if variance > limit**2:
            return None
    except np.linalg.LinAlgError:
        record("bundleSingular")
        return None
    return params[:11]
