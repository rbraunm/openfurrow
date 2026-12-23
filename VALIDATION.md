# Statistical validation

OpenFurrow 0.1.0.dev0: 117 of 117 published figures reproduced, in 13 analyses. `openfurrow validate` computes them again on the machine it runs on; the project's tests do so for every change.

A figure agrees when the computed value, rounded as the source prints it, is the printed one. Where a source rounded before it computed further, the allowed difference and its reason stand beside the figure.

## Randomized complete blocks: oat varieties

Source: Yates (1935), Complex Experiments; the variety table as reproduced in worked examples.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| blocks, sum of squares | 3969 | 3968.82 | yes |
| varieties, sum of squares | 447 | 446.59 | yes |
| error, sum of squares | 1503 | 1503.33 | yes |
| blocks, F | 5.28 | 5.2801 | yes |
| varieties, F | 1.49 | 1.4853 | yes |
| blocks, P | 0.012 | 0.01244 | yes |
| varieties, P | 0.272 | 0.27239 | yes |

## Randomized complete blocks: wheat varieties

Source: Clewer & Scarisbrick (2001), Practical Statistics and Experimental Design for Plant and Crop Science, Example 10.1.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| blocks, sum of squares | 9.78 | 9.7800 | yes |
| varieties, sum of squares | 6.63 | 6.6300 | yes |
| error, sum of squares | 2.40 | 2.4000 | yes |
| total, sum of squares | 18.81 | 18.8100 | yes |
| varieties, mean square | 2.21 | 2.2100 | yes |
| error, mean square | 0.40 | 0.4000 | yes |
| blocks, F | 12.22 | 12.2250 | yes, within 0.0055: the exact ratio is 12.225 |
| varieties, F | 5.52 | 5.5250 | yes, within 0.0055: the exact ratio is 5.525 |
| mean of V1 | 6.50 | 6.5000 | yes |
| mean of V2 | 7.60 | 7.6000 | yes |
| mean of V3 | 6.60 | 6.6000 | yes |
| mean of V4 | 8.30 | 8.3000 | yes |

## Randomized complete blocks: rice seeding rates

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 2.5 and 2.6.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| rates, sum of squares | 1198331 | 1198330.83 | yes |
| error, sum of squares | 1658376 | 1658376.17 | yes |
| error, mean square | 110558 | 110558.41 | yes |
| rates, F | 2.17 | 2.1678 | yes |
| coefficient of variation, % | 6.7 | 6.704 | yes |

## Completely randomized: rice insecticides

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 2.1 and 2.2.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| treatments, degrees of freedom | 6 | 6.00 | yes |
| error, degrees of freedom | 21 | 21.00 | yes |
| treatments, sum of squares | 5587174 | 5587174.93 | yes, within 1: the book subtracts a correction factor it had rounded |
| total, sum of squares | 7577412 | 7577412.43 | yes, within 1: the book subtracts a correction factor it had rounded |
| error, sum of squares | 1990238 | 1990237.50 | yes, within 1: the book takes it as a difference of figures it had rounded |
| treatments, F | 9.83 | 9.8255 | yes |
| coefficient of variation, % | 15.1 | 15.093 | yes |
| grand mean | 2040 | 2039.64 | yes |

## Completely randomized with unequal replication: rice herbicides

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 2.3 and 2.4.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| treatments, sum of squares | 15090304 | 15090304.47 | yes |
| treatments, mean square | 1509030 | 1509030.45 | yes |
| error, sum of squares | 5119420 | 5119419.50 | yes, within 1: the book takes it as a difference of figures it had rounded |
| error, mean square | 176532 | 176531.71 | yes |
| total, sum of squares | 20209724 | 20209723.98 | yes |
| treatments, F | 8.55 | 8.5482 | yes |
| mean of handweeding | 2798 | 2798.00 | yes |
| mean of the control | 1237 | 1237.25 | yes |
| coefficient of variation, % | 16.3 | 16.266 | yes |

## Two factors in blocks: rice variety by nitrogen

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Table 3.3 and section 3.3.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| replications, sum of squares | 2.599 | 2.59982 | yes, within 0.001: the book subtracts a correction factor it had rounded |
| variety, sum of squares | 1.052 | 1.05278 | yes, within 0.001: the book subtracts a correction factor it had rounded |
| nitrogen, sum of squares | 41.234 | 41.23475 | yes, within 0.001: the book subtracts a correction factor it had rounded |
| variety by nitrogen, sum of squares | 2.292 | 2.29073 | yes, within 0.0015: the book takes it as a difference of figures it had rounded |
| error, sum of squares | 6.353 | 6.35280 | yes, within 0.0015: the book takes it as a difference of figures it had rounded |
| total, sum of squares | 53.530 | 53.53087 | yes, within 0.001: the book subtracts a correction factor it had rounded |
| variety, F | 3.48 | 3.4801 | yes, within 0.0174: the book divides mean squares cut to three decimals |
| nitrogen, F | 68.26 | 68.1534 | yes, within 0.3413: the book divides mean squares cut to three decimals |
| variety by nitrogen, F | 1.89 | 1.8931 | yes, within 0.00945: the book divides mean squares cut to three decimals |
| error, degrees of freedom | 42 | 42.00 | yes |

