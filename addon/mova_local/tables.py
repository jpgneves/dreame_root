"""Robot property, action and enum tables (data only, no logic).

Source: Tasshack dreame_vacuum v2.0.3, custom_components/dreame_vacuum/dreame/types.py; the name tables at the
end also from dreame/const.py and vacuum.py
(https://github.com/Tasshack/dreame-vacuum), MIT licence, Copyright (c) 2022 Tasshack. See THIRD_PARTY_NOTICES.md.
Extracted mechanically; the MOVA V50 (mova.vacuum.r2582a) may not implement every entry.
Generated from the upstream file; do not edit numbers by hand.
"""

from enum import Enum, IntEnum

# name -> (siid, piid)
PROPERTIES = {
    "state": (2, 1),
    "error": (2, 2),
    "battery_level": (3, 1),
    "charging_status": (3, 2),
    "off_peak_charging": (3, 3),
    "status": (4, 1),
    "cleaning_time": (4, 2),
    "cleaned_area": (4, 3),
    "suction_level": (4, 4),
    "water_volume": (4, 5),
    "water_tank": (4, 6),
    "task_status": (4, 7),
    "cleaning_start_time": (4, 8),
    "clean_log_file_name": (4, 9),
    "cleaning_properties": (4, 10),
    "resume_cleaning": (4, 11),
    "carpet_boost": (4, 12),
    "clean_log_status": (4, 13),
    "serial_number": (4, 14),
    "remote_control": (4, 15),
    "mop_cleaning_remainder": (4, 16),
    "cleaning_paused": (4, 17),
    "faults": (4, 18),
    "nation_matched": (4, 19),
    "relocation_status": (4, 20),
    "obstacle_avoidance": (4, 21),
    "ai_obstacle_detection": (4, 22),
    "cleaning_mode": (4, 23),
    "upload_map": (4, 24),
    "self_wash_base_status": (4, 25),
    "customized_cleaning": (4, 26),
    "child_lock": (4, 27),
    "carpet_sensitivity": (4, 28),
    "tight_mopping": (4, 29),
    "cleaning_cancel": (4, 30),
    "y_clean": (4, 31),
    "water_electrolysis": (4, 32),
    "carpet_recognition": (4, 33),
    "self_clean": (4, 34),
    "warn_status": (4, 35),
    "carpet_cleaning": (4, 36),
    "auto_add_detergent": (4, 37),
    "capability": (4, 38),
    "save_water_tips": (4, 39),
    "drying_time": (4, 40),
    "low_water_warning": (4, 41),
    "map_index": (4, 42),
    "map_name": (4, 43),
    "cruise_type": (4, 44),
    "auto_mount_mop": (4, 45),
    "mop_wash_level": (4, 46),
    "scheduled_clean": (4, 47),
    "shortcuts": (4, 48),
    "intelligent_recognition": (4, 49),
    "auto_switch_settings": (4, 50),
    "auto_water_refilling": (4, 51),
    "mop_in_station": (4, 52),
    "mop_pad_installed": (4, 53),
    "water_check": (4, 54),
    "dry_stop_remainder": (4, 55),
    "numeric_message_prompt": (4, 56),
    "message_prompt": (4, 57),
    "task_type": (4, 58),
    "pet_detective": (4, 59),
    "drainage_status": (4, 60),
    "dock_cleaning_status": (4, 61),
    "back_clean_mode": (4, 62),
    "cleaning_progress": (4, 63),
    "drying_progress": (4, 64),
    "cleaning_progress_info": (4, 66),
    "device_capability": (4, 83),
    "onboard_wetness_level": (4, 105),
    "dnd": (5, 1),
    "dnd_start": (5, 2),
    "dnd_end": (5, 3),
    "dnd_task": (5, 4),
    "map_data": (6, 1),
    "frame_info": (6, 2),
    "object_name": (6, 3),
    "map_extend_data": (6, 4),
    "robot_time": (6, 5),
    "result_code": (6, 6),
    "multi_floor_map": (6, 7),
    "map_list": (6, 8),
    "recovery_map_list": (6, 9),
    "map_recovery": (6, 10),
    "map_recovery_status": (6, 11),
    "old_map_data": (6, 13),
    "map_backup_status": (6, 14),
    "wifi_map": (6, 15),
    "restore_map_from_data": (6, 16),
    "volume": (7, 1),
    "voice_packet_id": (7, 2),
    "voice_change_status": (7, 3),
    "voice_change": (7, 4),
    "voice_assistant": (7, 5),
    "empty_stamp": (7, 6),
    "current_city": (7, 7),
    "voice_test": (7, 9),
    "voice_assistant_language": (7, 10),
    "listen_language_type": (7, 10),
    "baidu_log": (7, 11),
    "response_word": (7, 12),
    "dreame_gpt": (7, 14),
    "listen_language": (7, 15),
    "listen_language_status": (7, 16),
    "dev_voice_control": (7, 17),
    "full_duplex_sound": (7, 18),
    "disable_voice_wake_up": (7, 19),
    "custom_wake_up": (7, 20),
    "custom_wake_up_word": (7, 21),
    "custom_wake_up_word_status": (7, 22),
    "combine_wake_up_word_command": (7, 23),
    "timezone": (8, 1),
    "schedule": (8, 2),
    "schedule_id": (8, 3),
    "schedule_cancel_reason": (8, 4),
    "cruise_schedule": (8, 5),
    "pet_cruise_schedule": (8, 6),
    "main_brush_time_left": (9, 1),
    "main_brush_left": (9, 2),
    "side_brush_time_left": (10, 1),
    "side_brush_left": (10, 2),
    "filter_left": (11, 1),
    "filter_time_left": (11, 2),
    "first_cleaning_date": (12, 1),
    "total_cleaning_time": (12, 2),
    "cleaning_count": (12, 3),
    "total_cleaned_area": (12, 4),
    "total_runtime": (12, 5),
    "total_cruise_time": (12, 6),
    "map_saving": (13, 1),
    "keep_alive": (14, 4),
    "get_public_key": (14, 5),
    "matter_network_startup": (14, 6),
    "country_code": (14, 7),
    "mains_power_frequency": (14, 9),
    "auto_dust_collecting": (15, 1),
    "auto_empty_frequency": (15, 2),
    "dust_collection": (15, 3),
    "auto_empty_status": (15, 5),
    "sensor_dirty_left": (16, 1),
    "sensor_dirty_time_left": (16, 2),
    "tank_filter_left": (17, 1),
    "tank_filter_time_left": (17, 2),
    "mop_pad_left": (18, 1),
    "mop_pad_time_left": (18, 2),
    "silver_ion_time_left": (19, 1),
    "silver_ion_left": (19, 2),
    "silver_ion_add": (19, 3),
    "detergent_left": (20, 1),
    "detergent_time_left": (20, 2),
    "squeegee_time_left": (24, 1),
    "squeegee_left": (24, 2),
    "dirty_water_channel_dirty_time_left": (25, 1),
    "dirty_water_channel_dirty_left": (25, 2),
    "onboard_dirty_water_tank_time_left": (26, 1),
    "onboard_dirty_water_tank_left": (26, 2),
    "clean_water_tank_status": (27, 1),
    "dirty_water_tank_status": (27, 2),
    "dust_bag_status": (27, 3),
    "detergent_status": (27, 4),
    "station_drainage_status": (27, 5),
    "lds_status": (27, 6),
    "ai_map_optimization_status": (27, 7),
    "second_cleaning_status": (27, 8),
    "water_tank_status": (27, 9),
    "add_cleaning_area_status": (27, 10),
    "add_cleaning_area_result": (27, 11),
    "first_connect_wifi": (27, 12),
    "hand_dust_status": (27, 13),
    "hand_dust_connect_status": (27, 14),
    "hot_water_status": (27, 15),
    "threshold_confirmation_status": (27, 16),
    "dust_bag_drying_left": (27, 17),
    "dust_bag_drying_status": (27, 18),
    "dust_box_status": (27, 19),
    "roller_cover": (27, 20),
    "cabin_door_drying_left_time": (27, 21),
    "robot_arm_cover_status": (27, 22),
    "mop_transport_carrier_reset": (27, 24),
    "mop_transport_carrier_status": (27, 25),
    "roller_cover_status": (27, 26),
    "washboard_cleaning_status": (27, 27),
    "mechanical_foot_status": (27, 28),
    "robot_arm_available": (27, 29),
    "station_ota_status": (27, 30),
    "climber_pair_status": (27, 33),
    "intelligent_supercharging_status": (27, 43),
    "intelligent_supercharging_level": (27, 44),
    "pressurized_roller_status": (27, 45),
    "wetness_level": (28, 1),
    "clean_carpets_first": (28, 2),
    "auto_lds_coverage": (28, 3),
    "lds_state": (28, 4),
    "cleangenius_mode": (28, 5),
    "quick_wash_mode": (28, 6),
    "has_children": (28, 7),
    "water_temperature": (28, 8),
    "clean_efficiency": (28, 9),
    "impact_injection_pump": (28, 12),
    "obstacle_videos": (28, 13),
    "dnd_disable_resume_cleaning": (28, 14),
    "dnd_disable_auto_empty": (28, 15),
    "dnd_reduce_volume": (28, 16),
    "hand_vacuum_auto_dusting": (28, 17),
    "dynamic_obstacle_cleaning": (28, 18),
    "human_noise_reduction": (28, 19),
    "pet_care": (28, 20),
    "lower_hatch_control": (28, 21),
    "smart_mop_washing": (28, 22),
    "block_health_checks": (28, 23),
    "mop_after_vacuum": (28, 24),
    "small_area_fast_clean": (28, 25),
    "shield_ultrasonic_signals": (28, 26),
    "silent_drying": (28, 27),
    "hair_compression": (28, 28),
    "side_brush_carpet_rotate": (28, 29),
    "erp_low_power": (28, 30),
    "shield_washboard_in_place": (28, 31),
    "self_cleaning_problem": (28, 32),
    "washing_test": (28, 33),
    "wifi_performance_test": (28, 34),
    "emergency_information_upload": (28, 35),
    "feedback_switch": (28, 36),
    "carpet_ai_segment": (28, 37),
    "obstacle_crossing": (28, 38),
    "visual_resume": (28, 39),
    "fan_abnormal_noise": (28, 40),
    "large_memory_reset": (28, 41),
    "bow_before_edge": (28, 42),
    "voltage": (28, 43),
    "detergent_a": (28, 44),
    "detergent_b": (28, 45),
    "mop_temperature": (28, 46),
    "battery_charge_level": (28, 47),
    "dust_bag_drying": (28, 48),
    "sweep_distance": (28, 49),
    "low_lying_area_frequency": (28, 51),
    "mopping_with_detergent": (28, 52),
    "pressurized_cleaning": (28, 53),
    "scraper_frequency": (28, 54),
    "realtime_particle_detect": (28, 58),
    "ignore_stairs": (28, 59),
    "lift_chassis_on_carpet": (28, 60),
    "ring_light_always_on": (28, 61),
    "auto_change_mop": (28, 62),
    "power_saving": (28, 63),
    "wheel_lift_boost_mopping": (28, 64),
    "cabin_door_drying_time": (28, 66),
    "cabin_door_silent_drying": (28, 67),
    "cabin_door_drying": (28, 68),
    "close_roller_cover_on_carpet": (28, 69),
    "robot_arm_status": (28, 70),
    "auxiliary_cleaning": (28, 71),
    "auto_arrangement": (28, 72),
    "robot_arm_overweight_protection": (28, 73),
    "robot_arm_arrangement_mode": (28, 74),
    "floor_maintaining": (28, 75),
    "detergent_c": (28, 76),
    "robot_arm_object_status": (28, 77),
    "robot_arm_camera_status": (28, 78),
    "store_mode": (28, 79),
    "robot_arm_mode": (28, 80),
    "integrated_power": (28, 81),
    "narrow_wall_cleaning": (28, 82),
    "intelligent_stain_cleaning": (28, 83),
    "active_suspension_crossing": (28, 84),
    "shield_roller_active": (28, 85),
    "mop_pressure": (28, 86),
    "pet_ai_model": (28, 87),
    "lower_lds_while_docking": (28, 88),
    "rl_navigation_message": (28, 89),
    "dust_light": (28, 90),
    "quick_mop_switching": (28, 92),
    "block_agency_alarm": (28, 93),
    "exhibition_mode": (28, 94),
    "auto_empty_area": (28, 95),
    "minimal_voice_prompts": (28, 97),
    "clearance_leg_obstacle_crossing": (28, 98),
    "omnidirectional_whell_lifting": (28, 99),
    "only_identify_cleaning_obstacles": (28, 100),
    "mop_scrubbing_speed": (28, 101),
    "active_light_enhanced_detection": (28, 102),
    "shielded_membrane_sensor": (28, 103),
    "mop_high_speed_rotation": (28, 104),
    "stain_recognition": (28, 106),
    "dynamic_edge_extension": (28, 107),
    "offline_demo_mode": (28, 108),
    "intelligent_supercharging": (28, 109),
    "steam_cleaning_mode": (28, 111),
    "battery_abnormal": (28, 110),
    "stain_recognition_sensitivity": (28, 112),
    "stair_cleaning": (28, 113),
    "extended_safety_regulation": (28, 114),
    "ground_detection": (28, 115),
    "drive_wheel_mos_short": (28, 116),
    "drive_wheel_extended_safety_regulation": (28, 117),
    "deodorizer_time_left": (29, 1),
    "deodorizer_left": (29, 2),
    "wheel_dirty_time_left": (30, 1),
    "wheel_dirty_left": (30, 2),
    "scale_inhibitor_time_left": (31, 1),
    "scale_inhibitor_left": (31, 2),
    "fluffing_roller_dirty_left": (32, 1),
    "fluffing_roller_dirty_time_left": (32, 2),
    "roller_mop_filter_dirty_left": (33, 1),
    "roller_mop_filter_dirty_time_left": (33, 2),
    "block_exception_list": (34, 1),
    "map_floor_matching": (34, 4),
    "climber_error_code": (34, 5),
    "multi_floor_cleaning": (34, 6),
    "water_outlet_filter_dirty_time_left": (35, 1),
    "water_outlet_filter_dirty_left": (35, 2),
    "track_cleaning_time_left": (36, 1),
    "track_cleaning_left": (36, 2),
    "washboard_cleaning_time_left": (37, 1),
    "washboard_cleaning_left": (37, 2),
    "filter_cleaning_time_left": (38, 1),
    "filter_cleaning_left": (38, 2),
    "climber_ota_parameter": (40, 1),
    "climber_ota_progress": (40, 2),
    "climber_ota_status": (40, 3),
    "climber_system_information": (40, 4),
    "climber_connection_status": (40, 5),
    "factory_test_status": (99, 1),
    "factory_test_result": (99, 3),
    "self_test_status": (99, 8),
    "lsd_test_status": (99, 9),
    "debug_switch": (99, 11),
    "serial": (99, 14),
    "calibration_status": (99, 15),
    "version": (99, 17),
    "performance_switch": (99, 24),
    "ai_test_status": (99, 25),
    "public_key": (99, 27),
    "auto_pair": (99, 28),
    "mcu_version": (99, 31),
    "mop_test_status": (99, 35),
    "system_guard_monitoring": (99, 40),
    "tcp_dump": (99, 36),
    "enable_system_guard": (99, 49),
    "matter_qr_code": (99, 50),
    "disable_dtof_verification": (99, 51),
    "disable_dtof_left_back_tof": (99, 52),
    "demo_mode_configuration": (99, 90),
    "platform_network": (99, 95),
    "wifi_info": (99, 98),
    "disable_projector": (99, 100),
    "stream_status": (10001, 1),
    "stream_audio": (10001, 2),
    "stream_record": (10001, 4),
    "take_photo": (10001, 5),
    "stream_keep_alive": (10001, 6),
    "stream_fault": (10001, 7),
    "camera_light_brightness": (10001, 9),
    "camera_light": (10001, 10),
    "stream_vendor": (10001, 11),
    "stream_property": (10001, 99),
    "stream_cruise_point": (10001, 101),
    "stream_task": (10001, 103),
    "steam_human_follow": (10001, 110),
    "obstacle_video_status": (10001, 111),
    "obstacle_video_data": (10001, 112),
    "stream_upload": (10001, 1003),
    "stream_code": (10001, 1100),
    "stream_set_code": (10001, 1101),
    "stream_verify_code": (10001, 1102),
    "stream_reset_code": (10001, 1103),
    "access_enable_status": (10001, 1104),
    "stream_space": (10001, 2003),
}

