"""Handheld-scanner boundary around the pinned ROS 2 FAST-LIVO2 candidate.

LIO-only mode (``common.img_en: 0``) runs without camera calibration. Visual
mode (``common.img_en: 1``) additionally requires measured camera intrinsics
and LiDAR-to-camera extrinsics, supplied as absolute paths so no calibration
number is committed to the workspace.
"""

from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def _ros_parameters(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("/**", {}).get("ros__parameters", {})


def _floats(values: list, label: str, path: Path) -> None:
    # rclcpp declares these as vector<double>; an integer-only YAML list is
    # inferred as integer[] and aborts the node with InvalidParameterType.
    for value in values:
        if isinstance(value, bool) or not isinstance(value, float):
            raise RuntimeError(
                f"{path}: {label} must contain only float values (write 0.0, "
                f"not 0), got {value!r}"
            )


def _require_file(value: str, label: str) -> Path:
    if not value:
        raise RuntimeError(
            f"{label} is required because common.img_en is 1; pass a path "
            "(absolute recommended) to a file produced by tools/calibration"
        )
    path = Path(value)
    if not path.is_file():
        raise RuntimeError(f"{label} not found: {path}")
    return path


def _validate_lidar_imu_extrinsics(params: dict, path: Path) -> None:
    extrin = params.get("extrin_calib") or {}
    extrinsic_t = extrin.get("extrinsic_T") or []
    extrinsic_r = extrin.get("extrinsic_R") or []
    if len(extrinsic_t) != 3 or len(extrinsic_r) != 9:
        raise RuntimeError(
            f"{path} must define extrin_calib.extrinsic_T (3 values) and "
            "extrin_calib.extrinsic_R (9 values); FAST-LIVO2 reads them "
            "without bounds checks"
        )
    _floats(extrinsic_t, "extrin_calib.extrinsic_T", path)
    _floats(extrinsic_r, "extrin_calib.extrinsic_R", path)


def _validate_camera_extrinsics(path: Path) -> None:
    params = _ros_parameters(path)
    extrin = params.get("extrin_calib") or {}
    rcl = extrin.get("Rcl") or []
    pcl = extrin.get("Pcl") or []
    if len(rcl) != 9 or len(pcl) != 3:
        raise RuntimeError(
            f"{path} must define extrin_calib.Rcl (9 values) and "
            "extrin_calib.Pcl (3 values) from LiDAR-camera calibration"
        )
    _floats(rcl, "extrin_calib.Rcl", path)
    _floats(pcl, "extrin_calib.Pcl", path)


def _validate_time_offsets(path: Path) -> None:
    params = _ros_parameters(path)
    offsets = params.get("time_offset")
    if not isinstance(offsets, dict):
        raise RuntimeError(
            f"{path} must define time_offset with measured/explicit values for "
            "visual mode"
        )
    required = [
        "imu_time_offset",
        "img_time_offset",
        "lidar_time_offset",
        "exposure_time_init",
    ]
    missing = [key for key in required if key not in offsets]
    if missing:
        raise RuntimeError(
            f"{path}: time_offset is missing {', '.join(missing)}; visual mode "
            "must not silently inherit zeroed profile values"
        )
    _floats([offsets[key] for key in required], "time_offset", path)


def _validate_camera_model(path: Path) -> None:
    params = _ros_parameters(path)
    camera = params.get("camera")
    if not isinstance(camera, dict):
        raise RuntimeError(f"{path} must contain a camera: parameter mapping")
    model = camera.get("model")
    required = ["model", "width", "height", "scale", "fx", "fy", "cx", "cy"]
    if model == "EquidistantCamera":
        required += ["k1", "k2", "k3", "k4"]
    elif model == "Pinhole":
        required += ["d0", "d1", "d2", "d3"]
    else:
        raise RuntimeError(
            f"{path}: camera.model must be EquidistantCamera or Pinhole, "
            f"got {model!r}"
        )
    missing = [key for key in required if key not in camera]
    if missing:
        raise RuntimeError(f"{path}: camera is missing {', '.join(missing)}")
    numeric_keys = [key for key in required if key not in ("model", "width", "height")]
    _floats([camera[key] for key in numeric_keys], "camera parameters", path)
    for key in ("width", "height"):
        if not isinstance(camera[key], int) or isinstance(camera[key], bool):
            raise RuntimeError(f"{path}: camera.{key} must be an integer pixel count")


def _launch_setup(context):
    config_path = Path(LaunchConfiguration("config_file").perform(context))
    camera_config = LaunchConfiguration("camera_config").perform(context)
    calibration_config = LaunchConfiguration("calibration_config").perform(context)
    map_file_path = LaunchConfiguration("map_file_path").perform(context)

    if not config_path.is_file():
        raise RuntimeError(f"config_file not found: {config_path}")

    params = _ros_parameters(config_path)
    common = params.get("common") or {}
    if "img_en" not in common:
        raise RuntimeError(
            f"{config_path}: common.img_en must be explicitly set to 0 or 1; "
            "the node itself defaults to 1 and would require camera calibration"
        )
    raw_img_en = common["img_en"]
    if isinstance(raw_img_en, bool):
        img_en_value = int(raw_img_en)
    elif isinstance(raw_img_en, int):
        img_en_value = raw_img_en
    elif isinstance(raw_img_en, str) and raw_img_en in ("0", "1"):
        img_en_value = int(raw_img_en)
    else:
        raise RuntimeError(f"{config_path}: common.img_en must be exactly 0 or 1")
    if img_en_value not in (0, 1):
        raise RuntimeError(f"{config_path}: common.img_en must be exactly 0 or 1")
    img_enabled = img_en_value == 1

    _validate_lidar_imu_extrinsics(params, config_path)

    frames = params.get("frames") or {}
    missing_frames = [key for key in ("map", "body", "camera") if not frames.get(key)]
    if missing_frames:
        raise RuntimeError(
            f"{config_path}: frames is missing {', '.join(missing_frames)}; "
            "do not rely on the patched vendor defaults"
        )

    parameters = [str(config_path)]
    if camera_config or calibration_config:
        if not img_enabled:
            raise RuntimeError(
                "camera_config/calibration_config were supplied but "
                "common.img_en is 0; set img_en: 1 to use visual mode"
            )
        camera_path = _require_file(camera_config, "camera_config")
        calibration_path = _require_file(calibration_config, "calibration_config")
        _validate_camera_model(camera_path)
        _validate_camera_extrinsics(calibration_path)
        _validate_time_offsets(calibration_path)
        parameters.extend([str(camera_path), str(calibration_path)])
    elif img_enabled:
        _require_file("", "camera_config")

    parameters.append(
        {
            "use_sim_time": ParameterValue(
                LaunchConfiguration("use_sim_time"), value_type=bool
            ),
            "pcd_save.path": map_file_path,
        }
    )

    return [
        Node(
            package="fast_livo",
            executable="fastlivo_mapping",
            name="fast_livo2",
            output="screen",
            # pcd_save on shutdown can take seconds for a long session.
            sigterm_timeout="30.0",
            sigkill_timeout="10.0",
            parameters=parameters,
            remappings=[
                ("/aft_mapped_to_init", "/localization/lio/odometry"),
                ("/path", "/localization/lio/path"),
                ("/cloud_registered", "/mapping/cloud_registered"),
                ("/cloud_effected", "/mapping/cloud_effected"),
                ("/Laser_map", "/mapping/laser_map"),
                ("/cloud_visual_sub_map_before", "/mapping/cloud_visual_sub_map"),
                ("/LIVO2/imu_propagate", "/localization/lio/imu_propagate"),
                ("/map_save", "/mapping/save"),
                # Debug-only vendor publishers stay inside the mapping
                # namespace instead of leaking to the root topic namespace.
                ("/visualization_marker", "/mapping/debug/visualization_marker"),
                ("/planner_normal", "/mapping/debug/planner_normal"),
                ("/voxels", "/mapping/debug/voxels"),
                ("/planes", "/mapping/debug/planes"),
                ("/dyn_obj", "/mapping/debug/dyn_obj"),
                ("/dyn_obj_removed", "/mapping/debug/dyn_obj_removed"),
                ("/dyn_obj_dbg_hist", "/mapping/debug/dyn_obj_dbg_hist"),
                ("/mavros/vision_pose/pose", "/mapping/debug/mavros_vision_pose"),
                ("/rgb_img", "/mapping/debug/rgb_img"),
            ],
        )
    ]


def generate_launch_description():
    package_share = Path(get_package_share_directory("handheld_scanner_mapping"))
    default_config = package_share / "config" / "public_mid360_pointcloud2.yaml"

    return LaunchDescription(
        [
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            DeclareLaunchArgument("config_file", default_value=str(default_config)),
            DeclareLaunchArgument(
                "camera_config",
                default_value="",
                description="Absolute camera intrinsics YAML; required for img_en: 1.",
            ),
            DeclareLaunchArgument(
                "calibration_config",
                default_value="",
                description="Absolute Rcl/Pcl/time-offset YAML; required for img_en: 1.",
            ),
            DeclareLaunchArgument(
                "map_file_path",
                default_value=str(Path.home() / "handheld_scanner_map.pcd"),
                description="PCD written on clean shutdown when pcd_save_en is true.",
            ),
            OpaqueFunction(function=_launch_setup),
        ]
    )
