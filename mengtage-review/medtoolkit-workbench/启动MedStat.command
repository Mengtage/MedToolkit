#!/bin/bash
source "$(dirname "$0")/scripts/mac_common.sh"
if [[ ! -x .venv/bin/python ]]; then echo '请先双击安装环境.command'; exit 1; fi
.venv/bin/python -c 'import platform; assert platform.machine()=="arm64", "Python 架构不匹配"'
"$MEDSTAT_RSCRIPT" --vanilla scripts/mac_runtime.R
.venv/bin/python scripts/start_local.py --ui medstat --disable-llm