# name -> (siid, aiid)
ACTIONS = {
    "start": (2, 1),
    "pause": (2, 2),
    "charge": (3, 1),
    "start_custom": (4, 1),
    "stop": (4, 2),
    "clear_warning": (4, 3),
    "start_washing": (4, 4),
    "get_photo_info": (4, 6),
    "shortcuts": (4, 8),
    "delete_dnd_task": (5, 1),
    "request_map": (6, 1),
    "update_map_data": (6, 2),
    "backup_map": (6, 3),
    "wifi_map": (6, 4),
    "locate": (7, 1),
    "play_sound": (7, 2),
    "delete_scheduled_task": (8, 1),
    "delete_cruise_schedule": (8, 2),
    "delete_pet_cruise_schedule": (8, 3),
    "reset_main_brush": (9, 1),
    "reset_side_brush": (10, 1),
    "reset_filter": (11, 1),
    "reset_sensor": (16, 1),
    "start_auto_empty": (15, 1),
    "reset_tank_filter": (17, 1),
    "reset_mop_pad": (18, 1),
    "reset_silver_ion": (19, 1),
    "reset_detergent": (20, 1),
    "reset_squeegee": (24, 1),
    "reset_dirty_water_channel": (25, 1),
    "reset_onboard_dirty_water_tank": (26, 1),
    "reset_deodorizer": (29, 1),
    "reset_wheel": (30, 1),
    "reset_scale_inhibitor": (31, 1),
    "reset_fluffing_roller": (32, 1),
    "reset_roller_mop_filter": (33, 1),
    "reset_water_outlet_filter": (35, 1),
    "reset_track_cleaning": (36, 1),
    "reset_washboard_cleaning": (37, 1),
    "reset_filter_cleaning": (38, 1),
    "stream_video": (10001, 1),
    "stream_audio": (10001, 2),
    "stream_property": (10001, 3),
    "stream_code": (10001, 4),
    "video_vendor": (10001, 7),
}


