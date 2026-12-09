#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=scripts/env.sh
source "${ROOT}/scripts/env.sh"
# shellcheck source=versions.env
source "${ROOT}/versions.env"
python3 -c 'import torch, torch_npu, hixl; print("hixl:", hixl.__file__)'
npu-smi info
if command -v ibv_devices >/dev/null; then
    ibv_devices
else
    echo "ibv_devices is unavailable; install rdma-core tools and verify the host RoCE NIC" >&2
fi
printf 'CANN=%s\nPinned HCOMM source=%s\nPinned HIXL source=%s\nHIXL package version=%s\n' \
    "${ASCEND_HOME_PATH}" "${HCOMM_COMMIT}" "${HIXL_COMMIT}" "${HIXL_PACKAGE_VERSION}"
echo "Pins identify the requested source, not the identity of the installed binary."
echo "MEM_DEVICE registration is only the first capability gate; successful registration does not prove RDMA/HBM works."
