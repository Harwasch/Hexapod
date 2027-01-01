"""Linear design calculation, not a pose estimator. No pictures or map input."""

import math

import numpy as np


def budget(
    tracks,
    distance,
    focal,
    lidar,
    closed=True,
    *,
    prior=1,
    lever=3,
    pad=False,
    outline=False,
    inward=None,
    shaft=False,
    common=0,
):
    # The final view is the fixed placement view. Unknowns at each of the
    # other views are xyz and yaw (gravity known). Point xyz is a nuisance
    # variable. Linearize at the design geometry, never feed this to a map.
    count = 3 if pad else 25
    dim = (count - 1) * 4
    info = np.zeros((dim + 4, dim + 4))
    views = []
    for i in range(count):
        a = 0 if pad else i * math.pi / 12
        if inward:
            a /= 2
        ca, sa = math.cos(a), math.sin(a)
        axes = np.array([[ca, 0, -sa], [0, 1, 0], [sa, 0, ca]])
        centre = np.array([0.2 * (i - 1), 0, 0]) if pad else 0.5 * axes[2]
        if inward:
            centre = -inward * axes[2]
        views.append((axes, centre))
        if i:
            # Relative displacement expressed in the old camera axes.
            prev, origin = views[-2]
            dx, _, dz = prev @ (views[-1][1] - origin)
            jac = np.zeros((4, 8))
            jac[:3, :3], jac[:3, 4:7] = -prev, prev
            jac[:, 3] = [-dz, 0, dx, -1]
            jac[3, 7] = 1
            jac /= prior * np.array([0.01] * 3 + [math.radians(0.2)])[:, None]
            span = slice(4 * i - 4, 4 * i + 4)
            info[span, span] += jac.T @ jac
    # Distinct patches centred in each sector, followed into its two
    # neighbours. The start and finish see the same points on closure.
    sectors = views[1:2] if pad else views[:24]
    if inward:
        sectors = views
    for sector, (axes, origin) in enumerate(sectors):
        for j in range(tracks):
            x = ((j + 0.5) / tracks - 0.5) * 0.4
            y = ((j * 3 % tracks + 0.5) / tracks - 0.5) * 0.6
            z = distance * (1 if distance == 2.9 else 0.8 + 0.4 * (j % 2))
            point = origin + axes.T @ (z * np.array([x, y, 1]))
            ids = [i for i in range(count) if pad or (i - sector) % 24 in (23, 0, 1)]
            if inward:
                ids = [i for i in range(count) if abs(i - sector) <= 1]
            # Break the seam without discarding measurements.
            groups = [ids]
            if not closed and sector in (23, 0, 1):
                groups = [
                    [i for i in ids if (i < 12) == side] for side in (True, False)
                ]
            for group in groups:
                if len(group) < 2:
                    continue
                width = len(group) * 4
                block = np.zeros((width + 3, width + 3))
                for n, i in enumerate(group):
                    rot, pos = views[i]
                    u, v, w = rot @ (point - pos)
                    assert abs(u / w) < 960 / 1414 and abs(v / w) < 720 / 1414
                    projection = (
                        np.array([[1, 0, -u / w], [0, 1, -v / w]]) * focal / (0.5 * w)
                    )
                    if lidar:
                        # One depth per independent surface patch per view.
                        projection = np.vstack([projection, [0, 0, 1 / (0.02 * w)]])
                    jac = np.zeros((3, width + 3))
                    jac[:, 4 * n : 4 * n + 3] = -rot
                    jac[:, 4 * n + 3] = [-w, 0, u]
                    jac[:, -3:] = rot
                    a = projection @ jac
                    block += a.T @ a
                # Schur complement: points are fitted, not known control marks.
                cross = block[:-3, -3:]
                indices = [4 * i + k for i in group for k in range(4)]
                info[np.ix_(indices, indices)] += block[
                    :-3, :-3
                ] - cross @ np.linalg.solve(block[-3:, -3:], cross.T)
    if common:
        assert inward and shaft
        # Disjoint features within 10 cm of the pad centre in every view.
        # No scale or point position is supplied as a measurement. Approximate
        # tilt by placing these patches a quarter radius below the optical axis.
        for j in range(common):
            a = j * 2 * math.pi / common
            point = np.array([0.1 * math.sin(a), -0.25 * inward, 0.1 * math.cos(a)])
            block = np.zeros((dim + 3, dim + 3))
            for n, (rot, pos) in enumerate(views):
                u, v, w = rot @ (point - pos)
                jac = np.zeros((3, dim + 3))
                if n < count - 1:
                    jac[:, 4 * n : 4 * n + 3] = -rot
                    jac[:, 4 * n + 3] = [-w, 0, u]
                jac[:, -3:] = rot
                projection = (
                    np.array([[1, 0, -u / w], [0, 1, -v / w]]) * focal / (0.5 * w)
                )
                if lidar:
                    projection = np.vstack([projection, [0, 0, 1 / (0.02 * w)]])
                h = projection @ jac
                block += h.T @ h
            cross = block[:dim, -3:]
            info[:dim, :dim] += block[:dim, :dim] - cross @ np.linalg.solve(
                block[-3:, -3:], cross.T
            )
    if outline:
        # Best case for the local pad sweep. See both guard tips in all
        # three pictures. Linearized fixed length constrains their x
        # difference alone. Centre xyz and two direction DOFs are unknown.
        assert pad
        block = np.zeros((dim + 5, dim + 5))
        for sign in (-1, 1):
            point = np.array([sign * 0.171 / 2, -0.35, 1])
            for i, (rot, pos) in enumerate(views):
                u, v, w = rot @ (point - pos)
                jac = np.zeros((3, dim + 5))
                if i < count - 1:
                    jac[:, 4 * i : 4 * i + 3] = -rot
                    jac[:, 4 * i + 3] = [-w, 0, u]
                jac[:, dim : dim + 3] = rot
                jac[:, -2:] = sign * rot[:, 1:]
                a = np.array([[1, 0, -u / w], [0, 1, -v / w]]) @ jac * focal / (0.5 * w)
                block += a.T @ a
        cross = block[:dim, dim:]
        info[:dim, :dim] += block[:dim, :dim] - cross @ np.linalg.solve(
            block[dim:, dim:], cross.T
        )
    covariance = np.linalg.inv(info[:dim, :dim])
    position, envelope = [], []
    for i in range(0, dim, 4):
        c = covariance[i : i + 4, i : i + 4]
        position.append(300 * math.sqrt(np.linalg.eigvalsh(c[:3, :3])[-1]))
        if not shaft:
            envelope.append(position[-1] + 300 * lever * math.sqrt(c[3, 3]))
            continue
        # Three-vector displacement of the ray at a shaft corner,
        # dt + dyaw * (up cross (corner - camera)). Retain cross terms.
        # Worst direction includes the optical axis. A conservative upper
        # estimate for just its lateral component, conditional on the model.
        for dx in [-0.28, 0.28]:
            for dz in [-0.28, 0.28]:
                x, _, z = np.array([dx, 0, dz]) - views[i // 4][1]
                jac = np.column_stack((np.eye(3), [z, 0, -x]))
                eig = np.linalg.eigvalsh(jac @ c @ jac.T)[-1]
                envelope.append(300 * math.sqrt(eig))
    return max(position), max(envelope)


def pair(angle, z):
    # Symmetric circular arc, same point in front of the middle view.
    a = math.radians(angle / 2)
    base = math.sin(a)
    d = z + 0.5 * (1 - math.cos(a))
    assert a + math.atan(base / (2 * d)) < math.atan(960 / 1414)
    return (
        100 * base,
        100 * d**2 / (1414 * base),
        100 * d**2 / (353.5 * base),
        100 * d * 0.001 / base,
        100 * d**2 * math.radians(0.2) / base,
    )


def rounded(values):
    return tuple(round(t, 2) for t in values)


if __name__ == "__main__":
    for scene in [(16, 2), (5, 2.9)]:
        for f in [264, 353.5, 1414]:
            for depth in [False, True]:
                results = [
                    budget(*scene, f, depth, inward=r, shaft=True)[1]
                    for r in [None, 1, 1.25, 1.5]
                ]
                with_pad = budget(*scene, f, depth, inward=1.25, shaft=True, common=4)
                print(
                    "shaft turn/1/1.25/1.5/4 tracks",
                    scene,
                    f,
                    depth,
                    rounded(results + [with_pad[1]]),
                )
        for f in [52.8, 1414 / 7.5, 353.5, 1414]:
            for depth in [False, True]:
                opened = budget(*scene, f, depth, False)
                closed = budget(*scene, f, depth)
                assert all(c <= o for c, o in zip(closed, opened))
                print(scene, f, depth, rounded(opened), rounded(closed))
        for depth in [False, True]:
            n, d = scene
            print("pad", scene, depth, rounded(budget(3 * n, d, 1414, depth, pad=True)))
            print(
                "tips",
                scene,
                depth,
                rounded(budget(3 * n, d, 1414, depth, pad=True, outline=True)),
            )
            print("5 m", scene, depth, rounded(budget(*scene, 1414, depth, lever=5)))
            print(
                "double prior sigma",
                scene,
                depth,
                rounded(budget(*scene, 1414, depth, prior=2)),
            )
    print(
        "arc degrees, range m, chord cm, cm per native px, tracker px, mm slip, 0.2 deg yaw"
    )
    for angle in [10, 20, 30, 45]:
        for z in [1, 2, 3]:
            print(angle, z, rounded(pair(angle, z)))
    print("Neo width px, % and cm at 3 m for 0.5, 1, 2, 5 pixel edge errors")
    for z in [1, 1.5, 2]:
        px = 1414 * 0.171 / z
        errors = [200 * e / (px - 2 * e) for e in [0.5, 1, 2, 5]]
        print(z, px, rounded(errors), rounded(3 * e for e in errors))