class ChargingStatus(IntEnum):
    """Upstream DreameVacuumChargingStatus."""

    UNKNOWN = -1
    CHARGING = 1
    NOT_CHARGING = 2
    CHARGING_COMPLETED = 3
    RETURN_TO_CHARGE = 5


class ErrorCode(IntEnum):
    """Upstream DreameVacuumErrorCode."""

    UNKNOWN = -1
    NO_ERROR = 0
    DROP = 1
    CLIFF = 2
    BUMPER = 3
    GESTURE = 4
    BUMPER_REPEAT = 5
    DROP_REPEAT = 6
    OPTICAL_FLOW = 7
    BOX = 8
    TANKBOX = 9
    WATERBOX_EMPTY = 10
    BOX_FULL = 11
    BRUSH = 12
    SIDE_BRUSH = 13
    FAN = 14
    LEFT_WHEEL_MOTOR = 15
    RIGHT_WHEEL_MOTOR = 16
    TURN_SUFFOCATE = 17
    FORWARD_SUFFOCATE = 18
    CHARGER_GET = 19
    BATTERY_LOW = 20
    CHARGE_FAULT = 21
    BATTERY_PERCENTAGE = 22
    HEART = 23
    CAMERA_OCCLUSION = 24
    MOVE = 25
    FLOW_SHIELDING = 26
    INFRARED_SHIELDING = 27
    CHARGE_NO_ELECTRIC = 28
    BATTERY_FAULT = 29
    FAN_SPEED_ERROR = 30
    LEFTWHELL_SPEED = 31
    RIGHTWHELL_SPEED = 32
    BMI055_ACCE = 33
    BMI055_GYRO = 34
    XV7001 = 35
    LEFT_MAGNET = 36
    RIGHT_MAGNET = 37
    FLOW_ERROR = 38
    INFRARED_FAULT = 39
    CAMERA_FAULT = 40
    STRONG_MAGNET = 41
    WATER_PUMP = 42
    RTC = 43
    AUTO_KEY_TRIG = 44
    P3V3 = 45
    CAMERA_IDLE = 46
    BLOCKED = 47
    LDS_ERROR = 48
    LDS_BUMPER = 49
    WATER_PUMP_2 = 50
    FILTER_BLOCKED = 51
    EDGE = 54
    CARPET = 55
    LASER = 56
    EDGE_2 = 57
    ULTRASONIC = 58
    NO_GO_ZONE = 59
    ROUTE = 61
    ROUTE_2 = 62
    BLOCKED_2 = 63
    BLOCKED_3 = 64
    RESTRICTED = 65
    RESTRICTED_2 = 66
    RESTRICTED_3 = 67
    REMOVE_MOP = 68
    MOP_REMOVED = 69
    MOP_REMOVED_2 = 70
    MOP_PAD_STOP_ROTATE = 71
    MOP_PAD_STOP_ROTATE_2 = 72
    MOP_INSTALL_FAILED = 74
    LOW_BATTERY_TURN_OFF = 75
    DIRTY_TANK_NOT_INSTALLED = 76
    ROBOT_IN_HIDDEN_ROOM = 78
    LDS_FAILED_TO_LIFT = 79
    ROBOT_STUCK = 80
    ROBOT_STUCK_REPEAT = 81
    SLIPPERY_FLOOR = 82
    UNKNOWN_ERROR = 84
    CHECK_MOP_INSTALL = 85
    DIRTY_WATER_TANK_FULL = 86
    RETRACTABLE_LEG_STUCK = 88
    INTERNAL_ERROR = 89
    ROBOT_STUCK_2 = 90
    ROBOT_STUCK_ON_TABLES = 91
    ROBOT_STUCK_ON_PASSAGE = 92
    ROBOT_STUCK_ON_THRESHOLD = 93
    ROBOT_STUCK_ON_LOW_LYING_AREA = 94
    ROBOT_STUCK_ON_RAMP = 95
    ROBOT_STUCK_ON_OBSTACLE = 96
    ROBOT_STUCK_ON_PET = 97
    ROBOT_STUCK_ON_SLIPPERY_SURFACE = 98
    ROBOT_STUCK_ON_CARPET = 99
    BIN_FULL = 101
    BIN_OPEN = 102
    BIN_OPEN_2 = 103
    BIN_FULL_2 = 104
    WATER_TANK = 105
    DIRTY_WATER_TANK = 106
    WATER_TANK_DRY = 107
    DIRTY_WATER_TANK_2 = 108
    DIRTY_WATER_TANK_BLOCKED = 109
    DIRTY_WATER_TANK_PUMP = 110
    MOP_PAD = 111
    WET_MOP_PAD = 112
    CLEAN_MOP_PAD = 114
    CLEAN_TANK_LEVEL = 116
    STATION_DISCONNECTED = 117
    DIRTY_TANK_LEVEL = 118
    WASHBOARD_LEVEL = 119
    NO_MOP_IN_STATION = 120
    DUST_BAG_FULL = 121
    UNKNOWN_WARNING = 122
    SELF_TEST_FAILED = 123
    WASHBOARD_NOT_WORKING = 124
    DRAINAGE_FAILED = 125
    MOP_NOT_DETECTED = 126
    MOP_HOLDER_ERROR = 127
    DOCK_ERROR = 128
    WASH_FAILED = 129
    ROBOT_STUCK_ON_CURTAIN = 200
    EDGE_MOP_STOP_ROTATE = 201
    EDGE_MOP_DETACHED = 202
    CHASSIS_LIFT_MALFUNCTION = 203
    INTERNAL_ERROR_2 = 207
    MOP_COVER_ERROR = 209
    ROLLER_MOP_ERROR = 210
    ROBOTIC_ARM_STOPPED = 212
    ONBOARD_WATER_TANK_EMPTY = 213
    ONBOARD_DIRTY_WATER_TANK_FULL = 214
    MOP_NOT_INSTALLED = 215
    LDS_ERROR_2 = 217
    ROLLER_MOP_ERROR_2 = 218
    FLUFFING_ROLLER_ERROR = 222
    MOP_COVER_ERROR_2 = 223
    MOP_COVER_ERROR_3 = 224
    ROLLER_MOP_ERROR_3 = 225
    BLOCKED_BY_OBSTACLE = 226
    DRAINAGE_OUTLET_FILTER = 227
    MAIN_WHEELS_ERROR = 228
    INTERNAL_ERROR_3 = 229
    INTERNAL_ERROR_4 = 230
    RETURN_TO_CHARGE_FAILED = 1000


