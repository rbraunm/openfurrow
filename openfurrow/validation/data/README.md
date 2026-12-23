# Published data

The data `openfurrow validate` and the tests analyse: transcribed or exported from cited sources, not vendored datasets.
agridat (Kevin Wright) is MIT-licensed; what comes through it cites both agridat and the original source.

## yatesOatsVariety.csv

A single-factor randomized complete block design: 3 oat varieties (Golden rain,
Marvellous, Victory) across 6 blocks, one yield value per plot (long format:
`treatment, block, yield`). This is the published-table anchor for the RCBD ANOVA
-- its ANOVA table is documented, so it pins the analyzer's output independently of
statsmodels.

- Source: Yates (1935), as reproduced in standard worked RCBD examples.
- Published ANOVA: block df 5 SS 3969 MS 794 F 5.28 p 0.012; variety df 2 SS 447
  MS 223 F 1.49 p 0.272; residuals df 10 SS 1503 MS 150.

## stirretBorers.csv

A single-factor randomized complete block design from a crop-protection trial:
4 treatments (None, Early, Late, Both) across 15 blocks, with two numeric borer
counts per plot (long format: `block, trt, count1, count2`). This is the primary
realistic case -- real count data at a larger scale than Yates, exercising
multi-assessment analysis and, because the count1 treatment effect is
significant, the Protected LSD letter separation into multiple groups.

- Source: Stirrett, Beall & Timonin (1937), Scientific Agriculture 17:587-591,
  Table 2; obtained via the Rdatasets agridat CSV mirror (Vincent Arel-Bundock),
  dataset `agridat/stirret.borers`. Block labels B1-B15 mapped to integers 1-15.
- Known answer (count1 treatment means, from the agridat documentation): None
  61.13333, Early 62.93333, Late 40.93333, Both 47.86667.
- Cross-check: statsmodels on the same data reproduces the analyzer's full ANOVA
  table for both counts (block/treatment/error SS, df, F, p).

## clewerWheat.csv

A randomized complete block design comparing three new wheat varieties (V2, V3, V4) with
a standard (V1) in 3 blocks, grain yield in t/ha, with the row and column of every plot
(`row, col, block, gen, yield`). The second published-table anchor, and the one trial in
the suite entered with the layout it was grown in instead of a generated one.

- Source: Clewer & Scarisbrick (2001), Practical Statistics and Experimental Design for
  Plant and Crop Science, Example 10.1, Table 10.1; via agridat 1.27 (MIT),
  `data/clewer.wheat.txt`.
- Published ANOVA: block df 2 SS 9.78 MS 4.89 F 12.22; variety df 3 SS 6.63 MS 2.21
  F 5.52; error df 6 SS 2.40 MS 0.40; variety means 6.50, 7.60, 6.60, 8.30.

## stroupNIN.csv

The Nebraska Intrastate Nursery wheat trial: 56 varieties in 4 replications, 224 plots in a
field of 11 rows and 22 columns, grain yield in bushels per acre, with the row and column of
every plot (`rep, gen, row, col, yield`). The trial the literature on spatial adjustment is
worked on, and the second trial in the suite entered with the layout it was grown in.

- Source: Stroup, Baenziger & Mulitze (1994), Removing spatial variation from wheat yield
  trials: a comparison of methods, Journal of Production Agriculture 7:339-349; via agridat
  1.25 (MIT), dataset `stroup.nin`. The 18 filler plots of the field, which have no
  replication and no yield, are left out; the 224 plots of the trial are all recorded.
- Known answer (from the agridat documentation and the paper): the trial is laid out as four
  replications of 56 plots each, and the randomized-complete-block analysis of it is the one
  the paper improves on by taking the field's variation out.

## gomezSeedRate.csv

A randomized complete block design of six rice seeding rates (25 to 150 kg seed/ha) in 4
blocks, grain yield in kg/ha (`rate, rep, yield`). A published table with its CV, and a
treatment effect that is not significant.

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables
  2.5 and 2.6; obtained via the Rdatasets agridat CSV mirror, dataset
  `agridat/gomez.seedrate`. agridat notes the data are used with permission of K. A. Gomez.
- Published ANOVA: treatment SS 1,198,331; error df 15 SS 1,658,376 MS 110,558; F 2.17;
  CV 6.7%.
- The same book's missing-data examples take values of this table as missing: sections
  7.1.2.1 (Tables 7.1 to 7.3) and 7.1.2.6 (Tables 7.9 and 7.10), checked in
  `tests/testMissingPlotsPublished.py`.