## Split plot: nitrogen in main plots, rice varieties in subplots

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 3.7 and 3.10.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| replications, sum of squares | 1082577 | 1082576.69 | yes |
| nitrogen, sum of squares | 30429200 | 30429199.57 | yes |
| error (a), sum of squares | 1419678 | 1419678.81 | yes, within 1: the book takes it as a difference of figures it had rounded |
| variety, sum of squares | 89888101 | 89888101.15 | yes |
| nitrogen by variety, sum of squares | 69343487 | 69343486.93 | yes |
| error (b), sum of squares | 12584873 | 12584873.17 | yes |
| total, sum of squares | 204747916 | 204747916.32 | yes |
| nitrogen, F | 42.87 | 42.8677 | yes |
| variety, F | 85.71 | 85.7106 | yes |
| nitrogen by variety, F | 13.22 | 13.2242 | yes |
| coefficient of variation of main plots, % | 6.9 | 6.877 | yes |
| coefficient of variation of subplots, % | 10.8 | 10.791 | yes |

## Strip plot: rice varieties along, nitrogen across

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 3.11 and 3.15, as agridat gives them.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| replications, sum of squares | 9220962 | 9220962.33 | yes |
| variety, sum of squares | 57100201 | 57100201.28 | yes |
| error (a), sum of squares | 14922619 | 14922619.22 | yes |
| nitrogen, sum of squares | 50676061 | 50676061.44 | yes |
| error (b), sum of squares | 2974908 | 2974907.89 | yes |
| variety by nitrogen, sum of squares | 23877979 | 23877979.44 | yes |
| error (c), sum of squares | 8232917 | 8232917.22 | yes |
| error (a), mean square | 1492262 | 1492261.92 | yes |
| error (b), mean square | 743727 | 743726.97 | yes |
| error (c), mean square | 411646 | 411645.86 | yes |
| variety, F | 7.65 | 7.6528 | yes |
| nitrogen, F | 34.07 | 34.0690 | yes |
| variety by nitrogen, F | 5.80 | 5.8006 | yes |

## Latin square: maize hybrids

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 2.7 and 2.8.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| rows, sum of squares | 0.030154 | 0.030155 | yes, within 1e-06: the book subtracts a correction factor it had rounded |
| columns, sum of squares | 0.827342 | 0.827342 | yes |
| treatments, sum of squares | 0.426842 | 0.426842 | yes |
| error, sum of squares | 0.129585 | 0.129584 | yes, within 1e-06: the book takes it as a difference of figures it had rounded |
| total, sum of squares | 1.413923 | 1.413923 | yes |
| error, degrees of freedom | 6 | 6.00 | yes |
| treatments, F | 6.59 | 6.5879 | yes |
| columns, F | 12.77 | 12.7692 | yes |
| coefficient of variation, % | 11.0 | 11.006 | yes |

## A missing plot, estimated: rice seeding rates without one plot

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, section 7.1.2.1, Tables 7.1 to 7.3.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| the estimate | 5265 | 5264.87 | yes |
| error, sum of squares | 1540726 | 1540725.99 | yes |
| error, mean square | 110052 | 110051.86 | yes |
| rates, adjusted sum of squares | 1139955 | 1139954.21 | yes, within 1: the book works from the rounded estimate |
| rates, F | 2.07 | 2.0717 | yes |
| error, degrees of freedom | 14 | 14.00 | yes |
| standard error of a difference with the missing plot | 257 | 256.97 | yes |
| LSD at 5 % with the missing plot | 551 | 551.14 | yes |
| LSD at 1 % with the missing plot | 765 | 764.94 | yes |

## Counts analysed as log(x + 1): larvae on rice

