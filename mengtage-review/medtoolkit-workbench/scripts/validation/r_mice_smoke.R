# Isolated runtime smoke test; not a production statistical validation.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 1L) stop("usage: Rscript --vanilla r_mice_smoke.R output-directory")
dir.create(args[[1]], recursive = TRUE, showWarnings = FALSE)
suppressPackageStartupMessages(library(mice))
suppressPackageStartupMessages(library(jsonlite))
set.seed(20261129)
n <- 300L
x <- rnorm(n)
group <- factor(rbinom(n, 1, plogis(0.3 * x)), levels = 0:1)
y <- 1 + 0.7 * x + 0.5 * as.integer(group == "1") + rnorm(n)
d <- data.frame(y = y, x = x, group = group)
d$x[sample.int(n, 60)] <- NA_real_
d$group[sample.int(n, 45)] <- NA
method <- c(y = "", x = "pmm", group = "logreg")
pred <- make.predictorMatrix(d)
pred["y", ] <- 0L
warnings_seen <- character()
imp <- withCallingHandlers(
  mice(d, m = 5, maxit = 10, method = method, predictorMatrix = pred,
       seed = 20261129, printFlag = FALSE),
  warning = function(w) {
    warnings_seen <<- c(warnings_seen, conditionMessage(w))
    invokeRestart("muffleWarning")
  })
fits <- with(imp, lm(y ~ x + group))
pooled <- pool(fits)
estimates <- summary(pooled, conf.int = TRUE)
checks <- vapply(seq_len(imp$m), function(i) {
  completed <- complete(imp, i)
  observed <- !is.na(d)
  !anyNA(completed) && identical(levels(completed$group), levels(d$group)) &&
    all(vapply(names(d), function(k)
      identical(completed[[k]][observed[, k]], d[[k]][observed[, k]]), logical(1)))
}, logical(1))
stopifnot(all(checks), all(is.finite(estimates$estimate)), all(is.finite(estimates$std.error)))
repeated <- suppressWarnings(mice(d, m = 5, maxit = 10, method = method,
  predictorMatrix = pred, seed = 20261129, printFlag = FALSE))
reproducible <- all(vapply(seq_len(imp$m), function(i)
  identical(complete(imp, i), complete(repeated, i)), logical(1)))
stopifnot(reproducible)
saveRDS(imp, file.path(args[[1]], "imputations.rds"))
saveRDS(fits, file.path(args[[1]], "fits.rds"))
writeLines(capture.output(sessionInfo()), file.path(args[[1]], "sessionInfo.txt"))
write_json(list(status = "smoke_passed", formal_validation = FALSE,
  R = R.version.string, packages = list(mice = as.character(packageVersion("mice")),
  jsonlite = as.character(packageVersion("jsonlite"))), seed = 20261129,
  method = as.list(imp$method), predictor_matrix = imp$predictorMatrix,
  warnings = warnings_seen, logged_events = imp$loggedEvents,
  seed_reproducible = reproducible,
  observed_values_preserved = all(checks), estimates = estimates,
  individual_fits = lapply(fits$analyses, function(fit) list(
    coefficients = as.list(coef(fit)), variances = as.list(diag(vcov(fit))),
    residual_df = df.residual(fit), nobs = nobs(fit))),
  pooled = pooled$pooled, chain_mean = imp$chainMean, chain_variance = imp$chainVar),
  file.path(args[[1]], "result.json"), auto_unbox = TRUE, pretty = TRUE,
  na = "null", null = "null", digits = 16)
cat("mice smoke passed; formal validation remains pending\n")
