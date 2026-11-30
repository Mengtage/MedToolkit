#!/bin/bash
source "$(dirname "$0")/scripts/mac_common.sh"
py="${MEDSTAT_PYTHON:-$(command -v python3 || true)}"
if [[ -z "$py" ]]; then echo '请安装 python.org Python 3.12 或 3.13 universal2'; exit 1; fi
"$py" -c 'import platform,sys; assert platform.machine()=="arm64" and (3,12)<=sys.version_info[:2]<(3,14), "需要原生 arm64 Python 3.12 或 3.13"'
if [[ ! -d .venv ]]; then "$py" -m venv .venv; fi
.venv/bin/python -c 'import platform; assert platform.machine()=="arm64", "现有虚拟环境架构不匹配，请在新解压目录安装"'
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
"$MEDSTAT_RSCRIPT" --vanilla scripts/mac_runtime.R --install
.venv/bin/python -m pip freeze > installed-python-versions.txt
"$MEDSTAT_RSCRIPT" --vanilla -e 'sessionInfo(); print(installed.packages()[,c("Package","Version")])' > installed-r-versions.txt
printf '\n环境安装和 R 冒烟测试完成。可双击启动MedStat.command。按回车关闭。\n'
read -r _unused
