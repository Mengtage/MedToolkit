args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 1L)
out <- args[[1]]
suppressPackageStartupMessages(library(mice))
suppressPackageStartupMessages(library(jsonlite))
req <- read_json(file.path(out, 'request.json'), simplifyVector = FALSE)
stopifnot(req$schema_version == 1L, length(req$columns) >= 2L)
ids <- vapply(req$columns, function(c) c$id, character(1))
stopifnot(!anyDuplicated(ids), all(grepl('^v[0-9]+$', ids)))
d <- setNames(lapply(req$columns, function(c) {
  stopifnot(length(c$values) == req$n)
  if (c$type == 'numeric') {
    vapply(c$values, function(v) if (is.null(v)) NA_real_ else {
      stopifnot(is.numeric(v), length(v) == 1L, is.finite(v)); as.numeric(v)
    }, numeric(1))
  } else {
    stopifnot(c$type %in% c('categorical', 'ordered'))
    vals <- vapply(c$values, function(v) if (is.null(v)) NA_character_ else as.character(v), character(1))
    lev <- unlist(c$levels)
    stopifnot(all(vals[!is.na(vals)] %in% lev))
    factor(vals, levels = lev, ordered = c$type == 'ordered')
  }
}), ids)
d <- as.data.frame(d, check.names = FALSE)
method <- setNames(vapply(req$columns, function(c) c$method, character(1)), ids)
stopifnot(all(method %in% c('', 'pmm', 'norm', 'logreg', 'polyreg', 'polr')))
pred <- matrix(0L, length(ids), length(ids), dimnames = list(ids, ids))
for (target in names(req$predictors)) {
  predictors <- unlist(req$predictors[[target]])
  stopifnot(target %in% ids, all(predictors %in% ids), !target %in% predictors)
  pred[target, predictors] <- 1L
}
warnings <- character()
imp <- withCallingHandlers(mice(d, m = req$m, maxit = req$maxit, seed = req$seed,
  method = method, predictorMatrix = pred, printFlag = FALSE),
  warning = function(w) { warnings <<- c(warnings, conditionMessage(w)); invokeRestart('muffleWarning') })
completed <- lapply(seq_len(imp$m), function(i) {
  result <- complete(imp, i)
  stopifnot(!anyNA(result))
  setNames(lapply(ids, function(id) if (is.factor(result[[id]])) as.character(result[[id]]) else result[[id]]), ids)
})
saveRDS(imp, file.path(out, 'imputations.rds'))
writeLines(capture.output(sessionInfo()), file.path(out, 'sessionInfo.txt'))
write_json(list(completed = completed, warnings = warnings, logged_events = imp$loggedEvents,
  requested_method = as.list(method), effective_method = as.list(imp$method),
  requested_predictors = pred, effective_predictors = imp$predictorMatrix,
  chain_mean = imp$chainMean, chain_variance = imp$chainVar,
  R = R.version.string, mice = as.character(packageVersion('mice'))),
  file.path(out, 'result.json'), auto_unbox = TRUE, na = 'null', null = 'null', digits = 17)
