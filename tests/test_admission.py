"""Unit tests for the admission / operational layer.

Run:  PYTHONPATH=/workspace python3 -m unittest discover -s tests -v
"""

import unittest

from sonic_lab import admission
from sonic_lab.admission import (
    AdmissionDesk, OnSiteWindow, Program, PrepMaterial, PlaybackLedger,
    certify, recheck_triggers,
)


class TestCertificates(unittest.TestCase):
    def setUp(self):
        self.program = Program("narrow-lowband", (0, 3))
        self.cfg = ("sealed", "sealed")

    def test_class_booking_does_not_cover_every_seat(self):
        # A class booked for both rooms does NOT mean every seat passes.
        base = certify(self.program, self.cfg, "A1", "B1", "onsite",
                       cert_id="C1")
        self.assertTrue(base["cert"].certified)
        self.assertTrue(base["cert"].covers("A1"))
        self.assertTrue(base["cert"].covers("B1"))
        # The near seat was never verified - not covered by the certificate.
        self.assertFalse(base["cert"].covers("B2"))

    def test_seat_change_to_near_seat_needs_recheck_and_fails(self):
        out = certify(self.program, self.cfg, "A1", "B2", "onsite",
                      cert_id="C2")
        self.assertFalse(out["cert"].certified)
        self.assertFalse(out["cert"].covers("B2"))
        self.assertEqual(out["cert"].named_seats, ("A1", "B2"))

    def test_change_does_not_rewrite_old_certificate(self):
        base = certify(self.program, self.cfg, "A1", "B1", "onsite",
                       cert_id="C1")
        recheck = certify(self.program, ("sealed", "open"), "A1", "B1",
                          "onsite", cert_id="C2", supersedes=base["cert"].cert_id)
        # The old certificate object is untouched and still reports verbatim.
        self.assertEqual(base["cert"].cert_id, "C1")
        self.assertEqual(base["cert"].covered_seats, ("A1", "B1"))
        # The new one points one-way at the old id.
        self.assertEqual(recheck["cert"].supersedes, "C1")

    def test_recheck_triggers_include_seat_board_tail(self):
        t = recheck_triggers(seat_changed_to="B2",
                             config_from=("sealed", "sealed"),
                             config_to=("sealed", "open"),
                             tail_changed=True)
        self.assertIn("seat_change->B2", t)
        self.assertIn("board_change:sealed/sealed->sealed/open", t)
        self.assertIn("board_tail_lengthened", t)


class TestPrepAndAdmission(unittest.TestCase):
    def setUp(self):
        self.program = Program("narrow-lowband", (0, 3))
        self.cfg = ("sealed", "sealed")
        self.cert = certify(self.program, self.cfg, "A1", "B1", "onsite",
                            cert_id="C1")["cert"]

    def test_prep_lists_unprepared_requested_seat(self):
        prep = PrepMaterial("S", self.program, self.cfg, self.cert,
                            {"u1": ("A1",), "u2": ("B2",)},
                            awaiting_recheck=("B2",))
        dp = prep.device_preparation()
        self.assertEqual(dp["prepared_seats"], ["A1"])
        self.assertEqual(dp["unprepared_requested_seats"], ["B2"])
        self.assertEqual(dp["entry_point"], "original_program")

    def test_admission_requires_attendance_consent_and_cert(self):
        prep = PrepMaterial("S", self.program, self.cfg, self.cert,
                            {"u1": ("A1",), "u2": ("B1",)})
        desk = AdmissionDesk(prep)
        # no attendance yet
        a = desk.admit("u1", "A1", "c")
        self.assertFalse(a.admitted)
        desk.check_in("u1")
        a = desk.admit("u1", "B1", "c")   # no consent for B1
        self.assertFalse(a.admitted)
        a = desk.admit("u1", "A1", "c")
        self.assertTrue(a.admitted)
        desk.play("u1", "c", 9.0)
        self.assertEqual(desk.lookup("u1")["actual_start_min"], 9.0)

    def test_revoking_one_permit_leaves_certificate_intact(self):
        prep = PrepMaterial("S", self.program, self.cfg, self.cert,
                            {"u1": ("A1",), "u2": ("B1",)})
        desk = AdmissionDesk(prep)
        desk.check_in("u1")
        desk.check_in("u2")
        desk.revoke_permit("u2")
        self.assertTrue(desk.admit("u1", "A1", "c").admitted)
        self.assertFalse(desk.admit("u2", "B1", "c").admitted)
        # certificate still covers both seats (equipment unchanged)
        self.assertTrue(self.cert.covers("B1"))

    def test_playback_ledger_is_append_only(self):
        led = PlaybackLedger()
        led.record("S", "u1", "A1", "c", 9.0)
        self.assertTrue(led.delivered_to("S", "u1", "c"))
        self.assertEqual(led.delivered_seats("S", "c"), {"A1"})
        self.assertFalse(hasattr(led, "remove"))
        self.assertFalse(hasattr(led, "delete"))

    def test_existing_content_kept_new_content_blocked_after_board_move(self):
        # Old certificate at A1/B1; board moves and re-check fails.
        recheck = certify(self.program, ("sealed", "open"), "A1", "B1",
                          "onsite", cert_id="C2",
                          supersedes=self.cert.cert_id)["cert"]
        self.assertFalse(recheck.certified)
        prep = PrepMaterial("S", self.program, ("sealed", "open"), recheck,
                            {"u1": ("A1",)})
        desk = AdmissionDesk(prep)
        desk.check_in("u1")
        desk.ledger.record("S", "u1", "A1", "existing", 9.0)  # historical
        # Existing delivered audio cannot be recalled -> still admitted.
        self.assertTrue(desk.admit("u1", "A1", "existing").admitted)
        # New content has no certified seat -> blocked.
        self.assertFalse(desk.admit("u1", "A1", "new").admitted)


class TestSharedWindow(unittest.TestCase):
    def test_window_fits_two_measurements_and_rejects_late(self):
        w = OnSiteWindow("am", 540.0, 570.0)
        a = w.book("hearing-aid", "u2", 540.0, 8.0)
        b = w.book("access-transfer", "u1", 548.0, 6.0)
        self.assertTrue(a.accepted)
        self.assertTrue(b.accepted)
        late = w.book("access-transfer LATE", "u1", 575.0, 6.0)
        self.assertFalse(late.accepted)
        occ = w.occupancy()
        self.assertEqual(occ["used_min"], 14.0)
        self.assertEqual(len([x for x in occ["bookings"] if x["accepted"]]), 2)

    def test_capacity_is_bounded(self):
        w = OnSiteWindow("am", 540.0, 546.0)   # 6 min capacity
        a = w.book("x", "u1", 540.0, 4.0)
        b = w.book("y", "u2", 543.0, 4.0)      # would run to 547 > 546
        self.assertTrue(a.accepted)
        self.assertFalse(b.accepted)


if __name__ == "__main__":
    unittest.main()
