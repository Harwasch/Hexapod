"""Bound descriptor products on long private runs. No poses or clocks as retrieval cues."""

import numpy as np


def limits(scans, frames):
    # Keep short controls exhaustive. At 3 minutes the distributed split
    # otherwise has over 100,000 dense descriptor cross-products.
    if scans * frames <= 1000:
        return 0, scans
    return 512, min(scans, 8)


def subset(xy, d, cap):
    if not cap or len(d) <= cap:
        return xy, d
    # Keep large scales first with a stable tie break.
    indices = np.argsort(-xy[:, 2], kind="stable")[:cap]
    return xy[indices], d[indices]


def signature(d):
    mean = d.sum(0)
    return mean / max(1e-9, np.linalg.norm(mean))


def shortlist(views, signatures, query, count):
    if count >= len(views) or not len(query):
        return views
    order = np.argsort(-(signatures @ signature(query)), kind="stable")
    return [views[i] for i in order[:count]]
