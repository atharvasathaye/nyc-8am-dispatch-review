# 75-second walkthrough script

For a screen recording or a live demo. Start the app with `python -m dispatch_review.cli demo --serve`
(offline sample) or `streamlit run app/dashboard.py` after a real-data build. Times are cumulative.

| Time | Screen | Say |
|---|---|---|
| 0:00 | Monday page | "It's 8 AM Monday. Last week more rides waited over ten minutes for pickup. The question is whether places got worse or the mix of rides changed." |
| 0:12 | Monday page, the split bar | "This splits the change into ride mix and what happened within comparable zones and hours. Only the within part is something an ops team can fix." |
| 0:25 | Monday page, five picks | "We can only investigate five places a week, so these are ranked by extra late rides they caused, with a lower bound. If nothing clears the bar, it says hold." |
| 0:38 | Challenge page, toggle "Hold the ride mix constant" | "Here's a city alert. Holding the mix constant, the rise shrinks. The search tried a fixed number of comparisons, shown here, so this is exploratory." |
| 0:50 | Replay page, move the week slider, press "Reveal next week" | "To check the ranking honestly, I replay past Mondays using only data available then, then reveal what happened the next week." |
| 1:02 | Replay summary | "On the locked holdout weeks, compared with the strongest simple rule, this is the result, with its uncertainty." |
| 1:10 | Data trust page | "Every ride is accounted for, with one reason for each exclusion. That's the 75 seconds." |
