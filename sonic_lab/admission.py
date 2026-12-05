"""Admission desk, certificates, playback ledger and on-site re-check policy.

This is the *operational* layer on top of the acoustic toolkit.  The physics
(``estimate``/``schedule``/``simulator``) decides what a given program, board
position and seat pair can certify.  This module decides what may actually be
*admitted*, *seated* and *played*, and — crucially — how a late change ripples
through an already-running lesson.

Ground rules enforced here
--------------------------
1. A class being booked is NOT the same as every seat passing.  A
   :class:`Certificate` covers exactly the observer seats that were verified;
   no other seat inherits it.
2. Stopping / moving a board never *silently rewrites* an old certificate.  A
   change produces a NEW certificate record; the old one is kept verbatim
   (``Certificate.supersedes`` points one way only).
3. The original program always plays from the SAME entry point
   (``PrepMaterial.entry_point``).
4. Audio already delivered to a person who was present cannot be recalled.  The
   :class:`PlaybackLedger` is append-only; once a seat has heard a content id it
   stays eligible to keep listening to *that existing content*, and nothing
   else, while a re-check is pending.

Policy chosen (the prompt allows either)
---------------------------------------
**Keep the promise on the already-certifiable layout.**  We do not upgrade a
requested seat on the strength of a class-level booking, and we do not
retroactively invalidate delivered audio.  A change triggers a re-check; while
the re-check is pending the only seats eligible to hear EXISTING content are
those that already received it (audio cannot be recalled).  New content waits
for a passing certificate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from . import estimate, schedule
from .model import (
    BIAS_ADAPTIVE_DB, BIAS_FIXED_DB, FIXED_UNCERTAINTY_DB, LEGAL_CONFIGS,
    TAIL_SHORT, make_layout,
)
from .schedule import design_courseware, predict, verify_slot

BandPair = Tuple[int, int]
Config = Tuple[str, str]


# --------------------------------------------------------------------------- #
# Program / excitement
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Program:
    """The *real* program: a name plus the two private bands it uses."""

    name: str
    band_pair: BandPair

    @property
    def label(self) -> str:
        return "%s[%d/%d]" % (self.name, self.band_pair[0], self.band_pair[1])


def build_excitement(program: Program, offset: int = 0,
                     tail: Sequence[Tuple[int, float]] = TAIL_SHORT):
    """Assemble the shared beat grid for ``program`` at ``offset``."""
    cw = design_courseware(program.name, {"A": program.band_pair[0],
                                          "B": program.band_pair[1]}, tail=tail)
    exc = make_layout(cw.mask_template, offset, cw.priv_a_rel, cw.priv_b_rel,
                      cw.priv_band, tail=tail)
    return cw, exc


# --------------------------------------------------------------------------- #
# Certificate
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Certificate:
    """A named proof that a (program, board position, seat pair) passed.

    Only the named observer seats are covered.  A certificate is issued from an
    offline audit (``fixed``) or an on-site measurement (``onsite``); depending
    on that, it had to clear a different uncertainty buffer.
    """

    cert_id: str
    program: str
    band_pair: BandPair
    config: Config
    seat_a: str
    seat_b: str
    mode: str
    predicted_margin: float
    measured: Dict[str, Dict[str, float]]
    certified: bool
    supersedes: Optional[str] = None

    @property
    def named_seats(self) -> Tuple[str, str]:
        return (self.seat_a, self.seat_b)

    @property
    def covered_seats(self) -> Tuple[str, ...]:
        return self.named_seats if self.certified else ()

    def covers(self, seat: str) -> bool:
        return self.certified and seat in self.covered_seats


def _measured_summary(v: Dict[str, object]) -> Dict[str, Dict[str, float]]:
    return {k: {kk: round(float(vv), 3) for kk, vv in m.items()
               if isinstance(vv, (int, float))}
            for k, m in v["measured"].items()}


def certify(program: Program, config: Config, seat_a: str, seat_b: str,
            mode: str = "onsite", cert_id: Optional[str] = None,
            tail: Sequence[Tuple[int, float]] = TAIL_SHORT,
            exc=None, supersedes: Optional[str] = None) -> Dict[str, object]:
    """Issue (or refuse) a certificate for a pinned layout.

    ``exc`` lets a re-check reuse the *same* morning lesson rather than a
    freshly built one.  Returns a dict with ``cert``, the raw ``verify`` result
    and the assembled ``excitement``.
    """
    if mode not in ("fixed", "onsite"):
        raise ValueError("mode must be 'fixed' or 'onsite'")
    if exc is None:
        _, exc = build_excitement(program, 0, tail)
    bias = BIAS_FIXED_DB if mode == "fixed" else BIAS_ADAPTIVE_DB
    buffer = FIXED_UNCERTAINTY_DB if mode == "fixed" else 0.0
    iso = estimate.iso_lower_bounds(config, bias_db=bias)
    pred = predict(exc, config, iso, seat_a, seat_b)
    v = verify_slot(exc, config, seat_a, seat_b)
    certified = bool(pred["margin"] >= buffer and v["ok"])
    cid = cert_id or "%s_%s_%s_%s_%s" % (program.name, config[0], config[1],
                                         seat_a, seat_b)
    cert = Certificate(
        cert_id=cid, program=program.name, band_pair=program.band_pair,
        config=tuple(config), seat_a=seat_a, seat_b=seat_b, mode=mode,
        predicted_margin=round(float(pred["margin"]), 3),
        measured=_measured_summary(v), certified=certified,
        supersedes=supersedes,
    )
    return {"cert": cert, "verify": v, "predicted": pred,
            "excitement": exc, "bias_db": bias, "buffer_db": buffer}


# --------------------------------------------------------------------------- #
# Re-check triggers
# --------------------------------------------------------------------------- #
def recheck_triggers(*, seat_changed_to: Optional[str] = None,
                     config_from: Optional[Config] = None,
                     config_to: Optional[Config] = None,
                     tail_changed: bool = False,
                     program_changed: bool = False) -> List[str]:
    """Which kinds of change force a fresh measurement."""
    t: List[str] = []
    if seat_changed_to is not None:
        t.append("seat_change->%s" % seat_changed_to)
    if config_to is not None and (config_from != config_to):
        t.append("board_change:%s->%s" % ("/".join(config_from) if config_from
                                         else "?", "/".join(config_to)))
    if tail_changed:
        t.append("board_tail_lengthened")
    if program_changed:
        t.append("program_change")
    return t


# --------------------------------------------------------------------------- #
# Prep material derived from program + boards + usable seats + audit
# --------------------------------------------------------------------------- #
@dataclass
class PrepMaterial:
    """Named teaching-prep packet handed to the admission desk.

    Built from the real program, the chosen board positions, each student's
    actually usable seats (booking + consent) and the certificate from this
    audit.  ``awaiting_recheck`` lists seats that were requested but are not
    yet proven.
    """

    session_id: str
    program: Program
    config: Config
    cert: Certificate
    bookings: Dict[str, Tuple[str, ...]]
    entry_point: str = "original_program"
    awaiting_recheck: Tuple[str, ...] = ()

    @property
    def certified_seats(self) -> Tuple[str, ...]:
        return tuple(s for s in self.cert.covered_seats)

    def configured_seats(self) -> Tuple[str, ...]:
        """Seats that are both requested (booked) and certified."""
        return tuple(s for s, seats in self.bookings.items()
                     if any(x in self.cert.covered_seats for x in seats))

    def device_preparation(self, ledger: Optional["PlaybackLedger"] = None,
                           content_id: Optional[str] = None) -> Dict[str, object]:
        """What the room/seat equipment is actually signed off to play."""
        certified = list(self.certified_seats)
        booked = sorted({s for seats in self.bookings.values() for s in seats})
        prepared = [s for s in booked if s in certified]
        unprepared = [s for s in booked if s not in certified]
        eligible = []
        if ledger is not None and content_id is not None:
            eligible = sorted(ledger.delivered_seats(self.session_id, content_id))
        return {
            "session_id": self.session_id,
            "program": self.program.label,
            "board_positions": list(self.config),
            "entry_point": self.entry_point,
            "cert_id": self.cert.cert_id,
            "certified_seats": certified,
            "booked_seats": booked,
            "prepared_seats": prepared,
            "unprepared_requested_seats": unprepared,
            "awaiting_recheck": list(self.awaiting_recheck),
            "eligible_existing_content_seats": eligible,
        }


# --------------------------------------------------------------------------- #
# Playback ledger (append-only: delivered audio cannot be recalled)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PlaybackRecord:
    session_id: str
    student: str
    seat: str
    content_id: str
    start_min: float
    delivered: bool = True


class PlaybackLedger:
    """Append-only record of what was actually played to whom.

    There is deliberately no ``remove`` / ``edit`` API: once a track reaches a
    person who was present, it cannot be recalled.
    """

    def __init__(self) -> None:
        self._records: List[PlaybackRecord] = []

    @property
    def records(self) -> Tuple[PlaybackRecord, ...]:
        return tuple(self._records)

    def record(self, session_id: str, student: str, seat: str,
               content_id: str, start_min: float) -> PlaybackRecord:
        rec = PlaybackRecord(session_id, student, seat, content_id,
                             float(start_min), True)
        self._records.append(rec)          # append-only
        return rec

    def delivered_seats(self, session_id: str, content_id: str) -> Set[str]:
        return {r.seat for r in self._records
                if r.session_id == session_id and r.content_id == content_id
                and r.delivered}

    def delivered_to(self, session_id: str, student: str,
                     content_id: str) -> bool:
        return any(r.session_id == session_id and r.student == student
                   and r.content_id == content_id and r.delivered
                   for r in self._records)

    def first_start(self, student: str) -> Optional[float]:
        starts = [r.start_min for r in self._records if r.student == student]
        return min(starts) if starts else None


# --------------------------------------------------------------------------- #
# Admission desk
# --------------------------------------------------------------------------- #
@dataclass
class Admission:
    student: str
    seat: str
    admitted: bool
    reason: str


class AdmissionDesk:
    """Owns actual attendance, seat-adjustment consent and real playback.

    Everything it acts on comes from a :class:`PrepMaterial`; it never invents
    a certificate.  New content needs a certified seat; existing delivered
    content remains listenable (cannot be recalled).
    """

    def __init__(self, prep: PrepMaterial) -> None:
        self.prep = prep
        self.ledger = PlaybackLedger()
        self.present: Dict[str, bool] = {}
        self.consent: Dict[str, Set[str]] = {s: set(seats)
                                             for s, seats in prep.bookings.items()}
        self.permits: Dict[str, bool] = {s: True for s in prep.bookings}
        self.seated: Dict[str, str] = {}
        self._admitted_content: Dict[str, Set[str]] = {}

    # -- facts the desk holds ------------------------------------------------
    def check_in(self, student: str) -> None:
        """Record actual attendance (实到)."""
        self.present[student] = True

    def grant_consent(self, student: str, seats: Sequence[str]) -> None:
        self.consent.setdefault(student, set()).update(seats)

    def revoke_permit(self, student: str) -> None:
        """Revoke only this person's admission permit (layout untouched)."""
        self.permits[student] = False

    # -- admission / seating ------------------------------------------------
    def admit(self, student: str, seat: str, content_id: str) -> Admission:
        if not self.present.get(student):
            return Admission(student, seat, False, "not checked in (no actual attendance)")
        if not self.permits.get(student, False):
            return Admission(student, seat, False, "admission permit revoked")
        if seat not in self.consent.get(student, set()):
            return Admission(student, seat, False,
                             "no seat-adjustment consent for %s" % seat)
        # Existing content the student already received may always be kept.
        if self.ledger.delivered_to(self.prep.session_id, student, content_id) \
                and self._seat_heard(student, seat, content_id):
            self.seated[student] = seat
            self._admitted_content.setdefault(student, set()).add(content_id)
            return Admission(student, seat, True,
                             "existing content: already delivered, cannot be recalled")
        if seat in self.prep.cert.covered_seats:
            self.seated[student] = seat
            self._admitted_content.setdefault(student, set()).add(content_id)
            return Admission(student, seat, True, "seat covered by certificate")
        return Admission(student, seat, False,
                         "seat %s not certified; re-check required" % seat)

    def _seat_heard(self, student: str, seat: str, content_id: str) -> bool:
        return any(r.student == student and r.seat == seat
                   and r.content_id == content_id and r.delivered
                   for r in self.ledger.records)

    def play(self, student: str, content_id: str,
             start_min: float) -> PlaybackRecord:
        """Actually play (实播).  Requires the student to be seated for it."""
        if student not in self.seated:
            raise PermissionError("student %s is not admitted/seated" % student)
        if content_id not in self._admitted_content.get(student, set()):
            raise PermissionError("student %s not admitted for %s"
                                  % (student, content_id))
        return self.ledger.record(self.prep.session_id, student,
                                  self.seated[student], content_id, start_min)

    # -- lookup by the student's own id ------------------------------------
    def lookup(self, student_id: str) -> Dict[str, object]:
        """The student's approved lesson segment and when it actually began."""
        certified = [s for s in self.prep.bookings.get(student_id, ())
                     if s in self.prep.cert.covered_seats]
        recs = [r for r in self.ledger.records if r.student == student_id]
        # Seats the student is cleared to keep listening to EXISTING content on,
        # even though the new certificate no longer covers them.
        existing_seats = sorted({r.seat for r in recs if r.delivered})
        approved = {
            "student": student_id,
            "session_id": self.prep.session_id,
            "approved_segment": self.prep.program.label,
            "approved_seats": certified,
            "existing_content_seats": existing_seats,
            "entry_point": self.prep.entry_point,
            "actual_start_min": self.ledger.first_start(student_id),
            "plays": [{"content": r.content_id, "seat": r.seat,
                       "start_min": r.start_min} for r in recs],
        }
        if not certified and recs:
            approved["note"] = ("no seat on the current certificate; may keep "
                                "only the existing delivered content")
        return approved


