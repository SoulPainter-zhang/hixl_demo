#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=scripts/env.sh
source "${ROOT}/scripts/env.sh"
# shellcheck source=versions.env
source "${ROOT}/versions.env"
OUTPUT=${1:-"${ROOT}/logs/hixl-hybrid-$(date +%Y%m%d_%H%M%S)_$$"}
mkdir -p "${OUTPUT}"
OUTPUT=$(cd "${OUTPUT}" && pwd)

capture() {
    local name=$1
    shift
    if "$@" > "${OUTPUT}/${name}.txt" 2>&1; then
        return 0
    else
        local status=$?
        printf 'command failed with status %s\n' "${status}" >> "${OUTPUT}/${name}.txt"
    fi
}

{
    printf 'HCOMM_URL=%s\nHCOMM_COMMIT=%s\nHIXL_URL=%s\nHIXL_COMMIT=%s\n' \
        "${HCOMM_URL}" "${HCOMM_COMMIT}" "${HIXL_URL}" "${HIXL_COMMIT}"
    printf 'ASCEND_HOME_PATH=%s\nCANN_INSTALL_ROOT=%s\n' "${ASCEND_HOME_PATH}" "${CANN_INSTALL_ROOT}"
    echo "Pins are source identifiers; they do not identify installed binaries."
    date --iso-8601=seconds
    uname -a
} > "${OUTPUT}/environment.txt"
capture python_modules python3 -c 'import torch, torch_npu, hixl; print("torch:", torch.__version__); print("torch_npu:", torch_npu.__version__); print("hixl:", hixl.__file__)'
capture npu_smi npu-smi info
capture rdma_devices ibv_devices
capture rdma_details ibv_devinfo
capture rdma_state ibstat
capture network_addresses ip -brief address
capture network_links ip -details link
capture memlock bash -c 'ulimit -l'
if [[ -r /var/log/syslog ]]; then
    capture kernel_messages tail -n 500 /var/log/syslog
elif [[ -r /var/log/messages ]]; then
    capture kernel_messages tail -n 500 /var/log/messages
else
    capture kernel_messages dmesg --level=err,warn
fi
tar -czf "${OUTPUT}.tar.gz" -C "$(dirname "${OUTPUT}")" "$(basename "${OUTPUT}")"
cat <<EOF
Logs: ${OUTPUT}
Archive: ${OUTPUT}.tar.gz
Files can contain IP addresses, device serial numbers, paths and kernel messages.
Inspect and redact them before sharing. No environment variables or credential files were collected.
EOF
