# 工控板环境基线：board_agt

> 本文件由 `tools/board/collect_environment.py` 只读采集生成，**不包含凭据**。
> 机器可读版本见 `config/environment/board_agt.yaml`。

## 采集信息

| 项 | 值 |
|---|---|
| 采集时间 | `2026-12-05T14:23:14+08:00` |
| 采集方式 | local read-only capture on the board |
| 采集脚本 | `tools/board/collect_environment.py` (v1) |
| 采集时源码 commit | `276f6a7843b3631f61c9987f4af15cb9495f90dd` |

## 硬件与系统

| 项 | 值 |
|---|---|
| 主机名 | `agt` |
| 系统 | Ubuntu 22.04.5 LTS (`jammy`) |
| 内核 | `6.8.0-149-generic` / `x86_64` |
| CPU | Intel(R) Core(TM) i5-8257U CPU @ 1.40GHz，8 线程 |
| 内存 | 15.5 GiB；swap 2.0 GiB |
| 根文件系统 | `/dev/nvme0n1p2` (ext4)，233.2G，可用 200.3G |
| 时区 / locale | `Asia/Shanghai` / `zh_CN.UTF-8` |
| NTP | yes |

## 网络

| 项 | 值 |
|---|---|
| 主接口 | `enp1s0` (up) |
| IPv4 | 10.42.0.127 |
| MAC | `e4:3a:6e:92:4b:d4` |
| 默认路由 | `10.42.0.1` dev `enp1s0` |
| DNS | 10.42.0.1 |

## ROS 2

| 项 | 值 |
|---|---|
| 发行版 | `humble` (ROS 2) |
| 安装前缀 | `/opt/ros/humble` |
| ROS 包数量 | 276 |

完整包名清单在 YAML 的 `ros.packages`。

## 关键系统依赖

| 包 | 版本 |
|---|---|
| `ros-humble-sophus` | `1.22.9102-2jammy.20260226.005142` |
| `libfmt-dev` | `8.1.1+ds1-2` |
| `libceres-dev` | `2.0.0+dfsg1-5` |
| `libeigen3-dev` | `3.4.0-2ubuntu2` |
| `libpcl-dev` | `1.12.1+dfsg-3build1` |
| `libopencv-dev` | `4.5.4+dfsg-9ubuntu4` |
| `ros-humble-pcl-ros` | `2.4.5-2jammy.20261110.105658` |
| `ros-humble-pcl-conversions` | `2.4.5-2jammy.20261110.101211` |
| `ros-humble-cv-bridge` | `3.2.1-1jammy.20261105.211131` |
| `ros-humble-image-transport` | `3.1.13-1jammy.20261110.101130` |
| `ros-humble-rosbag2` | `0.15.17-1jammy.20261110.133901` |
| `python3-serial` | `3.5-1` |
| `python3-yaml` | `5.4.1-1ubuntu1` |
| `python3-pytest` | `6.2.5-1ubuntu2` |
| `python3-vcstool` | `0.3.0-1` |
| `python3-rosdep` | `0.27.0-1` |
| `docker.io` | `29.1.3-0ubuntu3~22.04.2` |
| `openssh-server` | `1:8.9p1-3ubuntu0.18` |

apt 手动安装包共 95 个，完整列表在 YAML 的 `debian.manual_packages`。

## Python / 工具链

| 项 | 值 |
|---|---|
| Python | `Python 3.10.12` (`/usr/bin/python3`) |
| 用户级 pip 包 | apsw==3.54.0.0, backports.zstd==1.8.1, rosbags==0.11.11, ruamel.yaml==0.19.1, typing_extensions==4.16.0 |
| GCC / G++ | 11.4.0 / 11.4.0 |
| CMake / Make | 3.22.1 / 4.3 |
| Git | 2.34.1 |
| colcon / vcs / rosdep | 0.21.3+upstream-1 / 0.3.0 / 0.27.0 |

## Docker

- 版本：`29.1.3`；用户是否在 `docker` 组：`True`
- registry mirrors：https://docker.m.daocloud.io, https://docker.1ms.run
- 镜像：
  - `alpine:3.20 12.2MB`
  - `handheld_scanner/kalibr:1f60227 7.23GB`

## 串口与 udev

- `/etc/udev/rules.d/70-handheld-scanner-serial.rules`
  - symlinks: handheld-scanner-gnss, handheld-scanner-gnss-aux, handheld-scanner-timesync
  - USB IDs: 0483:5740, 152a:8231:00, 152a:8231:02

采集时设备节点：

| 类别 | 节点 |
|---|---|
| handheld 别名 | — |
| ttyACM | — |
| ttyUSB | — |
| video | — |

## 工作空间

| 路径 | commit | 分支 | 脏文件 | 已安装包 |
|---|---|---|---|---|
| `/home/ubuntu/Handheld-scanner` | `276f6a7843b3631f61c9987f4af15cb9495f90dd` | `refactor/naming-handheld-scanner` | 0 | data_cap, fast_livo, handheld_scanner_bringup, handheld_scanner_camera, handheld_scanner_description, handheld_scanner_interfaces, handheld_scanner_lidar, handheld_scanner_mapping, handheld_scanner_timesync, livox_ros_driver2, vikit_common, vikit_ros |
| `/home/ubuntu/calib_ws` | `—` | `—` | 0 | data_cap, fast_calib, handheld_scanner_calib_bringup, handheld_scanner_calib_tools, livox_ros_driver2 |

## 服务

| 服务 | enabled | active |
|---|---|---|
| `ssh` | `enabled` | `active` |
| `docker` | `enabled` | `active` |
| `NetworkManager` | `enabled` | `active` |
| `systemd-resolved` | `enabled` | `active` |

## CI 契约检查

`.github/workflows/environment-contract.yml` 在每次 PR 上运行 `tools/check_environment_contract.py`，
把仓库里的声明与本基线比对：

- 所有 `src/handheld_scanner_*/package.xml` 依赖必须在板端 ROS / apt / workspace 中存在；
- `tools/build_workspace.sh` 要求的 apt 包和 Sophus CMake 依赖必须匹配；
- `livo_contract.yaml` 的 Sophus / fmt 版本 pin 必须与板端一致；
- 串口 udev 别名和 USB ID 必须一致；
- `dependencies.repos` 必须固定到完整 commit；
- 基线文件本身不得包含凭据。

检查失败会在 PR 上以 annotation 和 step summary 的形式给出具体文件和依赖名。

## 刷新方法

```bash
# 在开发机上把采集脚本送到板端并执行（只读）
ssh ubuntu@10.42.0.127 'mkdir -p /tmp/board_env'
ssh ubuntu@10.42.0.127 'cat > /tmp/collect_environment.py' \
  < tools/board/collect_environment.py
ssh ubuntu@10.42.0.127 'python3 /tmp/collect_environment.py \
  --profile board_agt --output-dir /tmp/board_env'

cp /tmp/board_env/board_agt.yaml config/environment/board_agt.yaml
cp /tmp/board_env/board_agt.md   docs/environment/board_agt.md
```

提交前运行：

```bash
python3 tools/check_environment_contract.py
```
