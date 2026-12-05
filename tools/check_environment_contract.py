#!/usr/bin/env python3
"""Static environment-contract check for the Handheld-scanner board.

This runs on a GitHub-hosted runner and does not require the board to be
online.  It compares what the repository declares about its build and runtime
environment with the baseline captured from the industrial PC:

* target OS / CPU architecture / ROS distribution / Python version;
* every dependency declared in the project ``package.xml`` files;
* the apt packages required by ``tools/build_workspace.sh``;
* the Sophie/fmt pins in ``livo_contract.yaml``;
* the stable serial aliases in the check-in udev rule;
* supply-chain pins in ``dependencies.repos``;
* accidental credentials in tracked environment files.

Exit code is non-zero only for errors; stale or informational findings are
reported as warnings so a PR is not blocked by the mere passage of time.

Usage::

    python3 tools/check_environment_contract.py
    python3 tools/check_environment_contract.py --github
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml
except ImportError:  # pragma: no cover - CI installs PyYAML explicitly
    yaml = None

SCHEMA_VERSION = 1
DEFAULT_BASELINE = "config/environment/board_agt.yaml"
DEFAULT_DOC = "docs/environment/board_agt.md"
DEFAULT_MAX_AGE_DAYS = 180

TARGET_OS_VERSION = "22.04"
TARGET_CODENAME = "jammy"
TARGET_ROS_DISTRO = "humble"
TARGET_ROS_VERSION = "2"
TARGET_ARCH = "x86_64"
TARGET_DEBIAN_ARCH = "amd64"
TARGET_PYTHON_PREFIX = "3.10"

PACKAGE_XML_GLOBS = ("src/handheld_scanner_*/package.xml",)
WORKSPACE_SCRIPT = "tools/build_workspace.sh"
LIVO_CONTRACT = "src/handheld_scanner_mapping/config/livo_contract.yaml"
UDEV_RULE = "src/handheld_scanner_timesync/config/70-handheld-scanner-serial.rules"
DEPENDENCIES_REPOS = "dependencies.repos"
COLLECTOR = "tools/board/collect_environment.py"

DEP_TAGS = (
    "depend",
    "build_depend",
    "build_export_depend",
    "buildtool_depend",
    "exec_depend",
    "test_depend",
)

# ament build types are resolved by colcon, not by ``ros2 pkg list``.  They
# are valid buildtool dependencies even though no installed ROS package has
# that name.
KNOWN_BUILD_TYPES = {"ament_cmake", "ament_python", "cmake"}


@dataclass
class Finding:
    level: str  # error | warning | note
    message: str
    file: str | None = None
    line: int | None = None


@dataclass
class Context:
    root: Path
    baseline_path: Path
    baseline: dict[str, Any]
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, message: str, file: str | None = None, line: int | None = None) -> None:
        self.findings.append(Finding(level=level, message=message, file=file, line=line))


# ---------------------------------------------------------------------------
# generic helpers


def load_yaml(path: Path) -> Any:
    if yaml is None:
        raise RuntimeError("PyYAML is required: python3 -m pip install pyyaml")
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def as_set(values: Iterable[Any] | None) -> set[str]:
    return {str(value) for value in (values or [])}


def _join_udev_lines(text: str) -> list[str]:
    """Join backslash continuations so a udev rule stays one logical line."""
    logical: list[str] = []
    buffer = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if line.endswith("\\"):
            buffer += line[:-1] + " "
            continue
        buffer += line
        if buffer.strip():
            logical.append(buffer.strip())
        buffer = ""
    if buffer.strip():
        logical.append(buffer.strip())
    return logical


def parse_udev(text: str) -> tuple[set[str], set[str]]:
    logical = _join_udev_lines(text)
    symlinks = set(re.findall(r'SYMLINK\+="([^"]+)"', text))
    usb_ids: set[str] = set()
    for line in logical:
        vendor = re.search(r'idVendor\}=="([0-9a-fA-F]+)"', line)
        product = re.search(r'idProduct\}=="([0-9a-fA-F]+)"', line)
        if not vendor or not product:
            continue
        ident = f"{vendor.group(1)}:{product.group(1)}"
        iface = re.search(r'bInterfaceNumber\}=="([0-9a-fA-F]+)"', line)
        if iface:
            ident += f":{iface.group(1)}"
        usb_ids.add(ident)
    return symlinks, usb_ids


# ---------------------------------------------------------------------------
# checks


def check_schema(ctx: Context) -> None:
    baseline = ctx.baseline
    if not isinstance(baseline, dict):
        ctx.add("error", "baseline is not a mapping", rel(ctx.baseline_path, ctx.root))
        return
    if baseline.get("schema_version") != SCHEMA_VERSION:
        ctx.add(
            "error",
            f"unsupported baseline schema_version={baseline.get('schema_version')!r}; "
            f"expected {SCHEMA_VERSION}",
            rel(ctx.baseline_path, ctx.root),
        )
    for key in ("provenance", "host", "storage", "network", "ros", "debian", "python", "toolchain", "docker", "udev", "devices", "workspaces"):
        if key not in baseline:
            ctx.add("error", f"baseline is missing required section '{key}'", rel(ctx.baseline_path, ctx.root))


def check_target(ctx: Context) -> None:
    host = ctx.baseline.get("host", {})
    ros = ctx.baseline.get("ros", {})
    debian = ctx.baseline.get("debian", {})
    python = ctx.baseline.get("python", {})

    if str(host.get("os_version_id")) != TARGET_OS_VERSION:
        ctx.add("error", f"board OS is {host.get('os_version_id')!r}, project target is {TARGET_OS_VERSION}")
    if host.get("os_codename") != TARGET_CODENAME:
        ctx.add("error", f"board codename is {host.get('os_codename')!r}, expected {TARGET_CODENAME}")
    if host.get("kernel_arch") != TARGET_ARCH:
        ctx.add("error", f"board architecture is {host.get('kernel_arch')!r}, expected {TARGET_ARCH}")
    if ros.get("distro") != TARGET_ROS_DISTRO:
        ctx.add("error", f"board ROS distro is {ros.get('distro')!r}, expected {TARGET_ROS_DISTRO}")
    if str(ros.get("version")) != TARGET_ROS_VERSION:
        ctx.add("error", f"board ROS version is {ros.get('version')!r}, expected {TARGET_ROS_VERSION}")
    if debian.get("architecture") != TARGET_DEBIAN_ARCH:
        ctx.add("error", f"board Debian architecture is {debian.get('architecture')!r}, expected {TARGET_DEBIAN_ARCH}")
    if TARGET_PYTHON_PREFIX not in str(python.get("version", "")):
        ctx.add("error", f"board Python is {python.get('version')!r}, expected {TARGET_PYTHON_PREFIX}.x")
    if not ros.get("packages"):
        ctx.add("error", "baseline records no ROS packages")
    if not debian.get("manual_packages"):
        ctx.add("error", "baseline records no apt manual packages")


def check_provenance(ctx: Context, max_age_days: int) -> None:
    provenance = ctx.baseline.get("provenance", {})
    captured_at = provenance.get("captured_at")
    if not captured_at:
        ctx.add("error", "baseline provenance.captured_at is missing")
    else:
        try:
            captured = _dt.datetime.fromisoformat(str(captured_at))
        except ValueError:
            ctx.add("error", f"provenance.captured_at is not ISO-8601: {captured_at!r}")
        else:
            now = _dt.datetime.now(captured.tzinfo)
            age = now - captured
            if age.days > max_age_days:
                ctx.add(
                    "warning",
                    f"baseline is {age.days} days old (limit {max_age_days}); re-capture the board environment",
                )
            if age < _dt.timedelta(days=-1):
                ctx.add("warning", f"provenance.captured_at is in the future: {captured_at}")

    source_commit = provenance.get("source_commit")
    if source_commit and not re.fullmatch(r"[0-9a-f]{40}", str(source_commit)):
        ctx.add("error", f"provenance.source_commit is not a full 40-hex commit: {source_commit!r}")

    collector = ctx.root / COLLECTOR
    if not collector.is_file():
        ctx.add("error", f"collector script is missing: {COLLECTOR}")
        return
    expected_sha = provenance.get("collector_sha256")
    if expected_sha:
        actual_sha = hashlib.sha256(collector.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            ctx.add(
                "warning",
                "collector script changed since the baseline was captured; "
                "re-run it on the board to refresh provenance",
                COLLECTOR,
            )


def workspace_packages(root: Path) -> set[str]:
    script = root / WORKSPACE_SCRIPT
    if not script.is_file():
        return set()
    text = script.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"workspace_packages=\((.*?)\)", text, re.S)
    if not match:
        return set()
    return set(re.findall(r"[A-Za-z0-9_.-]+", match.group(1)))


def package_xml_dependencies(root: Path) -> dict[str, list[str]]:
    """Return {relative package.xml path: [dependency names]}."""
    result: dict[str, list[str]] = {}
    for pattern in PACKAGE_XML_GLOBS:
        for path in sorted(root.glob(pattern)):
            try:
                tree = ET.parse(path)
            except ET.ParseError as exc:
                result[rel(path, root)] = [f"<invalid XML: {exc}>"]
                continue
            deps: set[str] = set()
            for tag in DEP_TAGS:
                for node in tree.getroot().findall(tag):
                    if node.text and node.text.strip():
                        deps.add(node.text.strip())
            result[rel(path, root)] = sorted(deps)
    return result


def check_package_dependencies(ctx: Context) -> None:
    ros = ctx.baseline.get("ros", {})
    debian = ctx.baseline.get("debian", {})
    workspace = workspace_packages(ctx.root)

    provided = (
        as_set(ros.get("packages"))
        | as_set(debian.get("manual_packages"))
        | as_set(debian.get("key_versions"))
        | workspace
    )
    if not provided:
        ctx.add("error", "could not derive any provided packages from the baseline")
        return

    packages = package_xml_dependencies(ctx.root)
    if not packages:
        ctx.add("error", "no project package.xml files found under src/handheld_scanner_*")
        return

    for path, deps in packages.items():
        for dep in deps:
            if dep.startswith("<invalid XML"):
                ctx.add("error", f"cannot parse package manifest: {dep}", path)
                continue
            if dep in KNOWN_BUILD_TYPES:
                continue
            if dep not in provided:
                ctx.add(
                    "error",
                    f"dependency '{dep}' is not recorded in the board baseline "
                    f"(ROS, apt manual, or workspace package)",
                    path,
                )


def check_build_script(ctx: Context) -> None:
    script = ctx.root / WORKSPACE_SCRIPT
    if not script.is_file():
        ctx.add("error", f"build script is missing: {WORKSPACE_SCRIPT}")
        return
    text = script.read_text(encoding="utf-8", errors="replace")
    debian = ctx.baseline.get("debian", {})
    manual = as_set(debian.get("manual_packages"))
    key_versions = set(debian.get("key_versions", {}))

    # "sudo apt install a b c" in the error messages.  The text is prose
    # ("libceres-dev, libeigen3-dev and libfmt-dev"), so strip punctuation and
    # ignore connective words before checking package names.
    for match in re.finditer(r"sudo apt install ([^\"'\n]+)", text):
        for package in re.split(r"[\s,]+", match.group(1)):
            package = package.strip(" .;:")
            if not package or package in {"and", "or", "them", "with"}:
                continue
            if package not in manual and package not in key_versions:
                ctx.add(
                    "error",
                    f"build script requires apt package '{package}' but the board baseline does not record it",
                    WORKSPACE_SCRIPT,
                )

    # "dpkg -s a b c"
    for match in re.finditer(r"dpkg -s ([^\n]+?)\s*>", text):
        for package in match.group(1).split():
            package = package.strip()
            if package and package not in manual and package not in key_versions:
                ctx.add(
                    "error",
                    f"build script requires Debian package '{package}' but the board baseline does not record it",
                    WORKSPACE_SCRIPT,
                )

    # Sophus installs only a CMake config, not a ROS package, so ros2 pkg list
    # does not contain it.  The Debian package version is the right anchor.
    if "/opt/ros/humble/share/sophus/" in text:
        if "ros-humble-sophus" not in key_versions:
            ctx.add("error", "baseline is missing the pinned version of 'ros-humble-sophus'", WORKSPACE_SCRIPT)


def check_pinned_versions(ctx: Context) -> None:
    contract = ctx.root / LIVO_CONTRACT
    if not contract.is_file():
        ctx.add("error", f"mapping dependency contract is missing: {LIVO_CONTRACT}")
        return
    text = contract.read_text(encoding="utf-8", errors="replace")
    pins: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        match = re.match(r"\s*(sophus|fmt):\s*(\S+)\s+(\S+)\s*$", line)
        if match:
            pins[match.group(1)] = (match.group(2), match.group(3))
    if not pins:
        ctx.add("error", f"no sophus/fmt pins found in {LIVO_CONTRACT}", LIVO_CONTRACT)
        return

    key_versions = ctx.baseline.get("debian", {}).get("key_versions", {})
    for name, (package, version) in pins.items():
        recorded = key_versions.get(package)
        if not recorded:
            ctx.add("error", f"{name}: {package} is not recorded in the baseline", LIVO_CONTRACT)
            continue
        if not str(recorded).startswith(version):
            ctx.add(
                "error",
                f"{name}: contract pins {package} {version}, board baseline has {recorded}",
                LIVO_CONTRACT,
            )


def check_udev(ctx: Context) -> None:
    rule = ctx.root / UDEV_RULE
    if not rule.is_file():
        ctx.add("error", f"udev rule is missing: {UDEV_RULE}")
        return
    expected_symlinks, expected_ids = parse_udev(rule.read_text(encoding="utf-8", errors="replace"))

    rules = ctx.baseline.get("udev", {}).get("rules", [])
    recorded_symlinks: set[str] = set()
    recorded_ids: set[str] = set()
    for entry in rules:
        recorded_symlinks |= as_set(entry.get("symlinks"))
        recorded_ids |= as_set(entry.get("usb_ids"))

    if not rules:
        ctx.add("error", "baseline records no udev rules")
        return

    missing_links = expected_symlinks - recorded_symlinks
    extra_links = recorded_symlinks - expected_symlinks
    if missing_links:
        ctx.add("error", f"udev symlink(s) missing from board baseline: {sorted(missing_links)}", UDEV_RULE)
    if extra_links:
        ctx.add("warning", f"board baseline has extra udev symlink(s): {sorted(extra_links)}", UDEV_RULE)

    missing_ids = expected_ids - recorded_ids
    if missing_ids:
        ctx.add("error", f"udev USB ID(s) missing from board baseline: {sorted(missing_ids)}", UDEV_RULE)


def check_dependencies_repos(ctx: Context) -> None:
    path = ctx.root / DEPENDENCIES_REPOS
    if not path.is_file():
        ctx.add("error", f"dependency pin file is missing: {DEPENDENCIES_REPOS}")
        return
    try:
        data = load_yaml(path)
    except (OSError, RuntimeError, yaml.YAMLError) as exc:
        ctx.add("error", f"cannot parse {DEPENDENCIES_REPOS}: {exc}", DEPENDENCIES_REPOS)
        return

    for repo_path, entry in (data or {}).get("repositories", {}).items():
        if not isinstance(entry, dict):
            ctx.add("error", f"{repo_path}: repository entry is not a mapping", DEPENDENCIES_REPOS)
            continue
        version = str(entry.get("version", ""))
        if not re.fullmatch(r"[0-9a-f]{40}", version):
            ctx.add("error", f"{repo_path}: version must be a full 40-hex commit, got {version!r}", DEPENDENCIES_REPOS)
        if not entry.get("url"):
            ctx.add("error", f"{repo_path}: url is missing", DEPENDENCIES_REPOS)


def check_workspace_install(ctx: Context) -> None:
    workspace = workspace_packages(ctx.root)
    workspaces = ctx.baseline.get("workspaces", [])
    if not workspaces:
        ctx.add("error", "baseline records no workspaces")
        return

    main = None
    for entry in workspaces:
        if str(entry.get("path", "")).endswith("Handheld-scanner"):
            main = entry
            break
    if main is None:
        ctx.add("warning", "baseline has no ~/Handheld-scanner workspace entry")
        return

    installed = as_set(main.get("installed_packages"))
    missing = workspace - installed
    if missing:
        ctx.add(
            "warning",
            f"board workspace install is missing whitelisted package(s): {sorted(missing)}; rebuild on the board",
        )
    if main.get("git_dirty_entries"):
        ctx.add("warning", f"board workspace has {main['git_dirty_entries']} dirty file(s) at capture")


def check_docs(ctx: Context) -> None:
    doc = ctx.root / DEFAULT_DOC
    if not doc.is_file():
        ctx.add("error", f"human-readable environment record is missing: {DEFAULT_DOC}")
        return
    text = doc.read_text(encoding="utf-8", errors="replace")
    hostname = str(ctx.baseline.get("host", {}).get("hostname", ""))
    captured_at = str(ctx.baseline.get("provenance", {}).get("captured_at", ""))
    if hostname and hostname not in text:
        ctx.add("warning", f"{DEFAULT_DOC} does not mention hostname '{hostname}'", DEFAULT_DOC)
    if captured_at and captured_at not in text:
        ctx.add("warning", f"{DEFAULT_DOC} is not synchronized with the YAML capture time", DEFAULT_DOC)


SECRET_PATTERNS = (
    re.compile(r"(?im)^\s*(?:password|passwd|secret|token)\s*[:=]\s*\S+"),
    re.compile(r"(?i)BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"(?<!\d)123456(?!\d)"),
)


def check_secrets(ctx: Context) -> None:
    for path in (ctx.baseline_path, ctx.root / DEFAULT_DOC):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in SECRET_PATTERNS:
            match = pattern.search(text)
            if match:
                line = text[: match.start()].count("\n") + 1
                ctx.add(
                    "error",
                    "possible credential in a tracked environment file",
                    rel(path, ctx.root),
                    line,
                )


# ---------------------------------------------------------------------------
# reporting


def report(findings: list[Finding], root: Path, github: bool) -> int:
    order = {"error": 0, "warning": 1, "note": 2}
    findings = sorted(findings, key=lambda f: (order.get(f.level, 9), f.file or "", f.line or 0, f.message))

    errors = [f for f in findings if f.level == "error"]
    warnings = [f for f in findings if f.level == "warning"]
    notes = [f for f in findings if f.level == "note"]

    for finding in findings:
        location = finding.file or ""
        if finding.line:
            location += f":{finding.line}"
        prefix = f"[{location}] " if location else ""
        print(f"{finding.level.upper()}: {prefix}{finding.message}")

        if github:
            command = {"error": "error", "warning": "warning", "note": "notice"}[finding.level]
            props = []
            if finding.file:
                props.append(f"file={finding.file}")
            if finding.line:
                props.append(f"line={finding.line}")
            prop_text = f" {','.join(props)}" if props else ""
            print(f"::{command}{prop_text}::{finding.message}")

    print()
    print(f"environment contract: {len(errors)} error(s), {len(warnings)} warning(s), {len(notes)} note(s)")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = [
            "## Environment contract",
            "",
            f"- errors: **{len(errors)}**",
            f"- warnings: **{len(warnings)}**",
            "",
        ]
        if errors:
            lines.append("| Level | Location | Finding |")
            lines.append("|---|---|---|")
            for finding in errors:
                location = finding.file or "—"
                if finding.line:
                    location += f":{finding.line}"
                lines.append(f"| error | `{location}` | {finding.message} |")
            lines.append("")
        if warnings:
            lines.append("<details><summary>Warnings</summary>")
            lines.append("")
            for finding in warnings:
                location = finding.file or "—"
                if finding.line:
                    location += f":{finding.line}"
                lines.append(f"- `{location}`: {finding.message}")
            lines.append("")
            lines.append("</details>")
            lines.append("")
        if not errors and not warnings:
            lines.append("Baseline and repository declarations are consistent. ✅")
            lines.append("")
        Path(summary_path).write_text("\n".join(lines), encoding="utf-8")

    return 1 if errors else 0


# ---------------------------------------------------------------------------
# main


def run_checks(root: Path, baseline_path: Path, max_age_days: int) -> list[Finding]:
    if yaml is None:
        raise RuntimeError("PyYAML is required: python3 -m pip install pyyaml")
    baseline = load_yaml(baseline_path)
    ctx = Context(root=root, baseline_path=baseline_path, baseline=baseline if isinstance(baseline, dict) else {})

    check_schema(ctx)
    if ctx.baseline:
        check_target(ctx)
        check_provenance(ctx, max_age_days)
        check_package_dependencies(ctx)
        check_build_script(ctx)
        check_pinned_versions(ctx)
        check_udev(ctx)
        check_dependencies_repos(ctx)
        check_workspace_install(ctx)
        check_docs(ctx)
        check_secrets(ctx)
    return ctx.findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=None, help="repository root (default: parent of tools/)")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE, help="baseline YAML path")
    parser.add_argument("--github", action="store_true", help="emit GitHub Actions annotations")
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help="warn when the baseline is older than this many days",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    baseline_path = Path(args.baseline)
    if not baseline_path.is_absolute():
        baseline_path = root / baseline_path

    try:
        findings = run_checks(root, baseline_path, args.max_age_days)
    except (OSError, RuntimeError, yaml.YAMLError) as exc:
        print(f"ERROR: environment contract check could not run: {exc}", file=sys.stderr)
        return 2

    return report(findings, root, args.github)


if __name__ == "__main__":
    raise SystemExit(main())
