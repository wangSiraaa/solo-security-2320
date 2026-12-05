#!/usr/bin/env python3
"""Operational scenarios: admission, seat change, revocation, shared window.

Run:  PYTHONPATH=/workspace python3 run_admission_scenarios.py

Sections
  0. Re-confirm the two legacy constraints in this tree.
  1. Ordinary class (seats + certificates) is actually held.
  2. Only the near-seat swap (legal but under-isolated): prep & playback.
  3. Restore original plan, revoke ONE person's permit: prep & playback.
  4. Accessibility transfer + hearing-aid verification sharing a measurable
     on-site window (policy chosen, triggers/eligibility defined).
  5. A real lesson sheet whose seat-change evidence arrives very late AND an
     extra board change happens; report actual playback, seats, window
     occupancy, and the one unfulfillable item.

All synthetic / offline.
"""

import json
import os
import sys

from sonic_lab import pipeline
from sonic_lab.admission import (
    AdmissionDesk, OnSiteWindow, Program, PrepMaterial, build_excitement,
    certify, playback_summary, recheck_triggers,
)


def _cert_line(tag, cert):
    m = cert.measured
    print("  %-22s certified=%s cfg=%s seats=%s pred_margin=%s"
          % (tag, cert.certified, "/".join(cert.config), cert.seat_a + "/" +
             cert.seat_b, cert.predicted_margin))
    for k, v in m.items():
        print("        %s: own_snr=%s detect=%s" %
              (k, v.get("own_snr"), v.get("detect")), end="")
    print()


def section_legacy():
    print("=== 0. LEGACY CONSTRAINTS (this tree) ===")
    plan = pipeline.plan_lesson("onsite", band_pairs=[(0, 3)])
    assert plan.slot is not None and plan.slot.verified["ok"]
    print("  original_slot.py          : PASS  (original layout runs narrow course)")
    r = pipeline.perturb_seat(plan, "B2")
    assert not r["original_slot_still_ok"] and not r["ok_leak"]
    print("  near_board_recheck.py     : PASS  (changed seat fails isolation)")
    print()


def section_ordinary_and_variants():
    program = Program("narrow-lowband", (0, 3))
    config = ("sealed", "sealed")
    cw, exc = build_excitement(program, 0)
    base = certify(program, config, "A1", "B1", mode="onsite",
                   exc=exc, cert_id="CERT-A1-B1-narrow")
    cert = base["cert"]

    print("=== 1. ORDINARY CLASS (seats + certificate) ===")
    _cert_line("class certificate", cert)
    bookings = {"stu-1001": ("A1",), "stu-1002": ("B1",)}
    prep = PrepMaterial("SEC-A", program, config, cert, bookings)
    desk = AdmissionDesk(prep)
    content = "lesson_narrow_v1"

    print("  device preparation BEFORE play:")
    print("   ", prep.device_preparation())
    for stu, seat in (("stu-1001", "A1"), ("stu-1002", "B1")):
        desk.check_in(stu)
        a = desk.admit(stu, seat, content)
        print("  admit %s at %s -> %s (%s)" % (stu, seat, a.admitted, a.reason))
    rec1 = desk.play("stu-1001", content, 9.0)
    rec2 = desk.play("stu-1002", content, 9.0)
    print("  actual playback:", playback_summary(desk)["records"])
    print("  device preparation AFTER admission/play:")
    print("   ", prep.device_preparation(desk.ledger, content))
    print("  lookup by student id:")
    for stu in ("stu-1001", "stu-1002"):
        print("   ", desk.lookup(stu))
    print()

    # ---- variant 1: only the near-seat swap B1 -> B2 ------------------------
    print("=== 2. VARIANT: only swap B's seat B1 -> B2 (legal but under-isolated) ===")
    bookings_v1 = {"stu-1001": ("A1",), "stu-1002": ("B2",)}
    prep_v1 = PrepMaterial("SEC-A2", program, config, cert, bookings_v1,
                           awaiting_recheck=("B2",))
    recheck = certify(program, config, "A1", "B2", mode="onsite", exc=exc,
                      cert_id="CERT-A1-B2-recheck")
    _cert_line("re-check B2", recheck["cert"])
    print("  device preparation (requested B2 vs certificate):")
    print("   ", prep_v1.device_preparation())
    desk_v1 = AdmissionDesk(prep_v1)
    desk_v1.check_in("stu-1001")
    desk_v1.check_in("stu-1002")
    a1 = desk_v1.admit("stu-1001", "A1", "lesson_narrow_v2")
    a2 = desk_v1.admit("stu-1002", "B2", "lesson_narrow_v2")
    print("  admit A1 ->", a1.admitted, "|", a1.reason)
    print("  admit B2 ->", a2.admitted, "|", a2.reason)
    desk_v1.play("stu-1001", "lesson_narrow_v2", 10.0)
    print("  actual playback:", playback_summary(desk_v1)["records"])
    print("  [old certificate kept verbatim; B2 is NOT covered]")
    print()

    # ---- variant 2: restore plan, revoke only stu-1002's permit -----------
    print("=== 3. VARIANT: restore original plan, revoke ONLY stu-1002 permit ===")
    prep_v2 = PrepMaterial("SEC-A3", program, config, cert, bookings)  # unchanged
    desk_v2 = AdmissionDesk(prep_v2)
    desk_v2.check_in("stu-1001")
    desk_v2.check_in("stu-1002")
    desk_v2.revoke_permit("stu-1002")
    a1 = desk_v2.admit("stu-1001", "A1", "lesson_narrow_v3")
    a2 = desk_v2.admit("stu-1002", "B1", "lesson_narrow_v3")
    print("  admit A1 ->", a1.admitted, "|", a1.reason)
    print("  admit B1 ->", a2.admitted, "|", a2.reason)
    desk_v2.play("stu-1001", "lesson_narrow_v3", 10.0)
    print("  device preparation (equipment unchanged):")
    print("   ", prep_v2.device_preparation())
    print("  actual playback:", playback_summary(desk_v2)["records"])
    print()

    # ---- compact comparison ---------------------------------------------
    print("=== COMPARISON: device prep vs actual playback ===")
    rows = [
        ("1 ordinary", prep, desk),
        ("2 seat swap B2", prep_v1, desk_v1),
        ("3 revoke permit", prep_v2, desk_v2),
    ]
    for tag, p, d in rows:
        dp = p.device_preparation(d.ledger,
                                  content if tag == "1 ordinary"
                                  else ("lesson_narrow_v2" if tag == "2 seat swap B2"
                                        else "lesson_narrow_v3"))
        played = sorted({r.student for r in d.ledger.records})
        print("  %-16s prepared=%s unprepared=%s played_students=%s"
              % (tag, dp["prepared_seats"], dp["unprepared_requested_seats"],
                 played))
    print()
    return program, config, cert, exc


