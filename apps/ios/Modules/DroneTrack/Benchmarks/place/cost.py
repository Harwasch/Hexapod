"""Timing only. Use distinct XYZ images to fill every slot, even at long range."""

import sys

import cv2
import tum

cv2.setNumThreads(1)
rec = tum.Recording("1_xyz", controls=True)
sys.stdout.buffer.write(rec.feed[:144].tobytes())
