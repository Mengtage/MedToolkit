#!/bin/bash
set -euo pipefail
trap 'printf "\n执行失败，请保留上方错误信息。按回车关闭。\n"; read -r _unused' ERR
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo '本入口仅适用于 Apple Silicon 原生终端；请退出 Rosetta 模式。'; exit 1
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
if [[ -z "${MEDSTAT_RSCRIPT:-}" ]]; then
  MEDSTAT_RSCRIPT=$(command -v Rscript || true)
  if [[ -z "$MEDSTAT_RSCRIPT" ]]; then MEDSTAT_RSCRIPT=/Library/Frameworks/R.framework/Resources/bin/Rscript; fi
fi
export MEDSTAT_RSCRIPT
if [[ ! -x "$MEDSTAT_RSCRIPT" ]]; then
  echo '请安装官方 Apple Silicon R：https://cran.r-project.org/bin/macosx/'; exit 1
fi
r_series=$("$MEDSTAT_RSCRIPT" --vanilla -e 'cat(paste(R.version$major,strsplit(R.version$minor,".",fixed=TRUE)[[1]][1],sep="."))')
export R_LIBS_USER="$PWD/.r-library/$r_series"
mkdir -p "$R_LIBS_USER"