## gomezSplitPlot.csv

A split-plot trial of six nitrogen levels (main plots) and four rice varieties (subplots)
in three replications, grain yield in kg/ha (`nitrogen, variety, replication, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table
  3.7; the ANOVA it is checked against is Table 3.10. Transcribed from the book; the
  transcription is checked against the book's printed replication, factor and cell
  totals.

## gomezFactorial.csv

A factorial trial of three rice varieties and five nitrogen rates in a randomized complete
block design with four replications, grain yield in t/ha (`variety, nitrogen, replication,
yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table
  3.3; the analysis it is checked against follows in section 3.3. Transcribed from the
  book; the transcription is checked against the book's printed replication, factor, cell
  and grand totals.

## gomezLarvae.csv

Living larvae on rice under nine insecticide treatments in four replications of a
randomized complete block design (`treatment, replication, larvae`), analysed as
log10(count + 1).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table
  7.14; obtained via the Rdatasets agridat CSV mirror, dataset `agridat/gomez.nonnormal1`.
  The analysis it is checked against is Tables 7.16 and 7.17.

## gomezHerbicide.csv

Rice grain yield under eleven weed-control treatments in a completely randomized design
with unequal replication, four treatments on three plots and seven on four
(`treatment, replicate, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table
  2.3; the ANOVA it is checked against is Table 2.4. Transcribed from the book and checked
  against its printed treatment totals and grand total (103,301).
- Published ANOVA: treatment df 10 SS 15,090,304 MS 1,509,030 F 8.55; error df 29
  SS 5,119,420 MS 176,532; total df 39 SS 20,209,724; cv 16.3%.

## gomezInsecticide.csv

Rice grain yield under seven insecticide treatments in a completely randomized design
with four replications (`treatment, replicate, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table
  2.1; the ANOVA it is checked against is Table 2.2. Transcribed from the book and checked
  against its printed treatment totals and grand total.

## gomezLatinSquare.csv

Grain yield (t/ha) of three promising maize hybrids (A, B, D) and a check (C) in a 4 x 4 Latin
square (`row, column, treatment, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table 2.7; the
  ANOVA it is checked against is Table 2.8. Transcribed and checked against the printed row,
  column and grand totals (5.620, 5.350, 5.225, 5.170; 6.350, 4.395, 6.145, 4.475; 21.365).

## gomezStripPlot.csv

A strip-plot trial of six rice varieties (strips along) and three nitrogen rates (strips across)
in three replications, grain yield in kg/ha (`variety, nitrogen, replication, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table 3.11, with
  the ANOVA of Table 3.15; via agridat 1.27 (MIT), `gomez.stripplot`. agridat notes the data are
  used with permission of K. A. Gomez.

## gomezWetDry.csv

Grain yield of rice (t/ha) at five nitrogen rates in three replications of a randomized complete
block design, in a dry and a wet season (`season, nitrogen, rep, yield`).

- Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, page 318; via agridat
  1.27 (MIT), `gomez.wetdry`. The tests hold the combined analysis over the seasons against R's.

## fisherBarley.csv

Yields of five barley varieties at six stations in Minnesota in 1931 and 1932, each the total of three plots
(`station, year, variety, yield`).

- Source: Fisher (1935), The Design of Experiments, from Immer, Hayes & Powers (1934); via agridat 1.27 (MIT),
  `fisher.barley`. R's MASS package holds the same yields as `immer`. The tests take each station as a trial with
  its years as blocks and hold the analysis over the stations against R's.

## beallWebworms.csv

Webworms counted in 25 unit areas of each plot of a sugar beet field: 13 blocks, no treatment (T1), a contact spray
(T2), lead arsenate (T3) and both (T4) (`block, treatment, unit, count`; the unit areas are numbered along the rows).

- Source: Beall (1940), Ecology 21:460-474, Table 6; via agridat 1.27 (MIT), `beall.webworms`. The tests hold the
  analysis of the plots' means and sums against R's.

## johnAlphaLattice.csv

Dry matter yield (t/ha) of 24 spring oat varieties in three replications, each of six incomplete blocks of four plots,
at Craibstone near Aberdeen (`replicate, block, variety, yield`), the plots in field order.

- Source: John & Williams (1995), Cyclic and Computer Generated Designs, page 146; via agridat 1.27 (MIT), `john.alpha`.
- Known answers: residual variance 0.0852 and block variance 0.0619 with random blocks, the mean variance of a difference
  0.07010875 (agridat's documentation, from ASReml and lme4); the analysis within blocks is held against R's.
