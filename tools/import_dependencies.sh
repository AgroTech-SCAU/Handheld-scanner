#!/usr/bin/env bash
set -euo pipefail

workspace_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${workspace_dir}"

export PATH="/opt/ros/humble/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_PYTHON_EXE PYTHONHOME

vcs import . < dependencies.repos

if [[ -d "${workspace_dir}/src/vendor/FAST_LIO_ROS2" ]]; then
  echo "WARNING: stale src/vendor/FAST_LIO_ROS2 exists; it is no longer pinned" >&2
  echo "and is excluded from the build whitelist. Remove it to avoid confusion." >&2
fi

driver_dir="${workspace_dir}/src/vendor/livox_ros_driver2"
fast_livo_dir="${workspace_dir}/src/vendor/FAST_LIVO2"
fast_livo_patch="${workspace_dir}/patches/fast_livo2/0001-parameterize-integration.patch"
vikit_dir="${workspace_dir}/src/vendor/rpg_vikit"
vikit_patch="${workspace_dir}/patches/rpg_vikit/0001-fix-ament-build-metadata.patch"
camera_dir="${workspace_dir}/src/vendor/CyperstereoSDK"
camera_patch="${workspace_dir}/patches/CyperstereoSDK/0001-parameterize-outputs.patch"

if [[ ! -e "${driver_dir}/package.xml" ]]; then
  ln -s package_ROS2.xml "${driver_dir}/package.xml"
fi

apply_patch_idempotent() {
  local repo="$1" patch="$2" label="$3"
  if git -C "${repo}" apply --check "${patch}"; then
    git -C "${repo}" apply "${patch}"
  elif git -C "${repo}" apply --reverse --check "${patch}"; then
    echo "Handheld-scanner ${label} patch is already applied."
  else
    echo "${label} patch does not match the pinned source." >&2
    exit 1
  fi
}

git -C "${fast_livo_dir}" submodule update --init --recursive
git -C "${vikit_dir}" submodule update --init --recursive

apply_patch_idempotent "${fast_livo_dir}" "${fast_livo_patch}" "FAST-LIVO2 integration"
apply_patch_idempotent "${vikit_dir}" "${vikit_patch}" "rpg_vikit build metadata"

driver_patch="${workspace_dir}/patches/livox_ros_driver2/0001-parameterize-outputs.patch"
if git -C "${driver_dir}" apply --check "${driver_patch}"; then
  git -C "${driver_dir}" apply "${driver_patch}"
elif git -C "${driver_dir}" apply --reverse --check "${driver_patch}"; then
  echo "Handheld-scanner livox IMU-frame patch is already applied."
else
  echo "Livox IMU-frame patch does not match the pinned source." >&2
  exit 1
fi

if git -C "${camera_dir}" apply --check "${camera_patch}"; then
  git -C "${camera_dir}" apply "${camera_patch}"
elif git -C "${camera_dir}" apply --reverse --check "${camera_patch}"; then
  echo "Handheld-scanner camera output-frame patch is already applied."
else
  echo "CyperstereoSDK output-frame patch does not match the pinned source." >&2
  exit 1
fi

vcs status .