Source: Gomez & Gomez (1984), Statistical Procedures for Agricultural Research, Tables 7.14 to 7.17.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| replications, sum of squares | 0.95666 | 0.956664 | yes |
| treatments, sum of squares | 3.98235 | 3.982346 | yes |
| error, sum of squares | 2.09615 | 2.096146 | yes |
| total, sum of squares | 7.03516 | 7.035156 | yes |
| treatments, F | 5.70 | 5.6995 | yes |
| mean of T1 on the log scale | 0.6037 | 0.603743 | yes, within 6e-05: the book averages values it had rounded |
| mean of T5 on the log scale | 1.1963 | 1.196304 | yes, within 6e-05: the book averages values it had rounded |
| mean of T7 on the log scale | 0.0752 | 0.075257 | yes, within 6e-05: the book averages values it had rounded |
| mean of T9 on the log scale | 0.9307 | 0.930658 | yes, within 6e-05: the book averages values it had rounded |
| LSD at 5 % | 0.4313 | 0.431299 | yes, within 0.0005: the book multiplies its tabulated t and rounded error |

## Randomized complete blocks: corn borer counts

Source: Stirrett, Beall & Timonin (1937), Scientific Agriculture 17:587-591, means as agridat prints them.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| mean of None | 61.13333 | 61.133333 | yes |
| mean of Early | 62.93333 | 62.933333 | yes |
| mean of Late | 40.93333 | 40.933333 | yes |
| mean of Both | 47.86667 | 47.866667 | yes |

## Critical values

Source: Standard tables of t, F and the studentized range (Harter 1960); Dunnett (1964), Biometrics 20:482-491, two-sided.

| Figure | Printed | Computed | Agrees |
|---|---:|---:|---|
| t, 5 %, 15 degrees of freedom | 2.131 | 2.13145 | yes |
| t, 1 %, 15 degrees of freedom | 2.947 | 2.94671 | yes |
| F, 5 %, 3 and 6 degrees of freedom | 4.76 | 4.7571 | yes |
| F, 1 %, 5 and 14 degrees of freedom | 4.69 | 4.6950 | yes |
| studentized range, 5 %, 3 means, 10 degrees of freedom | 3.88 | 3.8768 | yes |
| studentized range, 5 %, 5 means, 20 degrees of freedom | 4.23 | 4.2319 | yes |
| studentized range, 5 %, 10 means, 30 degrees of freedom | 4.82 | 4.8241 | yes |
| studentized range, 1 %, 3 means, 10 degrees of freedom | 5.27 | 5.2702 | yes |
| Dunnett, 5 %, 6 treatments and a check, 24 degrees of freedom | 2.76 | 2.7603 | yes |

## Independent implementations

Beside the published figures above, the project's tests hold what it computes against other software, on these data and on generated trials. Some of those comparisons run in the suite itself; the rest are figures from a run made once, kept in the test that uses them and named there with the version that produced them.

Run in the suite, on every machine that has the library:

- **statsmodels**: the analyses of variance of every design, their least-squares means and errors, the residual correlations between assessments, the studentized residuals, the slopes of a treatment on its environments, and the lattice square's own model.
- **scipy**: the t, F, normal, chi-square and studentized-range distributions, Dunnett's test, Friedman's and Kruskal and Wallis's tests, Bartlett's test of equal variance, Shapiro and Wilk's test, and the correlations between assessments.
- **openpyxl**: the workbooks this project's own reader reads.
- **R**, where `Rscript` is on the machine and the package is installed; a test whose package is missing stands aside and says so. *agricolae* for the partition of a treatment by its environments and the stability components; *emmeans* for the adjusted means of an unbalanced or spatially adjusted design and for a mean's own confidence interval; *lmerTest* for the mixed model of a row-column design; *lme4* with *pbkrtest* for Kenward and Roger's correction under an error correlated both ways. `openfurrow validate --with-r` also recomputes every published analysis above from the files `openfurrow export --analysis` writes.

Figures from a run made once, each named in the test that holds them:

- **drc 4.0** and **minpack.lm**: the log-logistic dose-response curves on the ryegrass of Inderjit et al. (2002), the estimates from drc and the standard errors from minpack.lm with car's delta method, since drc takes its errors from the curvature of the likelihood instead of the design.
- **MASS 7.3-65** with R's glm: the quantal curves of a count out of a whole, binomial and quasibinomial, on the probit and the logit scale, with dose.p and Fieller's theorem on the fitted covariance, on the beetle mortality of Bliss (1935) as Table 7.2 of Dobson (2001) prints it. `scripts/quantalOracle.R` computes that comparison.
- **car 3.1**: the Type III table of a split or strip plot with plots missing, Greenhouse and Geisser's epsilon for a rating over time, and the test for an outlying plot.
- **ExpDes 1.2.2**: Levene's test on the residuals of a design with blocks.

SAS has not been used for any comparison: the project has no licence. `openfurrow export --analysis` writes a SAS program for whoever does.