class State(IntEnum):
    """Upstream DreameVacuumState."""

    UNKNOWN = -1
    SWEEPING = 1
    IDLE = 2
    PAUSED = 3
    ERROR = 4
    RETURNING = 5
    CHARGING = 6
    MOPPING = 7
    DRYING = 8
    WASHING = 9
    RETURNING_TO_WASH = 10
    BUILDING = 11
    SWEEPING_AND_MOPPING = 12
    CHARGING_COMPLETED = 13
    UPGRADING = 14
    CLEAN_SUMMON = 15
    STATION_RESET = 16
    RETURNING_INSTALL_MOP = 17
    RETURNING_REMOVE_MOP = 18
    WATER_CHECK = 19
    CLEAN_ADD_WATER = 20
    WASHING_PAUSED = 21
    AUTO_EMPTYING = 22
    REMOTE_CONTROL = 23
    SMART_CHARGING = 24
    SECOND_CLEANING = 25
    HUMAN_FOLLOWING = 26
    SPOT_CLEANING = 27
    RETURNING_AUTO_EMPTY = 28
    WAITING_FOR_TASK = 29
    STATION_CLEANING = 30
    RETURNING_TO_DRAIN = 31
    DRAINING = 32
    AUTO_WATER_DRAINING = 33
    EMPTYING = 34
    DUST_BAG_DRYING = 35
    DUST_BAG_DRYING_PAUSED = 36
    HEADING_TO_EXTRA_CLEANING = 37
    EXTRA_CLEANING = 38
    FINDING_PET_PAUSED = 95
    FINDING_PET = 96
    SHORTCUT = 97
    MONITORING = 98
    MONITORING_PAUSED = 99
    INITIAL_DEEP_CLEANING = 101
    INITIAL_DEEP_CLEANING_PAUSED = 102
    SANITIZING = 103
    SANITIZING_WITH_DRY = 104
    CHANGING_MOP = 105
    CHANGING_MOP_PAUSED = 106
    FLOOR_MAINTAINING = 107
    FLOOR_MAINTAINING_PAUSED = 108
    REMOTE_PICKUP = 109
    ARRANGING_ITEMS = 113
    PET_GUARDING = 114
    PET_GUARDING_PAUSED = 115
    INSTALLING_MOP = 116
    UNINSTALLING_MOP = 117
    INTELLIGENT_RECHARGING = 118
    ASSISTED_CLEANING = 120
    ENTERING_DOCK = 121
    LEAVING_DOCK = 122
    NAVIGATING_TO_CLIMBER = 140
    DOCKING_TO_CLIMBER = 141
    CLIMBER_DOCKED = 142
    CLIMBER_NAVIGATING = 143
    CLIMBING_STAIRS = 144
    CLIMBING_STAIRS_COMPLETED = 145
    CLIMBER_AT_DOCK = 146
    CLIMBER_LEAVING_DOCK = 147


class StateOld(IntEnum):
    """Upstream DreameVacuumStateOld."""

    UNKNOWN = -1
    SWEEPING = 1
    IDLE = 2
    PAUSED = 3
    ERROR = 4
    RETURNING = 5
    CHARGING = 6
    MOPPING = 7
    DRYING = 8
    WASHING = 9
    RETURNING_TO_WASH = 10
    BUILDING = 11
    SWEEPING_AND_MOPPING = 12
    CHARGING_COMPLETED = 13
    UPGRADING = 14
    CLEAN_SUMMON = 15
    STATION_RESET = 16
    RETURNING_INSTALL_MOP = 17
    RETURNING_REMOVE_MOP = 18
    REMOTE_CONTROL = 19
    CLEAN_ADD_WATER = 20
    MONITORING = 21
    MONITORING_PAUSED = 22
    WASHING_PAUSED = 23
    AUTO_EMPTYING = 24
    WATER_CHECK = 25
    SMART_CHARGING = 26


class SuctionLevel(IntEnum):
    """Upstream DreameVacuumSuctionLevel."""

    UNKNOWN = -1
    QUIET = 0
    STANDARD = 1
    STRONG = 2
    TURBO = 3


class CleaningMode(IntEnum):
    """Upstream DreameVacuumCleaningMode."""

    UNKNOWN = -1
    SWEEPING = 0
    MOPPING = 1
    SWEEPING_AND_MOPPING = 2
    MOPPING_AFTER_SWEEPING = 3


class WaterTank(IntEnum):
    """Upstream DreameVacuumWaterTank."""

    UNKNOWN = -1
    NOT_INSTALLED = 0
    INSTALLED = 1
    MOP_INSTALLED = 10
    IN_STATION = 99


class WaterVolume(IntEnum):
    """Upstream DreameVacuumWaterVolume."""

    UNKNOWN = -1
    LOW = 1
    MEDIUM = 2
    HIGH = 3


class MopPadHumidity(IntEnum):
    """Upstream DreameVacuumMopPadHumidity."""

    UNKNOWN = -1
    SLIGHTLY_DRY = 1
    MOIST = 2
    WET = 3


class CarpetSensitivity(IntEnum):
    """Upstream DreameVacuumCarpetSensitivity."""

    UNKNOWN = -1
    LOW = 1
    MEDIUM = 2
    HIGH = 3


class CarpetCleaning(IntEnum):
    """Upstream DreameVacuumCarpetCleaning."""

    UNKNOWN = -1
    NOT_SET = 0
    AVOIDANCE = 1
    ADAPTATION = 2
    REMOVE_MOP = 3
    ADAPTATION_WITHOUT_ROUTE = 4
    VACUUM_AND_MOP = 5
    IGNORE = 6
    CROSS = 7


class RelocationStatus(IntEnum):
    """Upstream DreameVacuumRelocationStatus."""

    UNKNOWN = -1
    LOCATED = 0
    LOCATING = 1
    FAILED = 10
    SUCCESS = 11


class TaskStatus(IntEnum):
    """Upstream DreameVacuumTaskStatus."""

    UNKNOWN = -1
    COMPLETED = 0
    AUTO_CLEANING = 1
    ZONE_CLEANING = 2
    SEGMENT_CLEANING = 3
    SPOT_CLEANING = 4
    FAST_MAPPING = 5
    AUTO_CLEANING_PAUSED = 6
    ZONE_CLEANING_PAUSED = 7
    SEGMENT_CLEANING_PAUSED = 8
    SPOT_CLEANING_PAUSED = 9
    MAP_CLEANING_PAUSED = 10
    DOCKING_PAUSED = 11
    MOPPING_PAUSED = 12
    SEGMENT_MOPPING_PAUSED = 13
    ZONE_MOPPING_PAUSED = 14
    AUTO_MOPPING_PAUSED = 15
    AUTO_DOCKING_PAUSED = 16
    SEGMENT_DOCKING_PAUSED = 17
    ZONE_DOCKING_PAUSED = 18
    CRUISING_PATH = 20
    CRUISING_PATH_PAUSED = 21
    CRUISING_POINT = 22
    CRUISING_POINT_PAUSED = 23
    SUMMON_CLEAN_PAUSED = 24
    RETURNING_INSTALL_MOP = 25
    RETURNING_REMOVE_MOP = 26
    STATION_CLEANING = 27
    PET_FINDING = 30
    AUTO_CLEANING_WASHING_PAUSED = 31
    AREA_CLEANING_WASHING_PAUSED = 32
    CUSTOM_CLEANING_WASHING_PAUSED = 33
    PICKING_UP_ITEM = 34
    PICKING_UP_ITEM_PAUSED = 35
    PICKING_UP_ITEM_SUCCESS = 36
    REMOTE_PICKUP_INITIALIZING = 37
    REMOTE_PICKUP_IDENTIFING = 38
    MANUAL_REMOTE_PICKUP = 39
    AUTOMATIC_REMOTE_PICKUP = 40
    REMOTE_PICKUP_IN_PROGRESS = 41
    REMOTE_PICKUP_PAUSED = 42
    PLACING_ITEM = 43
    PLACING_ITEM_PAUSED = 44


class Status(IntEnum):
    """Upstream DreameVacuumStatus."""

    UNKNOWN = -1
    IDLE = 0
    PAUSED = 1
    CLEANING = 2
    BACK_HOME = 3
    PARTIAL_CLEANING = 4
    FOLLOW_WALL = 5
    CHARGING = 6
    OTA = 7
    FCT = 8
    WIFI_SET = 9
    POWER_OFF = 10
    FACTORY = 11
    ERROR = 12
    REMOTE_CONTROL = 13
    SLEEPING = 14
    SELF_REPAIR = 15
    FACTORY_FUNCION_TEST = 16
    STANDBY = 17
    SEGMENT_CLEANING = 18
    ZONE_CLEANING = 19
    SPOT_CLEANING = 20
    FAST_MAPPING = 21
    CRUISING_PATH = 22
    CRUISING_POINT = 23
    SUMMON_CLEAN = 24
    SHORTCUT = 25
    PERSON_FOLLOW = 26
    PET_GUARDING = 27
    AUTO_ARRANGEMENT = 28
    SMART_ARRANGEMENT = 29
    ZONED_ARRANGEMENT = 30
    WATER_CHECK = 1501


class DustCollection(IntEnum):
    """Upstream DreameVacuumDustCollection."""

    UNKNOWN = -1
    NOT_AVAILABLE = 0
    AVAILABLE = 1
    OVER_USE = 2
    NEVER = 3


class AutoEmptyStatus(IntEnum):
    """Upstream DreameVacuumAutoEmptyStatus."""

    UNKNOWN = -1
    IDLE = 0
    ACTIVE = 1
    NOT_PERFORMED = 2
    RETURNING = 3


