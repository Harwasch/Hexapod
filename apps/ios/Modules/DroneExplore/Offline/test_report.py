"""Ledger invariants for simulation reports."""

import unittest

from report import events


def tick(t, reason=None, **fields):
    return dict(
        time=t,
        flight="flying",
        searchReason=reason,
        lock=True,
        confidence=0.8,
        action="none",
        **fields,
    )


class TestEvents(unittest.TestCase):
    def test_a_lost_fix_cannot_cure_a_pad_without_rechecking(self):
        timeline = [
            tick(1, "pad"),
            tick(2, "confidence"),
            tick(3, "fix"),
            tick(4, "current"),
            tick(5, "pitch"),
        ]
        self.assertEqual(
            list(events(timeline, False)),
            [
                ("confidence", 2, 4, "cured"),
                ("pad", 1, 5, "cured"),
                ("current", 4, 5, "cured"),
            ],
        )

    def test_a_temporary_guard_wait_does_not_hide_a_later_return(self):
        timeline = [
            tick(1, "awaiting fix", landing=True),
            tick(2, "capture"),
            tick(3, "pad proof"),
            tick(5, returnReason="pad proof"),
        ]
        self.assertEqual(
            list(events(timeline, True)),
            [("fix", 1, 2, "cured"), ("pad", 3, 5, "return")],
        )

    def test_cutoff_does_not_cure_a_hold(self):
        self.assertEqual(
            list(events([tick(2, "route"), tick(10, "route")], False)),
            [("route", 2, 10, "open")],
        )
