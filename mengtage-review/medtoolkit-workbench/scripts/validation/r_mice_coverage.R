# Controlled numeric benchmark; does not exercise the web transport layer.
args <- commandArgs(trailingOnly=TRUE)
stopifnot(length(args)==2L)
suppressPackageStartupMessages(library(mice))
suppressPackageStartupMessages(library(jsonlite))
input <- read_json(args[[1]],simplifyVector=FALSE)
rows <- list(); failures <- list(); diagnostics <- list()
for (index in seq_along(input$cases)) {
  case <- input$cases[[index]]
  d <- data.frame(x=vapply(case$x,function(v) if(is.null(v)) NA_real_ else v,numeric(1)),
                  y=vapply(case$y,function(v) if(is.null(v)) NA_real_ else v,numeric(1)))
  for (engine in c('norm','pmm','complete_case')) {
    warnings_seen <- character()
    tryCatch(withCallingHandlers({
      if (engine=='complete_case') {
        fit <- lm(y~x,data=d,na.action=na.omit)
        tab <- coef(summary(fit)); ci <- confint(fit)
        estimates <- tab[,1]; ses <- tab[,2]; lower <- ci[,1]; upper <- ci[,2]
        events <- NULL
      } else {
        methods <- c(x='',y='');methods[[case$target]] <- engine
        pred <- matrix(0L,2,2,dimnames=list(c('x','y'),c('x','y')))
        pred[case$target,setdiff(c('x','y'),case$target)] <- 1L
        imp <- mice(d,m=input$m,maxit=input$maxit,method=methods,predictorMatrix=pred,
                    seed=input$imputation_seed,printFlag=FALSE)
        fit <- with(imp,lm(y~x))
        result <- summary(pool(fit),conf.int=TRUE)
        estimates <- setNames(result$estimate,result$term);ses <- result$std.error
        lower <- result$conf.low;upper <- result$conf.high
        events <- imp$loggedEvents
        stopifnot(identical(imp$method,methods),isTRUE(all.equal(imp$predictorMatrix,pred)))
      }
      stopifnot(all(is.finite(c(estimates,ses,lower,upper))),all(ses>0))
      truth <- c('(Intercept)'=2,x=.8)
      for (j in seq_along(estimates)) {
        term <- names(estimates)[j]
        rows[[length(rows)+1L]] <- list(scenario=case$scenario,repetition=case$repetition,
          estimator=engine,term=term,estimate=unname(estimates[j]),se=unname(ses[j]),
          lower=unname(lower[j]),upper=unname(upper[j]),
          covered=unname(lower[j]<=truth[term] && truth[term]<=upper[j]),
          missing_fraction=case$missing_fraction)
      }
      if(length(warnings_seen)>0 || !is.null(events)) diagnostics[[length(diagnostics)+1L]] <-
        list(scenario=case$scenario,repetition=case$repetition,estimator=engine,
             warnings=warnings_seen,logged_events=events)
    },warning=function(w){warnings_seen <<- c(warnings_seen,conditionMessage(w));invokeRestart('muffleWarning')}),
    error=function(e){failures[[length(failures)+1L]] <<- list(scenario=case$scenario,
      repetition=case$repetition,estimator=engine,error=conditionMessage(e))})
  }
  if(index %% 50L==0L)cat(index,'/',length(input$cases),'datasets completed\n')
}
write_json(list(R=R.version.string,mice=as.character(packageVersion('mice')),records=rows,
                failures=failures,diagnostics=diagnostics),args[[2]],auto_unbox=TRUE,digits=17,na='null',null='null')
writeLines(capture.output(sessionInfo()),paste0(args[[2]],'.sessionInfo.txt'))
