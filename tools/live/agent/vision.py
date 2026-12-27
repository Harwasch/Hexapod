"""JPEG encoding for judge evidence and MCP images."""

import base64

import cv2
import numpy as np


def jpeg(image: np.ndarray) -> str:
    return base64.b64encode(
        cv2.imencode(".jpg", image[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 82])[1]
    ).decode()