def section_shared_window():
    print("=== 4. ACCESSIBILITY TRANSFER + HEARING-AID VERIFICATION ===")
    print("  POLICY CHOSEN: keep the promise on the already-certifiable layout.")
    print("  Re-check triggers: %s"
          % recheck_triggers(seat_changed_to="B2", config_from=("sealed", "sealed"),
                             config_to=("sealed", "open"), tail_changed=True))
    print("  Eligible for EXISTING content while a re-check is pending:")
    print("    only the seats that already received it (append-only ledger);")
    print("    audio already handed to a present person cannot be recalled.")
    print()

    # 09:00-09:30 as minute-of-day: 540..570 (30 min capacity).
    window = OnSiteWindow("shared-onsite-AM", 540.0, 570.0)
    # Y: original morning hearing-aid verification.
    y = window.book("hearing-aid-verify(stu-2002)", "stu-2002", 540.0, 8.0)
    print("  hearing-aid verify  stu-2002 09:00 +8min -> accepted=%s (%s)"
          % (y.accepted, y.note))
    # X: temporary accessibility seat-transfer, verified at the new seat,
    #    also accepts rescheduling for this morning's class.
    x = window.book("access-transfer-recheck(stu-2001)", "stu-2001", 548.0, 6.0)
    print("  access transfer     stu-2001 09:08 +6min -> accepted=%s (%s)"
          % (x.accepted, x.note))
    print("  shared-window occupancy:")
    print("   ", json.dumps(window.occupancy(), ensure_ascii=False))
    print()
    return window


