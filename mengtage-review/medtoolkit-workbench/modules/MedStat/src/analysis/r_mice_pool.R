args <- commandArgs(trailingOnly=TRUE)
stopifnot(length(args)==1L)
out <- args[[1]]
suppressPackageStartupMessages(library(mice))
suppressPackageStartupMessages(library(jsonlite))
req <- read_json(file.path(out,'model.json'),simplifyVector=TRUE)
stopifnot(all(grepl('^v[0-9]+$',c(req$outcome,req$predictors))))
imp <- readRDS(file.path(out,'parent_imputations.rds'))
stopifnot(inherits(imp,'mids'),imp$m>=2L)
fields <- c(req$outcome,req$predictors)
stopifnot(!anyDuplicated(fields),all(fields %in% names(imp$data)))
formula <- reformulate(req$predictors,response=req$outcome)
fits <- lapply(seq_len(imp$m),function(i){
  d <- complete(imp,i)
  stopifnot(all(vapply(d[fields],is.numeric,logical(1))),!anyNA(d[fields]),
            all(vapply(d[fields],function(v)all(is.finite(v)),logical(1))),
            length(unique(d[[req$outcome]]))>1L)
  f <- lm(formula,data=d,na.action=na.fail)
  stopifnot(f$rank==length(coef(f)),df.residual(f)>0L,
            all(is.finite(coef(f))),all(is.finite(vcov(f))),all(diag(vcov(f))>0))
  f
})
stopifnot(length(unique(vapply(fits,nobs,numeric(1))))==1L)
pooled <- pool(as.mira(fits))
summary <- summary(pooled,conf.int=TRUE)
stopifnot(all(is.finite(summary$estimate)),all(is.finite(summary$std.error)),
          all(is.finite(summary$p.value)),all(is.finite(summary$conf.low)),all(is.finite(summary$conf.high)))
write_json(list(m=imp$m,n_obs=nobs(fits[[1]]),summary=summary,pooled=pooled$pooled,
  individual_fits=lapply(fits,function(f)list(coefficients=as.list(coef(f)),variances=as.list(diag(vcov(f))),residual_df=df.residual(f))),
  R=R.version.string,mice=as.character(packageVersion('mice'))),
  file.path(out,'result.json'),auto_unbox=TRUE,digits=17,na='null',null='null')
saveRDS(fits,file.path(out,'fits.rds'))
saveRDS(pooled,file.path(out,'pooled.rds'))
writeLines(capture.output(sessionInfo()),file.path(out,'sessionInfo.txt'))
