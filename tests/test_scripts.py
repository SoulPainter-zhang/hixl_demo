# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BASH = "bash"
if os.name == "nt":
    git_exec_path = Path(subprocess.check_output(["git", "--exec-path"], text=True).strip())
    BASH = str(git_exec_path.parents[2] / "bin" / "bash.exe")


def shell_path(path):
    path = Path(path)
    if os.name != "nt" or not path.drive:
        return str(path)
    return f"/{path.drive[0].lower()}{path.as_posix()[2:]}"


class ScriptTest(unittest.TestCase):
    def test_fresh_clone_checkout_and_existing_dirty_tree_protection(self):
        bootstrap = (ROOT / "scripts" / "bootstrap.sh").read_text(encoding="utf-8")
        match = re.search(r"^clone_pinned\(\) \{\n.*?^\}", bootstrap, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(match)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            source.mkdir()
            (source / "payload.txt").write_text("test payload\n", encoding="utf-8")
            subprocess.run(["git", "init", "-b", "main", str(source)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(source), "config", "user.name", "HIXL Test"], check=True)
            subprocess.run(["git", "-C", str(source), "config", "user.email", "hixl-test@localhost"], check=True)
            subprocess.run(["git", "-C", str(source), "add", "payload.txt"], check=True)
            subprocess.run(["git", "-C", str(source), "commit", "-m", "test"], check=True, capture_output=True)
            commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
            demo_root = Path(temp) / "demo"
            script = f"set -euo pipefail\nROOT=$1\n{match.group()}\nclone_pinned hcomm \"$2\" \"$3\"\n"
            command = [BASH, "-c", script, "test", shell_path(demo_root), shell_path(source), commit]
            fresh = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(fresh.returncode, 0, fresh.stdout + fresh.stderr)
            clone = demo_root / "src" / "hcomm"
            self.assertEqual(subprocess.check_output(
                ["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip(), commit)
            self.assertEqual(subprocess.check_output(
                ["git", "-C", str(clone), "status", "--porcelain"], text=True), "")
            self.assertEqual((clone / "payload.txt").read_text(encoding="utf-8"), "test payload\n")
            (clone / "payload.txt").write_text("local edit\n", encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("refusing to overwrite", result.stderr)
            self.assertEqual((clone / "payload.txt").read_text(encoding="utf-8"), "local edit\n")

    def test_all_run_install_and_rollback_arguments_use_equals(self):
        script = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
        calls = [line for line in script.splitlines() if "bash " in line and "--install-path" in line]
        self.assertEqual(len(calls), 4)
        for call in calls:
            self.assertIn('--install-path="${CANN_INSTALL_ROOT}"', call)
            self.assertNotIn(' --install-path "', call)

    def test_hixl_package_version_is_explicit_and_overridable(self):
        script = (ROOT / "versions.env").read_text(encoding="utf-8")
        self.assertIn("HIXL_PACKAGE_VERSION=${HIXL_PACKAGE_VERSION:-9.2.1}", script)
        self.assertIn("export HIXL_PACKAGE_VERSION", script)
        command = [f'source "{shell_path(ROOT / "versions.env")}"', 'printf "%s" "$HIXL_PACKAGE_VERSION"']
        result = subprocess.check_output([BASH, "-c", ";".join(command)], text=True)
        self.assertEqual(result, "9.2.1")
        env = dict(os.environ, HIXL_PACKAGE_VERSION="9.2.2")
        result = subprocess.check_output([BASH, "-c", ";".join(command)], text=True, env=env)
        self.assertEqual(result, "9.2.2")

    def test_hixl_package_version_rejects_mismatch_and_usage_output(self):
        bootstrap = (ROOT / "scripts" / "bootstrap.sh").read_text(encoding="utf-8")
        match = re.search(r"^check_hixl_package_version\(\) \{\n.*?^\}", bootstrap, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(match)
        cases = [
            ("crlf_version", "printf '9.2.1\\r\\n'", 0, ""),
            ("mismatch", "printf '9.2.0\\n'", 1, "version mismatch"),
            ("usage", "printf 'usage: fake\\n--install-path=<path>\\n'", 1, "version mismatch"),
        ]
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "fake.run"
            for name, output, returncode, error in cases:
                with self.subTest(name=name):
                    package.write_text("#!/usr/bin/env bash\n" + output + "\n", encoding="utf-8")
                    script = (
                        "set -euo pipefail\n"
                        "HIXL_PACKAGE_VERSION=9.2.1\n"
                        f"{match.group()}\n"
                        'check_hixl_package_version "$1"\n'
                    )
                    result = subprocess.run(
                        [BASH, "-c", script, "test", shell_path(package)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, returncode, result.stdout + result.stderr)
                    self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