class SelfWashBaseStatus(IntEnum):
    """Upstream DreameVacuumSelfWashBaseStatus."""

    UNKNOWN = -1
    IDLE = 0
    WASHING = 1
    DRYING = 2
    RETURNING = 3
    PAUSED = 4
    CLEAN_ADD_WATER = 5
    RETURNING_TO_DRAIN = 6
    RETURNING_FOR_DRY_MOP = 7


class MopCleanFrequency(IntEnum):
    """Upstream DreameVacuumMopCleanFrequency."""

    UNKNOWN = -1
    BY_ROOM = 0
    EIGHT_SQUARE_METERS = 8
    TEN_SQUARE_METERS = 10
    FIVE_SQUARE_METERS = 5
    FIFTEEN_SQUARE_METERS = 15
    TWENTY_SQUARE_METERS = 20
    TWENTYFIVE_SQUARE_METERS = 25


class MopWashLevel(IntEnum):
    """Upstream DreameVacuumMopWashLevel."""

    UNKNOWN = -1
    WATER_SAVING = 0
    DAILY = 1
    DEEP = 2


class MoppingType(IntEnum):
    """Upstream DreameVacuumMoppingType."""

    UNKNOWN = -1
    DAILY = 0
    ACCURATE = 1
    DEEP = 2


class CleaningRoute(IntEnum):
    """Upstream DreameVacuumCleaningRoute."""

    UNKNOWN = -1
    NOT_SET = 0
    STANDARD = 1
    INTENSIVE = 2
    DEEP = 3
    QUICK = 4


class CustomMoppingRoute(IntEnum):
    """Upstream DreameVacuumCustomMoppingRoute."""

    UNKNOWN = -2
    OFF = -1
    STANDARD = 0
    INTENSIVE = 1
    DEEP = 2


class WiderCornerCoverage(IntEnum):
    """Upstream DreameVacuumWiderCornerCoverage."""

    UNKNOWN = -1
    OFF = 0
    HIGH_FREQUENCY = 1
    LOW_FREQUENCY = 7


class MopPadSwing(IntEnum):
    """Upstream DreameVacuumMopPadSwing."""

    UNKNOWN = -1
    OFF = 0
    AUTO = 1
    DAILY = 2
    WEEKLY = 7


class MopExtendFrequency(IntEnum):
    """Upstream DreameVacuumMopExtendFrequency."""

    UNKNOWN = -1
    STANDARD = 7
    INTELLIGENT = 1
    HIGH = 2


class SelfCleanFrequency(IntEnum):
    """Upstream DreameVacuumSelfCleanFrequency."""

    UNKNOWN = -1
    BY_AREA = 1
    BY_TIME = 2
    BY_ROOM = 3
    INTELLIGENT = 4


class AutoEmptyMode(IntEnum):
    """Upstream DreameVacuumAutoEmptyMode."""

    UNKNOWN = -1
    OFF = 0
    STANDARD = 1
    HIGH_FREQUENCY = 2
    LOW_FREQUENCY = 3


class AutoEmptyModeV2(IntEnum):
    """Upstream DreameVacuumAutoEmptyModeV2."""

    UNKNOWN = -1
    OFF = 0
    STANDARD = 1
    INTELLIGENT = 2
    LOW_FREQUENCY = 3
    CUSTOM_FREQUENCY = 4
    HIGH_FREQUENCY = 5


class CleanGenius(IntEnum):
    """Upstream DreameVacuumCleanGenius."""

    UNKNOWN = -1
    OFF = 0
    ROUTINE_CLEANING = 1
    DEEP_CLEANING = 2


class CleanGeniusMode(IntEnum):
    """Upstream DreameVacuumCleanGeniusMode."""

    UNKNOWN = -1
    VACUUM_AND_MOP = 2
    MOP_AFTER_VACUUM = 3


class SecondCleaning(IntEnum):
    """Upstream DreameVacuumSecondCleaning."""

    UNKNOWN = -1
    OFF = 0
    IN_DEEP_MODE = 1
    IN_ALL_MODES = 2


class FloorMaterial(IntEnum):
    """Upstream DreameVacuumFloorMaterial."""

    UNKNOWN = -1
    NONE = 0
    WOOD = 1
    TILE = 2
    MEDIUM_PILE_CARPET = 5
    LOW_PILE_CARPET = 6
    CARPET = 7


class FloorMaterialDirection(IntEnum):
    """Upstream DreameVacuumFloorMaterialDirection."""

    UNKNOWN = -1
    HORIZONTAL = 0
    VERTICAL = 90


class SegmentVisibility(IntEnum):
    """Upstream DreameVacuumSegmentVisibility."""

    HIDDEN = 0
    VISIBLE = 1


class VoiceAssistantLanguage(str, Enum):
    """Upstream DreameVacuumVoiceAssistantLanguage."""

    DEFAULT = ''
    ENGLISH = 'EN'
    GERMAN = 'DE'
    RUSSIAN = 'RU'
    ITALIAN = 'IT'
    FRENCH = 'FR'
    KOREAN = 'KO'
    CHINESE = 'ZH'


class MopPressure(IntEnum):
    """Upstream DreameVacuumMopPressure."""

    UNKNOWN = -1
    LIGHT = 0
    NORMAL = 2


class MopTemperature(IntEnum):
    """Upstream DreameVacuumMopTemperature."""

    UNKNOWN = -1
    NORMAL = 0
    WARM = 1


class LowLyingAreaFrequency(IntEnum):
    """Upstream DreameVacuumLowLyingAreaFrequency."""

    UNKNOWN = -1
    WEEKLY = 0
    DAILY = 1


class ScraperFrequency(IntEnum):
    """Upstream DreameVacuumScraperFrequency."""

    UNKNOWN = -1
    OFF = 0
    WEEKLY = 1
    DAILY = 2


class StreamStatus(IntEnum):
    """Upstream DreameVacuumStreamStatus."""

    UNKNOWN = -1
    IDLE = 0
    VIDEO = 1
    AUDIO = 2
    RECORDING = 3


class LowWaterWarning(IntEnum):
    """Upstream DreameVacuumLowWaterWarning."""

    UNKNOWN = -1
    NO_WARNING = 0
    NO_WATER_LEFT_DISMISS = 1
    NO_WATER_LEFT = 2
    NO_WATER_LEFT_AFTER_CLEAN = 3
    NO_WATER_FOR_CLEAN = 4
    LOW_WATER = 5
    TANK_NOT_INSTALLED = 6


class DrainageStatus(IntEnum):
    """Upstream DreameVacuumDrainageStatus."""

    UNKNOWN = -1
    IDLE = 0
    DRAINING = 1
    DRAINING_SUCCESS = 2
    DRAINING_FAILED = 3


class TaskType(IntEnum):
    """Upstream DreameVacuumTaskType."""

    UNKNOWN = -1
    IDLE = 0
    STANDARD = 1
    STANDARD_PAUSED = 2
    CUSTOM = 3
    CUSTOM_PAUSED = 4
    SHORTCUT = 5
    SHORTCUT_PAUSED = 6
    SCHEDULED = 7
    SCHEDULED_PAUSED = 8
    SMART = 9
    SMART_PAUSED = 10
    PARTIAL = 11
    PARTIAL_PAUSED = 12
    SUMMON = 13
    SUMMON_PAUSED = 14
    WATER_STAIN = 15
    WATER_STAIN_PAUSED = 16
    BOOSTED_EDGE_CLEANING = 17
    HAIR_COMPRESSING = 18
    LARGE_PARTICLE_CLEANING = 19
    INTENSIVE_STAIN_CLEANING = 20
    STAIN_CLEANING = 21
    INITIAL_DEEP_CLEANING = 22
    INITIAL_DEEP_CLEANING_PAUSED = 23
    MOP_PAD_HEATING = 24
    CLEANING_AFTER_MAPPING = 25
    SMALL_PARTICLE_CLEANING = 26
    CHANGING_MOP = 30
    CHANGING_MOP_PAUSED = 31
    FLOOR_MAINTAINING = 32
    FLOOR_MAINTAINING_PAUSED = 33
    ARRANGING_ITEMS = 34
    ARRANGING_ITEMS_PAUSED = 35
    INTENSIVE_HAIR_CLEANING = 36
    ACCESSORY_HANDLING = 37
    INCREASED_DRUM_SPEED_CLEANING = 38
    PRESSURIZED_CLEANING = 39
    STEAM_CLEANING = 40
    STEAM_CLEANING_PAUSED = 41


class MapRecoveryStatus(IntEnum):
    """Upstream DreameVacuumMapRecoveryStatus."""

    UNKNOWN = -1
    IDLE = 0
    RUNNING = 2
    SUCCESS = 3
    FAIL = 4
    FAIL_2 = 5


