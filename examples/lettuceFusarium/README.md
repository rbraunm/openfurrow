# A demonstration: Fusarium wilt of lettuce

Two trials to show OpenFurrow with. **Every number is invented**, and the varieties are called Variety 1 to 12. Only the
shape is that of real trials in the desert Southwest: twelve varieties in four replicates in infested soil, fifty plants
of each plot scored from 0 (no symptoms) to 4 (dead), and the share of marketable heads.

```bash
python examples/lettuceFusarium/makeStore.py lettuce.db
openfurrow serve lettuce.db          # then open http://127.0.0.1:8420
```

## Ten minutes

1. **The finished trial, `LFW-2025`.** Its page shows the field as it was laid out, drawn from a recorded seed.
2. **The report.** Mean severity of each variety with letters, the analysis of variance, the assumption checks, a chart.
   Print it, or download it as a Word file. Plot 307 was flooded: the report says so, leaves the plot out, and says
   how the missing plot was dealt with.
3. **Fifty plants are not fifty replicates.** The scores of a plot's plants give one value for the plot; the error has 32
   degrees of freedom, not two thousand.
4. **Where a number comes from.** The history of a value, the audit log, the analysis kept for the field day, which gives the
   same numbers again.
5. **Check it elsewhere.** *Take the data* gives a table of plots, a program for R and one for SAS that fit the same model.
6. **Next season, `LFW-2026`.** Made from the first trial's protocol with a new layout, and ready to rate. Open *Rate in the field*
   on a phone: a button for each score, plant after plant, without a connection if need be. *Plot labels* prints a label for
   every plot whose code opens that plot.
7. **Both seasons together**, under *Several trials together*, once the second has values.
