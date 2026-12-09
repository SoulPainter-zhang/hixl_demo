#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.
set -euo pipefail
shopt -s nullglob
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
ACTION=install
APPLY=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        --rollback) ACTION=rollback; shift ;;
        *) echo "usage: $0 --apply [--rollback]" >&2; exit 2 ;;
    esac
done
if [[ ${APPLY} -ne 1 || "${HIXL_DEMO_CONFIRM_INSTALL:-}" != "YES" ]]; then
    echo "This replaces the installed HCOMM/HIXL or uninstalls the custom build." >&2
    echo "Stop NPU jobs, then set HIXL_DEMO_CONFIRM_INSTALL=YES and pass --apply." >&2
    exit 2
fi
# shellcheck source=scripts/env.sh
source "${ROOT}/scripts/env.sh"
# shellcheck source=versions.env
source "${ROOT}/versions.env"
for pin in "${HCOMM_COMMIT}" "${HIXL_COMMIT}"; do
    [[ ${pin} =~ ^[0-9a-f]{40}$ ]] || { echo "invalid pinned commit: ${pin}" >&2; exit 2; }
done
STATE_ROOT="${ROOT}/build_out/install_state"
if [[ ${ACTION} == rollback ]]; then
    [[ -L "${STATE_ROOT}/latest" ]] || { echo "no custom install record found" >&2; exit 2; }
    SNAPSHOT=$(readlink -f "${STATE_ROOT}/latest")
    packages=("${SNAPSHOT}/cann-hixl.run" "${SNAPSHOT}/cann-hcomm.run")
    for package in "${packages[@]}"; do
        [[ -f "${package}" ]] || { echo "missing saved package: ${package}" >&2; exit 2; }
    done
    if ! bash "${packages[0]}" --uninstall --quiet --install-path="${CANN_INSTALL_ROOT}"; then
        echo "Custom HIXL uninstall failed; rollback may be partial. Do not resume NPU jobs." >&2
        exit 1
    fi
    if ! bash "${packages[1]}" --uninstall --quiet --install-path="${CANN_INSTALL_ROOT}"; then
        echo "Custom HCOMM uninstall failed; HIXL was already uninstalled. Do not resume NPU jobs." >&2
        exit 1
    fi
    echo "Custom package uninstall commands completed; original vendor files are NOT guaranteed to be restored."
    echo "Restore the matching vendor packages or system snapshot and test native workloads before service."
    exit 0
fi

hcomm_packages=("${ROOT}/src/hcomm/build_out/cann-hcomm_"*.run)
hixl_packages=("${ROOT}/src/hixl/build_out/cann-hixl_"*.run)
[[ ${#hcomm_packages[@]} -eq 1 ]] || {
    echo "expected exactly one HCOMM package, found ${#hcomm_packages[@]}; run bootstrap.sh first" >&2
    exit 2
}
[[ ${#hixl_packages[@]} -eq 1 ]] || {
    echo "expected exactly one HIXL package, found ${#hixl_packages[@]}; run bootstrap.sh first" >&2
    exit 2
}
SNAPSHOT="${STATE_ROOT}/$(date +%Y%m%d_%H%M%S)_$$"
mkdir -p "${SNAPSHOT}"
cp "${hcomm_packages[0]}" "${SNAPSHOT}/cann-hcomm.run"
cp "${hixl_packages[0]}" "${SNAPSHOT}/cann-hixl.run"
(cd "${SNAPSHOT}" && sha256sum cann-hcomm.run cann-hixl.run > packages.sha256)
{
    printf 'HCOMM_URL=%s\nHCOMM_COMMIT=%s\nHIXL_URL=%s\nHIXL_COMMIT=%s\nHIXL_PACKAGE_VERSION=%s\n' \
        "${HCOMM_URL}" "${HCOMM_COMMIT}" "${HIXL_URL}" "${HIXL_COMMIT}" "${HIXL_PACKAGE_VERSION}"
    printf 'ASCEND_HOME_PATH=%s\nCANN_INSTALL_ROOT=%s\n' "${ASCEND_HOME_PATH}" "${CANN_INSTALL_ROOT}"
} > "${SNAPSHOT}/source.env"
if command -v npu-smi >/dev/null; then
    npu-smi info > "${SNAPSHOT}/npu-smi-before.txt" 2>&1 || true
fi
ln -sfn "${SNAPSHOT}" "${STATE_ROOT}/latest"
if ! bash "${SNAPSHOT}/cann-hcomm.run" --full --quiet --install-path="${CANN_INSTALL_ROOT}"; then
    echo "HCOMM installation failed; HIXL was not installed. Restore vendor packages if files changed." >&2
    exit 1
fi
if ! bash "${SNAPSHOT}/cann-hixl.run" --full --quiet --pylocal --install-path="${CANN_INSTALL_ROOT}"; then
    echo "Partial installation: custom HCOMM succeeded but HIXL failed. Do not resume NPU jobs." >&2
    echo "Restore the matching vendor packages or system snapshot before retrying." >&2
    exit 1
fi
if ! python3 -c 'import hixl; print("installed hixl:", hixl.__file__)'; then
    echo "Both packages installed but Python import failed; check ASCEND_HOME_PATH and PYTHONPATH." >&2
    exit 1
fi
echo "Installed both custom packages. Install record: ${SNAPSHOT}"