class MapBackupStatus(IntEnum):
    """Upstream DreameVacuumMapBackupStatus."""

    UNKNOWN = -1
    IDLE = 0
    RUNNING = 2
    SUCCESS = 3
    FAIL = 4


class CleanWaterTankStatus(IntEnum):
    """Upstream DreameVacuumCleanWaterTankStatus."""

    UNKNOWN = -1
    INSTALLED = 0
    NOT_INSTALLED = 1
    LOW_WATER = 2
    CHECKING = 3


class DirtyWaterTankStatus(IntEnum):
    """Upstream DreameVacuumDirtyWaterTankStatus."""

    UNKNOWN = -1
    INSTALLED = 0
    NOT_INSTALLED_OR_FULL = 1


class DustBagStatus(IntEnum):
    """Upstream DreameVacuumDustBagStatus."""

    UNKNOWN = -1
    INSTALLED = 0
    NOT_INSTALLED = 1
    CHECK = 2


class DetergentStatus(IntEnum):
    """Upstream DreameVacuumDetergentStatus."""

    UNKNOWN = -1
    INSTALLED = 0
    DISABLED = 1
    LOW_DETERGENT = 2


class HotWaterStatus(IntEnum):
    """Upstream DreameVacuumHotWaterStatus."""

    UNKNOWN = -1
    DISABLED = 0
    ENABLED = 1


class StationDrainageStatus(IntEnum):
    """Upstream DreameVacuumStationDrainageStatus."""

    UNKNOWN = -1
    IDLE = 0
    DRAINING = 1


class WashingMode(IntEnum):
    """Upstream DreameVacuumWashingMode."""

    UNKNOWN = -1
    LIGHT = 0
    STANDARD = 1
    DEEP = 2
    ULTRA_WASHING = 3


class WaterTemperature(IntEnum):
    """Upstream DreameVacuumWaterTemperature."""

    UNKNOWN = -1
    NORMAL = 0
    MILD = 1
    WARM = 2
    HOT = 3
    MAX = 4


class DustBagDryingStatus(IntEnum):
    """Upstream DreameVacuumDustBagDryingStatus."""

    UNKNOWN = -1
    IDLE = 0
    DRYING = 1
    PAUSED = 2


class AutoLDSCoverage(IntEnum):
    """Upstream DreameVacuumAutoLDSCoverage."""

    UNKNOWN = -1
    OFF = 0
    SECURITY = 1
    EXTREME = 2


class ShortcutTaskType(IntEnum):
    """Upstream DreameVacuumShortcutTaskType."""

    UNKNOWN = -1
    ALL = 0
    SEGMENT = 1
    ZONE = 2
    CUSTOMIZED_CLEANING = 3


class AutoSwitchProperty(str, Enum):
    """Upstream DreameVacuumAutoSwitchProperty."""

    COLLISION_AVOIDANCE = 'LessColl'
    FILL_LIGHT = 'FillinLight'
    AUTO_DRYING = 'AutoDry'
    STAIN_AVOIDANCE = 'StainIdentify'
    MOPPING_TYPE = 'CleanType'
    CLEANGENIUS = 'SmartHost'
    WIDER_CORNER_COVERAGE = 'MeticulousTwist'
    FLOOR_DIRECTION_CLEANING = 'MaterialDirectionClean'
    PET_FOCUSED_CLEANING = 'PetPartClean'
    AUTO_RECLEANING = 'SmartAutoMop'
    AUTO_REWASHING = 'SmartAutoWash'
    MOP_PAD_SWING = 'MopScalable'
    AUTO_CHARGING = 'SmartCharge'
    HUMAN_FOLLOW = 'MonitorHumanFollow'
    MAX_SUCTION_POWER = 'SuctionMax'
    SMART_DRYING = 'SmartDrying'
    DRAINAGE_CONFIRM_RESULT = 'FluctuationConfirmResult'
    DRAINAGE_TEST_RESULT = 'FluctuationTestResult'
    HOT_WASHING = 'HotWash'
    UV_STERILIZATION = 'UVLight'
    CLEANING_ROUTE = 'CleanRoute'
    CUSTOM_MOPPING_MODE = 'MopEffectSwitch'
    MOPPING_MODE = 'MopEffectState'
    SELF_CLEAN_FREQUENCY = 'BackWashType'
    INTENSIVE_CARPET_CLEANING = 'CarpetFineClean'
    GAP_CLEANING_EXTENSION = 'LacuneMopScalable'
    MOPPING_UNDER_FURNITURES = 'MopScalable2'
    ULTRA_CLEAN_MODE = 'SuperWash'
    STREAMING_VOICE_PROMPT = 'MonitorPromptLevel'
    MOP_EXTEND = 'MopExtrSwitch'
    MOP_EXTEND_FREQUENCY = 'ExtrFreq'
    SIDE_REACH = 'SbrushExtrSwitch'
    INTELLIGENT_STAIN_CLEANING = 'HeavyStainSmart'


class StrAIProperty(str, Enum):
    """Upstream DreameVacuumStrAIProperty."""

    AI_OBSTACLE_DETECTION = 'obstacle_detect_switch'
    AI_OBSTACLE_IMAGE_UPLOAD = 'obstacle_app_display_switch'
    AI_PET_DETECTION = 'whether_have_pet'
    AI_HUMAN_DETECTION = 'human_detect_switch'
    AI_FURNITURE_DETECTION = 'furniture_detect_switch'
    AI_FLUID_DETECTION = 'fluid_detect_switch'


class AIProperty(IntEnum):
    """Upstream DreameVacuumAIProperty."""

    AI_FURNITURE_DETECTION = 1
    AI_OBSTACLE_DETECTION = 2
    AI_OBSTACLE_PICTURE = 4
    AI_FLUID_DETECTION = 8
    AI_PET_DETECTION = 16
    AI_OBSTACLE_IMAGE_UPLOAD = 32
    AI_IMAGE = 64
    AI_PET_AVOIDANCE = 128
    FUZZY_OBSTACLE_DETECTION = 256
    PET_PICTURE = 512
    PET_FOCUSED_DETECTION = 1024
    LARGE_PARTICLES_BOOST = 2048


class RobotType(IntEnum):
    """Upstream RobotType."""

    LIDAR = 0
    VSLAM = 1
    MOPPING = 2
    SWEEPING_AND_MOPPING = 3


class PathType(str, Enum):
    """Upstream PathType."""

    LINE = 'L'
    SWEEP = 'S'
    SWEEP_AND_MOP = 'W'
    MOP = 'M'


class ObstacleType(IntEnum):
    """Upstream ObstacleType."""

    UNKNOWN = 0
    BASE = 128
    SCALE = 129
    THREAD = 130
    WIRE = 131
    TOY = 132
    SHOES = 133
    SOCK = 134
    FECE = 135
    TRASH_CAN = 136
    FABRIC = 137
    POWER_STRIP = 138
    LIQUID_STAIN = 139
    OBSTACLE = 142
    PET = 158
    CLEANING_TOOLS = 163
    DETECTED_STAIN = 169
    BLOCKED_ROOM = 200
    EASY_TO_STUCK_FURNITURE = 201
    UNCLEANABLE_STAIN = 202
    LEG = 204
    LARGE_PARTICLES = 205
    DRIED_STAIN = 206
    FOOD_BOWL = 209
    PET_BED = 210
    CLEANED_STAIN = 214
    SKIPPED_UNCLEANABLE_STAIN = 215
    CLEANED_DRIED_STAIN = 216
    CLEANED_LARGE_PARTICLES = 217
    HAIR = 225
    PAPER = 226
    CLEANED_HAIR = 228
    SUNDRY = 229


class ObstacleIgnoreStatus(IntEnum):
    """Upstream ObstacleIgnoreStatus."""

    UNKNOWN = -1
    NOT_IGNORED = 0
    MANUALLY_IGNORED = 1
    AUTOMATICALLY_IGNORED = 2
    ERROR = 3
    HIDDEN = 4


class ObstaclePictureStatus(IntEnum):
    """Upstream ObstaclePictureStatus."""

    UNKNOWN = -1
    DISABLED = 0
    UPLOADING = 1
    UPLOADED = 2
    UPLOAD_FAILED = 3


class ObstacleReason(IntEnum):
    """Upstream ObstacleReason."""

    BLOCKED_BY_VIRTUAL_WALL = 2
    BLOCKED_BY_DOOR = 3
    BLOCKED_BY_THRESHOLD = 4
    BLOCKED_BY_OBSTACLE = 5
    BLOCKED_BY_CARPET = 6
    BLOCKED_BY_DETECTED_CARPET = 7
    BLOCKED_BY_HIDDEN_OBSTACLE = 8
    BLOCKED_BY_DYNAMIC_OBSTACLE = 9
    PASSAGE_TOO_LOW = 10
    STEP_TOO_LOW = 27
    FAILED_TO_CROSS_THRESHOLD = 33


