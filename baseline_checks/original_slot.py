"""The original layout can run the narrow-margin synthetic course."""
from sonic_lab import pipeline

plan = pipeline.plan_lesson("onsite", band_pairs=[(0, 3)])
assert plan.slot is not None and plan.slot.verified["ok"]
print("The original lesson layout passed its contract.")
