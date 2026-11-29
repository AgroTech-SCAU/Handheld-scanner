#!/usr/bin/env bash
set -euo pipefail

workspace_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${workspace_dir}"

fail() {
  echo "$1" >&2
  echo "Run ./tools/import_dependencies.sh and ./tools/build_workspace.sh first." >&2
  exit 1
}

livox_lib="install/livox_ros_driver2/lib/liblivox_ros_driver2.so"
if [[ ! -f "${livox_lib}" ]]; then
  fail "livox_ros_driver2 is not installed."
fi
if ! strings "${livox_lib}" | grep -F "imu_frame_id" > /dev/null; then
  fail "Installed livox_ros_driver2 lacks the output patch (imu_frame_id)."
fi

camera_bin="install/data_cap/lib/data_cap/capture_image_imu"
if [[ ! -x "${camera_bin}" ]]; then
  fail "data_cap is not installed."
fi
if ! strings "${camera_bin}" | grep -F "image_topic_template" > /dev/null; then
  fail "Installed data_cap lacks the output patch (image_topic_template)."
fi

fast_livo_bin="install/fast_livo/lib/fast_livo/fastlivo_mapping"
if [[ ! -x "${fast_livo_bin}" ]]; then
  fail "fast_livo is not installed."
fi
if ! strings "${fast_livo_bin}" | grep -F "frames.map" > /dev/null; then
  fail "Installed fast_livo lacks the integration patch (frames.map)."
fi
if ! strings "${fast_livo_bin}" | grep -F "frames.body" > /dev/null; then
  fail "Installed fast_livo lacks the integration patch (frames.body)."
fi
if ! strings "${fast_livo_bin}" | grep -F "pcd_save.path" > /dev/null; then
  fail "Installed fast_livo lacks the integration patch (pcd_save.path)."
fi
if ! strings "${fast_livo_bin}" | grep -F "/map_save" > /dev/null; then
  fail "Installed fast_livo lacks the save-service patch (/map_save)."
fi

for vikit_lib in install/vikit_common/lib/libvikit_common.so install/vikit_ros/lib/libvikit_ros.so; do
  if [[ ! -f "${vikit_lib}" ]]; then
    fail "${vikit_lib} is missing."
  fi
done

echo "Adapter prerequisites OK."