# --------------------------------------------------------------------------- #
# Actual playback summary
# --------------------------------------------------------------------------- #
def playback_summary(desk: AdmissionDesk) -> Dict[str, object]:
    recs = desk.ledger.records
    return {
        "session_id": desk.prep.session_id,
        "entry_point": desk.prep.entry_point,
        "records": [{"student": r.student, "seat": r.seat,
                     "content": r.content_id, "start_min": r.start_min}
                    for r in recs],
        "seats_played": sorted({r.seat for r in recs}),
        "delivered": len(recs),
    }


# --------------------------------------------------------------------------- #
# Shared on-site measurement window
# --------------------------------------------------------------------------- #
@dataclass
class OnSiteBooking:
    label: str
    student: str
    start_min: float
    duration_min: float
    accepted: bool
    note: str = ""


@dataclass
class OnSiteWindow:
    """A single shared, measurable on-site interval.

    Both students draw on the SAME interval; a booking must fit wholly inside
    it.  Late requests that no longer fit are rescheduled, not crammed in.
    """

    name: str
    start_min: float
    end_min: float
    bookings: List[OnSiteBooking] = field(default_factory=list)

    @property
    def capacity_min(self) -> float:
        return float(self.end_min - self.start_min)

    def book(self, label: str, student: str, start_min: float,
             duration_min: float, booked: bool = True) -> OnSiteBooking:
        end = start_min + duration_min
        fits = booked and start_min <= self.end_min and end <= self.end_min \
            and start_min >= self.start_min
        if fits:
            b = OnSiteBooking(label, student, start_min, duration_min, True,
                              "measured in shared window")
        elif not booked:
            b = OnSiteBooking(label, student, start_min, duration_min, False,
                              "not booked into this window; rescheduled")
        else:
            b = OnSiteBooking(label, student, start_min, duration_min, False,
                              "arrival too late to fit shared window; rescheduled")
        self.bookings.append(b)
        return b

    def occupancy(self) -> Dict[str, object]:
        accepted = [b for b in self.bookings if b.accepted]
        used = sorted((b.start_min, b.start_min + b.duration_min, b.label)
                      for b in accepted)
        return {
            "window": self.name,
            "interval_min": [self.start_min, self.end_min],
            "capacity_min": self.capacity_min,
            "bookings": [{"label": b.label, "student": b.student,
                          "start_min": b.start_min,
                          "duration_min": b.duration_min,
                          "accepted": b.accepted, "note": b.note}
                         for b in self.bookings],
            "used_intervals": used,
            "used_min": sum(b.duration_min for b in accepted),
        }
