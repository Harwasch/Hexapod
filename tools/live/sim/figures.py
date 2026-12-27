"""Procedural simulation only. Project shaded limbs and props into the analytic room."""

from dataclasses import dataclass

import cv2
import numpy as np

from change.view import Camera

Color = tuple[int, int, int]
Point = tuple[float, float]
DARK = (37, 29, 26)
WHITE = (237, 231, 213)


@dataclass
class Figure:
    rgb: np.ndarray
    camera: Camera
    xyz: tuple[float, float, float]
    lying: bool = False
    scale: float = 1.0

    def project(self, p: Point) -> tuple[int, int, float]:
        x, y = p
        if self.lying:
            x, y = y - 0.88, 0.27 - x
        xyz = np.array(self.xyz) + np.array([x, y, 0]) * self.scale
        u, v, z = self.camera.project(xyz[None])
        return int(u[0]), int(v[0]), self.camera.intrinsics[0] * self.scale / float(z[0])

    def oval(self, p: Point, w: float, h: float, color: Color, angle: float = 0) -> None:
        u, v, s = self.project(p)
        axes = (max(1, round(s * w)), max(1, round(s * h)))
        tilt = angle + (90 if self.lying else 0)
        for radius, light in ((1, 0.6), (0.92, 0.8), (0.78, 0.94), (0.58, 1.0)):
            size = (round(axes[0] * radius), round(axes[1] * radius))
            center = (
                u - round((1 - radius) * min(axes) * 0.7),
                v - round((1 - radius) * min(axes) * 0.8),
            )
            cv2.ellipse(
                self.rgb,
                center,
                size,
                tilt,
                0,
                360,
                tuple(int(c * light) for c in color),
                -1,
                cv2.LINE_AA,
            )

    def limb(self, a: Point, b: Point, width: float, color: Color) -> None:
        dx, dy = np.subtract(b, a)
        self.oval(
            ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
            width,
            float(np.hypot(dx, dy)) * 0.5 + width * 0.84,
            color,
            float(np.rad2deg(np.arctan2(dx, dy))),
        )

    def person(self, shirt: Color, seated: bool = False, stride: float = 0.0) -> None:
        skin = (216, 155, 111)
        jeans = (51, 69, 96)
        y = 0.49 if seated else 0.9
        if seated:
            for side in [-1, 1]:
                self.limb((side * 0.25, 0), (side * 0.25, 0.52), 0.025, DARK)
            self.limb((-0.27, 0.41), (0.27, 0.41), 0.04, (145, 88, 57))
        for side in [-1, 1]:
            knee = (side * (0.19 if seated else 0.11), 0.45)
            ankle = (side * (0.17 + stride), 0.095)
            self.limb((side * 0.09, y), knee, 0.108, jeans)
            self.limb(knee, ankle, 0.082, jeans)
            self.oval((ankle[0] + 0.025 * side, 0.035), 0.105, 0.033, WHITE)
            self.oval((ankle[0] + 0.02 * side, 0.068), 0.102, 0.055, DARK)
        self.oval((0, y), 0.202, 0.14, jeans)
        self.oval((0, y + 0.24), 0.218, 0.344, shirt)
        self.limb((-0.14, y + 0.055), (0.14, y + 0.055), 0.078, shirt)
        self.limb((-0.15, y + 0.445), (0.15, y + 0.445), 0.092, shirt)
        self.oval((0, y + 0.557), 0.077, 0.117, skin)
        self.oval((0, y + 0.702), 0.12, 0.153, skin)
        self.oval((-0.008, y + 0.81), 0.13, 0.076, DARK, -9)
        for side in [-1, 1]:
            self.oval((side * 0.11, y + 0.75), 0.02, 0.065, DARK)
            self.oval((side * 0.115, y + 0.69), 0.022, 0.039, skin)
            self.oval((side * 0.05, y + 0.717), 0.023, 0.009, DARK)
            elbow = (side * 0.29, y + 0.185)
            hand = (side * (0.16 if seated else 0.273), y - (0.02 if seated else 0.09))
            self.limb((side * 0.207, y + 0.449), elbow, 0.068, skin)
            self.limb(elbow, hand, 0.054, skin)
            self.oval(hand, 0.044, 0.074, skin)
            self.limb((side * 0.205, y + 0.44), (side * 0.255, y + 0.317), 0.093, shirt)
        self.oval((0, y + 0.626), 0.039, 0.008, (125, 53, 40))

    def pet(self, cat: bool) -> None:
        fur = (194, 135, 78) if cat else (172, 112, 62)
        for side in [-1, 1]:
            for dx in [-0.15, 0.14]:
                start = (dx, 0.28)
                end = (dx + 0.054 * side, 0.048)
                self.limb(start, end, 0.037, fur)
                self.oval((end[0] + 0.018, 0.028), 0.054, 0.028, WHITE)
        self.limb((-0.19, 0.31), (-0.34, 0.44), 0.036, fur)
        self.limb((-0.34, 0.44), (-0.38, 0.63 if cat else 0.54), 0.029, fur)
        self.oval((-0.02, 0.293), 0.26, 0.132, fur)
        self.limb((0.15, 0.29), (0.23, 0.48), 0.103, fur)
        self.oval((0.196, 0.38), 0.091, 0.019, (182, 32, 40))
        self.oval((0.24, 0.496), 0.123, 0.119, fur)
        for side in [-1, 1]:
            x = 0.24 + side * 0.092
            if cat:
                pts = [
                    self.project(p)[:2]
                    for p in [(x, 0.685), (x - 0.055, 0.549), (x + 0.055, 0.549)]
                ]
                cv2.fillConvexPoly(self.rgb, np.array(pts, np.int32), fur, cv2.LINE_AA)
            else:
                self.oval((x + side * 0.022, 0.48), 0.055, 0.116, (88, 52, 34), -side * 18)
            self.oval((0.25 + side * 0.05, 0.516), 0.017, 0.019, DARK)
            self.oval((0.25 + side * 0.05, 0.52), 0.005, 0.005, WHITE)
        self.oval((0.26, 0.444), 0.072, 0.048, WHITE)
        self.oval((0.26, 0.47), 0.019 if cat else 0.034, 0.02, DARK)
