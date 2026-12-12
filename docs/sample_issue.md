# Sample issue

An example of how a problem found in review is written up. It is illustrative.

**Title:** Weekly picks should hold when last week has a missing provider day

**What happened.** In a replay week where one provider's file had a partial day, the zone's
late share looked worse because its on-time rides from that provider were missing.

**Why it matters.** A review spent on a data gap is a wasted review.

**Proposed fix.** Before picking, check each zone-week's provider mix against its baseline. If
a provider's share drops by more than half, mark the zone "hold: data gap" instead of picking it.

**How to check.** Add a fault fixture that removes one provider for one day and assert the zone
is held, not picked.

**Out of scope.** Changing the late threshold.
