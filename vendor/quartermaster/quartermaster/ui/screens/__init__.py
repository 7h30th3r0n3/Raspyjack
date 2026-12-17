"""Screens. Each draws into the content area and handles logical keys.

Esc goes back everywhere, the arrow keys move and OK opens or confirms."""

from quartermaster.ui.screens.about import REPO, THANKS, About, Tips, Updates
from quartermaster.ui.screens.base import (TOP, WHITE, Details, ListMixin, Modal, Screen, empty_state, fmt_rssi,
                                           plural, size_text, when)
from quartermaster.ui.screens.dialogs import Confirm, Picker, TextInput
from quartermaster.ui.screens.hardware import Hardware, sky_ready
from quartermaster.ui.screens.home import Home, Splash
from quartermaster.ui.screens.logs import SITE_SHORT, STAMP, LogDetail, Logs, line_count, log_epoch, upload_mark
from quartermaster.ui.screens.nodes import (BOARD_NAMES, BOOT_HELP, CHIP_LIGHTS, FOREIGN, LIGHTS, Flashing,
                                            FlashTargets, NodeDetail, Nodes, Pairing, board_name, boot_help,
                                            bundled_firmware, channels_text, default_name, flash_targets, foreign,
                                            hub_note, light_name, lights_of, link_text, node_profile, node_word, old_firmware,
                                            saved_name)
from quartermaster.ui.screens.report import LogReport
from quartermaster.ui.screens.settings import IgnoreList, Settings, entry_kind, supported_alerts
from quartermaster.ui.screens.homewifi import HomeWifi
from quartermaster.ui.screens.sounds import MySounds
from quartermaster.ui.screens.uploads import FIELD_SERVICE, Keys, PhoneSetup, Uploads, test_line
from quartermaster.ui.screens.wardrive import SECURITY_COLOR, Summary, Wardrive, gps_help, gps_text, gps_wait

__all__ = [
    "TOP", "WHITE", "Details", "ListMixin", "Modal", "Screen", "empty_state", "fmt_rssi", "plural", "size_text", "when",
    "Confirm", "Picker", "TextInput", "Home", "Splash", "SECURITY_COLOR", "Summary", "Wardrive", "gps_help", "gps_text",
    "gps_wait", "Hardware", "sky_ready", "SITE_SHORT", "STAMP", "LogDetail", "Logs", "line_count", "log_epoch",
    "upload_mark", "LogReport", "FIELD_SERVICE", "Keys", "PhoneSetup", "Uploads", "test_line", "HomeWifi",
    "IgnoreList", "MySounds", "Settings", "entry_kind",
    "supported_alerts", "BOARD_NAMES", "BOOT_HELP", "CHIP_LIGHTS", "FOREIGN", "LIGHTS", "Flashing", "FlashTargets",
    "NodeDetail", "Nodes", "Pairing", "board_name", "boot_help", "bundled_firmware", "channels_text", "default_name",
    "flash_targets", "foreign", "hub_note", "light_name", "lights_of", "link_text", "node_profile", "node_word", "old_firmware",
    "saved_name", "REPO", "THANKS", "About", "Tips", "Updates",
]
