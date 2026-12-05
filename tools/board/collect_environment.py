#!/usr/bin/env python3
"""Read-only capture of a Handheld-scanner board environment.

Run this script *on the board* (or copy it there) to regenerate the
machine-readable baseline consumed by ``tools/check_environment_contract.py``
and the human-readable record under ``docs/environment/``.

Design rules:

* read-only: no package installation, no configuration changes, no sudo;
* no credentials: never reads ``~/.ssh``, shell history or ``/etc/sudoers``;
* deterministic enough to diff: package lists are sorted;
* degrades gracefully: a missing optional command is recorded as ``null``
  rather than aborting the capture.

Usage on the board::

    python3 collect_environment.py --profile board_agt --output-dir /tmp/board_env
    # writes /tmp/board_env/board_agt.yaml and board_agt.md

Then copy the files into the repository::

    config/environment/board_agt.yaml
    docs/environment/board_agt.md
"""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import glob
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only on minimal systems
    yaml = None

COLLECTOR_VERSION = 1
DEFAULT_ROS_SETUP = "/opt/ros/humble/setup.bash"
DEFAULT_WORKSPACES = ("~/Handheld-scanner", "~/calib_ws")


# ---------------------------------------------------------------------------
# command helpers


def run(cmd: list[str] | str, *, timeout: int = 20, shell: bool = False) -> tuple[int, str]:
    """Run a command and return (returncode, stdout). Never raises."""
    try:
        proc = subprocess.run(
            cmd,
            shell=shell,
            text=True,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return proc.returncode, proc.stdout.strip()


def read_text(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def read_kv_file(path: str | Path) -> dict[str, str]:
    """Parse shell-style KEY=VALUE files such as /etc/os-release."""
    result: dict[str, str] = {}
    for line in read_text(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def read_meminfo() -> dict[str, int]:
    result: dict[str, int] = {}
    for line in read_text("/proc/meminfo").splitlines():
        match = re.match(r"^(\w+):\s+(\d+)", line)
        if match:
            result[match.group(1)] = int(match.group(2))
    return result


def cpu_model() -> str | None:
    for line in read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return None


def cpu_threads() -> int | None:
    rc, out = run(["nproc", "--all"])
    if rc == 0 and out.isdigit():
        return int(out)
    return None


def root_filesystem() -> dict[str, str]:
    rc, out = run(["findmnt", "-n", "-o", "SOURCE,FSTYPE,SIZE,AVAIL", "/"])
    if rc != 0 or not out:
        return {}
    parts = out.split()
    if len(parts) < 4:
        return {}
    return {"device": parts[0], "fstype": parts[1], "size": parts[2], "available": parts[3]}


# ---------------------------------------------------------------------------
# network


def network_info() -> dict[str, Any]:
    rc, out = run(["ip", "-j", "addr", "show"])
    if rc != 0:
        return {}
    try:
        links = json.loads(out)
    except json.JSONDecodeError:
        return {}

    interfaces: list[dict[str, Any]] = []
    for link in links:
        name = link.get("ifname", "")
        if name in {"lo", "docker0"}:
            continue
        addrs = [
            a.get("local")
            for a in link.get("addr_info", [])
            if a.get("family") == "inet"
        ]
        interfaces.append(
            {
                "name": name,
                "state": link.get("operstate", "").lower(),
                "mac": link.get("address"),
                "ipv4": addrs,
            }
        )

    primary_match = next(
        (i for i in interfaces if i["state"] == "up" and i["ipv4"]),
        None,
    )
    # Deep-copy the dict so safe_dump does not emit a YAML anchor for a value
    # that also appears inside ``interfaces``.
    primary = copy.deepcopy(primary_match) if primary_match else None

    routes: dict[str, Any] = {}
    rc, out = run(["ip", "-j", "route", "show", "default"])
    if rc == 0 and out:
        try:
            default = json.loads(out)
            if default:
                routes = {
                    "gateway": default[0].get("gateway"),
                    "device": default[0].get("dev"),
                }
        except json.JSONDecodeError:
            pass

    dns: list[str] = []
    if primary:
        rc, out = run(["nmcli", "-t", "-f", "IP4.DNS", "device", "show", primary["name"]])
        if rc == 0:
            dns = sorted(
                {
                    line.split(":", 1)[1].strip()
                    for line in out.splitlines()
                    if ":" in line and line.split(":", 1)[1].strip()
                }
            )

    return {
        "interfaces": sorted(interfaces, key=lambda i: i["name"]),
        "primary": primary,
        "default_route": routes,
        "dns": dns,
    }


# ---------------------------------------------------------------------------
# packages and toolchain


def debian_packages() -> dict[str, str]:
    rc, out = run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"], timeout=30)
    packages: dict[str, str] = {}
    if rc != 0:
        return packages
    for line in out.splitlines():
        if "\t" not in line:
            continue
        name, version = line.split("\t", 1)
        packages[name] = version
    return dict(sorted(packages.items()))


def apt_manual_packages() -> list[str]:
    rc, out = run(["apt-mark", "showmanual"])
    if rc != 0:
        return []
    return sorted({line.strip() for line in out.splitlines() if line.strip()})


def ros_packages(ros_setup: str) -> list[str]:
    if not Path(ros_setup).is_file():
        return []
    cmd = f"set +u; source {ros_setup} >/dev/null 2>&1; ros2 pkg list 2>/dev/null"
    rc, out = run(["bash", "-c", cmd], timeout=60)
    if rc != 0:
        return []
    return sorted({line.strip() for line in out.splitlines() if line.strip()})


def pip_user_packages() -> dict[str, str]:
    rc, out = run([sys.executable, "-m", "pip", "list", "--user", "--format=freeze"])
    packages: dict[str, str] = {}
    if rc != 0:
        return packages
    for line in out.splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            packages[name] = version
    return dict(sorted(packages.items()))


def toolchain() -> dict[str, str | None]:
    def first_line(cmd: list[str]) -> str | None:
        rc, out = run(cmd)
        return out.splitlines()[0].strip() if rc == 0 and out else None

    def version_flag(binary: str) -> str | None:
        rc, out = run([binary, "--version"])
        if rc != 0 or not out:
            return None
        match = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
        return match.group(1) if match else out.splitlines()[0]

    rc, colcon_version = run(
        ["dpkg-query", "-W", "-f=${Version}", "python3-colcon-core"]
    )

    return {
        "gcc": first_line(["gcc", "-dumpfullversion"]),
        "g++": first_line(["g++", "-dumpfullversion"]),
        "cmake": version_flag("cmake"),
        "make": version_flag("make"),
        "git": version_flag("git"),
        "python3": first_line([sys.executable, "--version"]),
        "colcon": colcon_version if rc == 0 and colcon_version else None,
        "vcs": version_flag("vcs") if run(["vcs", "--version"])[0] == 0 else None,
        "rosdep": version_flag("rosdep") if run(["rosdep", "--version"])[0] == 0 else None,
    }


# ---------------------------------------------------------------------------
# Docker, udev, devices, workspaces


def docker_info() -> dict[str, Any]:
    rc, out = run(["docker", "--version"])
    version = None
    if rc == 0 and out:
        match = re.search(r"version\s+([0-9.]+)", out)
        version = match.group(1) if match else out

    images: list[str] = []
    rc, out = run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}"])
    if rc == 0:
        images = sorted(
            line.strip().replace("\t", " ")
            for line in out.splitlines()
            if line.strip()
        )

    daemon: dict[str, Any] = {}
    if Path("/etc/docker/daemon.json").is_file():
        try:
            daemon = json.loads(read_text("/etc/docker/daemon.json"))
        except json.JSONDecodeError:
            daemon = {"raw": read_text("/etc/docker/daemon.json")}

    group = False
    rc, out = run(["id", "-nG"])
    if rc == 0:
        group = "docker" in out.split()

    return {
        "version": version,
        "user_in_docker_group": group,
        "registry_mirrors": daemon.get("registry-mirrors", []),
        "images": images,
    }


def _join_udev_lines(text: str) -> list[str]:
    """Join backslash continuations so a rule stays one logical line."""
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


def udev_info() -> dict[str, Any]:
    rules: list[dict[str, Any]] = []
    for path in sorted(glob.glob("/etc/udev/rules.d/*handheld*")):
        text = read_text(path)
        logical = _join_udev_lines(text)
        symlinks = sorted(set(re.findall(r'SYMLINK\+="([^"]+)"', text)))
        ids: list[str] = []
        for line in logical:
            vendor = re.search(r'idVendor\}=="([0-9a-fA-F]+)"', line)
            product = re.search(r'idProduct\}=="([0-9a-fA-F]+)"', line)
            if not vendor or not product:
                continue
            ident = f"{vendor.group(1)}:{product.group(1)}"
            iface = re.search(r'bInterfaceNumber\}=="([0-9a-fA-F]+)"', line)
            if iface:
                ident += f":{iface.group(1)}"
            ids.append(ident)
        rules.append(
            {
                "path": path,
                "symlinks": symlinks,
                "usb_ids": sorted(set(ids)),
            }
        )
    return {"rules": rules}


def device_info() -> dict[str, Any]:
    def matches(pattern: str) -> list[str]:
        return sorted(glob.glob(pattern))

    usb: list[str] = []
    rc, out = run(["lsusb"])
    if rc == 0:
        usb = sorted(line.strip() for line in out.splitlines() if line.strip())

    return {
        "handheld_serial_aliases": matches("/dev/handheld-*"),
        "tty_acm": matches("/dev/ttyACM*"),
        "tty_usb": matches("/dev/ttyUSB*"),
        "video": matches("/dev/video*"),
        "usb": usb,
    }


def workspace_info(path: str | Path) -> dict[str, Any] | None:
    root = Path(path).expanduser()
    if not root.is_dir():
        return None
    info: dict[str, Any] = {"path": str(root)}

    rc, out = run(["git", "-C", str(root), "rev-parse", "HEAD"])
    info["git_commit"] = out if rc == 0 and out else None
    rc, out = run(["git", "-C", str(root), "branch", "--show-current"])
    info["git_branch"] = out if rc == 0 and out else None
    rc, out = run(["git", "-C", str(root), "status", "--short", "--porcelain"])
    info["git_dirty_entries"] = 0 if rc != 0 else len([l for l in out.splitlines() if l.strip()])

    install = root / "install"
    packages: list[str] = []
    if install.is_dir():
        ignored = {
            "COLCON_IGNORE",
            "local_setup.bash",
            "local_setup.ps1",
            "local_setup.sh",
            "local_setup.zsh",
            "setup.bash",
            "setup.ps1",
            "setup.sh",
            "setup.zsh",
        }
        for child in sorted(install.iterdir()):
            name = child.name
            if name in ignored or name.startswith("_local_setup_util"):
                continue
            if child.is_dir():
                packages.append(name)
    info["installed_packages"] = packages
    return info


def services(names: tuple[str, ...]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for name in names:
        rc_enabled, enabled = run(["systemctl", "is-enabled", name])
        rc_active, active = run(["systemctl", "is-active", name])
        result[name] = {
            "enabled": enabled if rc_enabled == 0 else "unknown",
            "active": active if rc_active == 0 else "unknown",
        }
    return result


def time_info() -> dict[str, str | None]:
    def show(prop: str) -> str | None:
        rc, out = run(["timedatectl", "show", "-p", prop, "--value"])
        return out if rc == 0 and out else None

    return {
        "timezone": show("Timezone"),
        "ntp": show("NTP"),
        "synchronized": show("NTPSynchronized"),
    }


def locale_info() -> dict[str, str]:
    values = read_kv_file("/etc/default/locale")
    return {
        "lang": values.get("LANG", ""),
        "language": values.get("LANGUAGE", ""),
        "lc_all": values.get("LC_ALL", ""),
    }


# ---------------------------------------------------------------------------
# assembly


def capture(profile: str, ros_setup: str, workspace_paths: tuple[str, ...]) -> dict[str, Any]:
    os_release = read_kv_file("/etc/os-release")
    mem = read_meminfo()
    rc, uname_r = run(["uname", "-r"])
    rc, uname_m = run(["uname", "-m"])
    rc, kernel_version = run(["uname", "-v"])

    deb_packages = debian_packages()
    ros_pkgs = ros_packages(ros_setup)

    key_packages = {
        name: deb_packages[name]
        for name in (
            "ros-humble-sophus",
            "libfmt-dev",
            "libceres-dev",
            "libeigen3-dev",
            "libpcl-dev",
            "libopencv-dev",
            "ros-humble-pcl-ros",
            "ros-humble-pcl-conversions",
            "ros-humble-cv-bridge",
            "ros-humble-image-transport",
            "ros-humble-rosbag2",
            "python3-serial",
            "python3-yaml",
            "python3-pytest",
            "python3-vcstool",
            "python3-rosdep",
            "docker.io",
            "openssh-server",
        )
        if name in deb_packages
    }

    collectors_sha = None
    try:
        collectors_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    except OSError:
        pass

    workspaces = [
        info
        for path in workspace_paths
        if (info := workspace_info(path)) is not None
    ]
    primary_workspace = workspaces[0] if workspaces else None

    device_state = device_info()
    sensors_attached = any(
        device_state.get(key)
        for key in ("handheld_serial_aliases", "tty_acm", "tty_usb", "video")
    )

    data: dict[str, Any] = {
        "schema_version": 1,
        "profile": profile,
        "provenance": {
            "captured_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "collector": "tools/board/collect_environment.py",
            "collector_version": COLLECTOR_VERSION,
            "collector_sha256": collectors_sha,
            "method": "local read-only capture on the board",
            "source_commit": primary_workspace.get("git_commit") if primary_workspace else None,
            "sensors_attached_at_capture": sensors_attached,
        },
        "host": {
            "hostname": socket.gethostname(),
            "os_pretty_name": os_release.get("PRETTY_NAME"),
            "os_version_id": os_release.get("VERSION_ID"),
            "os_codename": os_release.get("VERSION_CODENAME"),
            "kernel_release": uname_r,
            "kernel_arch": uname_m,
            "cpu_model": cpu_model(),
            "cpu_threads": cpu_threads(),
            "memory_total_kib": mem.get("MemTotal"),
            "swap_total_kib": mem.get("SwapTotal"),
            "timezone": time_info().get("timezone"),
            "locale": locale_info().get("lang"),
            "ntp": time_info().get("ntp"),
        },
        "storage": {"root": root_filesystem()},
        "network": network_info(),
        "ros": {
            "distro": "humble" if Path(ros_setup).is_file() else None,
            "version": "2",
            "install_prefix": str(Path(ros_setup).parent),
            "python_version": "3",
            "package_count": len(ros_pkgs),
            "packages": ros_pkgs,
        },
        "debian": {
            "architecture": run(["dpkg", "--print-architecture"])[1] or None,
            "apt_sources": sorted(
                {
                    line.strip()
                    for path in ["/etc/apt/sources.list"]
                    + sorted(glob.glob("/etc/apt/sources.list.d/*.list"))
                    for line in read_text(path).splitlines()
                    if line.strip() and not line.lstrip().startswith("#")
                }
            ),
            "manual_packages": apt_manual_packages(),
            "key_versions": key_packages,
        },
        "python": {
            "interpreter": sys.executable,
            "version": run([sys.executable, "--version"])[1],
            "user_packages": pip_user_packages(),
        },
        "toolchain": toolchain(),
        "docker": docker_info(),
        "udev": udev_info(),
        "devices": device_state,
        "services": services(("ssh", "docker", "NetworkManager", "systemd-resolved")),
        "workspaces": workspaces,
    }
    return data


# ---------------------------------------------------------------------------
# rendering


def _value(value: Any) -> str:
    return "—" if value in (None, "", [], {}) else str(value)


def render_markdown(data: dict[str, Any]) -> str:
    host = data["host"]
    storage = data.get("storage", {}).get("root", {})
    network = data.get("network", {})
    primary = network.get("primary") or {}
    route = network.get("default_route") or {}
    ros = data.get("ros", {})
    debian = data.get("debian", {})
    python = data.get("python", {})
    tc = data.get("toolchain", {})
    docker = data.get("docker", {})
    udev = data.get("udev", {}).get("rules", [])
    devices = data.get("devices", {})
    workspaces = data.get("workspaces", [])

    lines: list[str] = []
    add = lines.append
    add(f"# 工控板环境基线：{data.get('profile', 'board')}")
    add("")
    add("> 本文件由 `tools/board/collect_environment.py` 只读采集生成，**不包含凭据**。")
    add("> 机器可读版本见 `config/environment/" + str(data.get("profile", "board")) + ".yaml`。")
    add("")
    add("## 采集信息")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    prov = data.get("provenance", {})
    add(f"| 采集时间 | `{_value(prov.get('captured_at'))}` |")
    add(f"| 采集方式 | {_value(prov.get('method'))} |")
    add(f"| 采集脚本 | `{_value(prov.get('collector'))}` (v{_value(prov.get('collector_version'))}) |")
    add(f"| 采集时源码 commit | `{_value(prov.get('source_commit'))}` |")
    add("")

    add("## 硬件与系统")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    add(f"| 主机名 | `{_value(host.get('hostname'))}` |")
    add(f"| 系统 | {_value(host.get('os_pretty_name'))} (`{_value(host.get('os_codename'))}`) |")
    add(f"| 内核 | `{_value(host.get('kernel_release'))}` / `{_value(host.get('kernel_arch'))}` |")
    add(f"| CPU | {_value(host.get('cpu_model'))}，{_value(host.get('cpu_threads'))} 线程 |")
    mem_gib = None
    if host.get("memory_total_kib"):
        mem_gib = round(host["memory_total_kib"] / 1024 / 1024, 1)
    add(f"| 内存 | {_value(mem_gib)} GiB；swap {_value(round(host['swap_total_kib']/1024/1024, 1) if host.get('swap_total_kib') else None)} GiB |")
    add(f"| 根文件系统 | `{_value(storage.get('device'))}` ({_value(storage.get('fstype'))})，{_value(storage.get('size'))}，可用 {_value(storage.get('available'))} |")
    add(f"| 时区 / locale | `{_value(host.get('timezone'))}` / `{_value(host.get('locale'))}` |")
    add(f"| NTP | {_value(host.get('ntp'))} |")
    add("")

    add("## 网络")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    add(f"| 主接口 | `{_value(primary.get('name'))}` ({_value(primary.get('state'))}) |")
    add(f"| IPv4 | {_value(', '.join(primary.get('ipv4', [])))} |")
    add(f"| MAC | `{_value(primary.get('mac'))}` |")
    add(f"| 默认路由 | `{_value(route.get('gateway'))}` dev `{_value(route.get('device'))}` |")
    add(f"| DNS | {_value(', '.join(network.get('dns', [])))} |")
    add("")

    add("## ROS 2")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    add(f"| 发行版 | `{_value(ros.get('distro'))}` (ROS {_value(ros.get('version'))}) |")
    add(f"| 安装前缀 | `{_value(ros.get('install_prefix'))}` |")
    add(f"| ROS 包数量 | {_value(ros.get('package_count'))} |")
    add("")
    add("完整包名清单在 YAML 的 `ros.packages`。")
    add("")

    add("## 关键系统依赖")
    add("")
    add("| 包 | 版本 |")
    add("|---|---|")
    for name, version in debian.get("key_versions", {}).items():
        add(f"| `{name}` | `{version}` |")
    add("")
    add(f"apt 手动安装包共 {len(debian.get('manual_packages', []))} 个，完整列表在 YAML 的 `debian.manual_packages`。")
    add("")

    add("## Python / 工具链")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    add(f"| Python | `{_value(python.get('version'))}` (`{_value(python.get('interpreter'))}`) |")
    add(f"| 用户级 pip 包 | {_value(', '.join(f'{k}=={v}' for k, v in python.get('user_packages', {}).items()))} |")
    add(f"| GCC / G++ | {_value(tc.get('gcc'))} / {_value(tc.get('g++'))} |")
    add(f"| CMake / Make | {_value(tc.get('cmake'))} / {_value(tc.get('make'))} |")
    add(f"| Git | {_value(tc.get('git'))} |")
    add(f"| colcon / vcs / rosdep | {_value(tc.get('colcon'))} / {_value(tc.get('vcs'))} / {_value(tc.get('rosdep'))} |")
    add("")

    add("## Docker")
    add("")
    add(f"- 版本：`{_value(docker.get('version'))}`；用户是否在 `docker` 组：`{_value(docker.get('user_in_docker_group'))}`")
    mirrors = docker.get("registry_mirrors") or []
    add(f"- registry mirrors：{_value(', '.join(mirrors))}")
    images = docker.get("images") or []
    if images:
        add("- 镜像：")
        for image in images:
            add(f"  - `{image}`")
    else:
        add("- 镜像：无")
    add("")

    add("## 串口与 udev")
    add("")
    if udev:
        for rule in udev:
            add(f"- `{rule['path']}`")
            add(f"  - symlinks: {_value(', '.join(rule.get('symlinks', [])))}")
            add(f"  - USB IDs: {_value(', '.join(rule.get('usb_ids', [])))}")
    else:
        add("- 未找到 `/etc/udev/rules.d/*handheld*`。")
    add("")
    add("采集时设备节点：")
    add("")
    add("| 类别 | 节点 |")
    add("|---|---|")
    for key, label in (
        ("handheld_serial_aliases", "handheld 别名"),
        ("tty_acm", "ttyACM"),
        ("tty_usb", "ttyUSB"),
        ("video", "video"),
    ):
        add(f"| {label} | {_value(', '.join(devices.get(key, [])))} |")
    add("")

    add("## 工作空间")
    add("")
    if workspaces:
        add("| 路径 | commit | 分支 | 脏文件 | 已安装包 |")
        add("|---|---|---|---|---|")
        for ws in workspaces:
            add(
                f"| `{ws.get('path')}` | `{_value(ws.get('git_commit'))}` | "
                f"`{_value(ws.get('git_branch'))}` | {_value(ws.get('git_dirty_entries'))} | "
                f"{_value(', '.join(ws.get('installed_packages', [])))} |"
            )
    else:
        add("未发现默认工作空间。")
    add("")

    add("## 服务")
    add("")
    add("| 服务 | enabled | active |")
    add("|---|---|---|")
    for name, state in data.get("services", {}).items():
        add(f"| `{name}` | `{_value(state.get('enabled'))}` | `{_value(state.get('active'))}` |")
    add("")

    add("## CI 契约检查")
    add("")
    add("`.github/workflows/environment-contract.yml` 在每次 PR 上运行 `tools/check_environment_contract.py`，")
    add("把仓库里的声明与本基线比对：")
    add("")
    add("- 所有 `src/handheld_scanner_*/package.xml` 依赖必须在板端 ROS / apt / workspace 中存在；")
    add("- `tools/build_workspace.sh` 要求的 apt 包和 Sophus CMake 依赖必须匹配；")
    add("- `livo_contract.yaml` 的 Sophus / fmt 版本 pin 必须与板端一致；")
    add("- 串口 udev 别名和 USB ID 必须一致；")
    add("- `dependencies.repos` 必须固定到完整 commit；")
    add("- 基线文件本身不得包含凭据。")
    add("")
    add("检查失败会在 PR 上以 annotation 和 step summary 的形式给出具体文件和依赖名。")
    add("")

    add("## 刷新方法")
    add("")
    add("```bash")
    add("# 在开发机上把采集脚本送到板端并执行（只读）")
    add("ssh ubuntu@10.42.0.127 'mkdir -p /tmp/board_env'")
    add("ssh ubuntu@10.42.0.127 'cat > /tmp/collect_environment.py' \\")
    add("  < tools/board/collect_environment.py")
    add("ssh ubuntu@10.42.0.127 'python3 /tmp/collect_environment.py \\")
    add("  --profile board_agt --output-dir /tmp/board_env'")
    add("")
    add("cp /tmp/board_env/board_agt.yaml config/environment/board_agt.yaml")
    add("cp /tmp/board_env/board_agt.md   docs/environment/board_agt.md")
    add("```")
    add("")
    add("提交前运行：")
    add("")
    add("```bash")
    add("python3 tools/check_environment_contract.py")
    add("```")
    add("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="board_agt", help="baseline profile name")
    parser.add_argument("--output-dir", default=".", help="directory for <profile>.yaml/.md")
    parser.add_argument("--ros-setup", default=DEFAULT_ROS_SETUP, help="ROS 2 setup.bash")
    parser.add_argument(
        "--workspace",
        action="append",
        default=None,
        help="workspace to record; may be repeated (default: ~/Handheld-scanner, ~/calib_ws)",
    )
    args = parser.parse_args()

    if yaml is None:
        print("PyYAML is required: sudo apt install python3-yaml", file=sys.stderr)
        return 2

    workspace_paths = tuple(args.workspace or DEFAULT_WORKSPACES)
    data = capture(args.profile, args.ros_setup, workspace_paths)

    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = output_dir / f"{args.profile}.yaml"
    md_path = output_dir / f"{args.profile}.md"

    yaml_path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(data), encoding="utf-8")

    print(f"wrote {yaml_path}")
    print(f"wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