class TaskInterruptReason(IntEnum):
    """Upstream TaskInterruptReason."""

    TASK_COMPLETED = 0
    ROBOT_LIFTED = 11
    ROBOT_FALLEN = 12
    CLIFF_SENSOR_ERROR = 13
    MOP_PAD_REMOVED = 14
    MOP_PAD_FALLEN_OFF = 15
    MOP_PAD_STUCK = 16
    MOP_PAD_FALLEN_OFF_BY_TABLE = 17
    MOP_PAD_FALLEN_OFF_BY_OBSTACLE = 18
    MOP_PAD_ABNORMALLY_REMOVED = 19
    MOP_PAD_FALLEN_OFF_CROSSING_OBSTACLE = 20
    BRUSH_ENTANGLED_BY_OBSTACLE = 21
    BRUSH_ENTANGLED_BY_CARPET = 22
    BRUSH_ENTANGLED_BY_OBJECT = 23
    LASER_DISTANCE_SENSOR_ERROR = 24
    ROBOT_IS_STUCK_ON_STEP = 25
    ROBOT_IS_STUCK_ON_OBSTACLE = 26
    BASE_STATION_POWERED_OFF = 27
    ABNORMAL_DOCKING = 101
    CANNOT_FIND_BASE_STATION = 102


class FurnitureType(IntEnum):
    """Upstream FurnitureType."""

    SINGLE_BED = 1
    DOUBLE_BED = 2
    ARM_CHAIR = 3
    TWO_SEAT_SOFA = 4
    THREE_SEAT_SOFA = 5
    DINING_TABLE = 6
    NIGHTSTANT = 7
    COFFEE_TABLE = 8
    TOILET = 9
    LITTER_BOX = 10
    PET_BED = 11
    FOOD_BOWL = 12
    PET_TOILET = 13
    REFRIGERATOR = 14
    WASHING_MACHINE = 15
    ENCLOSED_LITTER_BOX = 16
    AIR_CONDITIONER = 17
    TV_CABINET = 18
    BOOKSHELF = 19
    SHOE_CABINET = 20
    WARDROBE = 21
    GREENERY = 22
    FLOOR_MIRROR = 23
    L_SHAPED_SOFA = 24
    ROUND_COFFEE_TABLE = 25
    TABLE = 26
    ARM_CHAIR_NARROW = 29
    THREE_SEAT_SOFA_NARROW = 30
    L_SHAPED_SOFA_RIGHT = 31


class CleansetType(IntEnum):
    """Upstream CleansetType."""

    NONE = 0
    DEFAULT = 1
    CLEANING_MODE = 2
    CUSTOM_MOPPING_ROUTE = 3
    CLEANING_ROUTE = 4
    WETNESS_LEVEL = 5
    WETNESS_LEVEL_MAX_15 = 6


class MapFrameType(IntEnum):
    """Upstream MapFrameType."""

    I = 73
    P = 80
    W = 87


class MapPixelType(IntEnum):
    """Upstream MapPixelType."""

    OUTSIDE = 0
    WIFI_WALL = 2
    WIFI_UNREACHED = 10
    WIFI_POOR = 11
    WIFI_LOW = 12
    WIFI_HIGH = 13
    WIFI_EXCELLENT = 14
    WALL = 255
    FLOOR = 254
    NEW_SEGMENT = 253
    UNKNOWN = 252
    OBSTACLE_WALL = 251
    DIRTY_AREA = 250
    CLEAN_AREA = 249


class RecoveryMapType(IntEnum):
    """Upstream RecoveryMapType."""

    UNKNOWN = -1
    EDITED = 0
    ORIGINAL = 1
    BACKUP = 2


class StartupMethod(IntEnum):
    """Upstream StartupMethod."""

    OTHER = -1
    BY_BUTTON = 0
    THROUGH_APP = 1
    SCHEDULED_ACTIVATION = 2
    THROUGH_VOICE = 3


class CleanupMethod(IntEnum):
    """Upstream CleanupMethod."""

    OTHER = -1
    DEFAULT_MODE = 0
    CUSTOMIZED_CLEANING = 1
    CLEANGENIUS = 2
    WATER_STAIN_CLEANING = 3


class TaskEndType(IntEnum):
    """Upstream TaskEndType."""

    OTHER = 0
    MANUAL_DOCKING = 1
    NORMAL_RECHARGING = 2
    ABNORMAL_DOCKING = 3
    STOP = 4


class CleaningStatus(IntEnum):
    """Upstream CleaningStatus."""

    INTERRUPTED = 0
    COMPLETED = 1
    MANUALLY_ENDED = 2
    FAILED = 3


# --- Name tables (ENTITIES E4): robot value -> the key the integration shows ---
# Generated from Tasshack dreame_vacuum v2.0.3 dreame/const.py, dreame/types.py and vacuum.py (MIT, see
# THIRD_PARTY_NOTICES.md), keyed by the integer values of the enums above. Do not edit by hand.

TASK_STATUS_NAMES = {  # upstream TASK_STATUS_CODE_TO_NAME
    -1: 'unknown',
    0: 'completed',
    1: 'cleaning',
    2: 'zone_cleaning',
    3: 'room_cleaning',
    4: 'spot_cleaning',
    5: 'fast_mapping',
    6: 'cleaning_paused',
    7: 'zone_cleaning_paused',
    8: 'room_cleaning_paused',
    9: 'spot_cleaning_paused',
    10: 'map_cleaning_paused',
    11: 'docking_paused',
    12: 'mopping_paused',
    13: 'room_mopping_paused',
    14: 'zone_mopping_paused',
    15: 'mopping_paused',
    16: 'docking_paused',
    17: 'docking_paused',
    18: 'docking_paused',
    20: 'cruising_path',
    21: 'cruising_path_paused',
    22: 'cruising_point',
    23: 'cruising_point_paused',
    24: 'summon_clean_paused',
    25: 'returning_to_install_mop',
    26: 'returning_to_remove_mop',
    27: 'station_cleaning',
    30: 'pet_finding',
    31: 'auto_cleaning_washing_paused',
    32: 'area_cleaning_washing_paused',
    33: 'custom_cleaning_washing_paused',
    34: 'picking_up_item',
    35: 'picking_up_item_paused',
    36: 'picking_up_item_success',
    37: 'remote_pickup_initializing',
    38: 'remote_pickup_identifing',
    39: 'manual_remote_pickup',
    40: 'automatic_remote_pickup',
    41: 'remote_pickup_in_progress',
    42: 'remote_pickup_paused',
    43: 'placing_item',
    44: 'placing_item_paused',
}

STATUS_NAMES = {  # upstream STATUS_CODE_TO_NAME
    -1: 'unknown',
    0: 'idle',
    1: 'paused',
    2: 'cleaning',
    3: 'returning',
    4: 'spot_cleaning',
    5: 'follow_wall_cleaning',
    6: 'charging',
    7: 'ota',
    8: 'fct',
    9: 'wifi_set',
    10: 'power_off',
    11: 'factory',
    12: 'error',
    13: 'remote_control',
    14: 'sleeping',
    15: 'self_repair',
    16: 'factory_test',
    17: 'standby',
    18: 'room_cleaning',
    19: 'zone_cleaning',
    20: 'spot_cleaning',
    21: 'fast_mapping',
    22: 'cruising_path',
    23: 'cruising_point',
    24: 'summon_clean',
    25: 'shortcut',
    26: 'person_follow',
    27: 'pet_guarding',
    28: 'auto_arrangement',
    29: 'smart_arrangement',
    30: 'zoned_arrangement',
    1501: 'water_check',
}

CHARGING_STATUS_NAMES = {  # upstream CHARGING_STATUS_CODE_TO_NAME
    -1: 'unknown',
    1: 'charging',
    2: 'not_charging',
    3: 'charging_completed',
    5: 'return_to_charge',
}

