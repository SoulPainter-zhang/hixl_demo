#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.
set -euo pipefail

if [[ -z "${ASCEND_HOME_PATH:-}" || ! -r "${ASCEND_HOME_PATH}/set_env.sh" ]]; then
    for candidate in /usr/local/Ascend/ascend-toolkit/latest /usr/local/Ascend/cann \
        "${HOME}/Ascend/ascend-toolkit/latest" "${HOME}/Ascend/cann"; do
        if [[ -r "${candidate}/set_env.sh" ]]; then
            export ASCEND_HOME_PATH="${candidate}"
            break
        fi
    done
fi
if [[ -z "${ASCEND_HOME_PATH:-}" || ! -r "${ASCEND_HOME_PATH}/set_env.sh" ]]; then
    echo "Set ASCEND_HOME_PATH to a CANN toolkit directory containing set_env.sh" >&2
    exit 2
fi
# shellcheck disable=SC1091
source "${ASCEND_HOME_PATH}/set_env.sh"
export PYTHONPATH="${ASCEND_HOME_PATH}/python/site-packages:${PYTHONPATH:-}"
export CANN_INSTALL_ROOT="${CANN_INSTALL_ROOT:-$([[ $(id -u) -eq 0 ]] && echo /usr/local/Ascend || echo "${HOME}/Ascend")}"