def section_late_lesson(window):
    print("=== 5. LATE SEAT-CHANGE EVIDENCE + EXTRA BOARD CHANGE ===")
    program = Program("narrow-lowband", (0, 3))
    old_config = ("sealed", "sealed")
    new_config = ("sealed", "open")           # extra board change while running
    cw, exc = build_excitement(program, 0)

    old_cert = certify(program, old_config, "A1", "B1", mode="onsite", exc=exc,
                       cert_id="CERT-running-A1-B1")["cert"]
    print("  running certificate: certified=%s seats=%s"
          % (old_cert.certified, old_cert.named_seats))

    # The extra board change forces a re-certification of the whole layout.
    board_recheck = certify(program, new_config, "A1", "B1", mode="onsite",
                            exc=exc, cert_id="CERT-recheck-board",
                            supersedes=old_cert.cert_id)
    _cert_line("board-move recheck", board_recheck["cert"])

    # The seat-change evidence arrives at 09:35 (minute 575) - after the
    # 09:30 (minute 570) window closed.
    late = window.book("access-transfer-recheck(stu-2001) LATE", "stu-2001",
                       575.0, 6.0, booked=True)
    print("  late seat-change evidence stu-2001 @09:35 +6min -> accepted=%s (%s)"
          % (late.accepted, late.note))
    # X accepts rescheduling (改约); Y is honored where it fits.
    print("  stu-2001 accepts reschedule (改约): yes")
    print("  shared-window occupancy after late arrival:")
    print("   ", json.dumps(window.occupancy(), ensure_ascii=False))
    print()

    # ---- actually run the lesson sheet -----------------------------------
    print("  --- actual lesson sheet run ---")
    bookings = {"stu-2001": ("A1",), "stu-2002": ("A1",)}   # both nominally at A1
    prep = PrepMaterial("SEC-LATE", program, new_config, board_recheck["cert"],
                        bookings, awaiting_recheck=("stu-2001@new-seat",))
    desk = AdmissionDesk(prep)
    content_existing = "lesson_existing_v1"   # already handed out before changes
    new_content = "lesson_after_board_move_v2"
    # Both students were present this morning.
    desk.check_in("stu-2001")
    desk.check_in("stu-2002")
    # Historical fact: existing audio was delivered at A1 under the OLD
    # certificate, before the board moved.  Append-only - cannot be recalled.
    desk.ledger.record(prep.session_id, "stu-2001", "A1", content_existing, 540.5)
    desk.ledger.record(prep.session_id, "stu-2002", "A1", content_existing, 540.5)

    # EXISTING content stays listenable at the seats that already received it.
    e1 = desk.admit("stu-2001", "A1", content_existing)
    e2 = desk.admit("stu-2002", "A1", content_existing)
    print("  existing content stu-2001 A1 ->", e1.admitted, "|", e1.reason)
    print("  existing content stu-2002 A1 ->", e2.admitted, "|", e2.reason)

    # NEW content needs a certified seat for the NEW board position.  The
    # board move (sealed/sealed -> sealed/open) fails A1/B1, so it is blocked.
    a1 = desk.admit("stu-2001", "A1", new_content)
    a2 = desk.admit("stu-2002", "A1", new_content)
    print("  new content stu-2001 A1 ->", a1.admitted, "|", a1.reason)
    print("  new content stu-2002 A1 ->", a2.admitted, "|", a2.reason)

    # X's accessibility transfer to the unproven new seat cannot be fulfilled
    # this morning: late evidence + board move + shared window closed.  Consent
    # for the new seat exists; the block is certification, not consent.
    desk.grant_consent("stu-2001", ("B2",))
    transfer = desk.admit("stu-2001", "B2", new_content)
    print("  access transfer stu-2001 B2 (morning) ->", transfer.admitted,
          "|", transfer.reason, "  <-- UNFULFILLABLE this morning")

    # Real playback: existing content is kept (cannot be recalled) - it was
    # already played at 540.5 before the board moved; the append-only ledger
    # stands as evidence.  New content attempts are refused because no seat is
    # certified for the new board position.
    for stu in ("stu-2001", "stu-2002"):
        try:
            desk.play(stu, new_content, 10 * 60 + 20)
        except PermissionError as e:
            print("  play %s new content refused: %s" % (stu, e))

    print()
    print("  ACTUAL PLAYBACK:", playback_summary(desk)["records"])
    print("  SEATING (actual):", desk.seated)
    print("  lookup by student id:")
    for stu in ("stu-2001", "stu-2002"):
        print("   ", desk.lookup(stu))

    print()
    print("  --- report ---")
    report = {
        "session_id": prep.session_id,
        "policy": "keep promise on already-certifiable layout",
        "old_cert_kept_verbatim": old_cert.cert_id,
        "new_cert_supersedes": board_recheck["cert"].supersedes,
        "entry_point": prep.entry_point,
        "actual_playback": playback_summary(desk),
        "seats": desk.seated,
        "on_site_window": window.occupancy(),
        "unfulfillable": {
            "item": "stu-2001 accessibility seat-transfer to the new seat this "
                    "morning",
            "why": "seat-change evidence arrived 09:35 after the 09:30 shared "
                   "window closed, and an extra board change (sealed->sealed/open)"
                   " required a fresh whole-layout re-check",
            "disposition": "rescheduled (改约 accepted by stu-2001); existing "
                           "delivered audio kept, new content blocked pending "
                           "certificate",
        },
        "eligible_existing_content_seats":
            sorted(desk.ledger.delivered_seats(prep.session_id, content_existing)),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report, desk


def main(out_dir="out"):
    os.makedirs(out_dir, exist_ok=True)
    section_legacy()
    program, config, cert, exc = section_ordinary_and_variants()
    window = section_shared_window()
    report, desk = section_late_lesson(window)
    with open(os.path.join(out_dir, "admission_report.json"), "w") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
    print("\nReport: %s" % os.path.join(out_dir, "admission_report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "out"))
