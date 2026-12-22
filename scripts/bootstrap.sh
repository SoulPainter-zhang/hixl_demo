#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.
set -euo pipefail
shopt -s nullglob
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
INSTALL=0
RUN_TESTS=0
for arg in "$@"; do
    case "${arg}" in
        --install) INSTALL=1 ;;
        --with-tests) RUN_TESTS=1 ;;
        *) echo "usage: $0 [--install] [--with-tests]" >&2; exit 2 ;;
    esac
done
# shellcheck source=scripts/env.sh
source "${ROOT}/scripts/env.sh"
# shellcheck source=versions.env
source "${ROOT}/versions.env"
printf 'Building HCOMM=%s HIXL=%s with HIXL_PACKAGE_VERSION=%s\n' \
    "${HCOMM_COMMIT}" "${HIXL_COMMIT}" "${HIXL_PACKAGE_VERSION}"
for tool in git cmake make gcc g++ python3 sha256sum curl patch sed pkg-config tar unzip getopt; do
    command -v "${tool}" >/dev/null || { echo "missing build tool: ${tool}" >&2; exit 2; }
done
for pin in "${HCOMM_COMMIT}" "${HIXL_COMMIT}"; do
    [[ ${pin} =~ ^[0-9a-f]{40}$ ]] || {
        echo "versions.env must contain full lowercase 40-character commit IDs" >&2
        exit 2
    }
done
python3 -c 'import torch, torch_npu' || {
    echo "Install the PyTorch/torch_npu versions matching the installed CANN first" >&2
    exit 2
}

clone_pinned() {
    local name=$1 url=$2 commit=$3 destination="${ROOT}/src/$1"
    local new_clone=0
    if [[ ! -d "${destination}/.git" ]]; then
        git clone --no-checkout "${url}" "${destination}"
        new_clone=1
    fi
    if [[ ${new_clone} -eq 0 && -n $(git -C "${destination}" status --porcelain) ]]; then
        echo "local or untracked source changes found in ${destination}; refusing to overwrite them" >&2
        exit 2
    fi
    git -C "${destination}" fetch origin "${commit}"
    git -C "${destination}" checkout --detach "${commit}"
    [[ $(git -C "${destination}" rev-parse HEAD) == "${commit}" ]]
}

clone_pinned hcomm "${HCOMM_URL}" "${HCOMM_COMMIT}"
HCOMM_3RD_PARTY_PATH=${HCOMM_3RD_PARTY_PATH:-${ROOT}/src/hcomm/third_party}
bash "${ROOT}/src/hcomm/scripts/download_3rd_party.sh" --3rd_party "${HCOMM_3RD_PARTY_PATH}"
clone_pinned hixl "${HIXL_URL}" "${HIXL_COMMIT}"
JOBS=${JOBS:-8}
[[ ${JOBS} =~ ^[1-9][0-9]*$ ]] || { echo "JOBS must be a positive integer" >&2; exit 2; }
if [[ ${RUN_TESTS} -eq 1 ]]; then
    (cd "${ROOT}/src/hcomm" && bash build.sh --ut --noexec -p "${ASCEND_HOME_PATH}" "-j${JOBS}" \
        --cann_3rd_lib_path="${HCOMM_3RD_PARTY_PATH}")
    (cd "${ROOT}/src/hcomm" && bash build.sh --st --noexec -p "${ASCEND_HOME_PATH}" "-j${JOBS}" \
        --cann_3rd_lib_path="${HCOMM_3RD_PARTY_PATH}")
    (cd "${ROOT}/src/hixl" && bash tests/run_test.sh -t cpp -s hixl)
fi
bash "${ROOT}/src/hcomm/build.sh" --pkg --full -p "${ASCEND_HOME_PATH}" "-j${JOBS}" \
    --cann_3rd_lib_path="${HCOMM_3RD_PARTY_PATH}"
bash "${ROOT}/src/hixl/build.sh" --host --pkg "-j${JOBS}"

hcomm_packages=("${ROOT}/src/hcomm/build_out/cann-hcomm_"*.run)
hixl_packages=("${ROOT}/src/hixl/build_out/cann-hixl_"*.run)
[[ ${#hcomm_packages[@]} -eq 1 ]] || {
    echo "expected exactly one HCOMM .run package; found ${#hcomm_packages[@]}" >&2
    exit 1
}
[[ ${#hixl_packages[@]} -eq 1 ]] || {
    echo "expected exactly one HIXL .run package; found ${#hixl_packages[@]}" >&2
    exit 1
}
check_hixl_package_version() {
    local actual_version
    actual_version=$(bash "$1" --version) || {
        echo "failed to read HIXL package version from $1" >&2
        return 1
    }
    actual_version=${actual_version%$'\r'}
    [[ ${actual_version} != *$'\n'* && ${actual_version} == "${HIXL_PACKAGE_VERSION}" ]] || {
        echo "HIXL package version mismatch: expected ${HIXL_PACKAGE_VERSION}, actual ${actual_version}" >&2
        return 1
    }
}
check_hixl_package_version "${hixl_packages[0]}"
packages=("${hcomm_packages[0]}" "${hixl_packages[0]}")
mkdir -p "${ROOT}/build_out"
sha256sum "${packages[@]}" | tee "${ROOT}/build_out/packages.sha256"
if [[ ${INSTALL} -eq 1 ]]; then
    if ! bash "${ROOT}/scripts/install.sh" --apply; then
        echo "ERROR: bootstrap installation did not complete; install was skipped or failed." >&2
        echo "To authorize installation, stop NPU jobs and run:" >&2
        echo "HIXL_DEMO_CONFIRM_INSTALL=YES bash ${ROOT}/scripts/install.sh --apply" >&2
        exit 2
    fi
fi
cat <<EOF
Build complete. On BOTH hosts use the same commits and run:
  bash ${ROOT}/scripts/install.sh --apply
Then open two terminals and follow ${ROOT}/README.md.
EOF
