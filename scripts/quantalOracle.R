# The oracle of the quantal curves in tests/testQuantal.py, for R 4.5.0 with MASS 7.3-65: run it with
# Rscript scripts/quantalOracle.R. glm's own stopping rule leaves the estimates short of the likelihood's
# best by about one part in a million, so epsilon is tightened here.
options(contrasts = c("contr.sum", "contr.poly"))
library(MASS)
how <- glm.control(epsilon = 1e-14, maxit = 200)
critical <- function(level, freedom) if (is.null(freedom)) qnorm(1 - level / 2) else qt(1 - level / 2, freedom)

fieller <- function(fit, share, link, t) {
  co <- coef(fit); vc <- vcov(fit)
  target <- if (link == "probit") qnorm(share) else qlogis(share)
  ratio <- (target - co[1]) / co[2]
  varOne <- vc[1, 1]; varTwo <- vc[2, 2]; covOneTwo <- -vc[1, 2]
  g <- t ^ 2 * varTwo / co[2] ^ 2
  middle <- (ratio - g * covOneTwo / varTwo) / (1 - g)
  width <- (t / (co[2] * (1 - g))) * sqrt(varOne - 2 * ratio * covOneTwo + ratio ^ 2 * varTwo - g * (varOne - covOneTwo ^ 2 / varTwo))
  turn <- c(-1 / co[2], -ratio / co[2])
  cat("ed", share * 100, "dose", format(exp(ratio), digits = 14),
      "se", format(exp(ratio) * sqrt(as.numeric(t(turn) %*% vc[1:2, 1:2] %*% turn)), digits = 14),
      "low", format(exp(middle - width), digits = 14), "high", format(exp(middle + width), digits = 14), "\n")
}

# Beetles dead after five hours in carbon disulphide: Table 7.2 of Dobson (2001), from Bliss (1935).
logdose <- c(1.691, 1.724, 1.755, 1.784, 1.811, 1.837, 1.861, 1.884)
number <- c(59, 60, 62, 56, 63, 59, 62, 60)
died <- c(6, 13, 18, 28, 52, 53, 61, 60)
x <- log(10 ^ logdose)
for (link in c("probit", "logit")) {
  fit <- glm(cbind(died, number - died) ~ x, family = binomial(link = link), control = how)
  cat("==", link, "\n")
  print(summary(fit)$coefficients, digits = 14)
  cat("deviance", format(deviance(fit), digits = 14), "df", df.residual(fit),
      "pearson", format(sum(residuals(fit, type = "pearson") ^ 2), digits = 14), "\n")
  for (share in c(0.1, 0.5, 0.9)) {
    held <- dose.p(fit, p = share)
    cat("dose.p", share * 100, "dose", format(exp(as.numeric(held)), digits = 14), "se", format(attr(held, "SE")[1], digits = 14), "\n")
    fieller(fit, share, link, critical(0.05, NULL))
  }
}

# Invented: four rates in three blocks, 20 insects a plot, the counts scattering further than the binomial allows.
dose <- rep(c(5, 10, 20, 40), each = 3)
block <- factor(rep(1:3, times = 4))
whole <- rep(20, 12)
dead <- c(1, 2, 9, 15, 3, 7, 10, 19, 14, 20, 15, 19)
fit <- glm(cbind(dead, whole - dead) ~ log(dose) + block, family = binomial(link = "probit"), control = how)
cat("== scattered, blocked\ndeviance", format(deviance(fit), digits = 14), "df", df.residual(fit),
    "pearson", format(sum(residuals(fit, type = "pearson") ^ 2), digits = 14),
    "p", format(pchisq(deviance(fit), df.residual(fit), lower.tail = FALSE), digits = 8), "\n")
quasi <- glm(cbind(dead, whole - dead) ~ log(dose) + block, family = quasibinomial(link = "probit"), control = how)
cat("dispersion", format(summary(quasi)$dispersion, digits = 14), "\n")
print(summary(quasi)$coefficients, digits = 14)
for (share in c(0.1, 0.5, 0.9)) fieller(quasi, share, "probit", critical(0.05, df.residual(quasi)))
