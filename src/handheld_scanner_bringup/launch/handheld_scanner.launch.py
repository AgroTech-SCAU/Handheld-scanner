"""The only operator-facing launch entry for the integrated scanner."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, LogInfo
from launch.conditions import IfCondition, UnlessCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


def generate_launch_description():
    enable_lidar = LaunchConfiguration("enable_lidar")
    enable_mapping = LaunchConfiguration("enable_mapping")
    enable_control = LaunchConfiguration("enable_control")
    device_config = LaunchConfiguration("device_config")
    mapping_config = LaunchConfiguration("mapping_config")
    map_file_path = LaunchConfiguration("map_file_path")
    camera_config = LaunchConfiguration("camera_config")
    calibration_config = LaunchConfiguration("calibration_config")
    control_port = LaunchConfiguration("control_port")

    lidar_launch = Path(
        get_package_share_directory("handheld_scanner_lidar")
    ) / "launch" / "lidar.launch.py"
    mapping_share = Path(get_package_share_directory("handheld_scanner_mapping"))
    mapping_launch = mapping_share / "launch" / "fast_livo2.launch.py"
    default_mapping_config = mapping_share / "config" / "mid360s_live.yaml"
    control_launch = Path(
        get_package_share_directory("handheld_scanner_timesync")
    ) / "launch" / "handheld_scanner_timesync.launch.py"

    return LaunchDescription([
        DeclareLaunchArgument(
            "enable_lidar",
            default_value="false",
            description="Enable after livox_ros_driver2 and a verified JSON are available.",
        ),
        DeclareLaunchArgument(
            "enable_mapping",
            default_value="false",
            description="Enable FAST-LIVO2 with the live MID360S profile by default.",
        ),
        DeclareLaunchArgument(
            "mapping_config",
            default_value=str(default_mapping_config),
            description="FAST-LIVO2 parameter profile; default is the live MID360S profile.",
        ),
        DeclareLaunchArgument(
            "map_file_path",
            default_value=str(Path.home() / "handheld_scanner_map.pcd"),
            description="PCD written on clean shutdown when pcd_save_en is true.",
        ),
        DeclareLaunchArgument(
            "camera_config",
            default_value="",
            description="Absolute camera intrinsics YAML; required only when mapping_config sets img_en: 1.",
        ),
        DeclareLaunchArgument(
            "calibration_config",
            default_value="",
            description="Absolute Rcl/Pcl/time-offset YAML; required only when mapping_config sets img_en: 1.",
        ),
        DeclareLaunchArgument(
            "device_config",
            default_value="",
            description="Absolute path to the verified device JSON (MID360S for the current lidar).",
        ),
        DeclareLaunchArgument(
            "enable_control",
            default_value="false",
            description="Enable the read-only TimeSyncV2 mainboard adapter.",
        ),
        DeclareLaunchArgument(
            "control_port",
            default_value="/dev/handheld-scanner-timesync",
            description="TimeSyncV2 USB CDC stable device alias.",
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(lidar_launch)),
            launch_arguments={
                "enabled": enable_lidar,
                "device_config": device_config,
            }.items(),
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(mapping_launch)),
            condition=IfCondition(enable_mapping),
            launch_arguments={
                "use_sim_time": "false",
                "config_file": mapping_config,
                "camera_config": camera_config,
                "calibration_config": calibration_config,
                "map_file_path": map_file_path,
            }.items(),
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(control_launch)),
            condition=IfCondition(enable_control),
            launch_arguments={"port": control_port}.items(),
        ),
        LogInfo(
            condition=UnlessCondition(enable_lidar),
            msg="Lidar is disabled; set enable_lidar:=true after installing its pinned driver.",
        ),
    ])
