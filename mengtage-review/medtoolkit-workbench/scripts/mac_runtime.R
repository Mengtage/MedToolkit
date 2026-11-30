args <- commandArgs(trailingOnly=TRUE)
if (Sys.info()[['sysname']] != 'Darwin' || !grepl('aarch64|arm64', R.version$arch)) stop('需要 Apple Silicon 原生 R，不能使用 Intel/Rosetta R')
lib <- Sys.getenv('R_LIBS_USER')
if (!nzchar(lib)) stop('R_LIBS_USER 未配置')
dir.create(lib, recursive=TRUE, showWarnings=FALSE)
.libPaths(c(lib, .libPaths()))
pkgs <- c('mice','survival','jsonlite')
if ('--install' %in% args) {
  missing <- pkgs[!vapply(pkgs, requireNamespace, logical(1), quietly=TRUE)]
  if (length(missing)) install.packages(missing, lib=lib, repos='https://cloud.r-project.org', type='binary')
}
for (p in pkgs) {
  if (!requireNamespace(p, quietly=TRUE)) stop(paste('缺少 R 包：',p,'；请先运行安装环境.command'))
  cat(p, as.character(packageVersion(p)), '\n')
}
# Exercise actual APIs without touching user datasets.
x <- data.frame(y=c(1,2,NA,4,6,7,8,9,11,12), x=c(1,3,2,5,4,8,6,9,10,12))
mi <- mice::mice(x, m=2, maxit=2, method=c('norm',''), printFlag=FALSE, seed=20261129)
stopifnot(!anyNA(mice::complete(mi,1)$y))
s <- survival::survfit(survival::Surv(c(1,2,3,4),c(1,0,1,0))~1)
stopifnot(length(s$surv)>0)
cat(jsonlite::toJSON(list(status='ok',R=R.version.string,arch=R.version$arch)), '\n')
