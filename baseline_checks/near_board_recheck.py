"""A seat change requires new certification even with the same program."""
from sonic_lab import pipeline

plan = pipeline.plan_lesson("onsite", band_pairs=[(0, 3)])
result = pipeline.perturb_seat(plan, "B2")
assert not result["original_slot_still_ok"] and not result["ok_leak"]
print("The changed seat failed the isolation check.")