ERROR_NAMES = {  # upstream ERROR_CODE_TO_ERROR_NAME
    -1: 'unknown',
    0: 'no_error',
    1: 'drop',
    2: 'cliff',
    3: 'bumper',
    4: 'gesture',
    5: 'bumper_repeat',
    6: 'drop_repeat',
    7: 'optical_flow',
    8: 'no_box',
    9: 'no_tank_box',
    10: 'water_box_empty',
    11: 'box_full',
    12: 'brush',
    13: 'side_brush',
    14: 'fan',
    15: 'left_wheel_motor',
    16: 'right_wheel_motor',
    17: 'turn_suffocate',
    18: 'forward_suffocate',
    19: 'charger_get',
    20: 'battery_low',
    21: 'charge_fault',
    22: 'battery_percentage',
    23: 'heart',
    24: 'camera_occlusion',
    25: 'move',
    26: 'flow_shielding',
    27: 'infrared_shielding',
    28: 'charge_no_electric',
    29: 'battery_fault',
    30: 'fan_speed_error',
    31: 'left_wheell_speed',
    32: 'right_wheell_speed',
    33: 'bmi055_acce',
    34: 'bmi055_gyro',
    35: 'xv7001',
    36: 'left_magnet',
    37: 'right_magnet',
    38: 'flow_error',
    39: 'infrared_fault',
    40: 'camera_fault',
    41: 'strong_magnet',
    42: 'water_pump',
    43: 'rtc',
    44: 'auto_key_trig',
    45: 'p3v3',
    46: 'camera_idle',
    47: 'blocked',
    48: 'lds_error',
    49: 'lds_bumper',
    50: 'water_pump',
    51: 'filter_blocked',
    54: 'edge',
    55: 'carpet',
    56: 'laser',
    57: 'edge',
    58: 'ultrasonic',
    59: 'no_go_zone',
    61: 'route',
    62: 'route',
    63: 'blocked',
    64: 'blocked',
    65: 'restricted',
    66: 'restricted',
    67: 'restricted',
    68: 'remove_mop',
    69: 'mop_removed',
    70: 'mop_removed',
    71: 'mop_pad_stop_rotate',
    72: 'mop_pad_stop_rotate',
    74: 'mop_install_failed',
    75: 'low_battery_turn_off',
    76: 'dirty_tank_not_installed',
    78: 'robot_in_hidden_room',
    79: 'lds_failed_to_lift',
    80: 'robot_stuck',
    81: 'robot_stuck',
    82: 'slippery_floor',
    84: 'unknown',
    85: 'check_mop_install',
    86: 'dirty_water_tank_full',
    88: 'retractable_leg_stuck',
    89: 'internal_error',
    90: 'robot_stuck',
    91: 'robot_stuck_on_tables',
    92: 'robot_stuck_on_passage',
    93: 'robot_stuck_on_threshold',
    94: 'robot_stuck_on_low_lying_area',
    95: 'robot_stuck_on_ramp',
    96: 'robot_stuck_on_obstacle',
    97: 'robot_stuck_on_pet',
    98: 'robot_stuck_on_slippery_surface',
    99: 'robot_stuck_on_carpet',
    101: 'bin_full',
    102: 'bin_open',
    103: 'bin_open',
    104: 'bin_full',
    105: 'water_tank',
    106: 'dirty_water_tank',
    107: 'water_tank_dry',
    108: 'dirty_water_tank',
    109: 'dirty_water_tank_blocked',
    110: 'dirty_water_tank_pump',
    111: 'mop_pad',
    112: 'wet_mop_pad',
    114: 'clean_mop_pad',
    116: 'clean_tank_level',
    117: 'station_disconnected',
    118: 'dirty_tank_level',
    119: 'washboard_level',
    120: 'no_mop_in_station',
    121: 'dust_bag_full',
    122: 'unknown',
    123: 'self_test_failed',
    124: 'washboard_not_working',
    125: 'drainage_failed',
    126: 'mop_not_detected',
    127: 'mop_holder_error',
    128: 'dock_error',
    129: 'wash_failed',
    200: 'robot_stuck_on_curtain',
    201: 'edge_mop_stop_rotate',
    202: 'edge_mop_detached',
    203: 'chassis_lift_malfunction',
    207: 'internal_error',
    209: 'mop_cover_error',
    210: 'roller_mop_error',
    212: 'robotic_arm_stopped',
    213: 'onboard_water_tank_empty',
    214: 'onboard_dirty_water_tank_full',
    215: 'mop_not_installed',
    217: 'lds_error',
    218: 'roller_mop_error',
    222: 'fluffing_roller_error',
    223: 'mop_cover_error',
    224: 'mop_cover_error',
    225: 'roller_mop_error',
    226: 'blocked_by_obstacle',
    227: 'drainage_outlet_filter',
    228: 'main_wheels_error',
    229: 'internal_error',
    230: 'internal_error',
    1000: 'return_to_charge_failed',
}

SELF_WASH_BASE_STATUS_NAMES = {  # upstream SELF_WASH_BASE_STATUS_TO_NAME
    -1: 'unknown',
    0: 'idle',
    1: 'washing',
    2: 'drying',
    3: 'returning',
    4: 'paused',
    5: 'clean_add_water',
    6: 'returning_to_drain',
    7: 'returning_for_dry_mop',
}

AUTO_EMPTY_STATUS_NAMES = {  # upstream AUTO_EMPTY_STATUS_TO_NAME
    -1: 'unknown',
    0: 'idle',
    1: 'active',
    2: 'not_performed',
    3: 'returning',
}

LOW_WATER_WARNING_NAMES = {  # upstream LOW_WATER_WARNING_TO_NAME
    -1: 'unknown',
    0: 'no_warning',
    1: 'no_warning',
    2: 'no_water_left',
    3: 'no_water_left_after_clean',
    4: 'no_water_for_clean',
    5: 'low_water',
    6: 'tank_not_installed',
}

CLEAN_WATER_TANK_STATUS_NAMES = {  # upstream CLEAN_WATER_TANK_STATUS_TO_NAME
    0: 'installed',
    1: 'not_installed',
    2: 'low_water',
    3: 'installed',
}

DIRTY_WATER_TANK_STATUS_NAMES = {  # upstream DIRTY_WATER_TANK_STATUS_TO_NAME
    0: 'installed',
    1: 'not_installed_or_full',
}

DUST_BAG_STATUS_NAMES = {  # upstream DUST_BAG_STATUS_TO_NAME
    0: 'installed',
    1: 'not_installed',
    2: 'check',
}

DETERGENT_STATUS_NAMES = {  # upstream DETERGENT_STATUS_TO_NAME
    0: 'installed',
    1: 'disabled',
    2: 'low_detergent',
}

HOT_WATER_STATUS_NAMES = {  # upstream HOT_WATER_STATUS_TO_NAME
    0: 'disabled',
    1: 'enabled',
}

STATION_DRAINAGE_STATUS_NAMES = {  # upstream STATION_DRAINAGE_STATUS_TO_NAME
    0: 'idle',
    1: 'draining',
}

SUCTION_LEVEL_NAMES = {  # upstream SUCTION_LEVEL_CODE_TO_NAME
    0: 'quiet',
    1: 'standard',
    2: 'strong',
    3: 'turbo',
}

MOP_PAD_HUMIDITY_NAMES = {  # upstream MOP_PAD_HUMIDITY_CODE_TO_NAME
    1: 'slightly_dry',
    2: 'moist',
    3: 'wet',
}

CLEANING_ROUTE_NAMES = {  # upstream CLEANING_ROUTE_TO_NAME
    1: 'standard',
    2: 'intensive',
    3: 'deep',
    4: 'quick',
}

CLEANGENIUS_NAMES = {  # upstream CLEANGENIUS_TO_NAME
    0: 'off',
    1: 'routine_cleaning',
    2: 'deep_cleaning',
}

MOP_TEMPERATURE_NAMES = {  # upstream MOP_TEMPERATURE_TO_NAME
    0: 'normal',
    1: 'warm',
}

VACUUM_STATES = {  # upstream vacuum.py STATE_CODE_TO_STATE: State value -> HA vacuum state
    -1: 'idle',
    1: 'cleaning',
    2: 'idle',
    3: 'paused',
    4: 'error',
    5: 'returning',
    6: 'docked',
    7: 'cleaning',
    8: 'docked',
    9: 'cleaning',
    10: 'returning',
    11: 'docked',
    12: 'cleaning',
    13: 'docked',
    14: 'idle',
    15: 'cleaning',
    16: 'idle',
    17: 'returning',
    18: 'returning',
    19: 'docked',
    20: 'cleaning',
    21: 'paused',
    22: 'docked',
    23: 'cleaning',
    24: 'docked',
    25: 'cleaning',
    26: 'cleaning',
    27: 'cleaning',
    28: 'returning',
    29: 'idle',
    30: 'cleaning',
    31: 'returning',
    32: 'cleaning',
    33: 'cleaning',
    34: 'docked',
    35: 'docked',
    36: 'paused',
    37: 'cleaning',
    38: 'cleaning',
    95: 'paused',
    96: 'cleaning',
    97: 'cleaning',
    98: 'cleaning',
    99: 'paused',
    101: 'cleaning',
    102: 'paused',
    103: 'docked',
    104: 'docked',
}

WARNING_ERROR_CODES = frozenset([9, 10, 20, 47, 51, 56, 68, 70, 71, 72, 75, 82, 85, 107, 114, 117, 121, 122, 123, 129, 213, 214])  # upstream types.py WARNING_ERROR_CODE
