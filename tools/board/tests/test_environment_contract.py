"""Tests for tools/check_environment_contract.py.

The checker is deliberately independent of ROS installation: these tests run
on a plain Python 3.10 interpreter with PyYAML.
"""

from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
CHECKER = ROOT / "tools" / "check_environment_contract.py"
BASELINE = ROOT / "config" / "environment" / "board_agt.yaml"


def load_checker():
    spec = importlib.util.spec_from_file_location("environment_contract", CHECKER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # dataclasses resolves string annotations through sys.modules; register
    # the module before executing it.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


env = load_checker()


def baseline_data() -> dict:
    with BASELINE.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def make_context(baseline: dict | None = None, baseline_path: Path | None = None):
    return env.Context(
        root=ROOT,
        baseline_path=baseline_path or BASELINE,
        baseline=copy.deepcopy(baseline if baseline is not None else baseline_data()),
    )


def errors(findings) -> list:
    return [finding for finding in findings if finding.level == "error"]


def test_repository_baseline_has_no_errors():
    findings = env.run_checks(ROOT, BASELINE, env.DEFAULT_MAX_AGE_DAYS)
    assert errors(findings) == []


def test_target_fields_are_enforced():
    baseline = baseline_data()
    baseline["host"]["os_version_id"] = "24.04"
    baseline["ros"]["distro"] = "jazzy"
    baseline["python"]["version"] = "Python 3.12.0"
    ctx = make_context(baseline)
    env.check_target(ctx)

    messages = " ".join(finding.message for finding in errors(ctx.findings))
    assert "OS" in messages
    assert "ROS distro" in messages
    assert "Python" in messages


def test_unexpected_package_dependency_is_an_error(tmp_path, monkeypatch):
    package_dir = tmp_path / "src" / "handheld_scanner_fake"
    package_dir.mkdir(parents=True)
    (package_dir / "package.xml").write_text(
        """<?xml version="1.0"?>
<package format="3">
  <name>handheld_scanner_fake</name>
  <buildtool_depend>ament_cmake</buildtool_depend>
  <exec_depend>not_installed_on_board</exec_depend>
</package>
""",
        encoding="utf-8",
    )
    scripts = tmp_path / "tools"
    scripts.mkdir()
    (scripts / "build_workspace.sh").write_text(
        "workspace_packages=(\n  handheld_scanner_fake\n)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(env, "PACKAGE_XML_GLOBS", ("src/handheld_scanner_*/package.xml",))

    ctx = env.Context(root=tmp_path, baseline_path=BASELINE, baseline=baseline_data())
    env.check_package_dependencies(ctx)

    messages = " ".join(finding.message for finding in errors(ctx.findings))
    assert "not_installed_on_board" in messages


def test_build_script_missing_apt_package_is_an_error(tmp_path):
    scripts = tmp_path / "tools"
    scripts.mkdir()
    (scripts / "build_workspace.sh").write_text(
        'echo "Install with: sudo apt install package-not-in-baseline"\n',
        encoding="utf-8",
    )
    ctx = env.Context(root=tmp_path, baseline_path=BASELINE, baseline=baseline_data())
    env.check_build_script(ctx)

    messages = " ".join(finding.message for finding in errors(ctx.findings))
    assert "package-not-in-baseline" in messages


def test_pinned_version_mismatch_is_an_error():
    baseline = baseline_data()
    baseline["debian"]["key_versions"]["libfmt-dev"] = "9.9.9+ds1-1"
    ctx = make_context(baseline)
    env.check_pinned_versions(ctx)

    messages = " ".join(finding.message for finding in errors(ctx.findings))
    assert "libfmt-dev" in messages
    assert "9.9.9" in messages


def test_missing_udev_alias_is_an_error():
    baseline = baseline_data()
    baseline["udev"]["rules"][0]["symlinks"].remove("handheld-scanner-timesync")
    ctx = make_context(baseline)
    env.check_udev(ctx)

    messages = " ".join(finding.message for finding in errors(ctx.findings))
    assert "handheld-scanner-timesync" in messages


def test_secret_scan_flags_password(tmp_path):
    baseline = baseline_data()
    baseline_path = tmp_path / "board_agt.yaml"
    baseline_path.write_text(
        yaml.safe_dump(baseline, sort_keys=False) + "\npassword: hunter2\n",
        encoding="utf-8",
    )
    ctx = env.Context(root=ROOT, baseline_path=baseline_path, baseline=baseline)
    env.check_secrets(ctx)

    assert errors(ctx.findings)


def test_secret_scan_ignores_package_names():
    assert env.check_secrets(make_context()) is None
    # base-passwd is a legitimate Debian package name, not a credential.
    assert "base-passwd" in baseline_data()["debian"]["manual_packages"]
