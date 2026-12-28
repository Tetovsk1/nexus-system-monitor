import os
import re
import json
import time
import subprocess
import shutil
import threading
import locale
import sys
import traceback
import math
import html
import ctypes
import hashlib
import urllib.request
import zipfile
try:
    import winreg
except ImportError:
    winreg = None
import copy
import csv
import queue
from collections import deque
from PySide6 import QtCore, QtGui, QtWidgets
from nexus_update_crypto import (
    update_signing_payload,
    verify_hex as verify_update_signature,
)
from nexus_sensor_engine import (
    SensorEngine,
    create_lhm_provider,
    lhm_core_frequencies,
    driverless_core_frequencies,
    windows_gpu_devices,
    windows_memory_modules,
    lhm_core_usage,
    lhm_dashboard_values,
    lhm_cpu_fan_rpm,
    lhm_gpu_values,
    lhm_gpu_values_by_device,
    lhm_ram_values,
    lhm_network_values,
    is_virtual_network_name,
    write_diagnostic_report,
)

# Os testes offscreen carregam este módulo com outro LOCALAPPDATA; nunca devem
# alterar a chave Run nem a bandeja do utilizador real.
DISABLE_SYSTEM_INTEGRATION = os.environ.get("NEXUS_DISABLE_SYSTEM_INTEGRATION") == "1"
_IS_WINDOWS = os.name == "nt"
_IS_LINUX = sys.platform.startswith("linux")
LINUX_SYS_ROOT = "/sys"
LINUX_PROC_ROOT = "/proc"
LINUX_USB_DEVICES_PATH = "/sys/bus/usb/devices"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
_ENV_LOCALAPPDATA = os.environ.get("LOCALAPPDATA")
if _ENV_LOCALAPPDATA:
    LOCAL_DATA_DIR = os.path.join(_ENV_LOCALAPPDATA, "NexusSystemMonitor")
elif _IS_LINUX:
    LOCAL_DATA_DIR = os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
        "NexusSystemMonitor",
    )
else:
    LOCAL_DATA_DIR = os.path.join(APP_DIR, "NexusSystemMonitor")
APP_DEPENDENCY_DIR = os.path.join(APP_DIR, "dependencies", "liquidctl")
LOCAL_DEPENDENCY_DIR = os.path.join(LOCAL_DATA_DIR, "liquidctl")

_RUNTIME_LOG_LOCK = threading.RLock()
_RUNTIME_LOG_PATH = os.path.join(LOCAL_DATA_DIR, "nexus_runtime.log")
_RUNTIME_LOG_MAX_BYTES = 2 * 1024 * 1024
_RUNTIME_LOG_BACKUPS = 3


def _rotate_runtime_log(path=None):
    """Roda o log quando passa o limite: .log -> .log.1 -> ... .log.3."""
    path = path or _RUNTIME_LOG_PATH
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < _RUNTIME_LOG_MAX_BYTES:
            return
        for index in range(_RUNTIME_LOG_BACKUPS - 1, 0, -1):
            source = f"{path}.{index}"
            target = f"{path}.{index + 1}"
            if os.path.exists(source):
                os.replace(source, target)
        os.replace(path, f"{path}.1")
    except OSError:
        pass


def _write_runtime_log(context, error=None):
    """Regista problemas de runtime sem abrir janelas modais durante a monitorização."""
    try:
        os.makedirs(LOCAL_DATA_DIR, exist_ok=True)
        if error is None:
            message = str(context)
        else:
            message = f"{context}: {type(error).__name__}: {error}\n{traceback.format_exc()}"
        with _RUNTIME_LOG_LOCK:
            try:
                if os.path.getsize(_RUNTIME_LOG_PATH) >= _RUNTIME_LOG_MAX_BYTES:
                    _rotate_runtime_log(_RUNTIME_LOG_PATH)
            except OSError:
                pass
            with open(_RUNTIME_LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        # A escrita do log nunca deve interromper a aplicação.
        pass

def _hidden_subprocess_kwargs():
    """Evita janelas de consola/PowerShell para subprocessos auxiliares no Windows."""
    if os.name != "nt":
        return {}
    kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startupinfo
    except Exception as exc:
        _write_runtime_log("Configurar subprocesso sem janela", exc)
    return kwargs
LIQUIDCTL_PATH = APP_DEPENDENCY_DIR
APP_VERSION = "0.1"
APP_RELEASE_STAGE = "Pre-Release"
APP_RELEASE_NUMBER = "R21.1"
APP_VERSION_LABEL = APP_VERSION
APP_BETA_LABEL = " ".join(part for part in (APP_RELEASE_STAGE.upper(), APP_RELEASE_NUMBER) if part)
APP_DISPLAY_VERSION = " ".join(part for part in (APP_VERSION, APP_RELEASE_STAGE, APP_RELEASE_NUMBER) if part)

# Chave pública Ed25519 (32 bytes em hex) que valida a assinatura do manifesto de
# atualizações remoto. A seed privada correspondente NÃO fica no repositório
# (guarda-se em %USERPROFILE%\.nexus\update-ed25519.key no PC de publicação).
UPDATE_SIGNING_PUBLIC_KEY = "7fdc0c3bb0a042e3fa625262d157bfc2887bdb9ee78bae5817af741dd68eab20"
UPDATE_ALLOWED_FILES = {
    "NexusPulse.pyw",
    "nexus_sensor_engine.py",
    "nexus_update_crypto.py",
    "nexus_linux_sensors.py",
    "Nexus.ico",
}
UPDATE_ALLOWED_SUFFIXES = (".md", ".txt", ".vbs")

UI_CONFIG_SCHEMA_VERSION = 13
CONFIG_FORMAT_VERSION = 4
# Schema independente para o layout: a migração pode corrigir a disposição
# sem resetar outras preferências da interface.
UI_LAYOUT_SCHEMA_VERSION = 2


# ---- Tema visual (acento a condizer com o LED spectrum-wave do Kraken) ----
# ---- Design system (Beta 4, "dark glass premium") ----
# Superfícies, texto e acentos. Os nomes históricos mantêm-se porque são usados
# em todo o código; os tokens novos vivem ao lado deles.
BG = "#08080d"
SURFACE = "#0e0e16"
SURFACE_2 = "#14141d"
BORDER = "#232334"
CARD_BG = "#12121b"
TEXT = "#eaeaf4"
TEXT_STRONG = "#ffffff"
MUTED = "#8e8eaa"
GOOD = "#34d399"
WARN = "#fbbf24"
CRIT = "#f87171"
ACCENT = "#8b5cf6"
ACCENT_2 = "#22d3ee"
ACCENT_SOFT = "#c4b5fd"
if _IS_LINUX:
    UI_TEXT_FONT = "Noto Sans"
    UI_DISPLAY_FONT = "Noto Sans"
    UI_MONO_FONT = "DejaVu Sans Mono"
    UI_TEXT_FONT_CSS = "'Noto Sans', 'DejaVu Sans', 'Liberation Sans', sans-serif"
    UI_DISPLAY_FONT_CSS = "'Noto Sans', 'DejaVu Sans', 'Liberation Sans', sans-serif"
    UI_MONO_FONT_CSS = "'DejaVu Sans Mono', 'Liberation Mono', 'Noto Sans Mono', monospace"
else:
    UI_TEXT_FONT = "Segoe UI Variable Text"
    UI_DISPLAY_FONT = "Segoe UI Variable Display"
    UI_MONO_FONT = "Cascadia Mono"
    UI_TEXT_FONT_CSS = "'Segoe UI Variable Text', 'Segoe UI'"
    UI_DISPLAY_FONT_CSS = "'Segoe UI Variable Display', 'Segoe UI'"
    UI_MONO_FONT_CSS = "'Cascadia Mono', 'Consolas'"
RADIUS = 14
RADIUS_SMALL = 9

# Paleta anterior: usada apenas para migrar configurações antigas sem tocar em
# cores escolhidas manualmente pelo utilizador.
LEGACY_THEME = {
    "bg": "#0f0f14", "card_bg": "#1a1a24", "text": "#e8e8f0",
    "muted": "#8888a0", "good": "#4caf50", "warn": "#ffb300",
    "crit": "#f44336", "accent": "#9b5cf6",
}

# Instalações em Program Files não são graváveis pelo utilizador: usa a pasta
# de dados local (LOCAL_DATA_DIR) para que as definições persistam entre arranques.
# Em desenvolvimento (APP_DIR gravável e não em Program Files) mantém-se APP_DIR.
if _IS_LINUX:
    if _ENV_LOCALAPPDATA:
        # Testes isolados: LOCALAPPDATA (temporário) continua a mandar.
        _linux_config_dir = LOCAL_DATA_DIR
    else:
        _linux_config_dir = os.path.join(
            os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"),
            "NexusPulse",
        )
    try:
        os.makedirs(_linux_config_dir, exist_ok=True)
    except Exception as exc:
        _write_runtime_log("Criar pasta de configuração", exc)
    CONFIG_PATH = os.path.join(_linux_config_dir, "nexus_config.json")
    if not os.path.isfile(CONFIG_PATH):
        for _src in (os.path.join(APP_DIR, "nexus_config.json"),
                     os.path.join(os.path.expanduser("~"), "Downloads", "nexus_config.json")):
            if os.path.isfile(_src):
                try:
                    shutil.copy2(_src, CONFIG_PATH)
                    break
                except Exception as exc:
                    _write_runtime_log(f"Migrar configuração de {_src}", exc)
elif "Program Files" in APP_DIR:
    try:
        os.makedirs(LOCAL_DATA_DIR, exist_ok=True)
    except Exception as exc:
        _write_runtime_log("Criar pasta de dados locais", exc)
    CONFIG_PATH = os.path.join(LOCAL_DATA_DIR, "nexus_config.json")
    if not os.path.isfile(CONFIG_PATH):
        for _src in (os.path.join(APP_DIR, "nexus_config.json"),
                     os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Downloads", "nexus_config.json")):
            if os.path.isfile(_src):
                try:
                    shutil.copy2(_src, CONFIG_PATH)
                    break
                except Exception as exc:
                    _write_runtime_log(f"Migrar configuração de {_src}", exc)
else:
    CONFIG_PATH = os.path.join(APP_DIR, "nexus_config.json")
    if not os.path.isfile(CONFIG_PATH):
        _downloads_config = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Downloads", "nexus_config.json")
        if os.path.isfile(_downloads_config):
            # Beta 4: consolida a configuração na pasta da aplicação. Mantém a
            # cópia antiga dos Downloads como origem única de migração.
            try:
                shutil.copy2(_downloads_config, CONFIG_PATH)
            except Exception:
                CONFIG_PATH = _downloads_config
LEGACY_CONFIG_PATH = os.path.join(APP_DIR, "kraken_config.json")

# ---- Tipografia por widget/card ----
LEGACY_CARD_FONT_DEFAULTS = {'cooling': {'title': 13,
             'label': 11,
             'value': 12,
             'summary': 6,
             'secondary': 6,
             'selector_label': 8,
             'selector': 8,
             'button': 7,
             'preview': 8,
             'icon': 14},
 'cpu': {'title': 13,
         'label': 11,
         'value': 12,
         'summary': 6,
         'secondary': 6,
         'core_label': 9,
         'core_clock': 12,
         'button': 7,
         'icon': 14},
 'memory': {'title': 13, 'label': 11, 'value': 12, 'summary': 6, 'secondary': 6, 'button': 7, 'icon': 14},
 'gpu': {'title': 13, 'label': 11, 'value': 12, 'summary': 6, 'secondary': 6, 'button': 7, 'icon': 14}}
LEGACY_CARD_FONT_PRESETS = {'normal': {'cooling': {'title': 13,
                        'label': 11,
                        'value': 12,
                        'summary': 6,
                        'secondary': 6,
                        'selector_label': 8,
                        'selector': 8,
                        'button': 7,
                        'preview': 8,
                        'icon': 14},
            'cpu': {'title': 13,
                    'label': 11,
                    'value': 12,
                    'summary': 6,
                    'secondary': 6,
                    'core_label': 9,
                    'core_clock': 12,
                    'button': 7,
                    'icon': 14},
            'memory': {'title': 13, 'label': 11, 'value': 12, 'summary': 6, 'secondary': 6, 'button': 7, 'icon': 14},
            'gpu': {'title': 13, 'label': 11, 'value': 12, 'summary': 6, 'secondary': 6, 'button': 7, 'icon': 14}},
 'compact': {'cooling': {'title': 12,
                         'label': 9,
                         'value': 11,
                         'summary': 7,
                         'secondary': 7,
                         'selector_label': 7,
                         'selector': 7,
                         'button': 7,
                         'preview': 7,
                         'icon': 12},
             'cpu': {'title': 12,
                     'label': 9,
                     'value': 11,
                     'summary': 7,
                     'secondary': 7,
                     'core_label': 7,
                     'core_clock': 11,
                     'button': 7,
                     'icon': 12},
             'memory': {'title': 12, 'label': 9, 'value': 11, 'summary': 7, 'secondary': 7, 'button': 7, 'icon': 12},
             'gpu': {'title': 12, 'label': 9, 'value': 11, 'summary': 7, 'secondary': 7, 'button': 7, 'icon': 12}},
 'large': {'cooling': {'title': 15,
                       'label': 13,
                       'value': 14,
                       'summary': 7,
                       'secondary': 7,
                       'selector_label': 10,
                       'selector': 10,
                       'button': 8,
                       'preview': 10,
                       'icon': 16},
           'cpu': {'title': 15,
                   'label': 13,
                   'value': 14,
                   'summary': 7,
                   'secondary': 7,
                   'core_label': 11,
                   'core_clock': 14,
                   'button': 8,
                   'icon': 16},
           'memory': {'title': 15, 'label': 13, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 8, 'icon': 16},
           'gpu': {'title': 15, 'label': 13, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 8, 'icon': 16}}}
CARD_FONT_DEFAULTS = {'cooling': {'title': 15,
             'label': 12,
             'value': 14,
             'summary': 7,
             'secondary': 7,
             'selector_label': 9,
             'selector': 9,
             'button': 9,
             'preview': 9,
             'icon': 16},
 'cpu': {'title': 15,
         'label': 12,
         'value': 14,
         'summary': 7,
         'secondary': 7,
         'core_label': 10,
         'core_clock': 13,
         'button': 9,
         'icon': 16},
 'memory': {'title': 15, 'label': 12, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 9, 'icon': 16},
 'gpu': {'title': 15, 'label': 12, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 9, 'icon': 16}}
CARD_FONT_PRESETS = {'normal': {'cooling': {'title': 15,
                        'label': 12,
                        'value': 14,
                        'summary': 7,
                        'secondary': 7,
                        'selector_label': 9,
                        'selector': 9,
                        'button': 9,
                        'preview': 9,
                        'icon': 16},
            'cpu': {'title': 15,
                    'label': 12,
                    'value': 14,
                    'summary': 7,
                    'secondary': 7,
                    'core_label': 10,
                    'core_clock': 13,
                    'button': 9,
                    'icon': 16},
            'memory': {'title': 15, 'label': 12, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 9, 'icon': 16},
            'gpu': {'title': 15, 'label': 12, 'value': 14, 'summary': 7, 'secondary': 7, 'button': 9, 'icon': 16}},
 'compact': {'cooling': {'title': 12,
                         'label': 9,
                         'value': 11,
                         'summary': 7,
                         'secondary': 7,
                         'selector_label': 7,
                         'selector': 7,
                         'button': 7,
                         'preview': 7,
                         'icon': 12},
             'cpu': {'title': 12,
                     'label': 9,
                     'value': 11,
                     'summary': 7,
                     'secondary': 7,
                     'core_label': 7,
                     'core_clock': 11,
                     'button': 7,
                     'icon': 12},
             'memory': {'title': 12, 'label': 9, 'value': 11, 'summary': 7, 'secondary': 7, 'button': 7, 'icon': 12},
             'gpu': {'title': 12, 'label': 9, 'value': 11, 'summary': 7, 'secondary': 7, 'button': 7, 'icon': 12}},
 'large': {'cooling': {'title': 17,
                       'label': 15,
                       'value': 16,
                       'summary': 8,
                       'secondary': 8,
                       'selector_label': 12,
                       'selector': 12,
                       'button': 9,
                       'preview': 12,
                       'icon': 18},
           'cpu': {'title': 17,
                   'label': 15,
                   'value': 16,
                   'summary': 8,
                   'secondary': 8,
                   'core_label': 13,
                   'core_clock': 16,
                   'button': 9,
                   'icon': 18},
           'memory': {'title': 17, 'label': 15, 'value': 16, 'summary': 8, 'secondary': 8, 'button': 9, 'icon': 18},
           'gpu': {'title': 17, 'label': 15, 'value': 16, 'summary': 8, 'secondary': 8, 'button': 9, 'icon': 18}}}
CARD_FONT_FIELDS = {
    "cooling":["title","label","value","summary","secondary","selector_label","selector","button","preview","icon"],
    "cpu":["title","label","value","summary","secondary","core_label","core_clock","button","icon"],
    "memory":["title","label","value","summary","secondary","button","icon"],
    "gpu":["title","label","value","summary","secondary","button","icon"],
}
def _copy_card_fonts(source):
    return {card:dict(cfg) for card,cfg in source.items()}
def _merge_card_fonts(existing):
    merged=_copy_card_fonts(CARD_FONT_DEFAULTS)
    for card,vals in (existing or {}).items():
        card=str(card)
        base="gpu" if re.fullmatch(r"gpu[2-9]", card) else card
        if base not in merged or not isinstance(vals,dict):
            continue
        if card not in merged:
            merged[card]=dict(merged[base])
        for key in merged[card]:
            if key in vals:
                try: merged[card][key]=max(7,min(36,int(vals[key])))
                except Exception: pass
    return merged

METRIC_VISIBILITY_DEFAULTS = {
    "cooling": {
        "expanded": {"pump": True, "fan": True, "liquid": True, "cpu_fan": True},
        "collapsed": {"pump": True, "fan": True, "liquid": True, "cpu_fan": True},
    },
    "cpu": {
        "expanded": {"temp": True, "power": True, "core_summary": True, "core_entries": True},
        "collapsed": {"temp": True, "usage": True, "clock_avg": True, "power": True},
    },
    "gpu": {
        "expanded": {"temp": True, "hotspot": True, "usage": True, "vram_usage": True,
                      "vram_temp": True, "vram_clock": True, "clock": True, "power": True,
                      "vram_shared": True, "vram_dedicated": True},
        "collapsed": {"temp": True, "hotspot": True, "usage": True, "vram_usage": True,
                       "vram_temp": True, "vram_clock": True, "clock": True, "power": True,
                       "vram_shared": True, "vram_dedicated": True},
    },
    "memory": {
        "expanded": {"ram_usage": True, "dimm_temps": True},
        "collapsed": {"ram_usage": True, "dimm_temps": True, "ram_power": True},
    },
}

CARD_METRIC_OPTIONS = {
    "cooling": {
        "expanded": [("pump", "metric_pump"), ("fan", "metric_fan"), ("liquid", "metric_liquid"), ("cpu_fan", "metric_cpu_fan")],
        "collapsed": [("pump", "metric_pump"), ("fan", "metric_fan"), ("liquid", "metric_liquid"), ("cpu_fan", "metric_cpu_fan")],
    },
    "cpu": {
        "expanded": [("temp", "metric_cpu_temp"), ("power", "metric_cpu_power"), ("core_summary", "metric_core_summary"), ("core_entries", "metric_core_details")],
        "collapsed": [("temp", "metric_cpu_temp"), ("usage", "metric_cpu_usage"), ("clock_avg", "metric_cpu_clock"), ("power", "metric_cpu_power")],
    },
    "gpu": {
        "expanded": [("temp", "metric_gpu_temp"), ("hotspot", "metric_gpu_hotspot"), ("usage", "metric_gpu_usage"),
                     ("vram_usage", "metric_vram_usage"), ("vram_temp", "metric_vram_temp"),
                     ("vram_shared", "metric_vram_shared"), ("vram_dedicated", "metric_vram_dedicated"),
                     ("vram_clock", "metric_vram_clock"), ("clock", "metric_gpu_clock"), ("power", "metric_gpu_power")],
        "collapsed": [("temp", "metric_gpu_temp"), ("hotspot", "metric_gpu_hotspot"), ("usage", "metric_gpu_usage"),
                      ("vram_usage", "metric_vram_usage"), ("vram_temp", "metric_vram_temp"),
                      ("vram_shared", "metric_vram_shared"), ("vram_dedicated", "metric_vram_dedicated"),
                      ("vram_clock", "metric_vram_clock"), ("clock", "metric_gpu_clock"), ("power", "metric_gpu_power")],
    },
    "memory": {
        "expanded": [("ram_usage", "metric_ram_usage"), ("dimm_temps", "metric_dimm_temps")],
        "collapsed": [("ram_usage", "metric_ram_usage"), ("dimm_temps", "metric_dimm_temps"), ("ram_power", "metric_ram_power")],
    },
}

def _merge_metric_visibility(existing):
    """Merge saved per-card metric switches safely, ignoring malformed entries."""
    merged = copy.deepcopy(METRIC_VISIBILITY_DEFAULTS)
    if not isinstance(existing, dict):
        return merged
    for card, views in existing.items():
        if card not in merged or not isinstance(views, dict):
            continue
        for view, metrics in views.items():
            if view not in merged[card] or not isinstance(metrics, dict):
                continue
            for metric, visible in metrics.items():
                if metric in merged[card][view] and isinstance(visible, bool):
                    merged[card][view][metric] = visible
    return merged


def metric_is_visible(config, card, view, metric):
    try:
        visibility = config.get("ui", {}).get("metric_visibility", {})
        card_config = visibility.get(card, {}) if isinstance(visibility, dict) else {}
        view_config = card_config.get(view, {}) if isinstance(card_config, dict) else {}
        if isinstance(view_config, dict) and isinstance(view_config.get(metric), bool):
            return view_config[metric]
    except Exception:
        pass
    return bool(METRIC_VISIBILITY_DEFAULTS.get(card, {}).get(view, {}).get(metric, True))


def core_entry_members(entries):
    """Flatten displayed core rows into physical/logical source cores for weighted summaries."""
    members = []
    seen = set()
    for item in entries or []:
        sources = item.get("members") if isinstance(item, dict) else None
        if not sources:
            sources = [item]
        for member in sources:
            if not isinstance(member, dict):
                continue
            key = str(member.get("key", ""))
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            members.append(member)
    return members


DEFAULT_CONFIG = {
    "config_format_version": CONFIG_FORMAT_VERSION,
    "fan_curve": [[20, 30], [25, 45], [30, 60], [35, 75], [40, 88], [45, 96], [50, 100]],
    "pump_speed": 100,
    "pump_max_rpm": 3200,
    "fan_max_rpm": 2000,
    "led_mode": "spectrum-wave",
    "led_speed": "faster",
    "led_channel": "sync",
    "led_direction": "forward",
    "led_colors": ["#ff2d95", "#7a5cff", "#00d4ff"],
    "refresh_seconds": 2,
    "temperature_unit": "celsius",
    "thresholds": {
        "liquid_warn": 45, "liquid_crit": 50,
        "cpu_warn": 85, "cpu_crit": 95,
        "ram_warn": 55, "ram_crit": 65,
        "gpu_warn": 80, "gpu_crit": 90,
        "hotspot_warn": 90, "hotspot_crit": 105,
        "vram_warn": 85, "vram_crit": 95,
        "ram_usage_warn": 80, "ram_usage_crit": 95,
        "gpu_usage_warn": 80, "gpu_usage_crit": 95,
        "vram_usage_warn": 80, "vram_usage_crit": 95
    },
    "theme": {
        "bg": BG, "card_bg": CARD_BG, "text": TEXT,
        "muted": MUTED, "good": GOOD, "warn": WARN,
        "crit": CRIT, "accent": ACCENT, "palette_version": 2
    },
    "component_names": {"cpu": "", "gpu": "", "memory": "", "dimms": {}},
    "cooling": {"mode": "auto", "name": ""},
    "ui": {"scale": 100, "layout": "2x2", "general_preset": "normal", "tour_completed": False, "setup_completed": False, "hidden_gpus": [], "hidden_cards": [], "custom_cards": [], "tray_enabled": True, "tray_temperature": True, "notify_critical": True, "customized_cards": {}, "collapsed": {"cooling": False, "cpu": False, "memory": False, "gpu": False, "network": False, "disk_c": False}, "card_order": [], "card_columns": {}, "card_fonts": _copy_card_fonts(CARD_FONT_DEFAULTS), "metric_visibility": copy.deepcopy(METRIC_VISIBILITY_DEFAULTS), "font_defaults_version": 6, "schema_version": UI_CONFIG_SCHEMA_VERSION, "layout_schema_version": UI_LAYOUT_SCHEMA_VERSION},
    "cpu_view": "auto",
    "language": "auto",
    "start_with_windows": True,
    "background": {"mode": "theme", "path": "", "preset": "dark_tech", "background_opacity": 80, "card_transparency": 70},
    "backup_retention": 1,
    "update": {"manifest_url": "", "channel": "beta"},
    "kraken_control": {
        "auto_apply": True,
        "fan_mode": "curve"
    },
    "debug": {
        "enabled": False,
        "cooling": "kraken",
        "cpu_preset": "ryzen_7_5800x",
        "custom_p_cores": 8,
        "custom_e_cores": 16,
        "custom_standard_cores": 8,
        "core_view": "auto",
        "gpu_load": 65,
        "ram_modules": 2,
        "ram_usage_pct": 45,
        "extra_colors": ["#ff2d95", "#7a5cff", "#00d4ff"]
    }
}

# Limites de cores por efeito, alinhados com os modos do driver Kraken X2.
# O preview pode ser mais livre, mas os comandos reais são normalizados antes
# de serem enviados ao liquidctl.
LED_COLOR_LIMITS = {
    "off": (0, 0), "fixed": (1, 1), "super-fixed": (1, 9),
    "fading": (2, 8), "spectrum-wave": (0, 0), "super-wave": (1, 8),
    "marquee-3": (1, 1), "marquee-4": (1, 1), "marquee-5": (1, 1), "marquee-6": (1, 1),
    "covering-marquee": (1, 8), "alternating": (2, 2), "moving-alternating": (2, 2),
    "breathing": (1, 8), "super-breathing": (1, 9), "pulse": (1, 8),
    "tai-chi": (2, 2), "water-cooler": (0, 0), "loading": (1, 1), "wings": (1, 1),
}

LED_DIRECTION_MODES = frozenset((
    "spectrum-wave", "super-wave", "marquee-3", "marquee-4",
    "marquee-5", "marquee-6", "covering-marquee", "moving-alternating"
))

def led_direction_supported(mode):
    return str(mode or "").lower() in LED_DIRECTION_MODES

def led_color_limits(mode):
    return LED_COLOR_LIMITS.get(str(mode or "off").lower(), (0, 0))

def led_colors_supported(mode):
    return led_color_limits(mode)[1] > 0

# Os valores de "speed"/"direction" têm de ser enviados ao liquidctl em
# inglês (slowest/slower/normal/faster/fastest, forward/backward), mas os
# menus mostram-nos em português. Estes dicionários fazem a tradução nos
# dois sentidos sem mexer no valor real guardado na configuração.
SPEED_LABELS = {
    "en": {"slowest":"Very slow","slower":"Slow","normal":"Normal","faster":"Fast","fastest":"Very fast"},
    "pt": {"slowest":"Muito lenta","slower":"Lenta","normal":"Normal","faster":"Rápida","fastest":"Muito rápida"},
    "fr": {"slowest":"Très lente","slower":"Lente","normal":"Normale","faster":"Rapide","fastest":"Très rapide"},
    "de": {"slowest":"Sehr langsam","slower":"Langsam","normal":"Normal","faster":"Schnell","fastest":"Sehr schnell"},
    "es": {"slowest":"Muy lenta","slower":"Lenta","normal":"Normal","faster":"Rápida","fastest":"Muy rápida"},
}
LED_SPEED_MODES = frozenset(set(LED_COLOR_LIMITS) - {"off", "fixed", "super-fixed"})
LED_SPEED_VALUES = frozenset(("slowest", "slower", "normal", "faster", "fastest"))

def led_speed_supported(mode):
    return str(mode or "off").lower() in LED_SPEED_MODES

DIRECTION_LABELS = {
    "en": {"forward":"Forward","backward":"Reverse"},
    "pt": {"forward":"Para a frente","backward":"Invertida"},
    "fr": {"forward":"Vers l’avant","backward":"Inversée"},
    "de": {"forward":"Vorwärts","backward":"Rückwärts"},
    "es": {"forward":"Hacia delante","backward":"Invertida"},
}

def get_speed_labels(config):
    return SPEED_LABELS.get(config.get("_ui_language") or "en", SPEED_LABELS["en"])

def get_direction_labels(config):
    return DIRECTION_LABELS.get(config.get("_ui_language") or "en", DIRECTION_LABELS["en"])


def _deep_merge(base, extra):
    result = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result

def _trim_config_backups(directory, keep=1):
    """Mantém apenas as cópias de configuração mais recentes."""
    try:
        keep = max(1, min(10, int(keep)))
        backups = [
            os.path.join(directory, name)
            for name in os.listdir(directory)
            if name.startswith("nexus_config.backup-") and name.endswith(".json")
            and os.path.isfile(os.path.join(directory, name))
        ]
        backups.sort(key=lambda item: os.path.getmtime(item), reverse=True)
        for old_path in backups[keep:]:
            try:
                os.remove(old_path)
            except OSError as exc:
                _write_runtime_log(f"Remover backup de config antigo {old_path}", exc)
    except Exception as exc:
        _write_runtime_log("Limpar backups de configuração", exc)


def _backup_config_file(path, keep=1):
    """Cria uma cópia de segurança antes de migrar uma configuração antiga."""
    try:
        if not path or not os.path.isfile(path):
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = os.path.join(os.path.dirname(path), f"nexus_config.backup-{stamp}.json")
        # Evita sobrescrever uma cópia criada no mesmo segundo.
        counter = 1
        original = backup
        while os.path.exists(backup):
            backup = original[:-5] + f"-{counter}.json"
            counter += 1
        shutil.copy2(path, backup)
        _trim_config_backups(os.path.dirname(path), keep)
        return backup
    except Exception:
        return None



def load_config():
    """Lê a configuração e migra versões sem apagar as preferências do utilizador."""
    try:
        source = CONFIG_PATH if os.path.exists(CONFIG_PATH) else (LEGACY_CONFIG_PATH if os.path.exists(LEGACY_CONFIG_PATH) else None)
        data = {}
        if source:
            with open(source, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}

        raw_ui = data.get("ui") if isinstance(data.get("ui"), dict) else {}
        def _as_int(v, default=0):
            try: return int(v)
            except Exception: return default
        stored_ui_version = _as_int(raw_ui.get("schema_version"), 0)
        stored_layout_version = _as_int(raw_ui.get("layout_schema_version"), 0)
        stored_format_version = _as_int(data.get("config_format_version"), 0)
        migration_needed = bool(source and (
            stored_ui_version < UI_CONFIG_SCHEMA_VERSION or
            stored_layout_version < UI_LAYOUT_SCHEMA_VERSION or
            stored_format_version < CONFIG_FORMAT_VERSION
        ))

        if migration_needed:
            backup_path = _backup_config_file(source, data.get("backup_retention", 1))
        else:
            backup_path = None

        # Merge all user settings over current defaults; never discard entire UI.
        merged = _deep_merge(DEFAULT_CONFIG, data)

        # Beta 4: paleta "dark glass". Só substitui valores que ainda sejam os
        # defaults antigos; cores escolhidas manualmente ficam intactas.
        previous_theme = data.get("theme") if isinstance(data.get("theme"), dict) else {}
        merged["theme"] = _deep_merge(DEFAULT_CONFIG.get("theme", {}), previous_theme)
        if _as_int(previous_theme.get("palette_version"), 0) < 2:
            for key, legacy_value in LEGACY_THEME.items():
                if str(previous_theme.get(key, "")).strip().lower() == legacy_value:
                    merged["theme"][key] = DEFAULT_CONFIG["theme"][key]
            merged["theme"]["palette_version"] = 2

        # Limites antigos demasiado agressivos (líquido aos 35 °C, CPU aos 75 °C).
        # Só migra valores que ainda sejam exatamente os defaults de então.
        raw_thresholds = data.get("thresholds") if isinstance(data.get("thresholds"), dict) else {}
        legacy_thresholds = {
            "liquid_warn": 35, "liquid_crit": 42,
            "cpu_warn": 75, "cpu_crit": 90,
            "gpu_warn": 75, "hotspot_crit": 100,
            "vram_warn": 80,
        }
        for key, old_value in legacy_thresholds.items():
            if raw_thresholds.get(key) == old_value:
                merged.setdefault("thresholds", {})[key] = DEFAULT_CONFIG["thresholds"][key]
        raw_card_fonts = raw_ui.get("card_fonts") if isinstance(raw_ui.get("card_fonts"), dict) else {}
        ui = _deep_merge(DEFAULT_CONFIG.get("ui", {}), raw_ui)
        ui.pop("fonts", None)
        ui["card_fonts"] = _merge_card_fonts(raw_card_fonts)
        ui["metric_visibility"] = _merge_metric_visibility(raw_ui.get("metric_visibility"))

        customized = raw_ui.get("customized_cards") if isinstance(raw_ui.get("customized_cards"), dict) else {}
        customized = {str(k): bool(v) for k,v in customized.items()
                      if str(k) in CARD_FONT_FIELDS or re.fullmatch(r"gpu[2-9]", str(k))}
        has_custom = any(customized.values())
        old_preset = str(raw_ui.get("general_preset", "normal"))

        # The former Large preset becomes the new Normal. Keep explicit custom
        # cards untouched; translate preset-based configurations to the new scale.
        if stored_ui_version < UI_CONFIG_SCHEMA_VERSION:
            if has_custom or old_preset == "custom":
                # Infer custom cards when migrating a config that used the old custom flag.
                if not has_custom:
                    for card in CARD_FONT_FIELDS:
                        cur = ui["card_fonts"].get(card, {})
                        legacy = LEGACY_CARD_FONT_DEFAULTS.get(card, {})
                        if any(int(cur.get(k, -999)) != int(legacy.get(k, -998)) for k in CARD_FONT_FIELDS[card]):
                            customized[card] = True
                has_custom = any(customized.values())
                ui["general_preset"] = "custom" if has_custom else "normal"
            elif old_preset == "compact":
                ui["card_fonts"] = _copy_card_fonts(CARD_FONT_PRESETS["compact"])
                ui["general_preset"] = "compact"
            else:
                ui["card_fonts"] = _copy_card_fonts(CARD_FONT_PRESETS["normal"])
                ui["general_preset"] = "normal"
        else:
            if has_custom:
                ui["general_preset"] = "custom"
            elif ui.get("general_preset") not in ("normal", "compact", "large"):
                ui["general_preset"] = "normal"

        ui["customized_cards"] = customized
        ui["font_defaults_version"] = 7
        ui["schema_version"] = UI_CONFIG_SCHEMA_VERSION
        ui["layout_schema_version"] = UI_LAYOUT_SCHEMA_VERSION
        if stored_format_version < 4:
            # R21: por omissão, arranque com o Windows + bandeja + temperatura + avisos.
            ui["tray_enabled"] = True
            ui["tray_temperature"] = True
            ui["notify_critical"] = True
            merged["start_with_windows"] = True
        merged["ui"] = ui
        merged["config_format_version"] = CONFIG_FORMAT_VERSION
        merged["backup_retention"] = max(1, min(10, _as_int(data.get("backup_retention", 1), 1)))
        raw_background = data.get("background") if isinstance(data.get("background"), dict) else {}
        background = _deep_merge(DEFAULT_CONFIG["background"], raw_background)
        if "background_opacity" not in raw_background:
            # Older builds stored image transparency (0 = image visible); the
            # new setting stores opacity (100 = image fully visible).
            old_transparency = max(0, min(100, _as_int(raw_background.get("opacity", 20), 20)))
            background["background_opacity"] = 100 - old_transparency
        background["background_opacity"] = max(0, min(100, _as_int(background.get("background_opacity", 80), 80)))
        if stored_ui_version < 12 and _as_int(raw_background.get("card_transparency", 20), 20) == 20:
            # 20% blended too subtly to read as a wallpaper behind the cards.
            background["card_transparency"] = 70
        background["card_transparency"] = max(0, min(80, _as_int(background.get("card_transparency", 70), 70)))
        background.pop("opacity", None)
        merged["background"] = background
        if migration_needed:
            merged["_config_migration"] = {
                "from_ui": stored_ui_version, "to_ui": UI_CONFIG_SCHEMA_VERSION,
                "from_layout": stored_layout_version, "to_layout": UI_LAYOUT_SCHEMA_VERSION,
                "from_format": stored_format_version, "to_format": CONFIG_FORMAT_VERSION,
                "backup": backup_path or "", "ui_reset": False
            }

        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2, ensure_ascii=False)
        merged.setdefault("component_names", {}).setdefault("dimms", {})
        return merged
    except Exception:
        fallback = _deep_merge(DEFAULT_CONFIG, {})
        fallback["ui"]["card_fonts"] = _copy_card_fonts(CARD_FONT_DEFAULTS)
        fallback["ui"]["customized_cards"] = {}
        fallback["ui"]["general_preset"] = "normal"
        fallback["ui"]["schema_version"] = UI_CONFIG_SCHEMA_VERSION
        fallback["ui"]["layout_schema_version"] = UI_LAYOUT_SCHEMA_VERSION
        fallback["config_format_version"] = CONFIG_FORMAT_VERSION
        return fallback



def apply_theme(theme):
    global BG, CARD_BG, TEXT, MUTED, GOOD, WARN, CRIT, ACCENT
    BG = theme.get("bg", BG)
    CARD_BG = theme.get("card_bg", CARD_BG)
    TEXT = theme.get("text", TEXT)
    MUTED = theme.get("muted", MUTED)
    GOOD = theme.get("good", GOOD)
    WARN = theme.get("warn", WARN)
    CRIT = theme.get("crit", CRIT)
    ACCENT = theme.get("accent", ACCENT)


def led_mode_label(mode):
    """'spectrum-wave' -> 'Spectrum Wave' (o comando do liquidctl continua a usar o nome técnico)."""
    return str(mode or "off").replace("-", " ").strip().title()


def led_mode_from_label(label):
    """'Spectrum Wave' -> 'spectrum-wave'."""
    return str(label or "off").strip().lower().replace(" ", "-")







# --- Interface localization and background helpers ---
TRANSLATIONS = {
    "en": {
        "title": "System Monitor", "settings": "Settings", "components": "Components",
        "cooling": "Cooling", "memory": "Memory", "cpu_temp": "CPU Temperature",
        "cpu_power": "CPU Power", "gpu_temp": "GPU Die Temperature", "gpu_hotspot": "GPU Hotspot",
        "gpu_usage": "GPU Usage", "gpu_clock": "GPU Clock", "vram_usage": "VRAM Usage",
        "vram_clock": "VRAM Clock", "gpu_power": "GPU Total Board Power", "air_cooler": "Air Cooler",
        "cpu_fan": "CPU Fan", "liquid_temp": "Liquid Temperature", "pump": "Pump", "fan": "Fan",
        "settings_saved": "Save", "cancel": "Cancel", "auto": "Auto", "background": "Background",
        "custom_background": "Custom image", "language": "Language",
        "lighting_mode": "Lighting mode", "lighting_zone": "Zone selector", "lighting_both": "Both",
        "lighting_ring": "LED Ring", "lighting_logo": "NZXT Logo", "lighting_speed": "Speed",
        "lighting_direction": "Direction", "lighting_colors": "Colors"
    },
    "pt": {
        "title": "Monitor de Sistema", "settings": "Definições", "components": "Componentes",
        "cooling": "Refrigeração", "memory": "Memória", "cpu_temp": "Temperatura do CPU",
        "cpu_power": "Potência do CPU", "gpu_temp": "Temperatura GPU", "gpu_hotspot": "Hotspot GPU",
        "gpu_usage": "Utilização GPU", "gpu_clock": "Clock GPU", "vram_usage": "Utilização VRAM",
        "vram_clock": "Clock VRAM", "gpu_power": "Potência Total da GPU", "air_cooler": "Cooler a ar",
        "cpu_fan": "Ventoinha CPU", "liquid_temp": "Temperatura do líquido", "pump": "Bomba", "fan": "Ventoinha",
        "settings_saved": "Guardar", "cancel": "Cancelar", "auto": "Automático", "background": "Fundo",
        "custom_background": "Imagem personalizada", "language": "Idioma",
        "lighting_mode": "Modo de iluminação", "lighting_zone": "Seletor de zona", "lighting_both": "Ambos",
        "lighting_ring": "Anel de LEDs", "lighting_logo": "Logótipo NZXT", "lighting_speed": "Velocidade",
        "lighting_direction": "Direção", "lighting_colors": "Cores"
    },
    "fr": {
        "title": "Moniteur système", "settings": "Paramètres", "components": "Composants",
        "cooling": "Refroidissement", "memory": "Mémoire", "cpu_temp": "Température CPU",
        "cpu_power": "Puissance CPU", "gpu_temp": "Température GPU", "gpu_hotspot": "Hotspot GPU",
        "gpu_usage": "Utilisation GPU", "gpu_clock": "Fréquence GPU", "vram_usage": "Utilisation VRAM",
        "vram_clock": "Fréquence VRAM", "gpu_power": "Puissance totale GPU", "air_cooler": "Ventirad",
        "cpu_fan": "Ventilateur CPU", "liquid_temp": "Température liquide", "pump": "Pompe", "fan": "Ventilateur",
        "settings_saved": "Enregistrer", "cancel": "Annuler", "auto": "Automatique", "background": "Arrière-plan",
        "custom_background": "Image personnalisée", "language": "Langue",
        "lighting_mode": "Mode d’éclairage", "lighting_zone": "Sélecteur de zone", "lighting_both": "Les deux",
        "lighting_ring": "Anneau de LED", "lighting_logo": "Logo NZXT", "lighting_speed": "Vitesse",
        "lighting_direction": "Direction", "lighting_colors": "Couleurs"
    },
    "de": {
        "title": "Systemmonitor", "settings": "Einstellungen", "components": "Komponenten",
        "cooling": "Kühlung", "memory": "Speicher", "cpu_temp": "CPU-Temperatur",
        "cpu_power": "CPU-Leistung", "gpu_temp": "GPU-Temperatur", "gpu_hotspot": "GPU-Hotspot",
        "gpu_usage": "GPU-Auslastung", "gpu_clock": "GPU-Takt", "vram_usage": "VRAM-Auslastung",
        "vram_clock": "VRAM-Takt", "gpu_power": "GPU-Gesamtleistung", "air_cooler": "Luftkühler",
        "cpu_fan": "CPU-Lüfter", "liquid_temp": "Flüssigkeitstemperatur", "pump": "Pumpe", "fan": "Lüfter",
        "settings_saved": "Speichern", "cancel": "Abbrechen", "auto": "Automatisch", "background": "Hintergrund",
        "custom_background": "Eigenes Bild", "language": "Sprache",
        "lighting_mode": "Beleuchtungsmodus", "lighting_zone": "Zonenauswahl", "lighting_both": "Beide",
        "lighting_ring": "LED-Ring", "lighting_logo": "NZXT Logo", "lighting_speed": "Geschwindigkeit",
        "lighting_direction": "Richtung", "lighting_colors": "Farben"
    },
    "es": {
        "title": "Monitor del sistema", "settings": "Configuración", "components": "Componentes",
        "cooling": "Refrigeración", "memory": "Memoria", "cpu_temp": "Temperatura CPU",
        "cpu_power": "Potencia CPU", "gpu_temp": "Temperatura GPU", "gpu_hotspot": "Hotspot GPU",
        "gpu_usage": "Uso GPU", "gpu_clock": "Frecuencia GPU", "vram_usage": "Uso VRAM",
        "vram_clock": "Frecuencia VRAM", "gpu_power": "Potencia total GPU", "air_cooler": "Refrigeración por aire",
        "cpu_fan": "Ventilador CPU", "liquid_temp": "Temperatura líquida", "pump": "Bomba", "fan": "Ventilador",
        "settings_saved": "Guardar", "cancel": "Cancelar", "auto": "Automático", "background": "Fondo",
        "custom_background": "Imagen personalizada", "language": "Idioma",
        "lighting_mode": "Modo de iluminación", "lighting_zone": "Selector de zona", "lighting_both": "Ambos",
        "lighting_ring": "Anillo de LED", "lighting_logo": "Logotipo NZXT", "lighting_speed": "Velocidad",
        "lighting_direction": "Dirección", "lighting_colors": "Colores"
    }
}

def detect_ui_language(config):
    requested = config.get("language", "auto")
    if requested in TRANSLATIONS:
        return requested
    try:
        if sys.platform == "win32":
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)):
                code = buf.value.lower().split("-")[0]
                if code in TRANSLATIONS:
                    return code
        lang = (locale.getlocale()[0] or "").lower().split("_")[0]
        return lang if lang in TRANSLATIONS else "en"
    except Exception:
        return "en"

EXTRA_TRANSLATIONS = {
    "en": {"card_config":"Card settings","card_settings_help":"These sizes affect only this card and apply immediately.","card_title_size":"Card title","card_label_size":"Labels","card_value_size":"Values","card_summary_size":"Summary","card_secondary_size":"Secondary text","card_selector_label_size":"Selector labels","card_selector_size":"Selectors","card_button_size":"Buttons","card_preview_size":"Preview text","card_core_label_size":"P/E-Core labels","card_core_clock_size":"Core clock","card_icon_size":"Icons","reset_default":"Restore defaults","apply":"Apply","close":"Close","interface_tab":"Interface","appearance_tab":"Appearance","thresholds_tab":"Temperatures","size_layout":"Size and layout","general_preset_label":"General preset","general_preset":"Card size preset","preset_help":"The preset applies to all cards. Individual cards can be adjusted with their gear button.","normal":"Normal","compact":"Compact","large":"Large","custom":"Custom","interface_scale":"Interface scale","layout_label":"Layout","layout_single":"Single column","layout_2x2":"2 × 2","names_custom":"Custom names","cooling_name":"Cooling (Kraken)","names_hint":"Leave empty to use automatic detection.","debug_sim":"Hardware-free simulation","debug_enable":"Enable DEBUG","debug_cooling":"Cooling","debug_cpu_preset":"CPU preset","debug_core_view":"Core view","custom_p":"Custom P-Cores","custom_e":"Custom E-Cores","custom_cores":"Custom cores","ram_modules":"RAM modules","ram_usage":"RAM usage %","debug_gpu_real":"GPU remains real: only CPU/RAM/cooling are simulated.","language_bg":"Language and background","theme_colors":"Interface colours","thermal_thresholds":"Thermal thresholds","browse":"Browse","starting":"Starting…","splash_loading":"Preparing system monitor","detecting_hardware":"Detecting hardware…","installing_liquidctl":"Preparing liquidctl…","liquidctl_folder":"Creating the local dependency folder and installing liquidctl.","debug_active":"DEBUG mode active","no_real_hardware_commands":"No commands are sent to real hardware.","check_hwinfo":"Checking HWiNFO64…","check_cooling":"Detecting cooling…","only_download_liquidctl":"liquidctl is downloaded only when a Kraken/NZXT device is detected.","kraken_ready":"Kraken ready","kraken_config":"Applying Kraken configuration…","pump_fan_lighting":"Pump, fan curve and lighting.","generic_cooling":"Air Cooler / generic monitor","no_kraken":"No Kraken detected; liquidctl is not required.","kraken_no_control":"Kraken detected, but without control","system_monitor_start":"Starting System Monitoring…","limited_start":"Startup completed with limitations","fan_curve":"Fan Curve","fan_curve_help":"Temperature above · target speed below. Add, remove or edit points.","point":"Point","temperature":"Temperature","speed_percent":"Speed %","add_point":"Add point","remove_point":"Remove point","restore_preset":"Restore preset","points_sorted":"Points are automatically sorted by temperature.","need_two_points":"At least two points are required.","save_curve":"Save curve","curve_applied":"Fan curve applied to Kraken.","fan_curve_error":"Fan Curve","colors":"Colors","color_singular":"colour","colors_for_effect":"Effect colours","colors_allowed":"colours allowed","no_custom_colors":"This mode does not use custom colours.","fixed":"Fixed","curve":"Curve","lighting_error":"Kraken Lighting","kraken_error":"Kraken","ram_usage_label":"RAM Usage","liquid_notice":"Liquid warning","liquid_critical":"Liquid critical","cpu_notice":"CPU warning","cpu_critical":"CPU critical","ram_notice":"RAM warning","ram_critical":"RAM critical","gpu_notice":"GPU warning","gpu_critical":"GPU critical","hotspot_notice":"Hotspot warning","hotspot_critical":"Hotspot critical","vram_notice":"VRAM warning","vram_critical":"VRAM critical","choose_color":"Choose color","theme_bg":"Background","cards":"Widgets","theme_text":"Text","secondary":"Secondary","normal_color":"Normal","warning":"Warning","critical":"Critical","background":"Background","language":"Language","auto":"Automatic","save":"Save","cancel2":"Cancel","saved":"Saved","save_error":"Could not save settings"},
    "pt": {"card_config":"Configuração do widget","card_settings_help":"Estes tamanhos afetam apenas este widget e aplicam-se imediatamente.","card_title_size":"Título do widget","card_label_size":"Rótulos","card_value_size":"Valores","card_summary_size":"Resumo/miniatura","card_secondary_size":"Texto secundário","card_selector_label_size":"Nomes dos seletores","card_selector_size":"Seletores","card_button_size":"Botões","card_preview_size":"Texto da pré-visualização","card_core_label_size":"Rótulos P/E-Cores","card_core_clock_size":"Frequência dos cores","card_icon_size":"Ícones","reset_default":"Restaurar predefinição","apply":"Aplicar","close":"Fechar","interface_tab":"Interface","appearance_tab":"Aparência","thresholds_tab":"Temperaturas","size_layout":"Tamanho e disposição","general_preset_label":"Predefinição geral","general_preset":"Predefinição de tamanho","preset_help":"A predefinição aplica-se a todos os widgets. Podes afinar cada um através do botão de configuração.","normal":"Normal","compact":"Compacta","large":"Grande","custom":"Personalizada","interface_scale":"Escala da interface","layout_label":"Disposição","layout_single":"Uma coluna","layout_2x2":"2 × 2","names_custom":"Nomes personalizados","cooling_name":"Arrefecimento (Kraken)","names_hint":"Deixa vazio para usar a deteção automática.","debug_sim":"Simulação sem hardware real","debug_enable":"Ativar DEBUG","debug_cooling":"Refrigeração","debug_cpu_preset":"Predefinição do CPU","debug_core_view":"Vista dos cores","custom_p":"P-Cores personalizados","custom_e":"E-Cores personalizados","custom_cores":"Núcleos personalizados","ram_modules":"Módulos de RAM","ram_usage":"Utilização RAM %","debug_gpu_real":"A GPU continua real: apenas CPU/RAM/refrigeração são simulados.","language_bg":"Idioma e fundo","theme_colors":"Cores da interface","thermal_thresholds":"Limiares térmicos","browse":"Procurar…","starting":"A iniciar…","splash_loading":"A preparar o monitor de sistema","detecting_hardware":"A detetar hardware…","installing_liquidctl":"A preparar o liquidctl…","liquidctl_folder":"A criar a pasta local de dependências e a instalar o liquidctl.","debug_active":"Modo DEBUG ativo","no_real_hardware_commands":"Nenhum comando é enviado para o hardware real.","check_hwinfo":"A verificar HWiNFO64…","check_cooling":"A detetar refrigeração…","only_download_liquidctl":"O liquidctl só é descarregado quando é detetado um dispositivo Kraken/NZXT.","kraken_ready":"Kraken pronto","kraken_config":"A aplicar configuração do Kraken…","pump_fan_lighting":"Bomba, curva da ventoinha e iluminação.","generic_cooling":"Refrigeração a ar / monitor genérico","no_kraken":"Sem Kraken detetado; o liquidctl não é necessário.","kraken_no_control":"Kraken detetado, mas sem controlo","system_monitor_start":"A iniciar o monitor do sistema…","limited_start":"Arranque concluído com limitações","fan_curve":"Curva da ventoinha","fan_curve_help":"Temperatura em cima · velocidade desejada em baixo. Podes adicionar, remover ou editar pontos.","point":"Ponto","temperature":"Temperatura","speed_percent":"Velocidade %","add_point":"Adicionar ponto","remove_point":"Remover ponto","restore_preset":"Restaurar predefinição","points_sorted":"Os pontos são ordenados automaticamente pela temperatura.","need_two_points":"São necessários pelo menos dois pontos.","save_curve":"Guardar curva","curve_applied":"Curva da ventoinha aplicada ao Kraken.","fan_curve_error":"Curva da ventoinha","colors":"Cores","color_singular":"cor","colors_for_effect":"Cores do efeito","colors_allowed":"cores permitidas","no_custom_colors":"Este modo não utiliza cores personalizadas.","fixed":"Fixa","curve":"Curva","lighting_error":"Iluminação do Kraken","kraken_error":"Kraken","ram_usage_label":"Utilização de RAM","liquid_notice":"Aviso do líquido","liquid_critical":"Líquido crítico","cpu_notice":"Aviso CPU","cpu_critical":"CPU crítico","ram_notice":"Aviso RAM","ram_critical":"RAM crítica","gpu_notice":"Aviso GPU","gpu_critical":"GPU crítico","hotspot_notice":"Aviso hotspot","hotspot_critical":"Hotspot crítico","vram_notice":"Aviso VRAM","vram_critical":"VRAM crítica","choose_color":"Escolher cor","theme_bg":"Fundo","cards":"Widgets","theme_text":"Texto","secondary":"Secundário","normal_color":"Normal","warning":"Aviso","critical":"Crítico","background":"Fundo","language":"Idioma","auto":"Automático","save":"Guardar","cancel2":"Cancelar","saved":"Guardado","save_error":"Não foi possível guardar as definições"},
    "fr": {"card_config":"Configuration du widget","card_settings_help":"Ces tailles concernent uniquement ce widget et s’appliquent immédiatement.","card_title_size":"Titre du widget","card_label_size":"Libellés","card_value_size":"Valeurs","card_summary_size":"Résumé","card_secondary_size":"Texte secondaire","card_selector_label_size":"Libellés des sélecteurs","card_selector_size":"Sélecteurs","card_button_size":"Boutons","card_preview_size":"Texte de l’aperçu","card_core_label_size":"Libellés P/E-Cores","card_core_clock_size":"Fréquence des cœurs","card_icon_size":"Icônes","reset_default":"Restaurer par défaut","apply":"Appliquer","close":"Fermer","interface_tab":"Interface","appearance_tab":"Apparence","thresholds_tab":"Températures","size_layout":"Taille et disposition","general_preset_label":"Préréglage général","general_preset":"Préréglage de taille","preset_help":"Le préréglage s’applique à tous les widgets. Ajustez chaque widget avec son bouton de configuration.","normal":"Normal","compact":"Compact","large":"Grand","custom":"Personnalisé","interface_scale":"Échelle de l’interface","layout_label":"Disposition","layout_single":"Une colonne","layout_2x2":"2 × 2","names_custom":"Noms personnalisés","cooling_name":"Refroidissement (Kraken)","names_hint":"Laissez vide pour utiliser la détection automatique.","debug_sim":"Simulation sans matériel","debug_enable":"Activer DEBUG","debug_cooling":"Refroidissement","debug_cpu_preset":"Préréglage CPU","debug_core_view":"Vue des cœurs","custom_p":"P-Cores personnalisés","custom_e":"E-Cores personnalisés","custom_cores":"Cœurs personnalisés","ram_modules":"Modules RAM","ram_usage":"Utilisation RAM %","debug_gpu_real":"Le GPU reste réel : seuls CPU/RAM/refroidissement sont simulés.","language_bg":"Langue et arrière-plan","theme_colors":"Couleurs de l’interface","thermal_thresholds":"Seuils thermiques","browse":"Parcourir…","starting":"Démarrage…","splash_loading":"Préparation du moniteur système","detecting_hardware":"Détection du matériel…","installing_liquidctl":"Préparation de liquidctl…","liquidctl_folder":"Création du dossier local de dépendances et installation de liquidctl.","debug_active":"Mode DEBUG actif","no_real_hardware_commands":"Aucune commande n’est envoyée au matériel réel.","check_hwinfo":"Vérification de HWiNFO64…","check_cooling":"Détection du refroidissement…","only_download_liquidctl":"liquidctl n’est téléchargé que lorsqu’un appareil Kraken/NZXT est détecté.","kraken_ready":"Kraken prêt","kraken_config":"Application de la configuration du Kraken…","pump_fan_lighting":"Pompe, courbe du ventilateur et éclairage.","generic_cooling":"Ventirad / moniteur générique","no_kraken":"Aucun Kraken détecté ; liquidctl n’est pas nécessaire.","kraken_no_control":"Kraken détecté, sans contrôle","system_monitor_start":"Démarrage du System Monitoring…","limited_start":"Démarrage terminé avec limitations","fan_curve":"Courbe du ventilateur","fan_curve_help":"Température au-dessus · vitesse cible en dessous. Ajoutez, supprimez ou modifiez des points.","point":"Point","temperature":"Température","speed_percent":"Vitesse %","add_point":"Ajouter un point","remove_point":"Supprimer le point","restore_preset":"Restaurer le préréglage","points_sorted":"Les points sont triés automatiquement par température.","need_two_points":"Au moins deux points sont nécessaires.","save_curve":"Enregistrer la courbe","curve_applied":"Courbe du ventilateur appliquée au Kraken.","fan_curve_error":"Courbe du ventilateur","colors":"Couleurs","color_singular":"couleur","colors_for_effect":"Couleurs de l’effet","colors_allowed":"couleurs autorisées","no_custom_colors":"Ce mode n’utilise pas de couleurs personnalisées.","fixed":"Fixe","curve":"Courbe","lighting_error":"Éclairage du Kraken","kraken_error":"Kraken","ram_usage_label":"Utilisation RAM","liquid_notice":"Avertissement liquide","liquid_critical":"Liquide critique","cpu_notice":"Avertissement CPU","cpu_critical":"CPU critique","ram_notice":"Avertissement RAM","ram_critical":"RAM critique","gpu_notice":"Avertissement GPU","gpu_critical":"GPU critique","hotspot_notice":"Avertissement hotspot","hotspot_critical":"Hotspot critique","vram_notice":"Avertissement VRAM","vram_critical":"VRAM critique","choose_color":"Choisir la couleur","theme_bg":"Arrière-plan","cards":"Cartes","theme_text":"Texte","secondary":"Secondaire","normal_color":"Normal","warning":"Avertissement","critical":"Critique","background":"Arrière-plan","language":"Langue","auto":"Automatique","save":"Enregistrer","cancel2":"Annuler","saved":"Enregistré","save_error":"Impossible d’enregistrer les paramètres"},
    "de": {"card_config":"Widget-Einstellungen","card_settings_help":"Diese Größen gelten nur für dieses Widget und werden sofort angewendet.","card_title_size":"Widget-Titel","card_label_size":"Beschriftungen","card_value_size":"Werte","card_summary_size":"Zusammenfassung","card_secondary_size":"Sekundärtext","card_selector_label_size":"Selektor-Beschriftungen","card_selector_size":"Selektoren","card_button_size":"Schaltflächen","card_preview_size":"Vorschautext","card_core_label_size":"P/E-Core-Beschriftungen","card_core_clock_size":"Core-Takt","card_icon_size":"Symbole","reset_default":"Standard wiederherstellen","apply":"Anwenden","close":"Schließen","interface_tab":"Oberfläche","appearance_tab":"Erscheinungsbild","thresholds_tab":"Temperaturen","size_layout":"Größe und Anordnung","general_preset_label":"Allgemeine Voreinstellung","general_preset":"Größen-Voreinstellung","preset_help":"Die Voreinstellung gilt für alle Widgets. Einzelne Widgets können über die Konfigurationstaste angepasst werden.","normal":"Normal","compact":"Kompakt","large":"Groß","custom":"Benutzerdefiniert","interface_scale":"Oberflächenskalierung","layout_label":"Anordnung","layout_single":"Eine Spalte","layout_2x2":"2 × 2","names_custom":"Benutzerdefinierte Namen","cooling_name":"Kühlung (Kraken)","names_hint":"Leer lassen für automatische Erkennung.","debug_sim":"Simulation ohne Hardware","debug_enable":"DEBUG aktivieren","debug_cooling":"Kühlung","debug_cpu_preset":"CPU-Voreinstellung","debug_core_view":"Core-Ansicht","custom_p":"Benutzerdefinierte P-Cores","custom_e":"Benutzerdefinierte E-Cores","custom_cores":"Benutzerdefinierte Cores","ram_modules":"RAM-Module","ram_usage":"RAM-Nutzung %","debug_gpu_real":"Die GPU bleibt real: Nur CPU/RAM/Kühlung werden simuliert.","language_bg":"Sprache und Hintergrund","theme_colors":"Oberflächenfarben","thermal_thresholds":"Temperaturschwellen","browse":"Durchsuchen…","starting":"Start…","splash_loading":"Systemmonitor wird vorbereitet","detecting_hardware":"Hardware wird erkannt…","installing_liquidctl":"liquidctl wird vorbereitet…","liquidctl_folder":"Lokalen Abhängigkeitsordner erstellen und liquidctl installieren.","debug_active":"DEBUG-Modus aktiv","no_real_hardware_commands":"Es werden keine Befehle an echte Hardware gesendet.","check_hwinfo":"HWiNFO64 wird geprüft…","check_cooling":"Kühlung wird erkannt…","only_download_liquidctl":"liquidctl wird nur heruntergeladen, wenn ein Kraken/NZXT-Gerät erkannt wird.","kraken_ready":"Kraken bereit","kraken_config":"Kraken-Konfiguration wird angewendet…","pump_fan_lighting":"Pumpe, Lüfterkurve und Beleuchtung.","generic_cooling":"Luftkühler / generischer Monitor","no_kraken":"Kein Kraken erkannt; liquidctl ist nicht erforderlich.","kraken_no_control":"Kraken erkannt, aber ohne Steuerung","system_monitor_start":"System Monitoring wird gestartet…","limited_start":"Start mit Einschränkungen abgeschlossen","fan_curve":"Lüfterkurve","fan_curve_help":"Temperatur oben · gewünschte Drehzahl unten. Punkte hinzufügen, entfernen oder bearbeiten.","point":"Punkt","temperature":"Temperatur","speed_percent":"Geschwindigkeit %","add_point":"Punkt hinzufügen","remove_point":"Punkt entfernen","restore_preset":"Voreinstellung wiederherstellen","points_sorted":"Punkte werden automatisch nach Temperatur sortiert.","need_two_points":"Mindestens zwei Punkte sind erforderlich.","save_curve":"Kurve speichern","curve_applied":"Lüfterkurve auf den Kraken angewendet.","fan_curve_error":"Lüfterkurve","colors":"Farben","color_singular":"Farbe","colors_for_effect":"Effektfarben","colors_allowed":"Farben erlaubt","no_custom_colors":"Dieser Modus verwendet keine benutzerdefinierten Farben.","fixed":"Fest","curve":"Kurve","lighting_error":"Kraken-Beleuchtung","kraken_error":"Kraken","ram_usage_label":"RAM-Nutzung","liquid_notice":"Flüssigkeitswarnung","liquid_critical":"Flüssigkeit kritisch","cpu_notice":"CPU-Warnung","cpu_critical":"CPU kritisch","ram_notice":"RAM-Warnung","ram_critical":"RAM kritisch","gpu_notice":"GPU-Warnung","gpu_critical":"GPU kritisch","hotspot_notice":"Hotspot-Warnung","hotspot_critical":"Hotspot kritisch","vram_notice":"VRAM-Warnung","vram_critical":"VRAM kritisch","choose_color":"Farbe wählen","theme_bg":"Hintergrund","cards":"Widgets","theme_text":"Text","secondary":"Sekundär","normal_color":"Normal","warning":"Warnung","critical":"Kritisch","background":"Hintergrund","language":"Sprache","auto":"Automatisch","save":"Speichern","cancel2":"Abbrechen","saved":"Gespeichert","save_error":"Einstellungen konnten nicht gespeichert werden"},
    "es": {"card_config":"Configuración del widget","card_settings_help":"Estos tamaños afectan solo a este widget y se aplican inmediatamente.","card_title_size":"Título del widget","card_label_size":"Etiquetas","card_value_size":"Valores","card_summary_size":"Resumen","card_secondary_size":"Texto secundario","card_selector_label_size":"Etiquetas de selectores","card_selector_size":"Selectores","card_button_size":"Botones","card_preview_size":"Texto de vista previa","card_core_label_size":"Etiquetas P/E-Cores","card_core_clock_size":"Frecuencia de núcleos","card_icon_size":"Iconos","reset_default":"Restaurar valores predeterminados","apply":"Aplicar","close":"Cerrar","interface_tab":"Interfaz","appearance_tab":"Apariencia","thresholds_tab":"Temperaturas","size_layout":"Tamaño y disposición","general_preset_label":"Preajuste general","general_preset":"Preajuste de tamaño","preset_help":"El preajuste se aplica a todos los widgets. Puedes ajustar cada widget con su botón de configuración.","normal":"Normal","compact":"Compacto","large":"Grande","custom":"Personalizado","interface_scale":"Escala de interfaz","layout_label":"Disposición","layout_single":"Una columna","layout_2x2":"2 × 2","names_custom":"Nombres personalizados","cooling_name":"Refrigeración (Kraken)","names_hint":"Déjalo vacío para usar la detección automática.","debug_sim":"Simulación sin hardware","debug_enable":"Activar DEBUG","debug_cooling":"Refrigeración","debug_cpu_preset":"Preajuste de CPU","debug_core_view":"Vista de núcleos","custom_p":"P-Cores personalizados","custom_e":"E-Cores personalizados","custom_cores":"Núcleos personalizados","ram_modules":"Módulos RAM","ram_usage":"Uso de RAM %","debug_gpu_real":"La GPU sigue siendo real: solo CPU/RAM/refrigeración se simulan.","language_bg":"Idioma y fondo","theme_colors":"Colores de la interfaz","thermal_thresholds":"Umbrales térmicos","browse":"Examinar…","starting":"Iniciando…","splash_loading":"Preparando el monitor del sistema","detecting_hardware":"Detectando hardware…","installing_liquidctl":"Preparando liquidctl…","liquidctl_folder":"Creando la carpeta local de dependencias e instalando liquidctl.","debug_active":"Modo DEBUG activo","no_real_hardware_commands":"No se envían comandos al hardware real.","check_hwinfo":"Comprobando HWiNFO64…","check_cooling":"Detectando refrigeración…","only_download_liquidctl":"liquidctl solo se descarga cuando se detecta un dispositivo Kraken/NZXT.","kraken_ready":"Kraken listo","kraken_config":"Aplicando configuración del Kraken…","pump_fan_lighting":"Bomba, curva del ventilador e iluminación.","generic_cooling":"Refrigeración por aire / monitor genérico","no_kraken":"No se detectó Kraken; no se necesita liquidctl.","kraken_no_control":"Kraken detectado, pero sin control","system_monitor_start":"Iniciando System Monitoring…","limited_start":"Inicio completado con limitaciones","fan_curve":"Curva del ventilador","fan_curve_help":"Temperatura arriba · velocidad deseada abajo. Puedes añadir, quitar o editar puntos.","point":"Punto","temperature":"Temperatura","speed_percent":"Velocidad %","add_point":"Añadir punto","remove_point":"Eliminar punto","restore_preset":"Restaurar preajuste","points_sorted":"Los puntos se ordenan automáticamente por temperatura.","need_two_points":"Se necesitan al menos dos puntos.","save_curve":"Guardar curva","curve_applied":"Curva del ventilador aplicada al Kraken.","fan_curve_error":"Curva del ventilador","colors":"Colores","color_singular":"color","colors_for_effect":"Colores del efecto","colors_allowed":"colores permitidos","no_custom_colors":"Este modo no utiliza colores personalizados.","fixed":"Fija","curve":"Curva","lighting_error":"Iluminación del Kraken","kraken_error":"Kraken","ram_usage_label":"Uso de RAM","liquid_notice":"Aviso de líquido","liquid_critical":"Líquido crítico","cpu_notice":"Aviso CPU","cpu_critical":"CPU crítico","ram_notice":"Aviso RAM","ram_critical":"RAM crítica","gpu_notice":"Aviso GPU","gpu_critical":"GPU crítico","hotspot_notice":"Aviso hotspot","hotspot_critical":"Hotspot crítico","vram_notice":"Aviso VRAM","vram_critical":"VRAM crítica","choose_color":"Elegir color","theme_bg":"Fondo","cards":"Widgets","theme_text":"Texto","secondary":"Secundario","normal_color":"Normal","warning":"Aviso","critical":"Crítico","background":"Fondo","language":"Idioma","auto":"Automático","save":"Guardar","cancel2":"Cancelar","saved":"Guardado","save_error":"No se pudieron guardar los ajustes"}
}

# ---- Traduções adicionais: textos dinâmicos, estado, definições e opções ----
_ADDITIONAL_TRANSLATIONS = {
    "en": {
        "custom_names_heading":"Custom names","auto_detection_hint":"Leave empty to use automatic detection.",
        "size_layout_heading":"Size and layout","global_scale":"Global scale","layout":"Layout",
        "general_preset":"General card preset","general_preset_help":"Use this clean preset as the base for every card. Each card can then be fine-tuned with its gear button.",
        "debug_heading":"Hardware-free simulation","enable_debug":"Enable DEBUG","debug_cooling":"Cooling","debug_cpu_preset":"CPU preset","debug_core_view":"Core view",
        "custom_p":"Custom P-Cores","custom_e":"Custom E-Cores","custom_cores":"Custom cores","ram_modules_debug":"RAM modules","ram_usage_debug":"RAM usage %",
        "debug_gpu_notice":"GPU remains real: only CPU/RAM/cooling are simulated.","language_background_heading":"Language and background","interface_colors_heading":"Interface colours","thermal_thresholds_heading":"Thermal thresholds",
        "choose_background":"Choose background","all_files":"All files","images":"Images","choose_color":"Choose colour","color_dialog":"Colour",
        "average":"Avg","maximum":"Max","cpu_average":"CPU Avg","p_core_average":"P-Core Avg","e_core_average":"E-Core Avg","e_core_views":"E-Cores","cores":"Cores","p_core":"P-Core","e_core":"E-Core","core":"Core",
        "no_core_sensors":"No core sensors found","hwinfo_no_core_data":"HWiNFO unavailable — no core data","fan_not_available":"Fan N/A","ram_not_available":"RAM N/A",
        "gpu_not_simulated":"GPU real · not simulated","no_reading":"No reading","hwinfo_ok":"HWiNFO OK","hwinfo_installed":"HWiNFO installed","hwinfo_not_installed":"HWiNFO not installed",
        "kraken_status":"Kraken","kraken_without_liquidctl":"Kraken without liquidctl","air_cooler_status":"Air Cooler","pump_summary":"Pump","fan_summary":"Fan","debug_summary":"DEBUG","ram_average":"Avg","dimm_summary":"DIMM","cpu_sensor_missing":"Sensor not found","unavailable_reading":"No reading available on this machine.","unavailable_msr":"No reading available. Install PawnIO (the hardware driver) so LHM can read the CPU sensors; Hyper-V/VBS can also block MSR access.","pawnio_missing":"PawnIO missing — install from pawnio.eu","setup_menu":"Initial setup","memory_type":"Type","ram_speed_label":"RAM speed","ram_type_label":"RAM type","ram_modules_count":"{count} modules","pawnio_missing_tip":"The signed PawnIO driver is required to read CPU temperature, power and clocks. Download it from https://pawnio.eu and restart the Nexus Pulse Sensors service.","vram_shared_label":"Shared VRAM","vram_dedicated_label":"Dedicated VRAM","metric_vram_shared":"Shared VRAM","metric_vram_dedicated":"Dedicated VRAM",
        "core_clock_label":"Core clock","all_cores":"All cores","p_only":"P-Cores only","e_only":"E-Cores only","p_plus_e_avg":"P-Cores + E-Cores average","p_avg_e_avg":"Average P-Cores + average E-Cores",
        "liquid_warn_label":"Liquid warning","fan_fixed":"Fixed","fan_curve_label":"Curve","pump_speed_label":"Pump speed","fan_mode_label":"Fan mode",
        "card_preset_label":"This card preset","card_preset_help":"Adjust only this card. Changes are applied immediately.","beta":"BETA"
    },
    "pt": {
        "custom_names_heading":"Nomes personalizados","auto_detection_hint":"Deixa vazio para usar a deteção automática.",
        "size_layout_heading":"Tamanho e disposição","global_scale":"Escala global","layout":"Disposição",
        "general_preset":"Predefinição geral dos widgets","general_preset_help":"Usa esta predefinição limpa como base para todos os widgets. Depois podes afinar cada widget através do botão de configuração.",
        "debug_heading":"Simulação sem hardware real","enable_debug":"Ativar DEBUG","debug_cooling":"Refrigeração","debug_cpu_preset":"Predefinição do CPU","debug_core_view":"Vista dos cores",
        "custom_p":"P-Cores personalizados","custom_e":"E-Cores personalizados","custom_cores":"Núcleos personalizados","ram_modules_debug":"Módulos de RAM","ram_usage_debug":"Utilização da RAM %",
        "debug_gpu_notice":"A GPU continua real: apenas CPU/RAM/refrigeração são simulados.","language_background_heading":"Idioma e fundo","interface_colors_heading":"Cores da interface","thermal_thresholds_heading":"Limiares térmicos",
        "choose_background":"Escolher fundo","all_files":"Todos os ficheiros","images":"Imagens","choose_color":"Escolher cor","color_dialog":"Cor",
        "average":"Média","maximum":"Máximo","cpu_average":"Média CPU","p_core_average":"Média P-Cores","e_core_average":"Média E-Cores","e_core_views":"E-Cores","cores":"Núcleos","p_core":"P-Core","e_core":"E-Core","core":"Núcleo",
        "no_core_sensors":"Nenhum sensor de core encontrado","hwinfo_no_core_data":"HWiNFO indisponível — sem dados de cores","fan_not_available":"Ventoinha N/A","ram_not_available":"RAM N/A",
        "gpu_not_simulated":"GPU real · não simulada","no_reading":"Sem leitura","hwinfo_ok":"HWiNFO OK","hwinfo_installed":"HWiNFO instalado","hwinfo_not_installed":"HWiNFO não instalado",
        "kraken_status":"Kraken","kraken_without_liquidctl":"Kraken sem liquidctl","air_cooler_status":"Refrigeração a ar","pump_summary":"Bomba","fan_summary":"Ventoinha","debug_summary":"DEBUG","ram_average":"Média","dimm_summary":"DIMM","cpu_sensor_missing":"Sensor não encontrado","unavailable_reading":"Sem leitura disponível nesta máquina.","unavailable_msr":"Sem leitura disponível. Instala o PawnIO (driver de hardware) para o LHM ler os sensores do CPU; o Hyper-V/VBS também pode bloquear os MSR.","pawnio_missing":"PawnIO em falta — instala em pawnio.eu","setup_menu":"Configuração inicial","memory_type":"Tipo","ram_speed_label":"Velocidade da RAM","ram_type_label":"Tipo de RAM","ram_modules_count":"{count} módulos","pawnio_missing_tip":"O driver PawnIO (assinado) é necessário para ler a temperatura, a potência e as frequências do CPU. Descarrega em https://pawnio.eu e reinicia o serviço Nexus Pulse Sensors.","vram_shared_label":"VRAM partilhada","vram_dedicated_label":"VRAM dedicada","metric_vram_shared":"VRAM partilhada","metric_vram_dedicated":"VRAM dedicada",
        "core_clock_label":"Clock dos cores","all_cores":"Todos os cores","p_only":"Apenas P-Cores","e_only":"Apenas E-Cores","p_plus_e_avg":"P-Cores + média dos E-Cores","p_avg_e_avg":"Média dos P-Cores + média dos E-Cores",
        "liquid_warn_label":"Aviso do líquido","fan_fixed":"Fixa","fan_curve_label":"Curva","pump_speed_label":"Velocidade da bomba","fan_mode_label":"Modo da ventoinha",
        "card_preset_label":"Predefinição deste widget","card_preset_help":"Ajusta apenas este widget. As alterações aplicam-se imediatamente.","beta":"BETA"
    },
    "fr": {
        "custom_names_heading":"Noms personnalisés","auto_detection_hint":"Laissez vide pour utiliser la détection automatique.",
        "size_layout_heading":"Taille et disposition","global_scale":"Échelle globale","layout":"Disposition",
        "general_preset":"Préréglage général des widgets","general_preset_help":"Utilisez ce préréglage propre comme base pour tous les widgets. Ajustez ensuite chaque widget avec son bouton de configuration.",
        "debug_heading":"Simulation sans matériel","enable_debug":"Activer DEBUG","debug_cooling":"Refroidissement","debug_cpu_preset":"Préréglage CPU","debug_core_view":"Vue des cœurs",
        "custom_p":"P-Cores personnalisés","custom_e":"E-Cores personnalisés","custom_cores":"Cœurs personnalisés","ram_modules_debug":"Modules RAM","ram_usage_debug":"Utilisation RAM %",
        "debug_gpu_notice":"Le GPU reste réel : seuls CPU/RAM/refroidissement sont simulés.","language_background_heading":"Langue et arrière-plan","interface_colors_heading":"Couleurs de l’interface","thermal_thresholds_heading":"Seuils thermiques",
        "choose_background":"Choisir l’arrière-plan","all_files":"Tous les fichiers","images":"Images","choose_color":"Choisir une couleur","color_dialog":"Couleur",
        "average":"Moyenne","maximum":"Maximum","cpu_average":"Moyenne CPU","p_core_average":"Moyenne P-Cores","e_core_average":"Moyenne E-Cores","e_core_views":"E-Cores","cores":"Cœurs","p_core":"P-Core","e_core":"E-Core","core":"Cœur",
        "no_core_sensors":"Aucun capteur de cœur trouvé","hwinfo_no_core_data":"HWiNFO indisponible — aucune donnée de cœur","fan_not_available":"Ventilateur N/A","ram_not_available":"RAM N/A",
        "gpu_not_simulated":"GPU réel · non simulé","no_reading":"Aucune lecture","hwinfo_ok":"HWiNFO OK","hwinfo_installed":"HWiNFO installé","hwinfo_not_installed":"HWiNFO non installé",
        "kraken_status":"Kraken","kraken_without_liquidctl":"Kraken sans liquidctl","air_cooler_status":"Ventirad","pump_summary":"Pompe","fan_summary":"Ventilateur","debug_summary":"DEBUG","ram_average":"Moyenne","dimm_summary":"DIMM","cpu_sensor_missing":"Capteur introuvable","unavailable_reading":"Aucune lecture disponible sur cette machine.","unavailable_msr":"Aucune lecture disponible. Installe PawnIO (pilote matériel) pour que LHM lise les capteurs du CPU ; Hyper-V/VBS peut aussi bloquer les MSR.","pawnio_missing":"PawnIO manquant — installer depuis pawnio.eu","setup_menu":"Configuration initiale","memory_type":"Type","ram_speed_label":"Vitesse de la RAM","ram_type_label":"Type de RAM","ram_modules_count":"{count} modules","pawnio_missing_tip":"Le pilote signé PawnIO est requis pour lire la température, la puissance et les fréquences du CPU. Télécharge-le sur https://pawnio.eu et redémarre le service Nexus Pulse Sensors.","vram_shared_label":"VRAM partagée","vram_dedicated_label":"VRAM dédiée","metric_vram_shared":"VRAM partagée","metric_vram_dedicated":"VRAM dédiée",
        "core_clock_label":"Fréquence des cœurs","all_cores":"Tous les cœurs","p_only":"P-Cores uniquement","e_only":"E-Cores uniquement","p_plus_e_avg":"P-Cores + moyenne E-Cores","p_avg_e_avg":"Moyenne P-Cores + moyenne E-Cores",
        "liquid_warn_label":"Avertissement liquide","fan_fixed":"Fixe","fan_curve_label":"Courbe","pump_speed_label":"Vitesse de la pompe","fan_mode_label":"Mode du ventilateur",
        "card_preset_label":"Préréglage de ce widget","card_preset_help":"Ajustez uniquement ce widget. Les modifications sont appliquées immédiatement.","beta":"BÊTA"
    },
    "de": {
        "custom_names_heading":"Benutzerdefinierte Namen","auto_detection_hint":"Leer lassen für automatische Erkennung.",
        "size_layout_heading":"Größe und Anordnung","global_scale":"Globale Skalierung","layout":"Anordnung",
        "general_preset":"Allgemeine Widget-Voreinstellung","general_preset_help":"Diese saubere Voreinstellung dient als Basis für alle Widgets. Jedes Widget kann anschließend über die Konfiguration angepasst werden.",
        "debug_heading":"Simulation ohne Hardware","enable_debug":"DEBUG aktivieren","debug_cooling":"Kühlung","debug_cpu_preset":"CPU-Voreinstellung","debug_core_view":"Kernansicht",
        "custom_p":"Benutzerdefinierte P-Cores","custom_e":"Benutzerdefinierte E-Cores","custom_cores":"Benutzerdefinierte Kerne","ram_modules_debug":"RAM-Module","ram_usage_debug":"RAM-Nutzung %",
        "debug_gpu_notice":"Die GPU bleibt real: Nur CPU/RAM/Kühlung werden simuliert.","language_background_heading":"Sprache und Hintergrund","interface_colors_heading":"Oberflächenfarben","thermal_thresholds_heading":"Temperaturschwellen",
        "choose_background":"Hintergrund auswählen","all_files":"Alle Dateien","images":"Bilder","choose_color":"Farbe auswählen","color_dialog":"Farbe",
        "average":"Mittelwert","maximum":"Maximum","cpu_average":"CPU-Mittel","p_core_average":"P-Core-Mittel","e_core_average":"E-Core-Mittel","e_core_views":"E-Cores","cores":"Kerne","p_core":"P-Core","e_core":"E-Core","core":"Kern",
        "no_core_sensors":"Keine Kernsensoren gefunden","hwinfo_no_core_data":"HWiNFO nicht verfügbar — keine Kerndaten","fan_not_available":"Lüfter N/A","ram_not_available":"RAM N/A",
        "gpu_not_simulated":"GPU real · nicht simuliert","no_reading":"Keine Messung","hwinfo_ok":"HWiNFO OK","hwinfo_installed":"HWiNFO installiert","hwinfo_not_installed":"HWiNFO nicht installiert",
        "kraken_status":"Kraken","kraken_without_liquidctl":"Kraken ohne liquidctl","air_cooler_status":"Luftkühler","pump_summary":"Pumpe","fan_summary":"Lüfter","debug_summary":"DEBUG","ram_average":"Mittelwert","dimm_summary":"DIMM","cpu_sensor_missing":"Sensor nicht gefunden","unavailable_reading":"Keine Messung auf diesem Rechner verfügbar.","unavailable_msr":"Keine Messung verfügbar. Installiere PawnIO (Hardware-Treiber), damit LHM die CPU-Sensoren lesen kann; Hyper-V/VBS kann MSR-Zugriffe ebenfalls blockieren.","pawnio_missing":"PawnIO fehlt — von pawnio.eu installieren","setup_menu":"Erste Einrichtung","memory_type":"Typ","ram_speed_label":"RAM-Geschwindigkeit","ram_type_label":"RAM-Typ","ram_modules_count":"{count} Module","pawnio_missing_tip":"Der signierte PawnIO-Treiber wird benötigt, um CPU-Temperatur, Leistung und Takte zu lesen. Lade ihn von https://pawnio.eu herunter und starte den Dienst Nexus Pulse Sensors neu.","vram_shared_label":"Gemeinsamer VRAM","vram_dedicated_label":"Dedizierter VRAM","metric_vram_shared":"Gemeinsamer VRAM","metric_vram_dedicated":"Dedizierter VRAM",
        "core_clock_label":"Core-Takt","all_cores":"Alle Kerne","p_only":"Nur P-Cores","e_only":"Nur E-Cores","p_plus_e_avg":"P-Cores + E-Core-Mittelwert","p_avg_e_avg":"P-Core-Mittelwert + E-Core-Mittelwert",
        "liquid_warn_label":"Flüssigkeitswarnung","fan_fixed":"Fest","fan_curve_label":"Kurve","pump_speed_label":"Pumpengeschwindigkeit","fan_mode_label":"Lüftermodus",
        "card_preset_label":"Voreinstellung für dieses Widget","card_preset_help":"Nur dieses Widget anpassen. Änderungen werden sofort angewendet.","beta":"BETA"
    },
    "es": {
        "custom_names_heading":"Nombres personalizados","auto_detection_hint":"Déjalo vacío para usar la detección automática.",
        "size_layout_heading":"Tamaño y disposición","global_scale":"Escala global","layout":"Disposición",
        "general_preset":"Preajuste general de widgets","general_preset_help":"Usa este preajuste limpio como base para todos los widgets. Después puedes ajustar cada widget con su botón de configuración.",
        "debug_heading":"Simulación sin hardware","enable_debug":"Activar DEBUG","debug_cooling":"Refrigeración","debug_cpu_preset":"Preajuste de CPU","debug_core_view":"Vista de núcleos",
        "custom_p":"P-Cores personalizados","custom_e":"E-Cores personalizados","custom_cores":"Núcleos personalizados","ram_modules_debug":"Módulos RAM","ram_usage_debug":"Uso de RAM %",
        "debug_gpu_notice":"La GPU sigue siendo real: solo se simulan CPU/RAM/refrigeración.","language_background_heading":"Idioma y fondo","interface_colors_heading":"Colores de la interfaz","thermal_thresholds_heading":"Umbrales térmicos",
        "choose_background":"Elegir fondo","all_files":"Todos los archivos","images":"Imágenes","choose_color":"Elegir color","color_dialog":"Color",
        "average":"Media","maximum":"Máximo","cpu_average":"Media CPU","p_core_average":"Media P-Cores","e_core_average":"Media E-Cores","e_core_views":"E-Cores","cores":"Núcleos","p_core":"P-Core","e_core":"E-Core","core":"Núcleo",
        "no_core_sensors":"No se encontraron sensores de núcleos","hwinfo_no_core_data":"HWiNFO no disponible — sin datos de núcleos","fan_not_available":"Ventilador N/A","ram_not_available":"RAM N/A",
        "gpu_not_simulated":"GPU real · no simulada","no_reading":"Sin lectura","hwinfo_ok":"HWiNFO OK","hwinfo_installed":"HWiNFO instalado","hwinfo_not_installed":"HWiNFO no instalado",
        "kraken_status":"Kraken","kraken_without_liquidctl":"Kraken sin liquidctl","air_cooler_status":"Refrigeración por aire","pump_summary":"Bomba","fan_summary":"Ventilador","debug_summary":"DEBUG","ram_average":"Media","dimm_summary":"DIMM","cpu_sensor_missing":"Sensor no encontrado","unavailable_reading":"No hay lectura disponible en este equipo.","unavailable_msr":"No hay lectura disponible. Instala PawnIO (controlador de hardware) para que LHM lea los sensores de la CPU; Hyper-V/VBS también puede bloquear los MSR.","pawnio_missing":"Falta PawnIO — instalar desde pawnio.eu","setup_menu":"Configuración inicial","memory_type":"Tipo","ram_speed_label":"Velocidad de la RAM","ram_type_label":"Tipo de RAM","ram_modules_count":"{count} módulos","pawnio_missing_tip":"El controlador firmado PawnIO es necesario para leer la temperatura, la potencia y las frecuencias de la CPU. Descárgalo en https://pawnio.eu y reinicia el servicio Nexus Pulse Sensors.","vram_shared_label":"VRAM compartida","vram_dedicated_label":"VRAM dedicada","metric_vram_shared":"VRAM compartida","metric_vram_dedicated":"VRAM dedicada",
        "core_clock_label":"Frecuencia de núcleos","all_cores":"Todos los núcleos","p_only":"Solo P-Cores","e_only":"Solo E-Cores","p_plus_e_avg":"P-Cores + media E-Cores","p_avg_e_avg":"Media P-Cores + media E-Cores",
        "liquid_warn_label":"Aviso de líquido","fan_fixed":"Fija","fan_curve_label":"Curva","pump_speed_label":"Velocidad de la bomba","fan_mode_label":"Modo del ventilador",
        "card_preset_label":"Preajuste de este widget","card_preset_help":"Ajusta solo este widget. Los cambios se aplican inmediatamente.","beta":"BETA"
    }
}
_MORE_LABELS={
    "en":{"theme_accent":"Accent","all_cores":"All cores","p_only":"P-Cores only","e_only":"E-Cores only","p_plus_e_avg":"P-Cores + E-Cores average","p_avg_e_avg":"Average P-Cores + average E-Cores"},
    "pt":{"theme_accent":"Acento","all_cores":"Todos os cores","p_only":"Apenas P-Cores","e_only":"Apenas E-Cores","p_plus_e_avg":"P-Cores + média dos E-Cores","p_avg_e_avg":"Média dos P-Cores + média dos E-Cores"},
    "fr":{"theme_accent":"Accent","all_cores":"Tous les cœurs","p_only":"P-Cores uniquement","e_only":"E-Cores uniquement","p_plus_e_avg":"P-Cores + moyenne E-Cores","p_avg_e_avg":"Moyenne P-Cores + moyenne E-Cores"},
    "de":{"theme_accent":"Akzent","all_cores":"Alle Kerne","p_only":"Nur P-Cores","e_only":"Nur E-Cores","p_plus_e_avg":"P-Cores + E-Core-Mittelwert","p_avg_e_avg":"P-Core-Mittelwert + E-Core-Mittelwert"},
    "es":{"theme_accent":"Acento","all_cores":"Todos los núcleos","p_only":"Solo P-Cores","e_only":"Solo E-Cores","p_plus_e_avg":"P-Cores + media E-Cores","p_avg_e_avg":"Media P-Cores + media E-Cores"},
}
for _lang,_vals in _MORE_LABELS.items(): EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)

for _lang,_vals in _ADDITIONAL_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)

_BETA_UI_TRANSLATIONS = {
    "en": {
        "tab_components":"Components","tab_interface":"Interface","tab_debug":"DEBUG","tab_appearance":"Appearance","tab_thresholds":"Temperatures",
        "component_cpu":"CPU","component_gpu":"GPU","dimm_label":"DIMM",
        "layout_single_button":"▤ Single column","layout_2x2_button":"▦ Grid Style",
        "background_theme":"Theme","background_custom":"Custom",
        "language_auto":"Automatic","language_en":"English","language_pt":"Portuguese","language_fr":"French","language_de":"German","language_es":"Spanish",
        "debug_cooling_kraken":"Kraken","debug_cooling_air":"Air cooler","debug_custom":"Custom","debug_cpu_ryzen":"AMD Ryzen 7 5800X","debug_cpu_xeon":"Intel Xeon — 8C/16T","debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "splash_title":"Nexus Pulse — Loading","splash_detail":"Preparing system monitor","lighting_fallback":"Lighting",
        "hwinfo_shared_memory":"HWiNFO Shared Memory","save_settings_error":"Could not save settings","debug_custom_summary":"Custom DEBUG","cpu_na":"CPU N/A","e_core_average_label":"E-Cores Average",
        "settings_saved_message":"Saved. Text sizes were applied immediately.","theme_accent":"Accent","installed":"installed","browse":"Browse","color_n":"Color {n}","lighting_editor_title":"Lighting colours","debug_build":"DEBUG BUILD","hwinfo_found":"HWiNFO64 found: {path}","hwinfo_not_found":"HWiNFO64 was not found. Install it and enable Shared Memory Support.","kraken_selection_missing":"Kraken mode was selected, but liquidctl did not return a Kraken device.","liquidctl_prepare_error":"Could not prepare liquidctl.","debug_kraken_simulated":"DEBUG — Kraken simulated","debug_air_simulated":"DEBUG — Air Cooler simulated"
    },
    "pt": {
        "tab_components":"Componentes","tab_interface":"Interface","tab_debug":"DEBUG","tab_appearance":"Aparência","tab_thresholds":"Temperaturas",
        "component_cpu":"CPU","component_gpu":"GPU","dimm_label":"DIMM",
        "layout_single_button":"▤ Uma coluna","layout_2x2_button":"▦ Estilo Grelha",
        "background_theme":"Tema","background_custom":"Personalizado",
        "language_auto":"Automático","language_en":"Inglês","language_pt":"Português","language_fr":"Francês","language_de":"Alemão","language_es":"Espanhol",
        "debug_cooling_kraken":"Kraken","debug_cooling_air":"Cooler a ar","debug_custom":"Personalizado","debug_cpu_ryzen":"AMD Ryzen 7 5800X","debug_cpu_xeon":"Intel Xeon — 8C/16T","debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "splash_title":"Nexus Pulse — A carregar","splash_detail":"A preparar o monitor de sistema","lighting_fallback":"Iluminação",
        "hwinfo_shared_memory":"Memória partilhada do HWiNFO","save_settings_error":"Não foi possível guardar as definições","debug_custom_summary":"Personalizado DEBUG","cpu_na":"CPU N/A","e_core_average_label":"Média dos E-Cores",
        "settings_saved_message":"Guardado. Os tamanhos de texto foram aplicados imediatamente.","theme_accent":"Acento","installed":"instalado","browse":"Procurar…","color_n":"Cor {n}","lighting_editor_title":"Cores da iluminação","debug_build":"BUILD DEBUG","hwinfo_found":"HWiNFO64 encontrado: {path}","hwinfo_not_found":"HWiNFO64 não foi encontrado. Instale-o e ative o Shared Memory Support.","kraken_selection_missing":"O modo Kraken foi selecionado, mas o liquidctl não devolveu nenhum dispositivo Kraken.","liquidctl_prepare_error":"Não foi possível preparar o liquidctl.","debug_kraken_simulated":"DEBUG — Kraken simulado","debug_air_simulated":"DEBUG — Cooler a ar simulado"
    },
    "fr": {
        "tab_components":"Composants","tab_interface":"Interface","tab_debug":"DEBUG","tab_appearance":"Apparence","tab_thresholds":"Températures",
        "component_cpu":"CPU","component_gpu":"GPU","dimm_label":"DIMM",
        "layout_single_button":"▤ Une colonne","layout_2x2_button":"▦ Style Grille",
        "background_theme":"Thème","background_custom":"Personnalisé",
        "language_auto":"Automatique","language_en":"Anglais","language_pt":"Portugais","language_fr":"Français","language_de":"Allemand","language_es":"Espagnol",
        "debug_cooling_kraken":"Kraken","debug_cooling_air":"Refroidissement à air","debug_custom":"Personnalisé","debug_cpu_ryzen":"AMD Ryzen 7 5800X","debug_cpu_xeon":"Intel Xeon — 8C/16T","debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "splash_title":"Nexus Pulse — Chargement","splash_detail":"Préparation du moniteur système","lighting_fallback":"Éclairage",
        "hwinfo_shared_memory":"Mémoire partagée HWiNFO","save_settings_error":"Impossible d’enregistrer les paramètres","debug_custom_summary":"Personnalisé DEBUG","cpu_na":"CPU N/A","e_core_average_label":"Moyenne E-Cores",
        "settings_saved_message":"Enregistré. Les tailles de texte ont été appliquées immédiatement.","theme_accent":"Accent","installed":"installé","browse":"Parcourir…","color_n":"Couleur {n}","lighting_editor_title":"Couleurs de l’éclairage","debug_build":"VERSION DEBUG","hwinfo_found":"HWiNFO64 trouvé : {path}","hwinfo_not_found":"HWiNFO64 est introuvable. Installez-le et activez Shared Memory Support.","kraken_selection_missing":"Le mode Kraken est sélectionné, mais liquidctl n’a renvoyé aucun appareil Kraken.","liquidctl_prepare_error":"Impossible de préparer liquidctl.","debug_kraken_simulated":"DEBUG — Kraken simulé","debug_air_simulated":"DEBUG — Ventirad simulé"
    },
    "de": {
        "tab_components":"Komponenten","tab_interface":"Oberfläche","tab_debug":"DEBUG","tab_appearance":"Darstellung","tab_thresholds":"Temperaturen",
        "component_cpu":"CPU","component_gpu":"GPU","dimm_label":"DIMM",
        "layout_single_button":"▤ Eine Spalte","layout_2x2_button":"▦ Rasterstil",
        "background_theme":"Thema","background_custom":"Benutzerdefiniert",
        "language_auto":"Automatisch","language_en":"Englisch","language_pt":"Portugiesisch","language_fr":"Französisch","language_de":"Deutsch","language_es":"Spanisch",
        "debug_cooling_kraken":"Kraken","debug_cooling_air":"Luftkühler","debug_custom":"Benutzerdefiniert","debug_cpu_ryzen":"AMD Ryzen 7 5800X","debug_cpu_xeon":"Intel Xeon — 8C/16T","debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "splash_title":"Nexus Pulse — Wird geladen","splash_detail":"Systemmonitor wird vorbereitet","lighting_fallback":"Beleuchtung",
        "hwinfo_shared_memory":"HWiNFO Shared Memory","save_settings_error":"Einstellungen konnten nicht gespeichert werden","debug_custom_summary":"Benutzerdefiniert DEBUG","cpu_na":"CPU N/A","e_core_average_label":"E-Core-Mittelwert",
        "settings_saved_message":"Gespeichert. Textgrößen wurden sofort angewendet.","theme_accent":"Akzent","installed":"installiert","browse":"Durchsuchen…","color_n":"Farbe {n}","lighting_editor_title":"Beleuchtungsfarben","debug_build":"DEBUG-VERSION","hwinfo_found":"HWiNFO64 gefunden: {path}","hwinfo_not_found":"HWiNFO64 wurde nicht gefunden. Installieren Sie es und aktivieren Sie Shared Memory Support.","kraken_selection_missing":"Der Kraken-Modus ist ausgewählt, aber liquidctl hat kein Kraken-Gerät zurückgegeben.","liquidctl_prepare_error":"liquidctl konnte nicht vorbereitet werden.","debug_kraken_simulated":"DEBUG — Kraken simuliert","debug_air_simulated":"DEBUG — Luftkühler simuliert"
    },
    "es": {
        "tab_components":"Componentes","tab_interface":"Interfaz","tab_debug":"DEBUG","tab_appearance":"Apariencia","tab_thresholds":"Temperaturas",
        "component_cpu":"CPU","component_gpu":"GPU","dimm_label":"DIMM",
        "layout_single_button":"▤ Una columna","layout_2x2_button":"▦ Estilo Cuadrícula",
        "background_theme":"Tema","background_custom":"Personalizado",
        "language_auto":"Automático","language_en":"Inglés","language_pt":"Portugués","language_fr":"Francés","language_de":"Alemán","language_es":"Español",
        "debug_cooling_kraken":"Kraken","debug_cooling_air":"Refrigeración por aire","debug_custom":"Personalizado","debug_cpu_ryzen":"AMD Ryzen 7 5800X","debug_cpu_xeon":"Intel Xeon — 8C/16T","debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "splash_title":"Nexus Pulse — Cargando","splash_detail":"Preparando el monitor del sistema","lighting_fallback":"Iluminación",
        "hwinfo_shared_memory":"Memoria compartida de HWiNFO","save_settings_error":"No se pudieron guardar los ajustes","debug_custom_summary":"Personalizado DEBUG","cpu_na":"CPU N/A","e_core_average_label":"Media E-Cores",
        "settings_saved_message":"Guardado. Los tamaños de texto se aplicaron inmediatamente.","theme_accent":"Acento","installed":"instalado","browse":"Examinar…","color_n":"Color {n}","lighting_editor_title":"Colores de iluminación","debug_build":"VERSIÓN DEBUG","hwinfo_found":"HWiNFO64 encontrado: {path}","hwinfo_not_found":"No se encontró HWiNFO64. Instálalo y activa Shared Memory Support.","kraken_selection_missing":"Se seleccionó el modo Kraken, pero liquidctl no devolvió ningún dispositivo Kraken.","liquidctl_prepare_error":"No se pudo preparar liquidctl.","debug_kraken_simulated":"DEBUG — Kraken simulado","debug_air_simulated":"DEBUG — Refrigeración por aire simulada"
    }
}
for _lang,_vals in _BETA_UI_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)

# Final UI vocabulary audit: these labels are used by live controls/dialogs.
_FINAL_UI_TRANSLATIONS = {
    "en": {
        "installed":"installed", "system_monitor_start":"Starting the system monitor…",
        "lighting_editor_title":"Lighting colours", "color_n":"Color {n}",
        "debug_build":"DEBUG BUILD", "choose_background":"Choose background",
        "all_files":"All files", "images":"Images", "reset_all_cards":"Reset all cards", "general_preset_clean":"Normal is the recommended clean starting preset.",
        "debug_cooling_kraken":"Kraken", "debug_cooling_air":"Air cooler",
        "debug_custom":"Custom", "debug_cpu_ryzen":"AMD Ryzen 7 5800X",
        "debug_cpu_xeon":"Intel Xeon — 8C/16T", "debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "hwinfo_found":"HWiNFO64 found: {path}",
        "hwinfo_not_found":"HWiNFO64 was not found. Install it and enable Shared Memory Support.",
        "kraken_selection_missing":"Kraken mode was selected, but liquidctl did not return a Kraken device.",
        "liquidctl_prepare_error":"Could not prepare liquidctl.",
    },
    "pt": {
        "installed":"instalado", "system_monitor_start":"A iniciar o monitor do sistema…",
        "lighting_editor_title":"Cores da iluminação", "color_n":"Cor {n}",
        "debug_build":"BUILD DEBUG", "choose_background":"Escolher fundo",
        "all_files":"Todos os ficheiros", "images":"Imagens", "reset_all_cards":"Restaurar todos os widgets", "general_preset_clean":"Normal é a predefinição recomendada para um primeiro arranque limpo.",
        "debug_cooling_kraken":"Kraken", "debug_cooling_air":"Cooler a ar",
        "debug_custom":"Personalizado", "debug_cpu_ryzen":"AMD Ryzen 7 5800X",
        "debug_cpu_xeon":"Intel Xeon — 8C/16T", "debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "hwinfo_found":"HWiNFO64 encontrado: {path}",
        "hwinfo_not_found":"HWiNFO64 não foi encontrado. Instale-o e ative o Shared Memory Support.",
        "kraken_selection_missing":"O modo Kraken foi selecionado, mas o liquidctl não devolveu nenhum dispositivo Kraken.",
        "liquidctl_prepare_error":"Não foi possível preparar o liquidctl.",
    },
    "fr": {
        "installed":"installé", "system_monitor_start":"Démarrage du moniteur système…",
        "lighting_editor_title":"Couleurs de l’éclairage", "color_n":"Couleur {n}",
        "debug_build":"VERSION DEBUG", "choose_background":"Choisir l’arrière-plan",
        "all_files":"Tous les fichiers", "images":"Images", "reset_all_cards":"Réinitialiser tous les widgets", "general_preset_clean":"Normal est le préréglage recommandé pour un démarrage propre.",
        "debug_cooling_kraken":"Kraken", "debug_cooling_air":"Refroidissement à air",
        "debug_custom":"Personnalisé", "debug_cpu_ryzen":"AMD Ryzen 7 5800X",
        "debug_cpu_xeon":"Intel Xeon — 8C/16T", "debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "hwinfo_found":"HWiNFO64 trouvé : {path}",
        "hwinfo_not_found":"HWiNFO64 est introuvable. Installez-le et activez Shared Memory Support.",
        "kraken_selection_missing":"Le mode Kraken est sélectionné, mais liquidctl n’a renvoyé aucun appareil Kraken.",
        "liquidctl_prepare_error":"Impossible de préparer liquidctl.",
    },
    "de": {
        "installed":"installiert", "system_monitor_start":"Systemmonitor wird gestartet…",
        "lighting_editor_title":"Beleuchtungsfarben", "color_n":"Farbe {n}",
        "debug_build":"DEBUG-VERSION", "choose_background":"Hintergrund auswählen",
        "all_files":"Alle Dateien", "images":"Bilder", "reset_all_cards":"Alle Widgets zurücksetzen", "general_preset_clean":"Normal ist die empfohlene saubere Ausgangsvoreinstellung.",
        "debug_cooling_kraken":"Kraken", "debug_cooling_air":"Luftkühler",
        "debug_custom":"Benutzerdefiniert", "debug_cpu_ryzen":"AMD Ryzen 7 5800X",
        "debug_cpu_xeon":"Intel Xeon — 8C/16T", "debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "hwinfo_found":"HWiNFO64 gefunden: {path}",
        "hwinfo_not_found":"HWiNFO64 wurde nicht gefunden. Installieren Sie es und aktivieren Sie Shared Memory Support.",
        "kraken_selection_missing":"Der Kraken-Modus ist ausgewählt, aber liquidctl hat kein Kraken-Gerät zurückgegeben.",
        "liquidctl_prepare_error":"liquidctl konnte nicht vorbereitet werden.",
    },
    "es": {
        "installed":"instalado", "system_monitor_start":"Iniciando el monitor del sistema…",
        "lighting_editor_title":"Colores de iluminación", "color_n":"Color {n}",
        "debug_build":"VERSIÓN DEBUG", "choose_background":"Elegir fondo",
        "all_files":"Todos los archivos", "images":"Imágenes", "reset_all_cards":"Restablecer todos los widgets", "general_preset_clean":"Normal es el preajuste recomendado para un inicio limpio.",
        "debug_cooling_kraken":"Kraken", "debug_cooling_air":"Refrigeración por aire",
        "debug_custom":"Personalizado", "debug_cpu_ryzen":"AMD Ryzen 7 5800X",
        "debug_cpu_xeon":"Intel Xeon — 8C/16T", "debug_cpu_i9":"Intel Core i9-13900K — 8 P + 16 E",
        "hwinfo_found":"HWiNFO64 encontrado: {path}",
        "hwinfo_not_found":"No se encontró HWiNFO64. Instálalo y activa Shared Memory Support.",
        "kraken_selection_missing":"Se seleccionó el modo Kraken, pero liquidctl no devolvió ningún dispositivo Kraken.",
        "liquidctl_prepare_error":"No se pudo preparar liquidctl.",
    },
}
for _lang,_vals in _FINAL_UI_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)

_CHANGELOG_TAB_TRANSLATIONS = {
    "en": {"tab_changelog":"Changelog"},
    "pt": {"tab_changelog":"Registo de alterações"},
    "fr": {"tab_changelog":"Journal des modifications"},
    "de": {"tab_changelog":"Änderungsprotokoll"},
    "es": {"tab_changelog":"Registro de cambios"},
}
for _lang,_vals in _CHANGELOG_TAB_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)



_NEW_UI_TRANSLATIONS = {
    "en": {
        "apply_preset":"Load preset", "layout_profiles":"Layout profile", "export_layout":"Export layout", "import_layout":"Import layout",
        "layout_profile_title":"Layout profile", "layout_profile_saved":"Layout profile exported successfully.", "layout_profile_imported":"Layout profile imported successfully.", "layout_profile_error":"Could not process the layout profile",
        "interface_colors_background":"Colours and background", "background_templates":"Background template", "background_opacity":"Background opacity", "cards_transparency":"Card transparency", "backup_retention":"Configuration backups kept", "bg_template_dark":"Dark Tech", "bg_template_cyber":"Cyber", "bg_template_neon":"Neon", "bg_template_matrix":"Matrix"
    },
    "pt": {
        "apply_preset":"Carregar predefinição", "layout_profiles":"Perfil de disposição", "export_layout":"Exportar disposição", "import_layout":"Importar disposição",
        "layout_profile_title":"Perfil de disposição", "layout_profile_saved":"Perfil de disposição exportado com sucesso.", "layout_profile_imported":"Perfil de disposição importado com sucesso.", "layout_profile_error":"Não foi possível processar o perfil de disposição",
        "interface_colors_background":"Cores e fundo", "background_templates":"Fundo predefinido", "background_opacity":"Opacidade do fundo", "cards_transparency":"Transparência dos cards", "backup_retention":"Cópias de configuração mantidas", "bg_template_dark":"Dark Tech", "bg_template_cyber":"Cyber", "bg_template_neon":"Neon", "bg_template_matrix":"Matrix"
    },
    "fr": {
        "apply_preset":"Charger le préréglage", "layout_profiles":"Profil de disposition", "export_layout":"Exporter la disposition", "import_layout":"Importer la disposition",
        "layout_profile_title":"Profil de disposition", "layout_profile_saved":"Profil de disposition exporté avec succès.", "layout_profile_imported":"Profil de disposition importé avec succès.", "layout_profile_error":"Impossible de traiter le profil de disposition",
        "interface_colors_background":"Couleurs et arrière-plan", "background_templates":"Modèle d’arrière-plan", "background_opacity":"Opacité de l’arrière-plan", "cards_transparency":"Transparence des cartes", "backup_retention":"Sauvegardes de configuration conservées", "bg_template_dark":"Dark Tech", "bg_template_cyber":"Cyber", "bg_template_neon":"Neon", "bg_template_matrix":"Matrix"
    },
    "de": {
        "apply_preset":"Voreinstellung laden", "layout_profiles":"Layout-Profil", "export_layout":"Layout exportieren", "import_layout":"Layout importieren",
        "layout_profile_title":"Layout-Profil", "layout_profile_saved":"Layout-Profil erfolgreich exportiert.", "layout_profile_imported":"Layout-Profil erfolgreich importiert.", "layout_profile_error":"Layout-Profil konnte nicht verarbeitet werden",
        "interface_colors_background":"Farben und Hintergrund", "background_templates":"Hintergrundvorlage", "background_opacity":"Hintergrunddeckkraft", "cards_transparency":"Kartentransparenz", "backup_retention":"Aufbewahrte Konfigurationssicherungen", "bg_template_dark":"Dark Tech", "bg_template_cyber":"Cyber", "bg_template_neon":"Neon", "bg_template_matrix":"Matrix"
    },
    "es": {
        "apply_preset":"Cargar preajuste", "layout_profiles":"Perfil de diseño", "export_layout":"Exportar diseño", "import_layout":"Importar diseño",
        "layout_profile_title":"Perfil de diseño", "layout_profile_saved":"Perfil de diseño exportado correctamente.", "layout_profile_imported":"Perfil de diseño importado correctamente.", "layout_profile_error":"No se pudo procesar el perfil de diseño",
        "interface_colors_background":"Colores y fondo", "background_templates":"Plantilla de fondo", "background_opacity":"Opacidad del fondo", "cards_transparency":"Transparencia de las tarjetas", "backup_retention":"Copias de configuración conservadas", "bg_template_dark":"Dark Tech", "bg_template_cyber":"Cyber", "bg_template_neon":"Neon", "bg_template_matrix":"Matrix"
    }
}
for _lang,_vals in _NEW_UI_TRANSLATIONS.items(): EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)

CHANGELOG_ENTRIES = {
    "en": [
        ("8.14.11", "Fixed CPU core internal layout: usage labels and frequencies now use stable columns, preventing overlap and misalignment at different widths."),
        ("8.14.9", "Fixed configuration upgrades so the known-good fullscreen layout is applied once without resetting user UI preferences; added a dedicated layout schema."),
        ("8.14.8", "Configuration migration is now non-destructive: user UI preferences are preserved between updates; only genuinely incompatible keys are reset."),
        ("8.14.6", "Added automatic UI/config schema migration: outdated configurations are backed up and the UI section is rebuilt cleanly for the current interface."),
        ("8.14.5", "Reduced internal card spacing and typography further, tightened CPU/GPU/Memory/Cooling layouts, and improved information density without removing metrics."),
        ("8.14.7", "More efficient card internals: CPU temperature/power split into two half-width metrics, clock averages moved into the core summary, tighter Cooling/Lighting layout and cleaner use of space without hiding readings."),
        ("8.14.4", "Compacted card internals: tighter metric rows, denser CPU cores, more compact GPU/Memory/Cooling content and reduced internal spacing while preserving all readings."),
        ("8.14.3", "Fixed fullscreen responsive layout sizing so the adaptive two-column dashboard uses the available screen width instead of remaining compressed on the left."),
        ("8.14.2", "Experimental fullscreen layout refined: independent columns with Cooling → GPU on the left and CPU → Memory on the right, plus smaller default text across the interface."),
        ("8.14.1", "Experimental fullscreen layout prototype and responsive dashboard work."),
        ("8.12", "Responsive 2×2 cards, adaptive card internals, smaller default typography, per-widget layout handling, settings Apply/Save workflow, and this changelog."),
        ("8.11.2", "Improved Intel/Xeon temperature and CPU power detection; added broader GPU power aliases."),
        ("8.11.1", "Fixed startup prerequisite dialogs for HWiNFO64 and Shared Memory."),
        ("8.11", "Added startup placement/behavior controls and HWiNFO/Shared Memory prerequisite checks."),
        ("8.10", "Moved card typography controls into individual widget settings and improved the beta-ready UI."),
    ],
    "pt": [
        ("8.14.11", "Corrigida a disposição interna dos cores do CPU: rótulo e frequência passam a usar colunas estáveis, evitando sobreposição e desalinhamento em diferentes larguras."),
        ("8.14.9", "Corrigidas as atualizações da configuração para aplicar uma vez o layout fullscreen conhecido como correto sem repor as preferências da interface; adicionado um esquema próprio de layout."),
        ("8.14.8", "Migração da configuração sem perda: as preferências da interface são preservadas entre atualizações; apenas chaves realmente incompatíveis são repostas."),
        ("8.14.6", "Adicionada migração automática do esquema da UI/configuração: configurações antigas são guardadas numa cópia de segurança e a secção da interface é reconstruída de forma limpa para a versão atual."),
        ("8.14.5", "Redução adicional do espaçamento e da tipografia interna dos widgets, maior densidade em CPU/GPU/Memória/Refrigeração e sem remover métricas."),
        ("8.14.7", "Layout interno mais eficiente: temperatura/potência do CPU divididas em duas metades, médias dos clocks junto ao resumo dos núcleos, Cooling/Lighting mais densos e melhor aproveitamento do espaço sem esconder dados."),
        ("8.14.4", "Compactados os conteúdos internos dos widgets: linhas métricas mais densas, cores do CPU mais compactos, GPU/Memória/Refrigeração com menos espaço desperdiçado e todos os dados preservados."),
        ("8.14.3", "Corrigido o dimensionamento do layout responsivo em ecrã inteiro, para que o dashboard de duas colunas use a largura disponível em vez de ficar comprimido à esquerda."),
        ("8.14.2", "Layout experimental de ecrã inteiro refinado: colunas independentes com Refrigeração → GPU à esquerda e CPU → Memória à direita, além de texto predefinido mais pequeno em toda a interface."),
        ("8.14.1", "Protótipo experimental de layout fullscreen e trabalho no dashboard responsivo."),
        ("8.12", "Cards responsivos em 2×2, reorganização automática dos conteúdos, tipografia predefinida mais pequena, configuração por widget, fluxo Aplicar/Guardar nas definições e este registo."),
        ("8.11.2", "Melhorada a deteção de temperatura e potência de CPU Intel/Xeon e acrescentados mais aliases para potência da GPU."),
        ("8.11.1", "Corrigidos os diálogos de arranque das dependências do HWiNFO64 e Shared Memory."),
        ("8.11", "Adicionados controlos de comportamento no arranque e verificações das dependências HWiNFO/Shared Memory."),
        ("8.10", "Passagem dos controlos de tipografia para cada widget e melhoria da interface para a fase beta."),
    ],
    "fr": [
        ("8.14.11", "Correction de la disposition interne des cœurs CPU : les libellés et fréquences utilisent désormais des colonnes stables pour éviter les chevauchements et décalages selon la largeur."),
        ("8.14.9", "Correction des mises à jour de configuration : la mise en page plein écran connue comme correcte est appliquée une fois sans réinitialiser les préférences de l’interface, avec un schéma de mise en page dédié."),
        ("8.14.8", "Migration de configuration non destructive : les préférences de l’interface sont conservées entre les mises à jour ; seules les clés réellement incompatibles sont réinitialisées."),
        ("8.14.6", "Ajout de la migration automatique du schéma UI/configuration : les anciennes configurations sont sauvegardées et la section d’interface est reconstruite proprement pour la version actuelle."),
        ("8.14.5", "Réduction supplémentaire des espacements et de la typographie internes, densité accrue pour CPU/GPU/Mémoire/Refroidissement sans supprimer de mesures."),
        ("8.14.7", "Mise en page interne plus efficace : température/puissance CPU en deux moitiés, moyennes des fréquences dans le résumé des cœurs, Cooling/Lighting plus denses et meilleur usage de l’espace sans masquer de mesures."),
        ("8.14.4", "Contenu interne des widgets compacté : lignes plus denses, cœurs CPU plus compacts, GPU/Mémoire/Refroidissement avec moins d’espace perdu, toutes les mesures conservées."),
        ("8.14.3", "Correction du dimensionnement de la mise en page responsive en plein écran afin que le tableau de bord à deux colonnes utilise toute la largeur disponible au lieu de rester compressé à gauche."),
        ("8.14.2", "Mise en page plein écran expérimentale affinée : colonnes indépendantes avec Refroidissement → GPU à gauche et CPU → Mémoire à droite, ainsi qu’un texte par défaut plus petit dans toute l’interface."),
        ("8.14.1", "Prototype expérimental de mise en page plein écran et travail sur le tableau de bord responsive."),
        ("8.12", "Cartes responsives en 2×2, réorganisation automatique du contenu, typographie par défaut plus petite, réglages par widget, workflow Appliquer/Enregistrer et ce journal."),
        ("8.11.2", "Amélioration de la détection de température et de puissance CPU Intel/Xeon et ajout d’alias de puissance GPU."),
        ("8.11.1", "Correction des boîtes de dialogue de démarrage pour HWiNFO64 et Shared Memory."),
        ("8.11", "Ajout des contrôles de comportement au démarrage et des vérifications HWiNFO/Shared Memory."),
        ("8.10", "Déplacement des réglages typographiques vers chaque widget et amélioration de l’interface pour la bêta."),
    ],
    "de": [
        ("8.14.11", "CPU-Core-Layout korrigiert: Auslastungslabels und Frequenzen verwenden nun stabile Spalten, um Überlappungen und Verschiebungen bei unterschiedlichen Breiten zu vermeiden."),
        ("8.14.9", "Konfigurations-Upgrades korrigiert: Das bekannte korrekte Vollbildlayout wird einmalig angewendet, ohne UI-Einstellungen zurückzusetzen; ein eigenes Layout-Schema wurde hinzugefügt."),
        ("8.14.8", "Nicht-destruktive Konfigurationsmigration: UI-Einstellungen bleiben bei Updates erhalten; nur wirklich inkompatible Schlüssel werden zurückgesetzt."),
        ("8.14.6", "Automatische Migration des UI-/Konfigurationsschemas hinzugefügt: alte Konfigurationen werden gesichert und der UI-Bereich für die aktuelle Oberfläche sauber neu aufgebaut."),
        ("8.14.5", "Interne Abstände und Typografie weiter reduziert, CPU/GPU/Speicher/Kühlung verdichtet, ohne Messwerte zu entfernen."),
        ("8.14.7", "Effizienteres Innenlayout: CPU-Temperatur und -Leistung auf zwei Hälften verteilt, Taktmittelwerte in der Core-Zusammenfassung, dichteres Cooling/Lighting und bessere Raumnutzung ohne Messwerte auszublenden."),
        ("8.14.4", "Widget-Inhalte kompakter gemacht: dichtere Messzeilen, kompaktere CPU-Kerne, weniger Leerraum in GPU/Speicher/Kühlung bei weiterhin vollständigen Daten."),
        ("8.14.3", "Fehler beim responsiven Vollbild-Layout behoben, sodass das adaptive Zwei-Spalten-Dashboard die verfügbare Bildschirmbreite nutzt und nicht links zusammengedrückt bleibt."),
        ("8.14.2", "Experimentelles Vollbildlayout verfeinert: unabhängige Spalten mit Kühlung → GPU links und CPU → Speicher rechts sowie kleinere Standardschrift in der gesamten Oberfläche."),
        ("8.14.1", "Experimenteller Vollbild-Layout-Prototyp und Arbeiten am responsiven Dashboard."),
        ("8.12", "Responsive 2×2-Karten, automatische interne Neuanordnung, kleinere Standardschrift, Einstellungen pro Widget, Anwenden/Speichern-Ablauf und dieses Änderungsprotokoll."),
        ("8.11.2", "Verbesserte Erkennung von Intel/Xeon-CPU-Temperatur und -Leistung sowie weitere GPU-Leistungs-Aliase."),
        ("8.11.1", "Startdialoge für HWiNFO64 und Shared Memory korrigiert."),
        ("8.11", "Startverhalten und Prüfungen für HWiNFO/Shared Memory hinzugefügt."),
        ("8.10", "Typografie-Einstellungen in die einzelnen Widgets verschoben und die Beta-Oberfläche verbessert."),
    ],
    "es": [
        ("8.14.11", "Corregida la disposición interna de los núcleos de CPU: etiquetas y frecuencias usan ahora columnas estables para evitar solapamientos y desalineación con distintos anchos."),
        ("8.14.9", "Corregidas las actualizaciones de configuración para aplicar una vez el diseño de pantalla completa conocido como correcto sin restablecer las preferencias de la interfaz; se añadió un esquema de diseño independiente."),
        ("8.14.8", "Migración de configuración no destructiva: las preferencias de la interfaz se conservan entre actualizaciones; solo se restablecen las claves realmente incompatibles."),
        ("8.14.6", "Añadida la migración automática del esquema de UI/configuración: las configuraciones antiguas se respaldan y la sección de interfaz se reconstruye limpiamente para la versión actual."),
        ("8.14.5", "Reducción adicional de espaciado y tipografía interna, mayor densidad en CPU/GPU/Memoria/Refrigeración sin eliminar métricas."),
        ("8.14.7", "Diseño interno más eficiente: temperatura/potencia de CPU divididas en dos mitades, medias de frecuencia junto al resumen de núcleos, Cooling/Lighting más densos y mejor uso del espacio sin ocultar datos."),
        ("8.14.4", "Contenidos internos de los widgets más compactos: filas métricas más densas, núcleos CPU más compactos y menos espacio desperdiciado en GPU/Memoria/Refrigeración, manteniendo todos los datos."),
        ("8.14.3", "Corregido el dimensionado del diseño adaptable en pantalla completa para que el panel de dos columnas utilice el ancho disponible en lugar de quedar comprimido a la izquierda."),
        ("8.14.2", "Diseño experimental de pantalla completa refinado: columnas independientes con Refrigeración → GPU a la izquierda y CPU → Memoria a la derecha, además de texto predeterminado más pequeño en toda la interfaz."),
        ("8.14.1", "Prototipo experimental de diseño de pantalla completa y trabajo en el panel adaptable."),
        ("8.12", "Tarjetas 2×2 adaptativas, reorganización automática del contenido, tipografía predeterminada más pequeña, ajustes por widget, flujo Aplicar/Guardar y este registro."),
        ("8.11.2", "Mejorada la detección de temperatura y potencia de CPU Intel/Xeon y añadidos más alias de potencia GPU."),
        ("8.11.1", "Corregidos los diálogos de inicio de HWiNFO64 y Shared Memory."),
        ("8.11", "Añadidos controles de comportamiento al iniciar y comprobaciones de HWiNFO/Shared Memory."),
        ("8.10", "Los ajustes de tipografía pasan a cada widget y se mejora la interfaz para la fase beta."),
    ],
}


# Keep the existing history and publish this work under the requested 8.14.12 version.
_812_CHANGELOG = {
    "en": "Improved CPU responsive layout and kept core usage and clocks visible in hybrid views. Rebalanced the Normal typography and metric spacing; moved Kraken selectors below their labels; added per-card Apply and layout profile import/export; matched DIMM name fields to detected memory modules; added separate card transparency and background opacity controls with background templates; reduced the startup window and splash while improving splash text; added configurable configuration-backup retention; and fixed cooling re-detection when DEBUG is disabled.",
    "pt": "Melhorado o layout responsivo do CPU e preservadas utilização e frequências dos cores nas vistas híbridas. Reequilibrada a tipografia Normal e o espaçamento das métricas; colocados os seletores do Kraken por baixo dos respetivos rótulos; adicionados Aplicar por card e importação/exportação de perfis de disposição; campos DIMM ajustados aos módulos de memória detetados; adicionados controlos separados para transparência dos cards e opacidade do fundo, com fundos predefinidos; reduzidos a janela inicial e o splash, com texto do splash maior; configurado o número de cópias de segurança mantidas; e corrigida a redeteção da refrigeração ao desativar DEBUG.",
    "fr": "Amélioration de la disposition responsive du CPU et conservation de l’utilisation et des fréquences des cœurs dans les vues hybrides. Typographie Normal et espacement des mesures rééquilibrés ; sélecteurs Kraken placés sous leurs libellés ; ajout de Appliquer par carte et de l’import/export des profils de disposition ; champs DIMM adaptés aux modules détectés ; réglages distincts de transparence des cartes et d’opacité de l’arrière-plan avec modèles intégrés ; fenêtre de démarrage et écran splash réduits avec un texte plus lisible ; nombre de sauvegardes configurable ; et redétection du refroidissement corrigée après désactivation de DEBUG.",
    "de": "Responsives CPU-Layout verbessert; Auslastung und Taktfrequenzen bleiben in Hybridansichten sichtbar. Normal-Typografie und Abstände der Messwerte angepasst; Kraken-Auswahlfelder unter ihre Beschriftungen verschoben; Anwenden pro Karte sowie Import/Export von Layout-Profilen ergänzt; DIMM-Namensfelder an erkannte Speichermodule angepasst; getrennte Regler für Kartentransparenz und Hintergrunddeckkraft samt Vorlagen hinzugefügt; Startfenster und Splash verkleinert und Splash-Text vergrößert; Anzahl der Konfigurationssicherungen einstellbar; Kühlungserkennung nach Deaktivierung von DEBUG korrigiert.",
    "es": "Mejorado el diseño adaptable de CPU y mantenidos visibles el uso y las frecuencias de los núcleos en las vistas híbridas. Ajustadas la tipografía Normal y la separación de métricas; selectores Kraken colocados debajo de sus etiquetas; añadidos Aplicar por tarjeta e importar/exportar perfiles de diseño; campos DIMM ajustados a los módulos detectados; controles separados de transparencia de tarjetas y opacidad del fondo con plantillas; ventana inicial y pantalla de inicio reducidas con texto más legible; número de copias de configuración configurable; y corregida la redetección de refrigeración al desactivar DEBUG."
}
_810_CHANGELOG = {
    "en": "Fixed detection and display of the CPU fan.",
    "pt": "Corrigida a deteção e apresentação da ventoinha do CPU.",
    "fr": "Détection et affichage du ventilateur CPU corrigés.",
    "de": "Erkennung und Anzeige des CPU-Lüfters korrigiert.",
    "es": "Corregidas la detección y la visualización del ventilador de CPU."
}
_813_CHANGELOG = {
    "en": "Balanced metric icon alignment and label size; kept detected physical CPU cores in two columns when they fit and prevented logical threads from appearing as extra cores; added a core-detection loading state; made the wallpaper blend more visible through cards; compacted pump/fan controls and arranged Kraken lighting selectors in one vertical column.",
    "pt": "Alinhados os ícones das métricas e aumentados os rótulos; cores físicos do CPU apresentados em duas colunas quando há espaço e threads lógicas impedidas de surgir como cores adicionais; adicionado estado de deteção dos cores; reforçada a mistura do fundo nos cards; compactados os controlos da bomba/ventoinha e dispostos os seletores de iluminação do Kraken numa única coluna.",
    "fr": "Alignement des icônes et agrandissement des libellés ; affichage des cœurs physiques du CPU sur deux colonnes lorsque l’espace le permet et exclusion des threads logiques comme cœurs supplémentaires ; ajout d’un état de détection des cœurs ; arrière-plan plus visible à travers les cartes ; commandes de pompe/ventilateur compactées et sélecteurs d’éclairage Kraken disposés sur une seule colonne.",
    "de": "Metriksymbole ausgerichtet und Beschriftungen vergrößert; physische CPU-Kerne werden bei ausreichender Breite in zwei Spalten angezeigt und logische Threads nicht als zusätzliche Kerne gezählt; Ladeanzeige für die Kernerkennung ergänzt; Hintergrundmischung in den Karten verstärkt; Pumpen-/Lüftersteuerung verkleinert und Kraken-Beleuchtungsmenüs in einer Spalte angeordnet.",
    "es": "Alineados los iconos de las métricas y ampliadas las etiquetas; los núcleos físicos de CPU se muestran en dos columnas cuando hay espacio y los hilos lógicos dejan de contarse como núcleos adicionales; añadido un estado de detección; fondo más visible a través de las tarjetas; controles de bomba/ventilador compactados y selectores de iluminación Kraken en una sola columna."
}
_814_CHANGELOG = {
    "en": "Rebuilt metric rows with dedicated icon, flexible label, and reserved value/control columns to prevent clipping. Unified card tinting to remove patchy backgrounds while keeping the wallpaper blend visible.",
    "pt": "Refeitas as linhas métricas com colunas próprias para ícone, rótulo flexível e valor/controlos reservados, evitando cortes e sobreposições. Uniformizada a mistura de cor dos cards para eliminar manchas e manter o fundo visível.",
    "fr": "Lignes de mesure reconstruites avec des colonnes distinctes pour l’icône, le libellé adaptatif et la valeur/les commandes afin d’éviter les coupures. Teinte des cartes uniformisée pour supprimer les taches tout en conservant le mélange du fond.",
    "de": "Messzeilen mit getrennten Spalten für Symbol, flexiblen Text und reservierte Werte/Steuerungen neu aufgebaut, um Überlagerungen und abgeschnittene Werte zu verhindern. Einheitliche Kartenfärbung beseitigt Flecken und lässt die Hintergrundmischung sichtbar.",
    "es": "Filas métricas reconstruidas con columnas separadas para icono, etiqueta flexible y valor/controles reservados para evitar cortes y solapamientos. Tinte uniforme de las tarjetas para eliminar manchas y mantener visible la mezcla del fondo."
}
_815_CHANGELOG = {
    "en": "Made card backgrounds reveal the actual wallpaper beneath their transparent widget surfaces, with a controllable blended card layer; retained the fixed metric columns so labels cannot cover sensor values.",
    "pt": "Os cards passam a revelar o fundo real por baixo das superfícies transparentes dos widgets, com controlo da mistura de cor; mantidas as colunas fixas das métricas para impedir que os rótulos cubram os valores dos sensores.",
    "fr": "Les cartes révèlent désormais l’image d’arrière-plan sous les surfaces transparentes des widgets, avec un réglage du mélange ; les colonnes fixes des mesures empêchent toujours les libellés de masquer les valeurs des capteurs.",
    "de": "Karten zeigen nun den tatsächlichen Hintergrund durch transparente Widget-Flächen mit einstellbarer Farbmischung; feste Messwertspalten verhindern weiterhin, dass Beschriftungen Sensorwerte verdecken.",
    "es": "Las tarjetas ahora muestran el fondo real a través de las superficies transparentes de los widgets, con mezcla ajustable; se mantienen las columnas fijas para que las etiquetas no tapen los valores de los sensores."
}
_816_CHANGELOG = {
    "en": "Stopped dashboard layout events from rebuilding the wallpaper and card surfaces. Native transparency keys are now applied only when their state or color changes, preventing repeated widget repaints and flicker.",
    "pt": "Impedida a reconstrução do fundo e das superfícies dos cards durante eventos normais de layout. As chaves nativas de transparência só são reaplicadas quando o estado ou a cor muda, evitando repinturas repetidas e cintilação dos widgets.",
    "fr": "Les événements de mise en page ne reconstruisent plus l’arrière-plan et les surfaces des cartes. Les clés de transparence natives ne sont réappliquées qu’en cas de changement d’état ou de couleur, afin d’éviter les redessins répétés et le scintillement.",
    "de": "Layout-Ereignisse bauen Hintergrund und Kartenflächen nicht mehr neu auf. Native Transparenzschlüssel werden nur bei einer Zustands- oder Farbänderung erneut angewendet, um wiederholtes Zeichnen und Flackern zu verhindern.",
    "es": "Los eventos de diseño ya no reconstruyen el fondo ni las superficies de las tarjetas. Las claves nativas de transparencia solo se vuelven a aplicar cuando cambia el estado o el color, evitando repintados repetidos y parpadeos."
}
_817_CHANGELOG = {
    "en": "Made card transparency rendering idempotent: unchanged layouts no longer recolor widgets or rebuild card images, and replacement background layers are installed before old layers are removed to prevent blank flashes.",
    "pt": "Tornada idempotente a composição da transparência: disposições sem alterações deixam de repintar widgets ou reconstruir imagens dos cards, e as novas camadas de fundo são instaladas antes de remover as antigas para evitar flashes.",
    "fr": "Le rendu de la transparence est désormais idempotent : une disposition inchangée ne recolore plus les widgets et ne reconstruit plus les images des cartes ; les nouvelles couches sont installées avant la suppression des anciennes pour éviter les flashes.",
    "de": "Die Transparenzdarstellung ist jetzt idempotent: Unveränderte Layouts färben Widgets nicht neu und bauen Kartenbilder nicht erneut auf. Neue Hintergrundebenen werden vor dem Entfernen der alten eingesetzt, um kurze Aussetzer zu vermeiden.",
    "es": "La composición de transparencia ahora es idempotente: los diseños sin cambios ya no repintan widgets ni reconstruyen imágenes de tarjetas, y las capas nuevas se instalan antes de retirar las anteriores para evitar destellos."
}
_818_CHANGELOG = {
    "en": "Stopped hiding and rebuilding CPU core and DIMM rows on every sensor poll; progress bars now update in place. Kept Kraken card action areas interactive under wallpaper transparency.",
    "pt": "As linhas dos cores do CPU e das DIMM deixam de ser ocultadas e recriadas em cada leitura; as barras atualizam no mesmo sítio. Os controlos dos cards Kraken continuam interativos com a transparência do fundo ativa.",
    "fr": "Les lignes des cœurs CPU et des DIMM ne sont plus masquées puis recréées à chaque mesure ; les barres se mettent à jour sur place. Les commandes des cartes Kraken restent interactives avec la transparence activée.",
    "de": "CPU-Kern- und DIMM-Zeilen werden bei jeder Sensorabfrage nicht mehr ausgeblendet und neu erstellt; Fortschrittsbalken werden direkt aktualisiert. Kraken-Kartenaktionen bleiben bei aktivierter Hintergrundtransparenz bedienbar.",
    "es": "Las filas de núcleos de CPU y DIMM ya no se ocultan y reconstruyen en cada lectura; las barras se actualizan en el mismo sitio. Los controles de las tarjetas Kraken siguen siendo interactivos con la transparencia activada."
}
_819_CHANGELOG = {
    "en": "Routed mouse clicks back to Kraken card minimize and settings buttons when Windows color-key transparency passes those clicks through the transparent card surface.",
    "pt": "Encaminhados os cliques para os botões de minimizar e definições dos cards Kraken quando a transparência por chave de cor do Windows fazia os cliques atravessar a superfície transparente.",
    "fr": "Les clics sont redirigés vers les boutons de réduction et de réglages des cartes Kraken lorsque la transparence Windows par clé de couleur les fait traverser la surface transparente.",
    "de": "Mausklicks auf Minimieren und Einstellungen der Kraken-Karten werden weitergeleitet, wenn die Windows-Farbtransparenz Klicks durch die transparente Kartenfläche hindurchleitet.",
    "es": "Los clics se redirigen a los botones de minimizar y ajustes de las tarjetas Kraken cuando la transparencia de Windows por clave de color deja pasar los clics a través de la superficie transparente."
}
_820_CHANGELOG = {
    "en": "Extended mouse routing to every interactive control inside dashboard cards while preserving transparent card surfaces; removed opaque control-host patches that obscured the lighting preview.",
    "pt": "Alargado o encaminhamento do rato a todos os controlos interativos dos cards, mantendo as superfícies transparentes; removidos os blocos opacos que tapavam o preview de iluminação.",
    "fr": "Le routage de la souris couvre désormais tous les contrôles interactifs des cartes tout en conservant leur transparence ; les blocs opaques qui masquaient l’aperçu d’éclairage ont été supprimés.",
    "de": "Mausereignisse werden nun an alle interaktiven Steuerelemente in den Karten weitergeleitet, während die Transparenz erhalten bleibt; undurchsichtige Flächen über der Beleuchtungsvorschau wurden entfernt.",
    "es": "El enrutamiento del ratón ahora cubre todos los controles interactivos de las tarjetas y conserva la transparencia; se eliminaron los bloques opacos que tapaban la vista previa de iluminación."
}
_821_CHANGELOG = {
    "en": "Completed press/release routing for card controls when Windows delivers the press to the transparent widget but sends the release to an underlying surface; normal button commands now receive the full click sequence.",
    "pt": "Completada a sequência de pressionar/soltar dos controlos dos cards quando o Windows entrega o pressionar ao widget transparente mas envia o soltar para a superfície por baixo; os comandos recebem agora o clique completo.",
    "fr": "La séquence appui/relâchement des contrôles est complétée lorsque Windows envoie l’appui au widget transparent mais le relâchement à la surface située dessous ; les commandes reçoivent maintenant le clic complet.",
    "de": "Die vollständige Drücken-/Loslassen-Folge für Kartensteuerungen wird sichergestellt, wenn Windows das Drücken an das transparente Widget, das Loslassen jedoch an die darunterliegende Fläche sendet.",
    "es": "Se completa la secuencia de pulsación y liberación de los controles cuando Windows envía la pulsación al widget transparente, pero la liberación a la superficie inferior; los comandos reciben el clic completo."
}
_822_CHANGELOG = {
    "en": "Introduced the first PySide6 interface preview with native controls, adaptive cards, wallpaper and card transparency, and simulated sensor readings.",
    "pt": "Introduzida a primeira pré-visualização da interface PySide6, com controlos nativos, cards adaptáveis, fundo e transparência, e leituras de sensores simuladas.",
    "fr": "Première prévisualisation de l’interface PySide6 avec commandes natives, cartes adaptatives, arrière-plan et transparence, ainsi que mesures simulées.",
    "de": "Erste PySide6-Oberflächenvorschau mit nativen Steuerelementen, adaptiven Karten, Hintergrund und Transparenz sowie simulierten Messwerten.",
    "es": "Primera vista previa de la interfaz PySide6 con controles nativos, tarjetas adaptables, fondo y transparencia, además de lecturas simuladas."
}
_823_CHANGELOG = {
    "en": "Consolidated the PySide6 dashboard migration, removed decorative metric icons, and carried the existing Nexus controls and sensor engine into the new interface.",
    "pt": "Consolidada a migração do dashboard para PySide6, removidos os ícones decorativos das métricas e integrados os controlos e o motor de sensores existentes na nova interface.",
    "fr": "Migration du tableau de bord vers PySide6 consolidée, icônes décoratives des mesures supprimées et commandes ainsi que moteur de capteurs existants intégrés à la nouvelle interface.",
    "de": "PySide6-Dashboardmigration gefestigt, dekorative Messwertsymbole entfernt und vorhandene Steuerungen sowie Sensor-Engine in die neue Oberfläche übernommen.",
    "es": "Consolidada la migración del panel a PySide6, eliminados los iconos decorativos de las métricas e integrados los controles y el motor de sensores existentes."
}
_900_CHANGELOG = {
    "en": "Beta 2: improved card titles and CPU summary readability; enlarged the LED preview without reducing its controls, corrected animation direction and speed, and kept the caption within bounds; grouped GPU clocks vertically; limited DIMM names to detected modules and compacted the settings dialog; added background presets beside image selection, consistent Save/Apply/Cancel actions, and Celsius/Fahrenheit selection while storing thresholds in Celsius. Release history is grouped by version family.",
    "pt": "Beta 2: aumentada a leitura dos títulos dos cards e do resumo do CPU; ampliada a preview dos LEDs sem reduzir os controlos, corrigidos o sentido e a velocidade da animação e ajustada a legenda; agrupados verticalmente os clocks da GPU; limitados os nomes DIMM aos módulos detetados e compactadas as definições; colocados os temas do fundo junto à escolha da imagem, adicionados os botões Guardar/Aplicar/Cancelar e a escolha Celsius/Fahrenheit, mantendo os limites guardados em Celsius. O histórico está organizado por famílias de versões.",
    "fr": "Bêta 2 : lisibilité des titres et du résumé CPU améliorée ; aperçu LED agrandi sans réduire les commandes, direction et vitesse corrigées et légende ajustée ; fréquences GPU regroupées verticalement ; noms DIMM limités aux modules détectés et réglages compactés ; thèmes d’arrière-plan rapprochés du choix d’image, boutons Enregistrer/Appliquer/Annuler et choix Celsius/Fahrenheit ajoutés, avec seuils conservés en Celsius. L’historique est regroupé par famille de versions.",
    "de": "Beta 2: Kartentitel und CPU-Zusammenfassung besser lesbar; LED-Vorschau ohne kleinere Bedienelemente vergrößert, Richtung und Geschwindigkeit korrigiert und Beschriftung angepasst; GPU-Takte vertikal gruppiert; DIMM-Namen auf erkannte Module begrenzt und Einstellungen kompakter gestaltet; Hintergrundthemen neben die Bildauswahl verschoben, Speichern/Anwenden/Abbrechen sowie Celsius/Fahrenheit ergänzt, während Grenzwerte in Celsius gespeichert bleiben. Der Versionsverlauf ist nach Reihen gruppiert.",
    "es": "Beta 2: mejorada la lectura de los títulos y el resumen de CPU; vista previa LED ampliada sin reducir sus controles, dirección y velocidad corregidas y leyenda ajustada; relojes de GPU agrupados verticalmente; nombres DIMM limitados a los módulos detectados y ajustes más compactos; temas de fondo junto a la selección de imagen, botones Guardar/Aplicar/Cancelar y selección Celsius/Fahrenheit, conservando los umbrales en Celsius. El historial se organiza por familias de versiones."
}
_900_BETA1_CHANGELOG = {
    "en": "Beta 1: first PySide6 preview of the Nexus dashboard, bringing native controls, adaptive cards, wallpaper and card transparency, and simulated sensor readings into the new interface.",
    "pt": "Beta 1: primeira preview PySide6 do dashboard Nexus, com controlos nativos, cards adaptáveis, fundo e transparência dos cards e leituras simuladas na nova interface.",
    "fr": "Bêta 1 : première prévisualisation PySide6 du tableau de bord Nexus, avec commandes natives, cartes adaptatives, arrière-plan, transparence des cartes et mesures simulées.",
    "de": "Beta 1: erste PySide6-Vorschau des Nexus-Dashboards mit nativen Steuerelementen, adaptiven Karten, Hintergrund, Kartentransparenz und simulierten Messwerten.",
    "es": "Beta 1: primera vista previa PySide6 del panel Nexus, con controles nativos, tarjetas adaptables, fondo, transparencia de tarjetas y lecturas simuladas."
}
_900_BETA3_CHANGELOG = {
    "en": "Beta 3: collapsed cards now retain a live summary of the most useful readings, including temperature, usage, current clocks, power, pump and fan speeds, and detected DIMM temperatures.",
    "pt": "Beta 3: os cards minimizados passam a manter um resumo atualizado das leituras mais úteis, incluindo temperatura, utilização, clocks atuais, consumo, rotações da bomba e ventoinha e temperaturas dos DIMMs detetados.",
    "fr": "Bêta 3 : les cartes réduites conservent désormais un résumé actualisé des mesures utiles : température, utilisation, fréquences actuelles, puissance, vitesses de pompe et de ventilateur, et températures DIMM détectées.",
    "de": "Beta 3: minimierte Karten zeigen jetzt eine aktuelle Zusammenfassung wichtiger Messwerte, darunter Temperatur, Auslastung, aktuelle Taktraten, Leistung, Pumpen- und Lüfterdrehzahlen sowie erkannte DIMM-Temperaturen.",
    "es": "Beta 3: las tarjetas minimizadas conservan un resumen actualizado de las lecturas útiles, como temperatura, uso, frecuencias actuales, consumo, velocidades de bomba y ventilador, y temperaturas DIMM detectadas."
}
_900_BETA4_CHANGELOG = {
    "en": "Beta 4: added per-card metric visibility for expanded and collapsed views, CPU aggregate readings, GPU memory temperature when HWiNFO exposes it, threshold alerts in compact summaries, clearer LED color-customization cues, a slower preview animation, and a BETA label in the footer.",
    "pt": "Beta 4: adicionada a escolha das métricas visíveis em cada card, aberto ou minimizado; leituras agregadas do CPU e temperatura da memória da GPU quando o HWiNFO a disponibiliza; alertas nos resumos; indicação dos modos LED com cores configuráveis; preview mais lento; e etiqueta BETA no rodapé.",
    "fr": "Bêta 4 : choix des mesures visibles dans chaque carte ouverte ou réduite, mesures agrégées du CPU et température mémoire du GPU lorsque HWiNFO la fournit, alertes dans les résumés, repères visuels pour les modes LED personnalisables, aperçu ralenti et mention BETA dans le pied de page.",
    "de": "Beta 4: Sichtbarkeit der Messwerte pro Karte und Ansicht konfigurierbar; CPU-Aggregatwerte und GPU-Speichertemperatur, sofern HWiNFO sie liefert; Warnungen in kompakten Zusammenfassungen; Hinweise auf anpassbare LED-Farben; langsamere Vorschauanimation und BETA-Kennzeichnung in der Fußzeile.",
    "es": "Beta 4: selección de métricas visibles por tarjeta, abierta o minimizada; lecturas agregadas de CPU y temperatura de memoria de GPU cuando HWiNFO la ofrece; alertas en los resúmenes; indicadores de modos LED con colores configurables; vista previa más lenta y etiqueta BETA en el pie."
}
def _merge_beta_notes(first, second):
    # Junta duas notas "Beta N: ..." numa só, sem repetir o prefixo da segunda.
    tail = re.sub(r"^[^:]+:\s*", "", second).strip()
    return first.rstrip() + " " + (tail[:1].upper() + tail[1:] if tail else "")
_900_BETA3_MERGED = {_l: _merge_beta_notes(_900_BETA3_CHANGELOG.get(_l, _900_BETA3_CHANGELOG["en"]),
                                           _900_BETA4_CHANGELOG.get(_l, _900_BETA4_CHANGELOG["en"]))
                     for _l in ("en", "pt", "fr", "de", "es")}
_900_BETA4_FIX_CHANGELOG = {
    "en": "Beta 4: fixed the missing coolant-temperature progress fill; tightened VRAM sensor selection and reject readings that exceed the adapter's dedicated memory capacity; added GPU sensor-source diagnostics for utilization and core-clock discrepancies; clarified HWiNFO Shared Memory recovery guidance.",
    "pt": "Beta 4: corrigido o preenchimento da barra de temperatura do líquido; reforçada a seleção do sensor de VRAM e rejeitadas leituras superiores à capacidade de memória dedicada do adaptador; adicionados diagnósticos das fontes de sensores da GPU para investigar discrepâncias de utilização e clock; clarificada a recuperação da HWiNFO Shared Memory.",
    "fr": "Bêta 4 : correction du remplissage de la barre de température du liquide ; sélection VRAM renforcée et rejet des valeurs dépassant la mémoire dédiée de l’adaptateur ; ajout de diagnostics des capteurs GPU pour analyser les écarts d’utilisation et de fréquence ; clarification de la récupération de la mémoire partagée HWiNFO.",
    "de": "Beta 4: Füllanzeige der Kühlmitteltemperatur korrigiert; VRAM-Sensorauswahl verschärft und Werte oberhalb des dedizierten Adapterspeichers verworfen; GPU-Sensorquellendiagnose zur Untersuchung von Auslastungs- und Taktabweichungen ergänzt; Hinweise zur Wiederherstellung des HWiNFO Shared Memory präzisiert.",
    "es": "Beta 4: corregido el relleno de la barra de temperatura del líquido; selección del sensor VRAM más estricta y descarte de lecturas superiores a la memoria dedicada del adaptador; añadidos diagnósticos de sensores GPU para investigar diferencias de uso y frecuencia; aclarada la recuperación de HWiNFO Shared Memory."
}
_900_BETA41_CHANGELOG = {
    "en": "Beta 4.1: prioritize AMD's dedicated D3D memory sensor and ignore the known unreliable generic GPU Memory Usage counter; prefer effective GPU core clock; rank aggregate GPU utilization ahead of per-engine readings; expand sensor diagnostics to include GPU memory counters.",
    "pt": "Beta 4.1: priorizado o sensor AMD de memória D3D dedicada e ignorado o contador genérico de utilização de memória GPU, conhecido por leituras pouco fiáveis; dada prioridade ao clock efetivo da GPU; priorizada a utilização global face às leituras por motor; diagnóstico alargado aos contadores de memória da GPU.",
    "fr": "Bêta 4.1 : priorité au capteur AMD de mémoire D3D dédiée et exclusion du compteur générique de mémoire GPU peu fiable ; priorité à la fréquence effective du GPU ; priorité à l’utilisation globale plutôt qu’aux moteurs individuels ; diagnostics étendus aux compteurs mémoire du GPU.",
    "de": "Beta 4.1: AMD-Sensor für dedizierten D3D-Speicher priorisiert und unzuverlässiger allgemeiner GPU-Speichernutzungszähler ignoriert; effektiver GPU-Takt bevorzugt; gesamte GPU-Auslastung vor einzelnen Engines priorisiert; Diagnose um GPU-Speicherzähler erweitert.",
    "es": "Beta 4.1: se prioriza el sensor AMD de memoria D3D dedicada y se ignora el contador genérico de memoria GPU poco fiable; se prefiere el reloj efectivo de la GPU; se prioriza el uso global frente a motores individuales; se amplía el diagnóstico de contadores de memoria GPU."
}
for _lang in CHANGELOG_ENTRIES:
    CHANGELOG_ENTRIES[_lang] = [(v,d) for v,d in CHANGELOG_ENTRIES[_lang] if v not in ("8.15","9.0","9.0 Beta 1","9.0 Beta 2","9.0 Beta 3","9.0 Beta 4","9.0 Beta 4.1","8.14.23","8.14.22","8.14.21","8.14.20","8.14.19","8.14.18","8.14.17","8.14.16","8.14.15","8.14.10")]
    CHANGELOG_ENTRIES[_lang].extend([
        ("9.0 Beta 4.1", _900_BETA41_CHANGELOG.get(_lang, _900_BETA41_CHANGELOG["en"])),
        ("9.0 Beta 4", _900_BETA4_FIX_CHANGELOG.get(_lang, _900_BETA4_FIX_CHANGELOG["en"])),
        ("9.0 Beta 3", _900_BETA3_MERGED.get(_lang, _900_BETA3_MERGED["en"])),
        ("9.0 Beta 2", _900_CHANGELOG.get(_lang, _900_CHANGELOG["en"])),
        ("9.0 Beta 1", _900_BETA1_CHANGELOG.get(_lang, _900_BETA1_CHANGELOG["en"])),
        ("8.14.23", _823_CHANGELOG.get(_lang, _823_CHANGELOG["en"])),
        ("8.14.22", _822_CHANGELOG.get(_lang, _822_CHANGELOG["en"])),
        ("8.14.21", _821_CHANGELOG.get(_lang,_821_CHANGELOG["en"])),
        ("8.14.20", _820_CHANGELOG.get(_lang,_820_CHANGELOG["en"])),
        ("8.14.19", _819_CHANGELOG.get(_lang,_819_CHANGELOG["en"])),
        ("8.14.18", _818_CHANGELOG.get(_lang,_818_CHANGELOG["en"])),
        ("8.14.17", _817_CHANGELOG.get(_lang,_817_CHANGELOG["en"])),
        ("8.14.16", _816_CHANGELOG.get(_lang,_816_CHANGELOG["en"])),
        ("8.14.15", _815_CHANGELOG.get(_lang,_815_CHANGELOG["en"])),
        ("8.14.14", _814_CHANGELOG.get(_lang,_814_CHANGELOG["en"])),
        ("8.14.13", _813_CHANGELOG.get(_lang,_813_CHANGELOG["en"])),
        ("8.14.12", _812_CHANGELOG.get(_lang,_812_CHANGELOG["en"])),
        ("8.14.10", _810_CHANGELOG.get(_lang,_810_CHANGELOG["en"]))
    ])

def _version_key(v):
    try: return tuple(int(x) for x in re.findall(r"\d+", str(v)))
    except Exception: return (0,)
_100_ALPHA1_CHANGELOG = {
    "en": "Alpha 1: started the v10 sensor architecture. Added a provider-independent sensor contract, normalized readings and snapshots, isolated provider status/error handling, and a compatibility bridge that exposes Beta 4.1 readings in the new format. Existing acquisition and dashboard behavior remain unchanged; autonomous providers are not integrated yet.",
    "pt": "Alpha 1: iniciada a arquitetura de sensores da v10. Adicionado um contrato independente dos fornecedores, leituras e snapshots normalizados, gestão isolada do estado/erros de cada fornecedor e uma ponte de compatibilidade que disponibiliza as leituras da Beta 4.1 no novo formato. A aquisição atual e o comportamento do dashboard mantêm-se; os fornecedores autónomos ainda não foram integrados.",
    "fr": "Alpha 1 : début de l’architecture de capteurs v10. Ajout d’un contrat indépendant des fournisseurs, de mesures et instantanés normalisés, d’une gestion isolée des états/erreurs des fournisseurs et d’un adaptateur de compatibilité pour exposer les mesures de la Beta 4.1 au nouveau format. L’acquisition et le tableau de bord existants restent inchangés ; les fournisseurs autonomes ne sont pas encore intégrés.",
    "de": "Alpha 1: Beginn der v10-Sensorarchitektur. Ergänzt wurden ein anbieteroffener Sensorvertrag, normalisierte Messwerte und Snapshots, isolierte Status-/Fehlerbehandlung je Anbieter sowie eine Kompatibilitätsschicht für Messwerte aus Beta 4.1. Die bisherige Erfassung und das Dashboard bleiben unverändert; autonome Anbieter sind noch nicht integriert.",
    "es": "Alpha 1: inicio de la arquitectura de sensores v10. Se añade un contrato independiente del proveedor, lecturas e instantáneas normalizadas, gestión aislada del estado y los errores de cada proveedor y un adaptador de compatibilidad para exponer las lecturas de Beta 4.1 en el nuevo formato. La adquisición y el panel actuales permanecen sin cambios; todavía no se han integrado proveedores autónomos."
}
_100_ALPHA2_CHANGELOG = {
    "en": "Alpha 2: integrated the Nexus-managed LibreHardwareMonitor provider through a headless .NET bridge, with a versioned JSON-lines stream, cached background acquisition, provider status/error isolation, and process shutdown/restart handling. Raw LHM hardware and sensor identifiers are added to the normalized snapshot in parallel with the existing HWiNFO64 path; dashboard readings and layout are intentionally unchanged pending real-hardware validation. LibreHardwareMonitorLib is pinned to stable 0.9.6.",
    "pt": "Alpha 2: integrado o fornecedor LibreHardwareMonitor gerido pelo Nexus através de uma bridge .NET sem interface gráfica, com fluxo JSON Lines versionado, aquisição em segundo plano com cache, isolamento de estado/erros e gestão do encerramento/reinício do processo. Os identificadores originais de hardware e sensores LHM são acrescentados ao snapshot normalizado em paralelo com a fonte HWiNFO64 existente; as leituras visíveis e o layout do dashboard mantêm-se deliberadamente inalterados até à validação em hardware real. LibreHardwareMonitorLib fixado na versão estável 0.9.6.",
    "fr": "Alpha 2 : intégration du fournisseur LibreHardwareMonitor géré par Nexus via un pont .NET sans interface graphique, avec flux JSON Lines versionné, acquisition en arrière-plan avec cache, isolation des états/erreurs et gestion de l’arrêt/redémarrage du processus. Les identifiants LHM d’origine sont ajoutés à l’instantané normalisé en parallèle de la source HWiNFO64 existante ; les mesures visibles et la disposition du tableau de bord restent volontairement inchangées jusqu’à la validation sur matériel réel. LibreHardwareMonitorLib est fixé à la version stable 0.9.6.",
    "de": "Alpha 2: Integration des von Nexus verwalteten LibreHardwareMonitor-Anbieters über eine kopflose .NET-Bridge mit versioniertem JSON-Lines-Datenstrom, Hintergrunderfassung mit Cache, isolierter Status-/Fehlerbehandlung sowie Prozess-Stopp und -Neustart. Originale LHM-Hardware- und Sensor-IDs werden parallel zum bestehenden HWiNFO64-Pfad in den normalisierten Snapshot übernommen; sichtbare Dashboard-Werte und Layout bleiben bis zur Validierung auf echter Hardware unverändert. LibreHardwareMonitorLib ist auf die stabile Version 0.9.6 festgelegt.",
    "es": "Alpha 2: integrado el proveedor LibreHardwareMonitor gestionado por Nexus mediante un puente .NET sin interfaz gráfica, con flujo JSON Lines versionado, adquisición en segundo plano con caché, aislamiento de estados/errores y gestión del cierre/reinicio del proceso. Los identificadores originales de hardware y sensores LHM se incorporan a la instantánea normalizada en paralelo con la fuente HWiNFO64 existente; las lecturas visibles y el diseño del panel permanecen intencionadamente sin cambios hasta validarlos con hardware real. LibreHardwareMonitorLib queda fijado en la versión estable 0.9.6."
}
_100_ALPHA3_CHANGELOG = {
    'en': 'Alpha 3: added a hardware inventory independent of sensor readings, a normalized capability model and explicit sensor states (available, unavailable, unsupported, stale, suspect, error, not detected). The LHM provider now captures stderr separately, waits for a first valid snapshot, reports bridge health and preserves stale values as stale rather than dropping them. Bridge protocol v2 carries parent hardware identifiers for generic SuperIO-to-motherboard association; protocol v1 remains accepted. Added privacy-conscious diagnostic report export and broader automated coverage. Dashboard acquisition and layout remain unchanged.',
    'pt': 'Alpha 3: adicionado um inventário de hardware independente das leituras, um modelo normalizado de capacidades e estados explícitos dos sensores (disponível, indisponível, não suportado, desatualizado, suspeito, erro e não detetado). O fornecedor LHM passa a capturar stderr separadamente, aguardar pelo primeiro snapshot válido, reportar a saúde da bridge e preservar leituras antigas como desatualizadas em vez de as descartar. O protocolo v2 da bridge transmite identificadores dos dispositivos-pai para associação genérica entre SuperIO e motherboard; o protocolo v1 continua aceite. Adicionada exportação de diagnóstico com atenção à privacidade e maior cobertura de testes automatizados. A aquisição do dashboard e o respetivo layout mantêm-se inalterados.',
    'fr': 'Alpha 3 : ajout d’un inventaire matériel indépendant des mesures, d’un modèle normalisé des capacités et d’états explicites des capteurs (disponible, indisponible, non pris en charge, obsolète, suspect, erreur, non détecté). Le fournisseur LHM capture désormais stderr séparément, attend le premier instantané valide, expose l’état du pont et conserve les dernières mesures avec l’état obsolète au lieu de les supprimer. Le protocole v2 transmet les identifiants des matériels parents pour associer génériquement SuperIO et carte mère ; le protocole v1 reste accepté. Ajout d’un rapport de diagnostic respectueux de la confidentialité et d’une couverture de tests élargie. L’acquisition et la disposition du tableau de bord restent inchangées.',
    'de': 'Alpha 3: Ein Hardware-Inventar unabhängig von Sensormesswerten, ein normalisiertes Fähigkeitsmodell und explizite Sensorzustände (verfügbar, nicht verfügbar, nicht unterstützt, veraltet, verdächtig, Fehler, nicht erkannt) wurden ergänzt. Der LHM-Anbieter erfasst stderr nun separat, wartet auf den ersten gültigen Snapshot, meldet den Bridge-Status und kennzeichnet ältere Messwerte als veraltet, statt sie zu verwerfen. Bridge-Protokoll v2 überträgt Eltern-Hardwarekennungen für eine generische Zuordnung von SuperIO zur Hauptplatine; Protokoll v1 bleibt kompatibel. Datenschutzbewusste Diagnoseberichte und zusätzliche automatisierte Tests wurden ergänzt. Dashboard-Erfassung und Layout bleiben unverändert.',
    'es': 'Alpha 3: se añadió un inventario de hardware independiente de las lecturas, un modelo normalizado de capacidades y estados explícitos de sensores (disponible, no disponible, no compatible, obsoleto, sospechoso, error y no detectado). El proveedor LHM captura stderr por separado, espera al primer snapshot válido, informa del estado del puente y conserva las lecturas antiguas como obsoletas en lugar de descartarlas. El protocolo v2 del puente transmite identificadores de hardware padre para asociar genéricamente SuperIO y placa base; el protocolo v1 sigue siendo compatible. Se añadió la exportación de diagnósticos respetuosa con la privacidad y se amplió la cobertura de pruebas. La adquisición y el diseño del panel permanecen sin cambios.',
}

_100_ALPHA3_ENGINE_CHANGELOG = {
    'en': 'Alpha 3.1: the Nexus engine is now the only sensor source. The splash stays visible until hardware detection and the first complete reading are ready, so no card ever opens showing "detecting". HWiNFO, DXGI and WMI/PowerShell dependencies were removed from the dashboard path, along with the legacy compatibility adapter and the NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE switches. Added a direct launcher (ABRIR-NEXUS.vbs) and an optional shortcut that open the app with no console window or environment variables.',
    'pt': 'Alpha 3.1: a engine Nexus passa a ser a única fonte de sensores. O splash mantém-se visível até o hardware estar detetado e a primeira leitura completa estar pronta, pelo que nenhum cartão chega a abrir a dizer "a detetar". Foram removidas do caminho do dashboard as dependências HWiNFO, DXGI e WMI/PowerShell, bem como o adaptador de compatibilidade legacy e as opções NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE. Adicionado um lançador direto (ABRIR-NEXUS.vbs) e um atalho opcional que abrem a app sem janela de consola nem variáveis de ambiente.',
    'fr': 'Alpha 3.1 : le moteur Nexus devient l’unique source de capteurs. L’écran de démarrage reste visible jusqu’à la détection du matériel et la première mesure complète, afin qu’aucune carte n’affiche « détection ». Les dépendances HWiNFO, DXGI et WMI/PowerShell ont été retirées du tableau de bord, ainsi que l’adaptateur de compatibilité hérité et les options NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE. Ajout d’un lanceur direct (ABRIR-NEXUS.vbs) et d’un raccourci facultatif qui ouvrent l’application sans console ni variables d’environnement.',
    'de': 'Alpha 3.1: Die Nexus-Engine ist jetzt die einzige Sensorquelle. Der Splash bleibt sichtbar, bis die Hardware erkannt und der erste vollständige Messwert verfügbar ist – keine Karte öffnet mehr mit „wird erkannt“. HWiNFO-, DXGI- und WMI/PowerShell-Abhängigkeiten wurden aus dem Dashboard-Pfad entfernt, ebenso der Legacy-Kompatibilitätsadapter und die Schalter NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE. Neu sind ein direkter Starter (ABRIR-NEXUS.vbs) und eine optionale Verknüpfung, die die App ohne Konsolenfenster und ohne Umgebungsvariablen öffnen.',
    'es': 'Alpha 3.1: la engine Nexus pasa a ser la única fuente de sensores. La pantalla de inicio permanece visible hasta que el hardware esté detectado y la primera lectura completa esté lista, de modo que ninguna tarjeta se abre mostrando «detectando». Se eliminaron del panel las dependencias de HWiNFO, DXGI y WMI/PowerShell, además del adaptador de compatibilidad heredado y las opciones NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE. Se añade un lanzador directo (ABRIR-NEXUS.vbs) y un acceso directo opcional que abren la aplicación sin ventana de consola ni variables de entorno.',
}

_100_BETA4_CHANGELOG = {
    "en": "Beta 4: a complete visual and UX overhaul under a 'dark glass premium' design system. The window now has a branded header, a live status pill and top navigation by section (Overview / CPU / GPU / Cooling / Memory), with Ctrl+1…Ctrl+5 shortcuts. Cards use rounded glass surfaces, soft borders and hover states; values show large numbers with discreet units; CPU, GPU, RAM and liquid temperature gained ~3-minute sparklines. Cards have context menus and there is a quick '⋯' menu (settings, advanced settings, what's new, log folder). Settings and all dialogs were rebuilt with a readable sidebar navigation and consistent primary/secondary buttons. The splash and the window fade-in were redesigned. Existing configs migrate to the new palette automatically without losing custom colours. No new dependencies. The product is now called Nexus Pulse and ships as a single NexusPulse-InstallerV1.exe that installs the app, service and shortcuts and can install Python/PySide6 automatically. Values use the theme accent; amber/red appear only above warning thresholds. Coolant warns at 45 °C and is critical at 50 °C, bars use the same accent, and the background is cached to avoid flicker. Includes a first-run tour, accent presets, cleaner typography, two-column sensor panels, a memory summary and lighting explanations. The Cooling tab is now a lighting gallery: select an effect card to see an animated preview, its colour rules and current controls, then apply it. Added in this revision: a Sensors section with every engine reading (fans, disks, network, motherboard) and filters/search; CPU usage history shows 0–100%; clicking a card opens its section; the splash progress bar now enters and leaves smoothly. Includes a Windows installer and a built-in updater (manifest + SHA256, backup and automatic restart).",
    "pt": "Beta 4: renovação visual e de UX completa sobre um sistema de design 'dark glass premium'. A janela ganhou cabeçalho de marca, pílula de estado em direto e navegação por secções no topo (Visão geral / CPU / GPU / Arrefecimento / Memória), com atalhos Ctrl+1…Ctrl+5. Os cartões usam superfícies de vidro arredondadas, bordas suaves e estados de hover; os valores mostram números grandes com unidades discretas; CPU, GPU, RAM e temperatura do líquido ganharam sparklines de ~3 minutos de histórico. Os cartões têm menu de contexto e existe um menu rápido '⋯' (definições, definições avançadas, novidades, pasta de registos). As definições e todos os diálogos foram reconstruídos com navegação lateral legível e botões primários/secundários coerentes. O splash e a transição de entrada da janela foram redesenhados. As configurações existentes migram automaticamente para a nova paleta, sem perder cores personalizadas. Sem novas dependências. O produto passa a chamar-se Nexus Pulse e é distribuído como um único NexusPulse-InstallerV1.exe, que instala a app, o serviço e os atalhos e pode instalar Python/PySide6 automaticamente. Os valores usam a cor de destaque do tema; âmbar/vermelho só aparecem acima dos limites. O líquido avisa aos 45 °C e é crítico aos 50 °C, as barras usam a mesma cor e o fundo é cacheado para evitar flicker. Inclui tour inicial, predefinições de cor, tipografia mais limpa, sensores em duas colunas, resumo de memória e explicações dos efeitos de luz. A aba Arrefecimento é agora uma galeria de iluminação: escolhe um cartão para ver o preview animado, as regras de cor e os controlos atuais, e aplica o efeito. Incluído nesta revisão: secção Sensores com todas as leituras da engine (ventoinhas, discos, rede, placa-mãe) e filtros/pesquisa; o histórico de utilização do CPU mostra 0–100%; clicar num cartão abre a secção respetiva; a barra do splash entra e sai suavemente. Inclui instalador Windows e atualizações integradas (manifesto + SHA256, backup e reinício automático).",
    "fr": "Beta 4 : refonte visuelle et UX complète autour d'un système de design « dark glass premium ». La fenêtre dispose désormais d'un en-tête de marque, d'une pastille d'état en direct et d'une navigation par section en haut (Vue d'ensemble / CPU / GPU / Refroidissement / Mémoire), avec les raccourcis Ctrl+1…Ctrl+5. Les cartes utilisent des surfaces de verre arrondies, des bordures douces et des états de survol ; les valeurs affichent de grands nombres avec des unités discrètes ; CPU, GPU, RAM et température du liquide gagnent des sparklines d'environ 3 minutes. Les cartes ont un menu contextuel et un menu rapide « ⋯ » existe (paramètres, paramètres avancés, nouveautés, dossier des journaux). Les paramètres et toutes les boîtes de dialogue ont été reconstruits avec une navigation latérale lisible et des boutons cohérents. L'écran de démarrage et l'apparition de la fenêtre ont été repensés. Les configurations existantes migrent automatiquement vers la nouvelle palette sans perdre les couleurs personnalisées. Aucune nouvelle dépendance. Le produit s’appelle désormais Nexus Pulse et est livré sous la forme d’un seul NexusPulse-InstallerV1.exe qui installe l’application, le service et les raccourcis, et peut installer Python/PySide6 automatiquement. Les valeurs utilisent la couleur d’accent du thème ; l’ambre/rouge n’apparaît qu’au-delà des seuils. Le liquide avertit à 45 °C et devient critique à 50 °C, les barres utilisent la même couleur et le fond est mis en cache pour éviter le scintillement. Comprend une visite initiale, des préréglages d’accent, une typographie plus nette, des panneaux de capteurs à deux colonnes, un résumé mémoire et des explications des effets. L’onglet Refroidissement est maintenant une galerie d’éclairage : sélectionnez une carte pour voir un aperçu animé, les règles de couleur et les contrôles actuels, puis appliquez l’effet. Ajouté dans cette révision : une section Capteurs avec toutes les mesures du moteur (ventilateurs, disques, réseau, carte mère) et des filtres/recherche ; l’historique d’utilisation CPU affiche 0–100 % ; un clic sur une carte ouvre sa section ; la barre de démarrage entre et sort en douceur. Comprend un installateur Windows et un système de mises à jour intégré (manifeste + SHA256, sauvegarde et redémarrage automatique).",
    "de": "Beta 4: komplette visuelle und UX-Überarbeitung auf Basis eines „Dark Glass Premium“-Designsystems. Das Fenster hat jetzt einen Marken-Kopfbereich, eine Live-Statuspille und eine Navigation nach Bereichen oben (Übersicht / CPU / GPU / Kühlung / Speicher) mit den Tastenkürzeln Strg+1…Strg+5. Karten nutzen abgerundete Glasflächen, weiche Rahmen und Hover-Zustände; Werte zeigen große Zahlen mit dezenten Einheiten; CPU, GPU, RAM und Kühlmitteltemperatur erhalten Sparklines über etwa 3 Minuten. Karten haben Kontextmenüs, zusätzlich gibt es ein Schnellmenü „⋯“ (Einstellungen, erweiterte Einstellungen, Neuerungen, Protokollordner). Einstellungen und alle Dialoge wurden mit lesbarer Seitenleisten-Navigation und einheitlichen Schaltflächen neu aufgebaut. Splash und Fenstereinblendung wurden neu gestaltet. Bestehende Konfigurationen übernehmen die neue Palette automatisch, ohne eigene Farben zu verlieren. Keine neuen Abhängigkeiten. Das Produkt heißt jetzt Nexus Pulse und wird als einzelne NexusPulse-InstallerV1.exe geliefert, die App, Dienst und Verknüpfungen installiert und Python/PySide6 automatisch einrichten kann. Werte nutzen die Akzentfarbe des Themes; Amber/Rot erscheint nur oberhalb der Schwellenwerte. Kühlmittel warnt bei 45 °C und ist kritisch bei 50 °C, Balken nutzen dieselbe Farbe, und der Hintergrund wird zwischengespeichert, um Flackern zu vermeiden. Enthält eine Einführungstour, Akzent-Voreinstellungen, klarere Typografie, zweispaltige Sensorpanels, eine Speicherübersicht und Effekterklärungen. Der Kühlungs-Tab ist jetzt eine Lichtgalerie: Eine Effektkarte zeigt animierte Vorschau, Farbregeln und aktuelle Steuerung; danach anwenden. In dieser Revision: ein Sensoren-Bereich mit allen Engine-Messwerten (Lüfter, Datenträger, Netzwerk, Mainboard) samt Filtern/Suche; Der CPU-Auslastungsverlauf zeigt 0–100 %; ein Klick auf eine Karte öffnet den Bereich; der Splash-Balken läuft weich ein und aus. Enthält einen Windows-Installer und integrierte Updates (Manifest + SHA256, Backup und automatischer Neustart).",
    "es": "Beta 4: renovación visual y de UX completa sobre un sistema de diseño «dark glass premium». La ventana incorpora cabecera de marca, indicador de estado en directo y navegación por secciones arriba (Resumen / CPU / GPU / Refrigeración / Memoria), con atajos Ctrl+1…Ctrl+5. Las tarjetas usan superficies de vidrio redondeadas, bordes suaves y estados hover; los valores muestran números grandes con unidades discretas; CPU, GPU, RAM y temperatura del líquido incorporan sparklines de unos 3 minutos. Las tarjetas tienen menú contextual y existe un menú rápido «⋯» (ajustes, ajustes avanzados, novedades, carpeta de registros). Los ajustes y todos los diálogos se reconstruyeron con navegación lateral legible y botones coherentes. El splash y la aparición de la ventana se rediseñaron. Las configuraciones existentes migran automáticamente a la nueva paleta sin perder colores personalizados. Sin nuevas dependencias. El producto pasa a llamarse Nexus Pulse y se distribuye como un único NexusPulse-InstallerV1.exe que instala la app, el servicio y los accesos directos, y puede instalar Python/PySide6 automáticamente. Los valores usan el color de acento del tema; ámbar/rojo solo aparecen por encima de los umbrales. El líquido avisa a 45 °C y es crítico a 50 °C, las barras usan el mismo color y el fondo se cachea para evitar parpadeos. Incluye tour inicial, preajustes de acento, tipografía más limpia, paneles de sensores a dos columnas, resumen de memoria y explicaciones de los efectos. La pestaña Refrigeración es ahora una galería de iluminación: elige una tarjeta para ver la vista previa animada, las reglas de color y los controles actuales, y aplica el efecto. Añadido en esta revisión: sección Sensores con todas las lecturas de la engine (ventiladores, discos, red, placa base) y filtros/búsqueda; el historial de uso de CPU muestra 0–100 %; al hacer clic en una tarjeta se abre su sección; la barra del splash entra y sale suavemente. Incluye instalador de Windows y actualizaciones integradas (manifiesto + SHA256, copia de seguridad y reinicio automático).",
}

for _lang in CHANGELOG_ENTRIES:
    CHANGELOG_ENTRIES[_lang].append(("10.0 Alpha 1", _100_ALPHA1_CHANGELOG.get(_lang, _100_ALPHA1_CHANGELOG["en"])))
    CHANGELOG_ENTRIES[_lang].append(("10.0 Alpha 2", _100_ALPHA2_CHANGELOG.get(_lang, _100_ALPHA2_CHANGELOG["en"])))
    CHANGELOG_ENTRIES[_lang].append(("10.0 Alpha 3", _100_ALPHA3_CHANGELOG.get(_lang, _100_ALPHA3_CHANGELOG["en"])))
    CHANGELOG_ENTRIES[_lang].append(("10.0 Alpha 3.1", _100_ALPHA3_ENGINE_CHANGELOG.get(_lang, _100_ALPHA3_ENGINE_CHANGELOG["en"])))
    CHANGELOG_ENTRIES[_lang].append(("10.0 Beta 4", _100_BETA4_CHANGELOG.get(_lang, _100_BETA4_CHANGELOG["en"])))

for _lang,_items in CHANGELOG_ENTRIES.items():
    _uniq={v:d for v,d in _items}
    CHANGELOG_ENTRIES[_lang]=sorted(_uniq.items(), key=lambda x:_version_key(x[0]), reverse=True)

_FINAL_RUNTIME_TRANSLATIONS = {
    "en": {"liquidctl_unavailable":"Kraken/NZXT detected, but liquidctl is not available.", "startup_error_title":"Nexus Pulse — startup error", "startup_error_message":"The program encountered an error while starting.", "source_status":"Source status", "liquidctl_run_error":"liquidctl error: {error}", "command_run_error":"Command error: {error}"},
    "pt": {"liquidctl_unavailable":"Kraken/NZXT detetado, mas o liquidctl não está disponível.", "startup_error_title":"Nexus Pulse — erro de arranque", "startup_error_message":"O programa encontrou um erro ao iniciar.", "source_status":"Estado da fonte", "liquidctl_run_error":"Erro do liquidctl: {error}", "command_run_error":"Erro do comando: {error}"},
    "fr": {"liquidctl_unavailable":"Kraken/NZXT détecté, mais liquidctl n’est pas disponible.", "startup_error_title":"Nexus Pulse — erreur au démarrage", "startup_error_message":"Le programme a rencontré une erreur au démarrage.", "source_status":"État de la source", "liquidctl_run_error":"Erreur liquidctl : {error}", "command_run_error":"Erreur de commande : {error}"},
    "de": {"liquidctl_unavailable":"Kraken/NZXT erkannt, aber liquidctl ist nicht verfügbar.", "startup_error_title":"Nexus Pulse — Startfehler", "startup_error_message":"Beim Starten des Programms ist ein Fehler aufgetreten.", "source_status":"Quellenstatus", "liquidctl_run_error":"liquidctl-Fehler: {error}", "command_run_error":"Befehlsfehler: {error}"},
    "es": {"liquidctl_unavailable":"Kraken/NZXT detectado, pero liquidctl no está disponible.", "startup_error_title":"Nexus Pulse — error de inicio", "startup_error_message":"El programa encontró un error al iniciarse.", "source_status":"Estado de la fuente", "liquidctl_run_error":"Error de liquidctl: {error}", "command_run_error":"Error de comando: {error}"},
}
for _lang,_vals in _FINAL_RUNTIME_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{}).update(_vals)
_CORE_LOADING_TRANSLATIONS = {
    "en": "Detecting CPU cores…", "pt": "A detetar os cores do CPU…",
    "fr": "Détection des cœurs du CPU…", "de": "CPU-Kerne werden erkannt…",
    "es": "Detectando núcleos de CPU…"
}
for _lang,_value in _CORE_LOADING_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang,{})["detecting_cpu_cores"] = _value

# Arranque: o splash acompanha o motor Nexus até existir a primeira leitura.
_ENGINE_STARTUP_TRANSLATIONS = {
    "en": {
        "engine_connecting": "Connecting to the Nexus sensor engine…",
        "engine_inventory": "Reading hardware inventory…",
        "engine_waiting_data": "Waiting for the first sensor reading…",
        "engine_ready": "Nexus engine ready · live data",
        "engine_unavailable": "Nexus engine unavailable",
        "engine_timeout": "Hardware still being detected · showing the dashboard",
    },
    "pt": {
        "engine_connecting": "A ligar à engine Nexus…",
        "engine_inventory": "A ler o inventário de hardware…",
        "engine_waiting_data": "À espera da primeira leitura dos sensores…",
        "engine_ready": "Engine Nexus pronta · dados em direto",
        "engine_unavailable": "Engine Nexus indisponível",
        "engine_timeout": "Ainda a detetar hardware · a abrir o dashboard",
    },
    "fr": {
        "engine_connecting": "Connexion au moteur Nexus…",
        "engine_inventory": "Lecture de l’inventaire matériel…",
        "engine_waiting_data": "En attente de la première mesure…",
        "engine_ready": "Moteur Nexus prêt · données en direct",
        "engine_unavailable": "Moteur Nexus indisponible",
        "engine_timeout": "Matériel encore en détection · ouverture du tableau de bord",
    },
    "de": {
        "engine_connecting": "Verbindung zur Nexus-Engine…",
        "engine_inventory": "Hardware-Inventar wird gelesen…",
        "engine_waiting_data": "Warten auf den ersten Sensorwert…",
        "engine_ready": "Nexus-Engine bereit · Live-Daten",
        "engine_unavailable": "Nexus-Engine nicht verfügbar",
        "engine_timeout": "Hardware wird noch erkannt · Dashboard wird geöffnet",
    },
    "es": {
        "engine_connecting": "Conectando con la engine Nexus…",
        "engine_inventory": "Leyendo el inventario de hardware…",
        "engine_waiting_data": "Esperando la primera lectura de sensores…",
        "engine_ready": "Engine Nexus lista · datos en directo",
        "engine_unavailable": "Engine Nexus no disponible",
        "engine_timeout": "Aún detectando hardware · abriendo el panel",
    },
}
for _lang, _values in _ENGINE_STARTUP_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

# Beta 4 — cabeçalho, navegação por secções e estados do rodapé.
_BETA4_UI_TRANSLATIONS = {
    "en": {
        "nav_overview": "Overview", "nav_cpu": "CPU", "nav_gpu": "GPU",
        "nav_cooling": "Cooling", "nav_memory": "Memory",
        "nav_tooltip": "Show only this section (Ctrl+{index})",
        "badge_live": "Live", "badge_connecting": "Connecting…", "badge_offline": "Offline",
        "settings_subtitle": "Appearance, components and behaviour",
        "sparkline_tooltip": "Recent history (about 3 minutes)",
        "splash_hint": "Preparing sensors and the engine connection…",
        "menu_more": "More", "menu_settings": "Settings…",
        "menu_advanced": "Advanced settings…", "menu_logs": "Open log folder",
        "menu_whats_new": "What's new", "menu_configure_card": "Configure card…",
        "menu_focus": "Show only this section", "menu_collapse": "Collapse card",
        "menu_expand": "Expand card", "menu_overview": "Back to overview",
        "cpu_usage_label": "CPU usage", "sensors_title": "Engine sensors",
        "sensors_search": "Filter sensors…", "sensors_all": "All", "sensors_fans": "Fans",
        "nav_sensors": "Sensors", "sensors_value": "Value", "sensors_state": "State",
        "sensors_device": "Device", "sensors_empty": "No sensors match this filter.",
        "cat_motherboard": "Motherboard", "cat_storage": "Storage", "cat_network": "Network", "cat_fans": "Fans", "cat_other": "Other", "sensors_count": "{shown} of {total} sensors",
        "system_tab": "System", "about_engine": "Nexus engine · LibreHardwareMonitor (service pipe)",
        "group_temperatures": "Temperatures", "group_fans": "Fans", "group_loads": "Load", "group_clocks": "Clocks", "group_power": "Power", "group_voltage": "Voltage", "group_data": "Capacity", "group_other": "Other",
        "lighting_help_title": "How the lighting effects work", "lighting_help_intro": "The Kraken applies the effect to the ring, the logo or both. Each effect accepts a different number of colours.", "lighting_help_body": "Static — one or more fixed colours (Fixed, Super Fixed).\nBreathing — intensity rises and falls (Breathing, Super Breathing, Pulse).\nFade — smooth transitions between the chosen colours (Fading).\nSpectrum — the effect generates its own colours; your colours are not used (Spectrum Wave, Water Cooler).\nMarquee — a band of colour travels around the ring (Marquee 3–6, Covering Marquee).\nAlternating — two colours swap (Alternating, Moving Alternating, Tai Chi).\nMotion — animated segments (Loading, Wings).\n\nThe colour button is only enabled for effects that use custom colours. Speed and direction only appear when the effect supports them.", "lighting_help_footer": "Tip: with 'Both' selected, the ring and the logo share the same effect and colours.", "menu_tour": "Show introduction tour", "tour_title": "Welcome to Nexus Pulse", "tour_intro": "A quick tour of the main areas.", "tour_step1_title": "Overview", "tour_step1_text": "The dashboard shows cooling, CPU, GPU and memory. Values use the theme accent; amber/red appear only when a temperature or usage crosses a warning threshold.", "tour_step2_title": "Sections and cards", "tour_step2_text": "Use the top tabs (or Ctrl+1…6) to focus a section. Clicking a card opens its section. The ⋯ menu has settings, updates and the log folder.", "tour_step3_title": "Sensors", "tour_step3_text": "The Sensors tab lists every reading from the engine — fans, disks, network and motherboard — in two-column panels. Use the chips and search to filter.", "tour_step4_title": "Personalisation and alerts", "tour_step4_text": "In ⋯ → Settings you can change language, layout, transparency and the accent colour. Values use that accent; amber/red appear only as alerts (coolant warns at 45 °C, critical at 50 °C).", "tour_step": "Step {current} of {total}", "tour_back": "Back", "tour_next": "Next", "tour_finish": "Done", "tour_skip": "Skip tour", "accent_hint": "Values use this colour.", "memory_details": "Memory details", "memory_total": "Total", "memory_used": "In use", "memory_free": "Free", "memory_modules": "Modules",
        "menu_updates": "Check for updates…", "update_title": "Updates", "update_no_manifest": "No update manifest is configured. Add update.manifest_url to nexus_config.json or place update.json next to the app.", "update_error": "Could not check for updates.\n{error}", "update_latest": "You already have the latest version ({version}).", "update_available": "Version {version} is available.", "update_downloading": "Downloading update…", "update_bad_hash": "The downloaded file failed the SHA256 check and was discarded.", "update_ready": "Update downloaded. The app will close, apply it and reopen automatically.", "update_packaged": "Automatic updates are not available in packaged Linux builds. Download the latest release from the project's Releases page."
    },
    "pt": {
        "nav_overview": "Visão geral", "nav_cpu": "CPU", "nav_gpu": "GPU",
        "nav_cooling": "Arrefecimento", "nav_memory": "Memória",
        "nav_tooltip": "Mostrar apenas esta secção (Ctrl+{index})",
        "badge_live": "Em direto", "badge_connecting": "A ligar…", "badge_offline": "Sem ligação",
        "settings_subtitle": "Aparência, componentes e comportamento",
        "sparkline_tooltip": "Histórico recente (cerca de 3 minutos)",
        "splash_hint": "A preparar sensores e ligação à engine…",
        "menu_more": "Mais", "menu_settings": "Definições…",
        "menu_advanced": "Definições avançadas…", "menu_logs": "Abrir pasta de registos",
        "menu_whats_new": "Novidades", "menu_configure_card": "Configurar cartão…",
        "menu_focus": "Mostrar apenas esta secção", "menu_collapse": "Minimizar cartão",
        "menu_expand": "Expandir cartão", "menu_overview": "Voltar à visão geral",
        "cpu_usage_label": "Utilização do CPU", "sensors_title": "Sensores da engine",
        "sensors_search": "Filtrar sensores…", "sensors_all": "Todos", "sensors_fans": "Ventoinhas",
        "nav_sensors": "Sensores", "sensors_value": "Valor", "sensors_state": "Estado",
        "sensors_device": "Dispositivo", "sensors_empty": "Nenhum sensor corresponde ao filtro.",
        "cat_motherboard": "Placa-mãe", "cat_storage": "Discos", "cat_network": "Rede", "cat_fans": "Ventoinhas", "cat_other": "Outros", "sensors_count": "{shown} de {total} sensores",
        "system_tab": "Sistema", "about_engine": "Engine Nexus · LibreHardwareMonitor (serviço)",
        "group_temperatures": "Temperaturas", "group_fans": "Ventoinhas", "group_loads": "Carga", "group_clocks": "Frequências", "group_power": "Potência", "group_voltage": "Tensão", "group_data": "Capacidade", "group_other": "Outros",
        "lighting_help_title": "Como funcionam os efeitos de luz", "lighting_help_intro": "O Kraken aplica o efeito ao anel, ao logótipo ou a ambos. Cada efeito aceita um número diferente de cores.", "lighting_help_body": "Estático — uma ou mais cores fixas (Fixed, Super Fixed).\nRespiração — a intensidade sobe e desce (Breathing, Super Breathing, Pulse).\nTransição — passa suavemente entre as cores escolhidas (Fading).\nEspetro — o efeito gera as próprias cores; as tuas cores não são usadas (Spectrum Wave, Water Cooler).\nMarquee — uma faixa de cor percorre o anel (Marquee 3–6, Covering Marquee).\nAlternado — duas cores trocam entre si (Alternating, Moving Alternating, Tai Chi).\nMovimento — segmentos animados (Loading, Wings).\n\nO botão Cores só fica ativo nos efeitos que usam cores personalizadas. A velocidade e a direção só aparecem quando o efeito as suporta.", "lighting_help_footer": "Dica: com 'Ambos' selecionado, o anel e o logótipo partilham o mesmo efeito e as mesmas cores.", "menu_tour": "Ver tour de introdução", "tour_title": "Bem-vindo ao Nexus Pulse", "tour_intro": "Uma visita rápida às áreas principais.", "tour_step1_title": "Visão geral", "tour_step1_text": "O dashboard mostra arrefecimento, CPU, GPU e memória. Os valores usam a cor de destaque do tema; âmbar/vermelho só aparecem quando uma temperatura ou utilização passa um limite de aviso.", "tour_step2_title": "Secções e cartões", "tour_step2_text": "Usa as abas no topo (ou Ctrl+1…6) para focar uma secção. Clicar num cartão abre a secção respetiva. O menu ⋯ tem as definições, atualizações e a pasta de registos.", "tour_step3_title": "Sensores", "tour_step3_text": "A aba Sensores lista todas as leituras da engine — ventoinhas, discos, rede e placa-mãe — em painéis de duas colunas. Usa os chips e a pesquisa para filtrar.", "tour_step4_title": "Personalização e alertas", "tour_step4_text": "Em ⋯ → Definições podes mudar idioma, disposição, transparência e a cor de destaque. Os valores usam essa cor; âmbar/vermelho só aparecem em alerta (líquido avisa aos 45 °C e é crítico aos 50 °C).", "tour_step": "Passo {current} de {total}", "tour_back": "Anterior", "tour_next": "Seguinte", "tour_finish": "Concluir", "tour_skip": "Saltar tour", "accent_hint": "Os valores usam esta cor.", "memory_details": "Detalhes da memória", "memory_total": "Total", "memory_used": "Em uso", "memory_free": "Livre", "memory_modules": "Módulos",
        "menu_updates": "Verificar atualizações…", "update_title": "Atualizações", "update_no_manifest": "Não há manifesto de atualizações configurado. Define update.manifest_url no nexus_config.json ou coloca update.json ao lado da aplicação.", "update_error": "Não foi possível verificar atualizações.\n{error}", "update_latest": "Já tens a versão mais recente ({version}).", "update_available": "Está disponível a versão {version}.", "update_downloading": "A transferir a atualização…", "update_bad_hash": "O ficheiro transferido não passou na verificação SHA256 e foi descartado.", "update_ready": "Atualização transferida. A app vai fechar, aplicá-la e reabrir automaticamente.", "update_packaged": "As atualizações automáticas não estão disponíveis nas versões Linux empacotadas. Descarrega a versão mais recente na página de Releases do projeto."
    },
    "fr": {
        "nav_overview": "Vue d’ensemble", "nav_cpu": "CPU", "nav_gpu": "GPU",
        "nav_cooling": "Refroidissement", "nav_memory": "Mémoire",
        "nav_tooltip": "Afficher uniquement cette section (Ctrl+{index})",
        "badge_live": "En direct", "badge_connecting": "Connexion…", "badge_offline": "Hors ligne",
        "settings_subtitle": "Apparence, composants et comportement",
        "sparkline_tooltip": "Historique récent (environ 3 minutes)",
        "splash_hint": "Préparation des capteurs et de la connexion au moteur…",
        "menu_more": "Plus", "menu_settings": "Paramètres…",
        "menu_advanced": "Paramètres avancés…", "menu_logs": "Ouvrir le dossier des journaux",
        "menu_whats_new": "Nouveautés", "menu_configure_card": "Configurer la carte…",
        "menu_focus": "Afficher uniquement cette section", "menu_collapse": "Réduire la carte",
        "menu_expand": "Développer la carte", "menu_overview": "Retour à la vue d’ensemble",
        "cpu_usage_label": "Utilisation CPU", "sensors_title": "Capteurs du moteur",
        "sensors_search": "Filtrer les capteurs…", "sensors_all": "Tous", "sensors_fans": "Ventilateurs",
        "nav_sensors": "Capteurs", "sensors_value": "Valeur", "sensors_state": "État",
        "sensors_device": "Appareil", "sensors_empty": "Aucun capteur ne correspond à ce filtre.",
        "cat_motherboard": "Carte mère", "cat_storage": "Stockage", "cat_network": "Réseau", "cat_fans": "Ventilateurs", "cat_other": "Autres", "sensors_count": "{shown} sur {total} capteurs",
        "system_tab": "Système", "about_engine": "Moteur Nexus · LibreHardwareMonitor (service)",
        "group_temperatures": "Températures", "group_fans": "Ventilateurs", "group_loads": "Charge", "group_clocks": "Fréquences", "group_power": "Puissance", "group_voltage": "Tension", "group_data": "Capacité", "group_other": "Autres",
        "lighting_help_title": "Comment fonctionnent les effets de lumière", "lighting_help_intro": "Le Kraken applique l’effet à l’anneau, au logo ou aux deux. Chaque effet accepte un nombre de couleurs différent.", "lighting_help_body": "Statique — une ou plusieurs couleurs fixes (Fixed, Super Fixed).\nRespiration — l’intensité monte et descend (Breathing, Super Breathing, Pulse).\nFondu — transitions douces entre les couleurs choisies (Fading).\nSpectre — l’effet génère ses propres couleurs ; les vôtres ne sont pas utilisées (Spectrum Wave, Water Cooler).\nMarquee — une bande de couleur parcourt l’anneau (Marquee 3–6, Covering Marquee).\nAlterné — deux couleurs s’échangent (Alternating, Moving Alternating, Tai Chi).\nMouvement — segments animés (Loading, Wings).\n\nLe bouton Couleurs n’est actif que pour les effets qui utilisent des couleurs personnalisées. La vitesse et la direction n’apparaissent que si l’effet les prend en charge.", "lighting_help_footer": "Astuce : avec « Les deux », l’anneau et le logo partagent le même effet et les mêmes couleurs.", "menu_tour": "Afficher la visite d’introduction", "tour_title": "Bienvenue dans Nexus Pulse", "tour_intro": "Un aperçu rapide des zones principales.", "tour_step1_title": "Vue d’ensemble", "tour_step1_text": "Le tableau de bord montre le refroidissement, le CPU, le GPU et la mémoire. Les valeurs utilisent la couleur d’accent du thème ; l’ambre/rouge n’apparaît qu’au-delà d’un seuil.", "tour_step2_title": "Sections et cartes", "tour_step2_text": "Utilisez les onglets (ou Ctrl+1…6) pour cibler une section. Cliquer sur une carte ouvre sa section. Le menu ⋯ contient les paramètres, les mises à jour et le dossier des journaux.", "tour_step3_title": "Capteurs", "tour_step3_text": "L’onglet Capteurs liste toutes les mesures du moteur — ventilateurs, disques, réseau et carte mère — en panneaux à deux colonnes. Utilisez les filtres et la recherche.", "tour_step4_title": "Personnalisation et alertes", "tour_step4_text": "Dans ⋯ → Paramètres, changez la langue, la disposition, la transparence et la couleur d’accent. Les valeurs utilisent cette couleur ; l’ambre/rouge n’apparaît qu’en alerte (liquide à 45 °C, critique à 50 °C).", "tour_step": "Étape {current} sur {total}", "tour_back": "Retour", "tour_next": "Suivant", "tour_finish": "Terminer", "tour_skip": "Ignorer la visite", "accent_hint": "Les valeurs utilisent cette couleur.", "memory_details": "Détails de la mémoire", "memory_total": "Total", "memory_used": "Utilisée", "memory_free": "Libre", "memory_modules": "Modules",
        "menu_updates": "Vérifier les mises à jour…", "update_title": "Mises à jour", "update_no_manifest": "Aucun manifeste de mise à jour configuré. Ajoutez update.manifest_url à nexus_config.json ou placez update.json à côté de l’application.", "update_error": "Impossible de vérifier les mises à jour.\n{error}", "update_latest": "Vous avez déjà la dernière version ({version}).", "update_available": "La version {version} est disponible.", "update_downloading": "Téléchargement de la mise à jour…", "update_bad_hash": "Le fichier téléchargé a échoué à la vérification SHA256 et a été supprimé.", "update_ready": "Mise à jour téléchargée. L’application va se fermer, l’appliquer et redémarrer automatiquement.", "update_packaged": "Les mises à jour automatiques ne sont pas disponibles dans les versions Linux empaquetées. Téléchargez la dernière version depuis la page Releases du projet."
    },
    "de": {
        "nav_overview": "Übersicht", "nav_cpu": "CPU", "nav_gpu": "GPU",
        "nav_cooling": "Kühlung", "nav_memory": "Speicher",
        "nav_tooltip": "Nur diesen Bereich anzeigen (Strg+{index})",
        "badge_live": "Live", "badge_connecting": "Verbinden…", "badge_offline": "Offline",
        "settings_subtitle": "Erscheinungsbild, Komponenten und Verhalten",
        "sparkline_tooltip": "Aktueller Verlauf (etwa 3 Minuten)",
        "splash_hint": "Sensoren und Engine-Verbindung werden vorbereitet…",
        "menu_more": "Mehr", "menu_settings": "Einstellungen…",
        "menu_advanced": "Erweiterte Einstellungen…", "menu_logs": "Protokollordner öffnen",
        "menu_whats_new": "Neuerungen", "menu_configure_card": "Karte konfigurieren…",
        "menu_focus": "Nur diesen Bereich anzeigen", "menu_collapse": "Karte einklappen",
        "menu_expand": "Karte ausklappen", "menu_overview": "Zurück zur Übersicht",
        "cpu_usage_label": "CPU-Auslastung", "sensors_title": "Engine-Sensoren",
        "sensors_search": "Sensoren filtern…", "sensors_all": "Alle", "sensors_fans": "Lüfter",
        "nav_sensors": "Sensoren", "sensors_value": "Wert", "sensors_state": "Status",
        "sensors_device": "Gerät", "sensors_empty": "Kein Sensor entspricht diesem Filter.",
        "cat_motherboard": "Mainboard", "cat_storage": "Datenträger", "cat_network": "Netzwerk", "cat_fans": "Lüfter", "cat_other": "Sonstige", "sensors_count": "{shown} von {total} Sensoren",
        "system_tab": "System", "about_engine": "Nexus-Engine · LibreHardwareMonitor (Dienst)",
        "group_temperatures": "Temperaturen", "group_fans": "Lüfter", "group_loads": "Auslastung", "group_clocks": "Takte", "group_power": "Leistung", "group_voltage": "Spannung", "group_data": "Kapazität", "group_other": "Sonstige",
        "lighting_help_title": "So funktionieren die Lichteffekte", "lighting_help_intro": "Der Kraken wendet den Effekt auf Ring, Logo oder beides an. Jeder Effekt erlaubt eine andere Anzahl von Farben.", "lighting_help_body": "Statisch — eine oder mehrere feste Farben (Fixed, Super Fixed).\nAtmen — die Intensität steigt und fällt (Breathing, Super Breathing, Pulse).\nÜbergang — weiche Wechsel zwischen den gewählten Farben (Fading).\nSpektrum — der Effekt erzeugt eigene Farben; deine Farben werden nicht verwendet (Spectrum Wave, Water Cooler).\nMarquee — ein Farbband wandert um den Ring (Marquee 3–6, Covering Marquee).\nWechselnd — zwei Farben tauschen (Alternating, Moving Alternating, Tai Chi).\nBewegung — animierte Segmente (Loading, Wings).\n\nDie Farben-Schaltfläche ist nur bei Effekten aktiv, die eigene Farben nutzen. Geschwindigkeit und Richtung erscheinen nur, wenn der Effekt sie unterstützt.", "lighting_help_footer": "Tipp: Mit „Beides“ teilen Ring und Logo denselben Effekt und dieselben Farben.", "menu_tour": "Einführungstour anzeigen", "tour_title": "Willkommen bei Nexus Pulse", "tour_intro": "Ein kurzer Rundgang durch die wichtigsten Bereiche.", "tour_step1_title": "Übersicht", "tour_step1_text": "Das Dashboard zeigt Kühlung, CPU, GPU und Speicher. Werte nutzen die Akzentfarbe des Themes; Amber/Rot erscheint nur oberhalb eines Schwellenwerts.", "tour_step2_title": "Bereiche und Karten", "tour_step2_text": "Nutze die Tabs (oder Strg+1…6), um einen Bereich zu fokussieren. Ein Klick auf eine Karte öffnet den Bereich. Das ⋯-Menü enthält Einstellungen, Updates und den Protokollordner.", "tour_step3_title": "Sensoren", "tour_step3_text": "Der Sensoren-Tab listet alle Messwerte der Engine — Lüfter, Datenträger, Netzwerk und Mainboard — in zweispaltigen Panels. Filter und Suche helfen beim Eingrenzen.", "tour_step4_title": "Personalisierung und Alarme", "tour_step4_text": "Unter ⋯ → Einstellungen änderst du Sprache, Layout, Transparenz und die Akzentfarbe. Werte nutzen diese Farbe; Amber/Rot erscheint nur als Alarm (Kühlmittel 45 °C, kritisch 50 °C).", "tour_step": "Schritt {current} von {total}", "tour_back": "Zurück", "tour_next": "Weiter", "tour_finish": "Fertig", "tour_skip": "Tour überspringen", "accent_hint": "Werte verwenden diese Farbe.", "memory_details": "Speicherdetails", "memory_total": "Gesamt", "memory_used": "Belegt", "memory_free": "Frei", "memory_modules": "Module",
        "menu_updates": "Nach Updates suchen…", "update_title": "Updates", "update_no_manifest": "Kein Update-Manifest konfiguriert. Setze update.manifest_url in nexus_config.json oder lege update.json neben die Anwendung.", "update_error": "Updates konnten nicht geprüft werden.\n{error}", "update_latest": "Die neueste Version ({version}) ist bereits installiert.", "update_available": "Version {version} ist verfügbar.", "update_downloading": "Update wird heruntergeladen…", "update_bad_hash": "Die heruntergeladene Datei hat die SHA256-Prüfung nicht bestanden und wurde verworfen.", "update_ready": "Update heruntergeladen. Die App schließt, wendet es an und startet automatisch neu.", "update_packaged": "Automatische Updates sind in paketierten Linux-Builds nicht verfügbar. Lade die neueste Version von der Releases-Seite des Projekts herunter."
    },
    "es": {
        "nav_overview": "Resumen", "nav_cpu": "CPU", "nav_gpu": "GPU",
        "nav_cooling": "Refrigeración", "nav_memory": "Memoria",
        "nav_tooltip": "Mostrar solo esta sección (Ctrl+{index})",
        "badge_live": "En directo", "badge_connecting": "Conectando…", "badge_offline": "Sin conexión",
        "settings_subtitle": "Apariencia, componentes y comportamiento",
        "sparkline_tooltip": "Historial reciente (unos 3 minutos)",
        "splash_hint": "Preparando sensores y la conexión con la engine…",
        "menu_more": "Más", "menu_settings": "Ajustes…",
        "menu_advanced": "Ajustes avanzados…", "menu_logs": "Abrir carpeta de registros",
        "menu_whats_new": "Novedades", "menu_configure_card": "Configurar tarjeta…",
        "menu_focus": "Mostrar solo esta sección", "menu_collapse": "Contraer tarjeta",
        "menu_expand": "Expandir tarjeta", "menu_overview": "Volver al resumen",
        "cpu_usage_label": "Uso de CPU", "sensors_title": "Sensores de la engine",
        "sensors_search": "Filtrar sensores…", "sensors_all": "Todos", "sensors_fans": "Ventiladores",
        "nav_sensors": "Sensores", "sensors_value": "Valor", "sensors_state": "Estado",
        "sensors_device": "Dispositivo", "sensors_empty": "Ningún sensor coincide con el filtro.",
        "cat_motherboard": "Placa base", "cat_storage": "Discos", "cat_network": "Red", "cat_fans": "Ventiladores", "cat_other": "Otros", "sensors_count": "{shown} de {total} sensores",
        "system_tab": "Sistema", "about_engine": "Engine Nexus · LibreHardwareMonitor (servicio)",
        "group_temperatures": "Temperaturas", "group_fans": "Ventiladores", "group_loads": "Carga", "group_clocks": "Frecuencias", "group_power": "Potencia", "group_voltage": "Tensión", "group_data": "Capacidad", "group_other": "Otros",
        "lighting_help_title": "Cómo funcionan los efectos de luz", "lighting_help_intro": "El Kraken aplica el efecto al anillo, al logotipo o a ambos. Cada efecto acepta un número distinto de colores.", "lighting_help_body": "Estático — uno o varios colores fijos (Fixed, Super Fixed).\nRespiración — la intensidad sube y baja (Breathing, Super Breathing, Pulse).\nTransición — pasa suavemente entre los colores elegidos (Fading).\nEspectro — el efecto genera sus propios colores; los tuyos no se usan (Spectrum Wave, Water Cooler).\nMarquee — una banda de color recorre el anillo (Marquee 3–6, Covering Marquee).\nAlternado — dos colores se intercambian (Alternating, Moving Alternating, Tai Chi).\nMovimiento — segmentos animados (Loading, Wings).\n\nEl botón Colores solo se activa en los efectos que usan colores personalizados. La velocidad y la dirección solo aparecen si el efecto las admite.", "lighting_help_footer": "Consejo: con «Ambos», el anillo y el logotipo comparten el mismo efecto y los mismos colores.", "menu_tour": "Ver tour de introducción", "tour_title": "Bienvenido a Nexus Pulse", "tour_intro": "Un recorrido rápido por las áreas principales.", "tour_step1_title": "Resumen", "tour_step1_text": "El panel muestra refrigeración, CPU, GPU y memoria. Los valores usan el color de acento del tema; ámbar/rojo solo aparecen al superar un umbral.", "tour_step2_title": "Secciones y tarjetas", "tour_step2_text": "Usa las pestañas (o Ctrl+1…6) para enfocar una sección. Al hacer clic en una tarjeta se abre su sección. El menú ⋯ tiene ajustes, actualizaciones y la carpeta de registros.", "tour_step3_title": "Sensores", "tour_step3_text": "La pestaña Sensores lista todas las lecturas de la engine — ventiladores, discos, red y placa base — en paneles de dos columnas. Usa los filtros y la búsqueda.", "tour_step4_title": "Personalización y alertas", "tour_step4_text": "En ⋯ → Ajustes puedes cambiar idioma, disposición, transparencia y el color de acento. Los valores usan ese color; ámbar/rojo solo aparecen como alerta (líquido avisa a 45 °C, crítico a 50 °C).", "tour_step": "Paso {current} de {total}", "tour_back": "Atrás", "tour_next": "Siguiente", "tour_finish": "Terminar", "tour_skip": "Saltar tour", "accent_hint": "Los valores usan este color.", "memory_details": "Detalles de la memoria", "memory_total": "Total", "memory_used": "En uso", "memory_free": "Libre", "memory_modules": "Módulos",
        "menu_updates": "Buscar actualizaciones…", "update_title": "Actualizaciones", "update_no_manifest": "No hay manifiesto de actualizaciones configurado. Añade update.manifest_url a nexus_config.json o coloca update.json junto a la aplicación.", "update_error": "No se pudieron buscar actualizaciones.\n{error}", "update_latest": "Ya tienes la versión más reciente ({version}).", "update_available": "La versión {version} está disponible.", "update_downloading": "Descargando la actualización…", "update_bad_hash": "El archivo descargado no superó la verificación SHA256 y fue descartado.", "update_ready": "Actualización descargada. La app se cerrará, la aplicará y se reabrirá automáticamente.", "update_packaged": "Las actualizaciones automáticas no están disponibles en las versiones Linux empaquetadas. Descarga la última versión desde la página de Releases del proyecto."
    },
}
for _lang, _values in _BETA4_UI_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_EFFECT_I18N = {'en': {'effects_title': 'Lighting effects', 'effect_quick_guide': 'Quick guide', 'effect_back': 'Back', 'effect_apply': 'Apply effect', 'effect_auto': 'Auto', 'effect_off_short': 'Off', 'effect_colors_short': '{count} colours', 'effect_colors_none': 'This effect generates its own colours; custom colours are not used.', 'effect_colors_custom': 'Up to {count} custom colours.', 'effect_colors_range': 'Colours: {min}–{max}.', 'effect_speed_yes': 'Speed: adjustable', 'effect_speed_no': 'Speed: fixed', 'effect_direction_yes': 'Direction: adjustable', 'effect_direction_no': 'Direction: fixed', 'effect_desc_off': 'Turns the lighting off.', 'effect_desc_static': 'One or more fixed colours, without animation.', 'effect_desc_breathing': 'Brightness rises and falls smoothly.', 'effect_desc_fade': 'Crossfades between the selected colours.', 'effect_desc_spectrum': 'Generated rainbow; custom colours are ignored.', 'effect_desc_water': 'Generated blue/cyan tones; custom colours are ignored.', 'effect_desc_wave': 'A wave of colour and brightness runs around the ring.', 'effect_desc_marquee': 'A short band of colour travels around the ring.', 'effect_desc_covering': 'The colour fills the ring progressively, then restarts.', 'effect_desc_alternating': 'Two colours alternate; the moving variant shifts the pattern.', 'effect_desc_pulse': 'A quick flash that fades before repeating.', 'effect_desc_taichi': 'Two halves of the ring use the two selected colours.', 'effect_desc_loading': 'A small block rotates like a loading spinner.', 'effect_desc_wings': 'Symmetric segments open and close from the centre.'}, 'pt': {'effects_title': 'Efeitos de luz', 'effect_quick_guide': 'Guia rápido', 'effect_back': 'Voltar', 'effect_apply': 'Aplicar efeito', 'effect_auto': 'Automáticas', 'effect_off_short': 'Desligado', 'effect_colors_short': '{count} cores', 'effect_colors_none': 'Este efeito gera as próprias cores; as cores personalizadas não são usadas.', 'effect_colors_custom': 'Até {count} cores personalizadas.', 'effect_colors_range': 'Cores: {min}–{max}.', 'effect_speed_yes': 'Velocidade: ajustável', 'effect_speed_no': 'Velocidade: fixa', 'effect_direction_yes': 'Direção: ajustável', 'effect_direction_no': 'Direção: fixa', 'effect_desc_off': 'Desliga a iluminação.', 'effect_desc_static': 'Uma ou mais cores fixas, sem animação.', 'effect_desc_breathing': 'A intensidade sobe e desce suavemente.', 'effect_desc_fade': 'Transição suave entre as cores escolhidas.', 'effect_desc_spectrum': 'Arco-íris gerado pelo controlador; as cores personalizadas são ignoradas.', 'effect_desc_water': 'Tons de azul/ciano gerados; as cores personalizadas são ignoradas.', 'effect_desc_wave': 'Uma onda de cor/intensidade percorre o anel.', 'effect_desc_marquee': 'Uma faixa curta de cor percorre o anel.', 'effect_desc_covering': 'A cor preenche o anel de forma progressiva e recomeça.', 'effect_desc_alternating': 'Duas cores alternam; a variante móvel desloca o padrão.', 'effect_desc_pulse': 'Um flash rápido que se apaga antes de repetir.', 'effect_desc_taichi': 'Duas metades do anel usam as duas cores escolhidas.', 'effect_desc_loading': 'Um bloco pequeno roda como um indicador de carregamento.', 'effect_desc_wings': 'Segmentos simétricos abrem e fecham a partir do centro.'}, 'fr': {'effects_title': 'Effets de lumière', 'effect_quick_guide': 'Guide rapide', 'effect_back': 'Retour', 'effect_apply': 'Appliquer l’effet', 'effect_auto': 'Auto', 'effect_off_short': 'Éteint', 'effect_colors_short': '{count} couleurs', 'effect_colors_none': 'Cet effet génère ses propres couleurs ; les couleurs personnalisées ne sont pas utilisées.', 'effect_colors_custom': 'Jusqu’à {count} couleurs personnalisées.', 'effect_colors_range': 'Couleurs : {min}–{max}.', 'effect_speed_yes': 'Vitesse : réglable', 'effect_speed_no': 'Vitesse : fixe', 'effect_direction_yes': 'Direction : réglable', 'effect_direction_no': 'Direction : fixe', 'effect_desc_off': 'Éteint l’éclairage.', 'effect_desc_static': 'Une ou plusieurs couleurs fixes, sans animation.', 'effect_desc_breathing': 'L’intensité monte et descend doucement.', 'effect_desc_fade': 'Fondu entre les couleurs choisies.', 'effect_desc_spectrum': 'Arc-en-ciel généré ; les couleurs personnalisées sont ignorées.', 'effect_desc_water': 'Tons bleu/cyan générés ; les couleurs personnalisées sont ignorées.', 'effect_desc_wave': 'Une onde de couleur et d’intensité parcourt l’anneau.', 'effect_desc_marquee': 'Une courte bande de couleur parcourt l’anneau.', 'effect_desc_covering': 'La couleur remplit l’anneau progressivement, puis recommence.', 'effect_desc_alternating': 'Deux couleurs alternent ; la variante mobile décale le motif.', 'effect_desc_pulse': 'Un flash rapide qui s’éteint avant de recommencer.', 'effect_desc_taichi': 'Deux moitiés de l’anneau utilisent les deux couleurs choisies.', 'effect_desc_loading': 'Un petit bloc tourne comme un indicateur de chargement.', 'effect_desc_wings': 'Des segments symétriques s’ouvrent et se ferment depuis le centre.'}, 'de': {'effects_title': 'Lichteffekte', 'effect_quick_guide': 'Kurzanleitung', 'effect_back': 'Zurück', 'effect_apply': 'Effekt anwenden', 'effect_auto': 'Auto', 'effect_off_short': 'Aus', 'effect_colors_short': '{count} Farben', 'effect_colors_none': 'Dieser Effekt erzeugt eigene Farben; benutzerdefinierte Farben werden nicht verwendet.', 'effect_colors_custom': 'Bis zu {count} eigene Farben.', 'effect_colors_range': 'Farben: {min}–{max}.', 'effect_speed_yes': 'Geschwindigkeit: einstellbar', 'effect_speed_no': 'Geschwindigkeit: fest', 'effect_direction_yes': 'Richtung: einstellbar', 'effect_direction_no': 'Richtung: fest', 'effect_desc_off': 'Schaltet die Beleuchtung aus.', 'effect_desc_static': 'Eine oder mehrere feste Farben, ohne Animation.', 'effect_desc_breathing': 'Die Helligkeit steigt und fällt sanft.', 'effect_desc_fade': 'Überblendung zwischen den gewählten Farben.', 'effect_desc_spectrum': 'Erzeugter Regenbogen; eigene Farben werden ignoriert.', 'effect_desc_water': 'Erzeugte Blau-/Cyan-Töne; eigene Farben werden ignoriert.', 'effect_desc_wave': 'Eine Welle aus Farbe und Helligkeit läuft um den Ring.', 'effect_desc_marquee': 'Ein kurzes Farbband wandert um den Ring.', 'effect_desc_covering': 'Die Farbe füllt den Ring schrittweise und beginnt neu.', 'effect_desc_alternating': 'Zwei Farben wechseln; die bewegte Variante verschiebt das Muster.', 'effect_desc_pulse': 'Ein kurzer Blitz, der vor der Wiederholung verblasst.', 'effect_desc_taichi': 'Zwei Ringhälften nutzen die beiden gewählten Farben.', 'effect_desc_loading': 'Ein kleiner Block dreht wie ein Ladeindikator.', 'effect_desc_wings': 'Symmetrische Segmente öffnen und schließen sich von der Mitte.'}, 'es': {'effects_title': 'Efectos de luz', 'effect_quick_guide': 'Guía rápida', 'effect_back': 'Volver', 'effect_apply': 'Aplicar efecto', 'effect_auto': 'Automáticas', 'effect_off_short': 'Apagado', 'effect_colors_short': '{count} colores', 'effect_colors_none': 'Este efecto genera sus propios colores; los personalizados no se usan.', 'effect_colors_custom': 'Hasta {count} colores personalizados.', 'effect_colors_range': 'Colores: {min}–{max}.', 'effect_speed_yes': 'Velocidad: ajustable', 'effect_speed_no': 'Velocidad: fija', 'effect_direction_yes': 'Dirección: ajustable', 'effect_direction_no': 'Dirección: fija', 'effect_desc_off': 'Apaga la iluminación.', 'effect_desc_static': 'Uno o varios colores fijos, sin animación.', 'effect_desc_breathing': 'La intensidad sube y baja suavemente.', 'effect_desc_fade': 'Transición suave entre los colores elegidos.', 'effect_desc_spectrum': 'Arcoíris generado; los colores personalizados se ignoran.', 'effect_desc_water': 'Tonos azul/cian generados; los colores personalizados se ignoran.', 'effect_desc_wave': 'Una onda de color e intensidad recorre el anillo.', 'effect_desc_marquee': 'Una banda corta de color recorre el anillo.', 'effect_desc_covering': 'El color llena el anillo progresivamente y reinicia.', 'effect_desc_alternating': 'Dos colores alternan; la variante móvil desplaza el patrón.', 'effect_desc_pulse': 'Un destello rápido que se apaga antes de repetir.', 'effect_desc_taichi': 'Dos mitades del anillo usan los dos colores elegidos.', 'effect_desc_loading': 'Un bloque pequeño gira como un indicador de carga.', 'effect_desc_wings': 'Segmentos simétricos se abren y cierran desde el centro.'}}
for _lang, _values in _EFFECT_I18N.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_EFFECT_UI_EXTRA = {
    "en": {"effect_controls": "Controls", "effect_colors_one": "1 colour",
           "effect_colors_custom_one": "1 custom colour.",
           "effect_colors_exact": "Exactly {count} colours."},
    "pt": {"effect_controls": "Controlos", "effect_colors_one": "1 cor",
           "effect_colors_custom_one": "1 cor personalizada.",
           "effect_colors_exact": "Exatamente {count} cores."},
    "fr": {"effect_controls": "Contrôles", "effect_colors_one": "1 couleur",
           "effect_colors_custom_one": "1 couleur personnalisée.",
           "effect_colors_exact": "Exactement {count} couleurs."},
    "de": {"effect_controls": "Steuerung", "effect_colors_one": "1 Farbe",
           "effect_colors_custom_one": "1 eigene Farbe.",
           "effect_colors_exact": "Genau {count} Farben."},
    "es": {"effect_controls": "Controles", "effect_colors_one": "1 color",
           "effect_colors_custom_one": "1 color personalizado.",
           "effect_colors_exact": "Exactamente {count} colores."},
}
for _lang, _values in _EFFECT_UI_EXTRA.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_COOLING_UI_EXTRA = {
    "en": {
        "effects_hint": "Select an effect to see how it works.",
        "air_cooling_note": "No watercooler detected. Motherboard fan readings appear below; fan-curve control is unavailable without a supported controller.",
    },
    "pt": {
        "effects_hint": "Seleciona um efeito para ver como funciona.",
        "air_cooling_note": "Sem watercooler detetado. As ventoinhas da motherboard aparecem abaixo; o controlo de curva não está disponível sem um controlador suportado.",
    },
    "fr": {
        "effects_hint": "Sélectionnez un effet pour voir son fonctionnement.",
        "air_cooling_note": "Aucun watercooling détecté. Les ventilateurs de la carte mère apparaissent ci-dessous ; le contrôle de courbe n’est pas disponible sans contrôleur pris en charge.",
    },
    "de": {
        "effects_hint": "Wähle einen Effekt, um seine Funktionsweise zu sehen.",
        "air_cooling_note": "Keine Wasserkühlung erkannt. Die Lüfter des Mainboards erscheinen unten; eine Lüfterkurven-Steuerung ist ohne unterstützten Controller nicht verfügbar.",
    },
    "es": {
        "effects_hint": "Selecciona un efecto para ver cómo funciona.",
        "air_cooling_note": "No se detectó refrigeración líquida. Los ventiladores de la placa base aparecen abajo; el control de curva no está disponible sin un controlador compatible.",
    },
}
for _lang, _values in _COOLING_UI_EXTRA.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)
_CUSTOM_CARD_TRANSLATIONS = {
    "en": {
        "add_card_button": "Add card",
        "add_card_title": "Add custom card",
        "add_card_hint": "Choose a device to show its sensors in this card.",
        "add_card_empty": "No selectable devices found.",
        "custom_card_default_title": "Custom device",
    },
    "pt": {
        "add_card_button": "Adicionar card",
        "add_card_title": "Adicionar card personalizado",
        "add_card_hint": "Escolhe um dispositivo para mostrar os seus sensores neste card.",
        "add_card_empty": "Não há dispositivos selecionáveis disponíveis.",
        "custom_card_default_title": "Dispositivo personalizado",
    },
    "fr": {
        "add_card_button": "Ajouter un carte",
        "add_card_title": "Ajouter un carte personnalisé",
        "add_card_hint": "Choisissez un appareil pour afficher ses capteurs dans cette carte.",
        "add_card_empty": "Aucun appareil sélectionnable trouvé.",
        "custom_card_default_title": "Appareil personnalisé",
    },
    "de": {
        "add_card_button": "Karte hinzufügen",
        "add_card_title": "Benutzerdefiniertes Element hinzufügen",
        "add_card_hint": "Wähle ein Gerät, um seine Sensoren in dieser Karte anzuzeigen.",
        "add_card_empty": "Keine auswählbaren Geräte gefunden.",
        "custom_card_default_title": "Benutzerdefiniertes Gerät",
    },
    "es": {
        "add_card_button": "Añadir tarjeta",
        "add_card_title": "Añadir tarjeta personalizada",
        "add_card_hint": "Elige un dispositivo para mostrar sus sensores en esta tarjeta.",
        "add_card_empty": "No se encontraron dispositivos seleccionables.",
        "custom_card_default_title": "Dispositivo personalizado",
    },
}
for _lang, _values in _CUSTOM_CARD_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)


_NEXUS_BETA3_FIX_TRANSLATIONS = {'en': {'debug_gpu_notice': 'GPU readings are disabled in DEBUG and shown as N/A; only CPU, RAM and cooling '
                            'are simulated.',
        'debug_gpu_real': 'GPU readings are disabled in DEBUG and shown as N/A.',
        'gpu_not_simulated': 'GPU N/A · disabled in DEBUG',
        'gpu_debug_unavailable': 'GPU N/A · disabled in DEBUG',
        'gpu_not_detected': '⚠ GPU no longer detected. Waiting for it to return…',
        'gpu_memory_temp': 'GPU memory temperature',
        'metric_visibility': 'Metric visibility…',
        'metrics_expanded': 'Expanded card',
        'metrics_collapsed': 'Minimized summary',
        'metrics_help': 'Choose which readings appear in each card view.',
        'metric_pump': 'Pump speed',
        'metric_fan': 'Fan speed',
        'metric_liquid': 'Liquid temperature',
        'metric_cpu_fan': 'CPU fan speed',
        'metric_cpu_temp': 'CPU temperature',
        'metric_cpu_power': 'CPU power',
        'metric_core_summary': 'Core summary',
        'metric_core_details': 'Individual core readings',
        'metric_cpu_usage': 'CPU usage average',
        'metric_cpu_clock': 'Average core clock',
        'metric_gpu_temp': 'GPU die temperature',
        'metric_gpu_hotspot': 'GPU hotspot',
        'metric_gpu_usage': 'GPU utilization',
        'metric_vram_usage': 'VRAM utilization',
        'metric_vram_temp': 'VRAM temperature',
        'metric_vram_clock': 'VRAM clock',
        'metric_gpu_clock': 'GPU clock',
        'metric_gpu_power': 'GPU power',
        'metric_ram_usage': 'RAM utilization',
        'metric_dimm_temps': 'RAM modules',
        'metric_ram_power': 'RAM power',
        'usage_thresholds': 'Utilization thresholds',
        'ram_usage_warn': 'RAM · warning (%)',
        'ram_usage_crit': 'RAM · critical (%)',
        'gpu_usage_warn': 'GPU · warning (%)',
        'gpu_usage_crit': 'GPU · critical (%)',
        'vram_usage_warn': 'VRAM · warning (%)',
        'vram_usage_crit': 'VRAM · critical (%)',
        'colors_customizable': 'This effect supports custom colours.',
        'direction_not_supported': 'Direction is not supported by this effect.',
        'beta': 'BETA',
        'settings_title': 'Nexus Pulse — Settings',
        'appearance_title': 'Nexus appearance',
        'card_transparency': 'Card transparency',
        'background_opacity': 'Background opacity',
        'background_image_optional': 'Background image (optional)',
        'choose_image': 'Choose image…',
        'background_theme': 'Background theme',
        'settings_advanced_note': 'Language, thermal thresholds and diagnostic mode are available in '
                                  'Advanced settings.',
        'advanced_settings': 'Advanced settings…',
        'appearance_tab': 'Nexus appearance',
        'component_names_help': 'Change the names shown on the cards. Leave a field empty to use automatic '
                                'detection.',
        'cooling_label': 'Cooling',
        'cpu_label': 'Processor',
        'gpu_label': 'Graphics card',
        'memory_label': 'Memory',
        'dimms_not_detected': 'No DIMM modules have been detected yet.',
        'components_tab': 'Components',
        'cancel': 'Cancel',
        'apply': 'Apply',
        'save': 'Save',
        'applied': 'Changes applied.',
        'choose_background_title': 'Choose background image',
        'image_filter': 'Images (*.png *.jpg *.jpeg *.bmp *.webp)',
        'card_size_title': 'Card size · {card}',
        'reset_normal': 'Restore normal',
        'led_colors_title': 'LED colours',
        'color_number': 'Colour {number}   {color}',
        'no_custom_led_colors': 'This lighting mode does not use custom colours.',
        'fan_curve_title': 'Fan curve',
        'fan_curve_help': 'Coolant temperature ({unit}) and fan speed (%).',
        'liquid_temperature': 'Coolant temperature ({unit})',
        'fan_speed': 'Speed (%)',
        'add_point': 'Add point',
        'remove_point': 'Remove point',
        'invalid_curve': 'Invalid curve',
        'check_curve_values': 'Check the curve values.',
        'curve_two_points': 'The curve must contain at least two points.',
        'advanced_settings_title': 'Nexus Pulse — Advanced settings',
        'language': 'Language',
        'layout': 'Layout',
        'adaptive_layout': 'Grid Style',
        'one_column': 'Single column',
        'general_card_size': 'General card size',
        'compact': 'Compact',
        'large': 'Large',
        'custom': 'Custom',
        'interface_scale': 'Interface scale (%)',
        'refresh_interval': 'Refresh interval (s)',
        'backup_copies': 'Configuration backup copies',
        'layout_profile': 'Layout profile',
        'export_profile': 'Export profile…',
        'import_profile': 'Import profile…',
        'interface_tab': 'Interface',
        'theme_colors': 'Colours',
        'accent': 'Accent',
        'background': 'Background',
        'cards': 'Cards',
        'text': 'Text',
        'secondary_text': 'Secondary text',
        'normal': 'Normal',
        'warning': 'Warning',
        'critical': 'Critical',
        'temperature_unit': 'Temperature unit',
        'celsius': 'Celsius (°C)',
        'fahrenheit': 'Fahrenheit (°F)',
        'temperatures_tab': 'Temperatures',
        'debug': 'Debug',
        'simulated_data': 'Enable simulated data',
        'simulated_cooling': 'Simulated cooling',
        'simulated_cpu': 'Simulated CPU',
        'core_view': 'Core view',
        'custom_p_cores': 'Custom P-Cores',
        'custom_e_cores': 'Custom E-Cores',
        'custom_standard_cores': 'Custom standard cores',
        'ram_modules': 'RAM modules',
        'simulated_ram_usage': 'Simulated RAM usage (%)',
        'series': 'Series',
        'export_profile_title': 'Export layout profile',
        'import_profile_title': 'Import layout profile',
        'profile_filter': 'Nexus profiles (*.json)',
        'profile_save_error': 'Could not save the profile.\n{error}',
        'profile_import_error': 'Could not import the profile.\n{error}',
        'unsupported_profile': 'Unsupported profile format.',
        'fan_curve_values': 'Check the curve values.',
        'preview_led_caption': 'LED ring  •  NZXT logo',
        'waiting_cpu_sensors': 'Waiting for CPU sensors…',
        'startup_status': 'Starting sensors and controls…',
        'sensors_starting': 'Starting sensors…',
        'detecting_sensors': 'Detecting processor, memory, GPU and cooling…',
        'debug_status': 'DEBUG mode · no commands sent to hardware',
        'sensors_ready': 'Sensors ready · live updates active',
        'settings_saved_status': 'Settings saved',
        'hwinfo_prefix': 'HWiNFO',
        'hwinfo_stale': 'HWiNFO · no updates',
        'sensor_engine_prefix': 'Sensor engine', 'see_runtime_log': 'details in nexus_runtime.log'},
 'pt': {'debug_gpu_notice': 'As leituras da GPU estão desativadas em DEBUG e são apresentadas como N/A; '
                            'apenas o CPU, a RAM e a refrigeração são simulados.',
        'debug_gpu_real': 'As leituras da GPU estão desativadas em DEBUG e são apresentadas como N/A.',
        'gpu_not_simulated': 'GPU N/A · desativada em DEBUG',
        'gpu_debug_unavailable': 'GPU N/A · desativada em DEBUG',
        'gpu_not_detected': '⚠ GPU deixou de ser detetada. A aguardar que volte…',
        'gpu_memory_temp': 'Temperatura da memória VRAM',
        'metric_visibility': 'Visibilidade das métricas…',
        'metrics_expanded': 'Card aberto',
        'metrics_collapsed': 'Resumo minimizado',
        'metrics_help': 'Escolha as leituras apresentadas em cada estado do card.',
        'metric_pump': 'Velocidade da bomba',
        'metric_fan': 'Velocidade da ventoinha',
        'metric_liquid': 'Temperatura do líquido',
        'metric_cpu_fan': 'Velocidade da ventoinha do CPU',
        'metric_cpu_temp': 'Temperatura do CPU',
        'metric_cpu_power': 'Consumo do CPU',
        'metric_core_summary': 'Resumo dos cores',
        'metric_core_details': 'Leituras individuais dos cores',
        'metric_cpu_usage': 'Utilização média do CPU',
        'metric_cpu_clock': 'Clock médio dos cores',
        'metric_gpu_temp': 'Temperatura do chip GPU',
        'metric_gpu_hotspot': 'Hotspot da GPU',
        'metric_gpu_usage': 'Utilização da GPU',
        'metric_vram_usage': 'Utilização da VRAM',
        'metric_vram_temp': 'Temperatura da VRAM',
        'metric_vram_clock': 'Clock da VRAM',
        'metric_gpu_clock': 'Clock da GPU',
        'metric_gpu_power': 'Consumo da GPU',
        'metric_ram_usage': 'Utilização da RAM',
        'metric_dimm_temps': 'Módulos de RAM',
        'metric_ram_power': 'Consumo da RAM',
        'usage_thresholds': 'Limiares de utilização',
        'ram_usage_warn': 'RAM · aviso (%)',
        'ram_usage_crit': 'RAM · crítico (%)',
        'gpu_usage_warn': 'GPU · aviso (%)',
        'gpu_usage_crit': 'GPU · crítico (%)',
        'vram_usage_warn': 'VRAM · aviso (%)',
        'vram_usage_crit': 'VRAM · crítico (%)',
        'colors_customizable': 'Este efeito permite personalizar as cores.',
        'direction_not_supported': 'Este efeito não suporta a escolha da direção.',
        'beta': 'BETA',
        'settings_title': 'Nexus Pulse — Definições',
        'appearance_title': 'Aspeto do Nexus',
        'card_transparency': 'Transparência dos cards',
        'background_opacity': 'Opacidade do fundo',
        'background_image_optional': 'Imagem de fundo (opcional)',
        'choose_image': 'Escolher imagem…',
        'background_theme': 'Tema do fundo',
        'settings_advanced_note': 'Idioma, limites térmicos e modo de diagnóstico estão nas definições '
                                  'avançadas.',
        'advanced_settings': 'Definições avançadas…',
        'appearance_tab': 'Aparência do Nexus',
        'component_names_help': 'Altera os nomes apresentados nos cards. Deixa um campo vazio para usar a '
                                'deteção automática.',
        'cooling_label': 'Refrigeração',
        'cpu_label': 'Processador',
        'gpu_label': 'Placa gráfica',
        'memory_label': 'Memória',
        'dimms_not_detected': 'Ainda não foram detetados módulos DIMM.',
        'components_tab': 'Componentes',
        'cancel': 'Cancelar',
        'apply': 'Aplicar',
        'save': 'Guardar',
        'applied': 'Alterações aplicadas.',
        'choose_background_title': 'Escolher imagem de fundo',
        'image_filter': 'Imagens (*.png *.jpg *.jpeg *.bmp *.webp)',
        'card_size_title': 'Tamanho do card · {card}',
        'reset_normal': 'Repor normal',
        'led_colors_title': 'Cores dos LEDs',
        'color_number': 'Cor {number}   {color}',
        'no_custom_led_colors': 'Este modo de iluminação não utiliza cores personalizadas.',
        'fan_curve_title': 'Curva da ventoinha',
        'fan_curve_help': 'Temperatura do líquido ({unit}) e velocidade da ventoinha (%).',
        'liquid_temperature': 'Temperatura do líquido ({unit})',
        'fan_speed': 'Velocidade (%)',
        'add_point': 'Adicionar ponto',
        'remove_point': 'Remover ponto',
        'invalid_curve': 'Curva inválida',
        'check_curve_values': 'Verifica os valores da curva.',
        'curve_two_points': 'A curva precisa de pelo menos dois pontos.',
        'advanced_settings_title': 'Nexus Pulse — Definições avançadas',
        'language': 'Idioma',
        'layout': 'Layout',
        'adaptive_layout': 'Estilo Grelha',
        'one_column': 'Uma coluna',
        'general_card_size': 'Tamanho geral dos cards',
        'compact': 'Compacta',
        'large': 'Grande',
        'custom': 'Personalizada',
        'interface_scale': 'Escala da interface (%)',
        'refresh_interval': 'Intervalo de atualização (s)',
        'backup_copies': 'Cópias de segurança da configuração',
        'layout_profile': 'Perfil de disposição',
        'export_profile': 'Exportar perfil…',
        'import_profile': 'Importar perfil…',
        'interface_tab': 'Interface',
        'theme_colors': 'Cores',
        'accent': 'Destaque',
        'background': 'Fundo',
        'cards': 'Cards',
        'text': 'Texto',
        'secondary_text': 'Texto secundário',
        'normal': 'Normal',
        'warning': 'Aviso',
        'critical': 'Crítico',
        'temperature_unit': 'Unidade de temperatura',
        'celsius': 'Celsius (°C)',
        'fahrenheit': 'Fahrenheit (°F)',
        'temperatures_tab': 'Temperaturas',
        'debug': 'Debug',
        'simulated_data': 'Ativar dados simulados',
        'simulated_cooling': 'Refrigeração simulada',
        'simulated_cpu': 'CPU simulado',
        'core_view': 'Vista dos cores',
        'custom_p_cores': 'P-Cores personalizados',
        'custom_e_cores': 'E-Cores personalizados',
        'custom_standard_cores': 'Cores standard personalizados',
        'ram_modules': 'Módulos de RAM',
        'simulated_ram_usage': 'Utilização RAM simulada (%)',
        'series': 'Série',
        'export_profile_title': 'Exportar perfil de disposição',
        'import_profile_title': 'Importar perfil de disposição',
        'profile_filter': 'Perfis Nexus (*.json)',
        'profile_save_error': 'Não foi possível guardar o perfil.\n{error}',
        'profile_import_error': 'Não foi possível importar o perfil.\n{error}',
        'unsupported_profile': 'Formato de perfil não suportado.',
        'fan_curve_values': 'Verifica os valores da curva.',
        'preview_led_caption': 'Anel LED  •  Logótipo NZXT',
        'waiting_cpu_sensors': 'À espera de sensores do CPU…',
        'startup_status': 'A iniciar sensores e controlos…',
        'sensors_starting': 'Sensores a iniciar…',
        'detecting_sensors': 'A detetar processador, memória, GPU e refrigeração…',
        'debug_status': 'Modo DEBUG · sem comandos ao hardware',
        'sensors_ready': 'Sensores prontos · atualização ativa',
        'settings_saved_status': 'Definições guardadas',
        'hwinfo_prefix': 'HWiNFO',
        'hwinfo_stale': 'HWiNFO · sem atualizações',
        'sensor_engine_prefix': 'Motor de sensores', 'see_runtime_log': 'detalhes em nexus_runtime.log'},
 'fr': {'debug_gpu_notice': 'Les mesures du GPU sont désactivées en mode DEBUG et affichées N/A ; seuls le '
                            'CPU, la RAM et le refroidissement sont simulés.',
        'debug_gpu_real': 'Les mesures du GPU sont désactivées en mode DEBUG et affichées N/A.',
        'gpu_not_simulated': 'GPU N/A · désactivé en DEBUG',
        'gpu_debug_unavailable': 'GPU N/A · désactivé en DEBUG',
        'gpu_not_detected': '⚠ GPU plus détecté. En attente de son retour…',
        'gpu_memory_temp': 'Température de la mémoire GPU',
        'metric_visibility': 'Visibilité des mesures…',
        'metrics_expanded': 'Carte développée',
        'metrics_collapsed': 'Résumé réduit',
        'metrics_help': 'Choisissez les mesures affichées dans chaque vue de la carte.',
        'metric_pump': 'Vitesse de la pompe',
        'metric_fan': 'Vitesse du ventilateur',
        'metric_liquid': 'Température du liquide',
        'metric_cpu_fan': 'Vitesse du ventilateur CPU',
        'metric_cpu_temp': 'Température CPU',
        'metric_cpu_power': 'Puissance CPU',
        'metric_core_summary': 'Résumé des cœurs',
        'metric_core_details': 'Mesures individuelles des cœurs',
        'metric_cpu_usage': 'Utilisation moyenne CPU',
        'metric_cpu_clock': 'Fréquence moyenne des cœurs',
        'metric_gpu_temp': 'Température du GPU',
        'metric_gpu_hotspot': 'Hotspot GPU',
        'metric_gpu_usage': 'Utilisation GPU',
        'metric_vram_usage': 'Utilisation VRAM',
        'metric_vram_temp': 'Température VRAM',
        'metric_vram_clock': 'Fréquence VRAM',
        'metric_gpu_clock': 'Fréquence GPU',
        'metric_gpu_power': 'Puissance GPU',
        'metric_ram_usage': 'Utilisation RAM',
        'metric_dimm_temps': 'Modules de RAM',
        'metric_ram_power': 'Puissance RAM',
        'usage_thresholds': 'Seuils d’utilisation',
        'ram_usage_warn': 'RAM · avertissement (%)',
        'ram_usage_crit': 'RAM · critique (%)',
        'gpu_usage_warn': 'GPU · avertissement (%)',
        'gpu_usage_crit': 'GPU · critique (%)',
        'vram_usage_warn': 'VRAM · avertissement (%)',
        'vram_usage_crit': 'VRAM · critique (%)',
        'colors_customizable': 'Cet effet permet de personnaliser les couleurs.',
        'direction_not_supported': 'Cet effet ne prend pas en charge le choix de direction.',
        'beta': 'BÊTA',
        'settings_title': 'Nexus Pulse — Paramètres',
        'appearance_title': 'Apparence de Nexus',
        'card_transparency': 'Transparence des cartes',
        'background_opacity': 'Opacité de l’arrière-plan',
        'background_image_optional': 'Image d’arrière-plan (facultative)',
        'choose_image': 'Choisir une image…',
        'background_theme': 'Thème d’arrière-plan',
        'settings_advanced_note': 'La langue, les seuils thermiques et le mode diagnostic se trouvent dans '
                                  'les paramètres avancés.',
        'advanced_settings': 'Paramètres avancés…',
        'appearance_tab': 'Apparence de Nexus',
        'component_names_help': 'Modifiez les noms affichés sur les cartes. Laissez un champ vide pour '
                                'utiliser la détection automatique.',
        'cooling_label': 'Refroidissement',
        'cpu_label': 'Processeur',
        'gpu_label': 'Carte graphique',
        'memory_label': 'Mémoire',
        'dimms_not_detected': 'Aucun module DIMM détecté pour le moment.',
        'components_tab': 'Composants',
        'cancel': 'Annuler',
        'apply': 'Appliquer',
        'save': 'Enregistrer',
        'applied': 'Modifications appliquées.',
        'choose_background_title': 'Choisir une image d’arrière-plan',
        'image_filter': 'Images (*.png *.jpg *.jpeg *.bmp *.webp)',
        'card_size_title': 'Taille de la carte · {card}',
        'reset_normal': 'Rétablir la normale',
        'led_colors_title': 'Couleurs des LED',
        'color_number': 'Couleur {number}   {color}',
        'no_custom_led_colors': 'Ce mode d’éclairage n’utilise pas de couleurs personnalisées.',
        'fan_curve_title': 'Courbe du ventilateur',
        'fan_curve_help': 'Température du liquide ({unit}) et vitesse du ventilateur (%).',
        'liquid_temperature': 'Température du liquide ({unit})',
        'fan_speed': 'Vitesse (%)',
        'add_point': 'Ajouter un point',
        'remove_point': 'Supprimer le point',
        'invalid_curve': 'Courbe invalide',
        'check_curve_values': 'Vérifiez les valeurs de la courbe.',
        'curve_two_points': 'La courbe doit comporter au moins deux points.',
        'advanced_settings_title': 'Nexus Pulse — Paramètres avancés',
        'language': 'Langue',
        'layout': 'Disposition',
        'adaptive_layout': 'Style Grille',
        'one_column': 'Une colonne',
        'general_card_size': 'Taille générale des cartes',
        'compact': 'Compacte',
        'large': 'Grande',
        'custom': 'Personnalisée',
        'interface_scale': 'Échelle de l’interface (%)',
        'refresh_interval': 'Intervalle d’actualisation (s)',
        'backup_copies': 'Copies de sauvegarde de la configuration',
        'layout_profile': 'Profil de disposition',
        'export_profile': 'Exporter le profil…',
        'import_profile': 'Importer le profil…',
        'interface_tab': 'Interface',
        'theme_colors': 'Couleurs',
        'accent': 'Accentuation',
        'background': 'Arrière-plan',
        'cards': 'Cartes',
        'text': 'Texte',
        'secondary_text': 'Texte secondaire',
        'normal': 'Normal',
        'warning': 'Avertissement',
        'critical': 'Critique',
        'temperature_unit': 'Unité de température',
        'celsius': 'Celsius (°C)',
        'fahrenheit': 'Fahrenheit (°F)',
        'temperatures_tab': 'Températures',
        'debug': 'Debug',
        'simulated_data': 'Activer les données simulées',
        'simulated_cooling': 'Refroidissement simulé',
        'simulated_cpu': 'CPU simulé',
        'core_view': 'Vue des cœurs',
        'custom_p_cores': 'P-Cores personnalisés',
        'custom_e_cores': 'E-Cores personnalisés',
        'custom_standard_cores': 'Cœurs standard personnalisés',
        'ram_modules': 'Modules RAM',
        'simulated_ram_usage': 'Utilisation RAM simulée (%)',
        'series': 'Série',
        'export_profile_title': 'Exporter le profil de disposition',
        'import_profile_title': 'Importer le profil de disposition',
        'profile_filter': 'Profils Nexus (*.json)',
        'profile_save_error': 'Impossible d’enregistrer le profil.\n{error}',
        'profile_import_error': 'Impossible d’importer le profil.\n{error}',
        'unsupported_profile': 'Format de profil non pris en charge.',
        'fan_curve_values': 'Vérifiez les valeurs de la courbe.',
        'preview_led_caption': 'Anneau LED  •  Logo NZXT',
        'waiting_cpu_sensors': 'En attente des capteurs CPU…',
        'startup_status': 'Démarrage des capteurs et des commandes…',
        'sensors_starting': 'Démarrage des capteurs…',
        'detecting_sensors': 'Détection du processeur, de la mémoire, du GPU et du refroidissement…',
        'debug_status': 'Mode DEBUG · aucune commande envoyée au matériel',
        'sensors_ready': 'Capteurs prêts · actualisation active',
        'settings_saved_status': 'Paramètres enregistrés',
        'hwinfo_prefix': 'HWiNFO',
        'hwinfo_stale': 'HWiNFO · aucune mise à jour',
        'sensor_engine_prefix': 'Moteur de capteurs', 'see_runtime_log': 'détails dans nexus_runtime.log'},
 'de': {'debug_gpu_notice': 'GPU-Messwerte sind im DEBUG-Modus deaktiviert und werden als N/A angezeigt; nur '
                            'CPU, RAM und Kühlung werden simuliert.',
        'debug_gpu_real': 'GPU-Messwerte sind im DEBUG-Modus deaktiviert und werden als N/A angezeigt.',
        'gpu_not_simulated': 'GPU N/A · in DEBUG deaktiviert',
        'gpu_debug_unavailable': 'GPU N/A · in DEBUG deaktiviert',
        'gpu_not_detected': '⚠ GPU nicht mehr erkannt. Warte auf Rückkehr…',
        'gpu_memory_temp': 'GPU-Speichertemperatur',
        'metric_visibility': 'Messwertsichtbarkeit…',
        'metrics_expanded': 'Ausgeklappte Karte',
        'metrics_collapsed': 'Minimierte Zusammenfassung',
        'metrics_help': 'Wählen Sie die Messwerte für die jeweilige Kartenansicht.',
        'metric_pump': 'Pumpendrehzahl',
        'metric_fan': 'Lüfterdrehzahl',
        'metric_liquid': 'Flüssigkeitstemperatur',
        'metric_cpu_fan': 'CPU-Lüfterdrehzahl',
        'metric_cpu_temp': 'CPU-Temperatur',
        'metric_cpu_power': 'CPU-Leistung',
        'metric_core_summary': 'Kernübersicht',
        'metric_core_details': 'Einzelne Kernmesswerte',
        'metric_cpu_usage': 'CPU-Auslastung im Mittel',
        'metric_cpu_clock': 'Mittlerer Kerntakt',
        'metric_gpu_temp': 'GPU-Chiptemperatur',
        'metric_gpu_hotspot': 'GPU-Hotspot',
        'metric_gpu_usage': 'GPU-Auslastung',
        'metric_vram_usage': 'VRAM-Auslastung',
        'metric_vram_temp': 'VRAM-Temperatur',
        'metric_vram_clock': 'VRAM-Takt',
        'metric_gpu_clock': 'GPU-Takt',
        'metric_gpu_power': 'GPU-Leistung',
        'metric_ram_usage': 'RAM-Auslastung',
        'metric_dimm_temps': 'RAM-Module',
        'metric_ram_power': 'RAM-Leistung',
        'usage_thresholds': 'Auslastungsgrenzwerte',
        'ram_usage_warn': 'RAM · Warnung (%)',
        'ram_usage_crit': 'RAM · Kritisch (%)',
        'gpu_usage_warn': 'GPU · Warnung (%)',
        'gpu_usage_crit': 'GPU · Kritisch (%)',
        'vram_usage_warn': 'VRAM · Warnung (%)',
        'vram_usage_crit': 'VRAM · Kritisch (%)',
        'colors_customizable': 'Dieser Effekt unterstützt benutzerdefinierte Farben.',
        'direction_not_supported': 'Dieser Effekt unterstützt keine Richtungswahl.',
        'beta': 'BETA',
        'settings_title': 'Nexus Pulse — Einstellungen',
        'appearance_title': 'Nexus-Erscheinungsbild',
        'card_transparency': 'Kartentransparenz',
        'background_opacity': 'Hintergrunddeckkraft',
        'background_image_optional': 'Hintergrundbild (optional)',
        'choose_image': 'Bild auswählen…',
        'background_theme': 'Hintergrundthema',
        'settings_advanced_note': 'Sprache, Temperaturgrenzwerte und Diagnosemodus befinden sich in den '
                                  'erweiterten Einstellungen.',
        'advanced_settings': 'Erweiterte Einstellungen…',
        'appearance_tab': 'Nexus-Erscheinungsbild',
        'component_names_help': 'Ändern Sie die auf den Karten angezeigten Namen. Lassen Sie ein Feld leer, '
                                'um die automatische Erkennung zu verwenden.',
        'cooling_label': 'Kühlung',
        'cpu_label': 'Prozessor',
        'gpu_label': 'Grafikkarte',
        'memory_label': 'Speicher',
        'dimms_not_detected': 'Es wurden noch keine DIMM-Module erkannt.',
        'components_tab': 'Komponenten',
        'cancel': 'Abbrechen',
        'apply': 'Anwenden',
        'save': 'Speichern',
        'applied': 'Änderungen angewendet.',
        'choose_background_title': 'Hintergrundbild auswählen',
        'image_filter': 'Bilder (*.png *.jpg *.jpeg *.bmp *.webp)',
        'card_size_title': 'Kartengröße · {card}',
        'reset_normal': 'Normal wiederherstellen',
        'led_colors_title': 'LED-Farben',
        'color_number': 'Farbe {number}   {color}',
        'no_custom_led_colors': 'Dieser Beleuchtungsmodus verwendet keine benutzerdefinierten Farben.',
        'fan_curve_title': 'Lüfterkurve',
        'fan_curve_help': 'Flüssigkeitstemperatur ({unit}) und Lüftergeschwindigkeit (%).',
        'liquid_temperature': 'Flüssigkeitstemperatur ({unit})',
        'fan_speed': 'Geschwindigkeit (%)',
        'add_point': 'Punkt hinzufügen',
        'remove_point': 'Punkt entfernen',
        'invalid_curve': 'Ungültige Kurve',
        'check_curve_values': 'Überprüfen Sie die Kurvenwerte.',
        'curve_two_points': 'Die Kurve benötigt mindestens zwei Punkte.',
        'advanced_settings_title': 'Nexus Pulse — Erweiterte Einstellungen',
        'language': 'Sprache',
        'layout': 'Layout',
        'adaptive_layout': 'Rasterstil',
        'one_column': 'Eine Spalte',
        'general_card_size': 'Allgemeine Kartengröße',
        'compact': 'Kompakt',
        'large': 'Groß',
        'custom': 'Benutzerdefiniert',
        'interface_scale': 'Oberflächenskalierung (%)',
        'refresh_interval': 'Aktualisierungsintervall (s)',
        'backup_copies': 'Konfigurationssicherungen',
        'layout_profile': 'Layoutprofil',
        'export_profile': 'Profil exportieren…',
        'import_profile': 'Profil importieren…',
        'interface_tab': 'Oberfläche',
        'theme_colors': 'Farben',
        'accent': 'Akzent',
        'background': 'Hintergrund',
        'cards': 'Karten',
        'text': 'Text',
        'secondary_text': 'Sekundärtext',
        'normal': 'Normal',
        'warning': 'Warnung',
        'critical': 'Kritisch',
        'temperature_unit': 'Temperatureinheit',
        'celsius': 'Celsius (°C)',
        'fahrenheit': 'Fahrenheit (°F)',
        'temperatures_tab': 'Temperaturen',
        'debug': 'Debug',
        'simulated_data': 'Simulierte Daten aktivieren',
        'simulated_cooling': 'Simulierte Kühlung',
        'simulated_cpu': 'Simulierte CPU',
        'core_view': 'Kernansicht',
        'custom_p_cores': 'Benutzerdefinierte P-Cores',
        'custom_e_cores': 'Benutzerdefinierte E-Cores',
        'custom_standard_cores': 'Benutzerdefinierte Standardkerne',
        'ram_modules': 'RAM-Module',
        'simulated_ram_usage': 'Simulierte RAM-Auslastung (%)',
        'series': 'Reihe',
        'export_profile_title': 'Layoutprofil exportieren',
        'import_profile_title': 'Layoutprofil importieren',
        'profile_filter': 'Nexus-Profile (*.json)',
        'profile_save_error': 'Profil konnte nicht gespeichert werden.\n{error}',
        'profile_import_error': 'Profil konnte nicht importiert werden.\n{error}',
        'unsupported_profile': 'Nicht unterstütztes Profilformat.',
        'fan_curve_values': 'Überprüfen Sie die Kurvenwerte.',
        'preview_led_caption': 'LED-Ring  •  NZXT-Logo',
        'waiting_cpu_sensors': 'Warte auf CPU-Sensoren…',
        'startup_status': 'Sensoren und Steuerung werden gestartet…',
        'sensors_starting': 'Sensoren werden gestartet…',
        'detecting_sensors': 'Prozessor, Speicher, GPU und Kühlung werden erkannt…',
        'debug_status': 'DEBUG-Modus · keine Befehle an die Hardware',
        'sensors_ready': 'Sensoren bereit · Live-Aktualisierung aktiv',
        'settings_saved_status': 'Einstellungen gespeichert',
        'hwinfo_prefix': 'HWiNFO',
        'hwinfo_stale': 'HWiNFO · keine Aktualisierungen',
        'sensor_engine_prefix': 'Sensor-Engine', 'see_runtime_log': 'Details in nexus_runtime.log'},
 'es': {'debug_gpu_notice': 'Las lecturas de GPU están desactivadas en DEBUG y se muestran como N/A; solo se '
                            'simulan CPU, RAM y refrigeración.',
        'debug_gpu_real': 'Las lecturas de GPU están desactivadas en DEBUG y se muestran como N/A.',
        'gpu_not_simulated': 'GPU N/A · desactivada en DEBUG',
        'gpu_debug_unavailable': 'GPU N/A · desactivada en DEBUG',
        'gpu_not_detected': '⚠ GPU ya no detectada. Esperando su regreso…',
        'gpu_memory_temp': 'Temperatura de la memoria GPU',
        'metric_visibility': 'Visibilidad de métricas…',
        'metrics_expanded': 'Tarjeta desplegada',
        'metrics_collapsed': 'Resumen minimizado',
        'metrics_help': 'Elige qué lecturas aparecen en cada vista de la tarjeta.',
        'metric_pump': 'Velocidad de la bomba',
        'metric_fan': 'Velocidad del ventilador',
        'metric_liquid': 'Temperatura del líquido',
        'metric_cpu_fan': 'Velocidad del ventilador CPU',
        'metric_cpu_temp': 'Temperatura CPU',
        'metric_cpu_power': 'Potencia CPU',
        'metric_core_summary': 'Resumen de núcleos',
        'metric_core_details': 'Lecturas individuales de núcleos',
        'metric_cpu_usage': 'Uso medio de CPU',
        'metric_cpu_clock': 'Frecuencia media de núcleos',
        'metric_gpu_temp': 'Temperatura del chip GPU',
        'metric_gpu_hotspot': 'Hotspot GPU',
        'metric_gpu_usage': 'Uso de GPU',
        'metric_vram_usage': 'Uso de VRAM',
        'metric_vram_temp': 'Temperatura de VRAM',
        'metric_vram_clock': 'Frecuencia VRAM',
        'metric_gpu_clock': 'Frecuencia GPU',
        'metric_gpu_power': 'Potencia GPU',
        'metric_ram_usage': 'Uso de RAM',
        'metric_dimm_temps': 'Módulos de RAM',
        'metric_ram_power': 'Potencia RAM',
        'usage_thresholds': 'Umbrales de uso',
        'ram_usage_warn': 'RAM · aviso (%)',
        'ram_usage_crit': 'RAM · crítico (%)',
        'gpu_usage_warn': 'GPU · aviso (%)',
        'gpu_usage_crit': 'GPU · crítico (%)',
        'vram_usage_warn': 'VRAM · aviso (%)',
        'vram_usage_crit': 'VRAM · crítico (%)',
        'colors_customizable': 'Este efecto permite personalizar los colores.',
        'direction_not_supported': 'Este efecto no admite elegir la dirección.',
        'beta': 'BETA',
        'settings_title': 'Nexus Pulse — Ajustes',
        'appearance_title': 'Apariencia de Nexus',
        'card_transparency': 'Transparencia de las tarjetas',
        'background_opacity': 'Opacidad del fondo',
        'background_image_optional': 'Imagen de fondo (opcional)',
        'choose_image': 'Elegir imagen…',
        'background_theme': 'Tema del fondo',
        'settings_advanced_note': 'El idioma, los umbrales térmicos y el modo de diagnóstico están en los '
                                  'ajustes avanzados.',
        'advanced_settings': 'Ajustes avanzados…',
        'appearance_tab': 'Apariencia de Nexus',
        'component_names_help': 'Cambia los nombres que aparecen en las tarjetas. Deja un campo vacío para '
                                'usar la detección automática.',
        'cooling_label': 'Refrigeración',
        'cpu_label': 'Procesador',
        'gpu_label': 'Tarjeta gráfica',
        'memory_label': 'Memoria',
        'dimms_not_detected': 'Todavía no se han detectado módulos DIMM.',
        'components_tab': 'Componentes',
        'cancel': 'Cancelar',
        'apply': 'Aplicar',
        'save': 'Guardar',
        'applied': 'Cambios aplicados.',
        'choose_background_title': 'Elegir imagen de fondo',
        'image_filter': 'Imágenes (*.png *.jpg *.jpeg *.bmp *.webp)',
        'card_size_title': 'Tamaño de tarjeta · {card}',
        'reset_normal': 'Restablecer normal',
        'led_colors_title': 'Colores LED',
        'color_number': 'Color {number}   {color}',
        'no_custom_led_colors': 'Este modo de iluminación no utiliza colores personalizados.',
        'fan_curve_title': 'Curva del ventilador',
        'fan_curve_help': 'Temperatura del líquido ({unit}) y velocidad del ventilador (%).',
        'liquid_temperature': 'Temperatura del líquido ({unit})',
        'fan_speed': 'Velocidad (%)',
        'add_point': 'Añadir punto',
        'remove_point': 'Eliminar punto',
        'invalid_curve': 'Curva no válida',
        'check_curve_values': 'Comprueba los valores de la curva.',
        'curve_two_points': 'La curva debe tener al menos dos puntos.',
        'advanced_settings_title': 'Nexus Pulse — Ajustes avanzados',
        'language': 'Idioma',
        'layout': 'Diseño',
        'adaptive_layout': 'Estilo Cuadrícula',
        'one_column': 'Una columna',
        'general_card_size': 'Tamaño general de las tarjetas',
        'compact': 'Compacta',
        'large': 'Grande',
        'custom': 'Personalizada',
        'interface_scale': 'Escala de la interfaz (%)',
        'refresh_interval': 'Intervalo de actualización (s)',
        'backup_copies': 'Copias de seguridad de la configuración',
        'layout_profile': 'Perfil de diseño',
        'export_profile': 'Exportar perfil…',
        'import_profile': 'Importar perfil…',
        'interface_tab': 'Interfaz',
        'theme_colors': 'Colores',
        'accent': 'Acento',
        'background': 'Fondo',
        'cards': 'Tarjetas',
        'text': 'Texto',
        'secondary_text': 'Texto secundario',
        'normal': 'Normal',
        'warning': 'Aviso',
        'critical': 'Crítico',
        'temperature_unit': 'Unidad de temperatura',
        'celsius': 'Celsius (°C)',
        'fahrenheit': 'Fahrenheit (°F)',
        'temperatures_tab': 'Temperaturas',
        'debug': 'Debug',
        'simulated_data': 'Activar datos simulados',
        'simulated_cooling': 'Refrigeración simulada',
        'simulated_cpu': 'CPU simulado',
        'core_view': 'Vista de núcleos',
        'custom_p_cores': 'P-Cores personalizados',
        'custom_e_cores': 'E-Cores personalizados',
        'custom_standard_cores': 'Núcleos estándar personalizados',
        'ram_modules': 'Módulos RAM',
        'simulated_ram_usage': 'Uso de RAM simulado (%)',
        'series': 'Serie',
        'export_profile_title': 'Exportar perfil de diseño',
        'import_profile_title': 'Importar perfil de diseño',
        'profile_filter': 'Perfiles Nexus (*.json)',
        'profile_save_error': 'No se pudo guardar el perfil.\n{error}',
        'profile_import_error': 'No se pudo importar el perfil.\n{error}',
        'unsupported_profile': 'Formato de perfil no compatible.',
        'fan_curve_values': 'Comprueba los valores de la curva.',
        'preview_led_caption': 'Anillo LED  •  Logotipo NZXT',
        'waiting_cpu_sensors': 'Esperando los sensores de CPU…',
        'startup_status': 'Iniciando sensores y controles…',
        'sensors_starting': 'Iniciando sensores…',
        'detecting_sensors': 'Detectando procesador, memoria, GPU y refrigeración…',
        'debug_status': 'Modo DEBUG · no se envían comandos al hardware',
        'sensors_ready': 'Sensores listos · actualización activa',
        'settings_saved_status': 'Ajustes guardados',
        'hwinfo_prefix': 'HWiNFO',
        'hwinfo_stale': 'HWiNFO · sin actualizaciones',
        'sensor_engine_prefix': 'Motor de sensores', 'see_runtime_log': 'detalles en nexus_runtime.log'}}
for _lang, _values in _NEXUS_BETA3_FIX_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_HISTORY_TRANSLATIONS = {
    "en": {
        "menu_history": "History and export", "history_title": "History and export",
        "history_subtitle": "Session samples recorded since the app started.",
        "history_empty": "No samples recorded yet.",
        "history_samples": "{count} samples since {start}",
        "history_export_csv": "Export CSV", "history_export_json": "Export JSON",
        "history_clear": "Clear history", "history_close": "Close",
        "history_exported": "Exported to:\n{path}",
        "history_export_error": "Could not export: {error}",
        "history_col_time": "Time", "history_col_cpu": "CPU °C",
        "history_col_gpu": "GPU °C", "history_col_ram": "RAM %",
        "history_col_liquid": "Liquid °C", "history_col_power": "CPU W",
        "menu_mini_hud": "Mini HUD (Ctrl+Shift+H)",
        "mini_hud_no_data": "Nexus Pulse · waiting for sensors",
        "card_removed_hint": "Card removed. You can add it again from the Sensors tab.",
        "card_added_hint": "Card '{name}' added to the Overview.",
        "alert_title": "Nexus Pulse — alert",
        "alert_value": "{label}: {value}",
        "alert_cpu": "CPU", "alert_gpu": "GPU", "alert_hotspot": "GPU hotspot",
        "alert_liquid": "Liquid", "alert_ram_usage": "RAM usage",
    },
    "pt": {
        "menu_history": "Histórico e exportação", "history_title": "Histórico e exportação",
        "history_subtitle": "Amostras da sessão registadas desde o arranque da app.",
        "history_empty": "Ainda não há amostras registadas.",
        "history_samples": "{count} amostras desde {start}",
        "history_export_csv": "Exportar CSV", "history_export_json": "Exportar JSON",
        "history_clear": "Limpar histórico", "history_close": "Fechar",
        "history_exported": "Exportado para:\n{path}",
        "history_export_error": "Não foi possível exportar: {error}",
        "history_col_time": "Hora", "history_col_cpu": "CPU °C",
        "history_col_gpu": "GPU °C", "history_col_ram": "RAM %",
        "history_col_liquid": "Líquido °C", "history_col_power": "CPU W",
        "menu_mini_hud": "Mini HUD (Ctrl+Shift+H)",
        "mini_hud_no_data": "Nexus Pulse · à espera dos sensores",
        "card_removed_hint": "Card removido. Pode adicioná-lo novamente na aba Sensores.",
        "card_added_hint": "Card '{name}' adicionado à Visão geral.",
        "alert_title": "Nexus Pulse — alerta",
        "alert_value": "{label}: {value}",
        "alert_cpu": "CPU", "alert_gpu": "GPU", "alert_hotspot": "Hotspot GPU",
        "alert_liquid": "Líquido", "alert_ram_usage": "Utilização de RAM",
    },
    "fr": {
        "menu_history": "Historique et export", "history_title": "Historique et export",
        "history_subtitle": "Échantillons de la session enregistrés depuis le démarrage.",
        "history_empty": "Aucun échantillon enregistré.",
        "history_samples": "{count} échantillons depuis {start}",
        "history_export_csv": "Exporter CSV", "history_export_json": "Exporter JSON",
        "history_clear": "Effacer l'historique", "history_close": "Fermer",
        "history_exported": "Exporté vers :\n{path}",
        "history_export_error": "Impossible d'exporter : {error}",
        "history_col_time": "Heure", "history_col_cpu": "CPU °C",
        "history_col_gpu": "GPU °C", "history_col_ram": "RAM %",
        "history_col_liquid": "Liquide °C", "history_col_power": "CPU W",
        "menu_mini_hud": "Mini HUD (Ctrl+Shift+H)",
        "mini_hud_no_data": "Nexus Pulse · en attente des capteurs",
        "card_removed_hint": "Carte supprimée. Vous pouvez l'ajouter à nouveau depuis l'onglet Capteurs.",
        "card_added_hint": "Carte « {name} » ajoutée à la Vue d'ensemble.",
        "alert_title": "Nexus Pulse — alerte",
        "alert_value": "{label} : {value}",
        "alert_cpu": "CPU", "alert_gpu": "GPU", "alert_hotspot": "Hotspot GPU",
        "alert_liquid": "Liquide", "alert_ram_usage": "Utilisation RAM",
    },
    "de": {
        "menu_history": "Verlauf und Export", "history_title": "Verlauf und Export",
        "history_subtitle": "Seit dem Start aufgezeichnete Sitzungswerte.",
        "history_empty": "Noch keine Werte aufgezeichnet.",
        "history_samples": "{count} Werte seit {start}",
        "history_export_csv": "CSV exportieren", "history_export_json": "JSON exportieren",
        "history_clear": "Verlauf löschen", "history_close": "Schließen",
        "history_exported": "Exportiert nach:\n{path}",
        "history_export_error": "Export fehlgeschlagen: {error}",
        "history_col_time": "Zeit", "history_col_cpu": "CPU °C",
        "history_col_gpu": "GPU °C", "history_col_ram": "RAM %",
        "history_col_liquid": "Flüssigkeit °C", "history_col_power": "CPU W",
        "menu_mini_hud": "Mini-HUD (Strg+Umschalt+H)",
        "mini_hud_no_data": "Nexus Pulse · warte auf Sensoren",
        "card_removed_hint": "Karte entfernt. Du kannst sie im Reiter Sensoren erneut hinzufügen.",
        "card_added_hint": "Karte '{name}' zur Übersicht hinzugefügt.",
        "alert_title": "Nexus Pulse — Warnung",
        "alert_value": "{label}: {value}",
        "alert_cpu": "CPU", "alert_gpu": "GPU", "alert_hotspot": "GPU-Hotspot",
        "alert_liquid": "Flüssigkeit", "alert_ram_usage": "RAM-Auslastung",
    },
    "es": {
        "menu_history": "Historial y exportación", "history_title": "Historial y exportación",
        "history_subtitle": "Muestras de la sesión registradas desde el inicio.",
        "history_empty": "Aún no hay muestras registradas.",
        "history_samples": "{count} muestras desde {start}",
        "history_export_csv": "Exportar CSV", "history_export_json": "Exportar JSON",
        "history_clear": "Borrar historial", "history_close": "Cerrar",
        "history_exported": "Exportado a:\n{path}",
        "history_export_error": "No se pudo exportar: {error}",
        "history_col_time": "Hora", "history_col_cpu": "CPU °C",
        "history_col_gpu": "GPU °C", "history_col_ram": "RAM %",
        "history_col_liquid": "Líquido °C", "history_col_power": "CPU W",
        "menu_mini_hud": "Mini HUD (Ctrl+Mayús+H)",
        "mini_hud_no_data": "Nexus Pulse · esperando sensores",
        "card_removed_hint": "Tarjeta eliminada. Puedes volver a añadirla desde la pestaña Sensores.",
        "card_added_hint": "Tarjeta '{name}' añadida a la Vista general.",
        "alert_title": "Nexus Pulse — alerta",
        "alert_value": "{label}: {value}",
        "alert_cpu": "CPU", "alert_gpu": "GPU", "alert_hotspot": "Hotspot GPU",
        "alert_liquid": "Líquido", "alert_ram_usage": "Uso de RAM",
    },
}
for _lang, _values in _HISTORY_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_OVERVIEW_STATS_TRANSLATIONS = {
    "en": {
        "network_title": "Network", "network_adapter": "Adapter: {name}",
        "network_adapter_multi": "Adapter: {name} (+{count})",
        "network_download": "Download", "network_upload": "Upload",
        "network_utilization": "Network utilization",
        "network_downloaded": "Data received", "network_uploaded": "Data sent",
        "network_unavailable": "No active network adapter detected.",
        "disk_c_title": "Disk C:", "disk_c_usage": "Disk C: usage",
        "disk_c_free": "Free space", "disk_c_total": "Total capacity",
        "disk_c_unavailable": "Disk usage is unavailable.",
    },
    "pt": {
        "network_title": "Rede", "network_adapter": "Adaptador: {name}",
        "network_adapter_multi": "Adaptador: {name} (+{count})",
        "network_download": "Download", "network_upload": "Upload",
        "network_utilization": "Utilização da rede",
        "network_downloaded": "Dados recebidos", "network_uploaded": "Dados enviados",
        "network_unavailable": "Nenhum adaptador de rede ativo detetado.",
        "disk_c_title": "Disco C:", "disk_c_usage": "Utilização do disco C:",
        "disk_c_free": "Espaço livre", "disk_c_total": "Capacidade total",
        "disk_c_unavailable": "Não foi possível obter o uso do disco.",
    },
    "fr": {
        "network_title": "Réseau", "network_adapter": "Adaptateur : {name}",
        "network_adapter_multi": "Adaptateur : {name} (+{count})",
        "network_download": "Téléchargement", "network_upload": "Envoi",
        "network_utilization": "Utilisation du réseau",
        "network_downloaded": "Données reçues", "network_uploaded": "Données envoyées",
        "network_unavailable": "Aucun adaptateur réseau actif détecté.",
        "disk_c_title": "Disque C :", "disk_c_usage": "Utilisation du disque C :",
        "disk_c_free": "Espace libre", "disk_c_total": "Capacité totale",
        "disk_c_unavailable": "L'utilisation du disque est indisponible.",
    },
    "de": {
        "network_title": "Netzwerk", "network_adapter": "Adapter: {name}",
        "network_adapter_multi": "Adapter: {name} (+{count})",
        "network_download": "Download", "network_upload": "Upload",
        "network_utilization": "Netzwerkauslastung",
        "network_downloaded": "Empfangene Daten", "network_uploaded": "Gesendete Daten",
        "network_unavailable": "Kein aktiver Netzwerkadapter erkannt.",
        "disk_c_title": "Datenträger C:", "disk_c_usage": "Nutzung von Laufwerk C:",
        "disk_c_free": "Freier Speicher", "disk_c_total": "Gesamtkapazität",
        "disk_c_unavailable": "Laufwerksnutzung ist nicht verfügbar.",
    },
    "es": {
        "network_title": "Red", "network_adapter": "Adaptador: {name}",
        "network_adapter_multi": "Adaptador: {name} (+{count})",
        "network_download": "Descarga", "network_upload": "Subida",
        "network_utilization": "Uso de la red",
        "network_downloaded": "Datos recibidos", "network_uploaded": "Datos enviados",
        "network_unavailable": "No se detectó ningún adaptador de red activo.",
        "disk_c_title": "Disco C:", "disk_c_usage": "Uso del disco C:",
        "disk_c_free": "Espacio libre", "disk_c_total": "Capacidad total",
        "disk_c_unavailable": "El uso del disco no está disponible.",
    },
}
for _lang, _values in _OVERVIEW_STATS_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_CATEGORY_TRANSLATIONS = {
    "en": {
        "category_storage_one": "Disk", "category_storage_many": "Disks",
        "category_network_one": "Network", "category_network_many": "Networks",
        "category_motherboard_one": "Motherboard", "category_motherboard_many": "Motherboards",
        "category_fans_one": "Fan", "category_fans_many": "Fans",
        "category_other_one": "Other", "category_other_many": "Others",
        "custom_disk_usage": "Usage", "custom_disk_free": "Free space",
        "custom_disk_total": "Total capacity", "custom_disk_temp": "Temperature",
        "custom_disk_activity": "Activity", "custom_network_download": "Download",
        "custom_network_upload": "Upload", "custom_network_util": "Utilization",
        "custom_network_down": "Data received", "custom_network_up": "Data sent",
        "disk_c_path": "Volume C:\\", "disk_c_used": "Used space",
        "sensors_show_other_adapters": "Other adapters",
        "disk_letter_title": "Disk {letter}:", "disk_no_letter": "Disk",
        "disk_volume_details": "Volume C:\\ details",
        "custom_disk_life": "Remaining life", "custom_disk_transfer": "Read / Write",
        "disk_volume_details_letter": "Volume {letter}:\\ details", "disk_volume_details_generic": "Volume details",
        "menu_arrange": "Arrange cards", "menu_move_up": "Move up", "menu_move_down": "Move down",
        "menu_move_top": "Move to top", "menu_move_bottom": "Move to bottom",
        "menu_move_left": "Move to left column", "menu_move_right": "Move to right column",
        "menu_reset_order": "Reset automatic order",
        "edit_layout_tooltip": "Edit card layout (drag cards to reorder)",
        "edit_layout_hint": "Edit mode — drag cards to reorder them. Click ✎ again to exit.",
    },
    "pt": {
        "category_storage_one": "Disco", "category_storage_many": "Discos",
        "category_network_one": "Rede", "category_network_many": "Redes",
        "category_motherboard_one": "Placa-mãe", "category_motherboard_many": "Placas-mãe",
        "category_fans_one": "Ventoinha", "category_fans_many": "Ventoinhas",
        "category_other_one": "Outro", "category_other_many": "Outros",
        "custom_disk_usage": "Utilização", "custom_disk_free": "Espaço livre",
        "custom_disk_total": "Capacidade total", "custom_disk_temp": "Temperatura",
        "custom_disk_activity": "Atividade", "custom_network_download": "Download",
        "custom_network_upload": "Upload", "custom_network_util": "Utilização",
        "custom_network_down": "Dados recebidos", "custom_network_up": "Dados enviados",
        "disk_c_path": "Volume C:\\", "disk_c_used": "Espaço usado",
        "sensors_show_other_adapters": "Outros adaptadores",
        "disk_letter_title": "Disco {letter}:", "disk_no_letter": "Disco",
        "disk_volume_details": "Detalhes do volume C:\\",
        "custom_disk_life": "Vida restante", "custom_disk_transfer": "Leitura / Escrita",
        "disk_volume_details_letter": "Detalhes do volume {letter}:\\", "disk_volume_details_generic": "Detalhes do volume",
        "menu_arrange": "Ordenar cards", "menu_move_up": "Mover para cima", "menu_move_down": "Mover para baixo",
        "menu_move_top": "Mover para o topo", "menu_move_bottom": "Mover para o fundo",
        "menu_move_left": "Mover para a coluna esquerda", "menu_move_right": "Mover para a coluna direita",
        "menu_reset_order": "Repor ordem automática",
        "edit_layout_tooltip": "Editar disposição dos cards (arrastar para ordenar)",
        "edit_layout_hint": "Modo edição — arrasta os cards para mudar a ordem. Clica em ✎ novamente para sair.",
    },
    "fr": {
        "category_storage_one": "Disque", "category_storage_many": "Disques",
        "category_network_one": "Réseau", "category_network_many": "Réseaux",
        "category_motherboard_one": "Carte mère", "category_motherboard_many": "Cartes mères",
        "category_fans_one": "Ventilateur", "category_fans_many": "Ventilateurs",
        "category_other_one": "Autre", "category_other_many": "Autres",
        "custom_disk_usage": "Utilisation", "custom_disk_free": "Espace libre",
        "custom_disk_total": "Capacité totale", "custom_disk_temp": "Température",
        "custom_disk_activity": "Activité", "custom_network_download": "Téléchargement",
        "custom_network_upload": "Envoi", "custom_network_util": "Utilisation",
        "custom_network_down": "Données reçues", "custom_network_up": "Données envoyées",
        "disk_c_path": "Volume C:\\", "disk_c_used": "Espace utilisé",
        "sensors_show_other_adapters": "Autres adaptateurs",
        "disk_letter_title": "Disque {letter} :", "disk_no_letter": "Disque",
        "disk_volume_details": "Détails du volume C:\\",
        "custom_disk_life": "Durée de vie restante", "custom_disk_transfer": "Lecture / Écriture",
        "disk_volume_details_letter": "Détails du volume {letter} :\\", "disk_volume_details_generic": "Détails du volume",
        "menu_arrange": "Organiser les cartes", "menu_move_up": "Monter", "menu_move_down": "Descendre",
        "menu_move_top": "Tout en haut", "menu_move_bottom": "Tout en bas",
        "menu_move_left": "Vers la colonne de gauche", "menu_move_right": "Vers la colonne de droite",
        "menu_reset_order": "Réinitialiser l’ordre automatique",
        "edit_layout_tooltip": "Modifier la disposition des cartes (glisser pour réordonner)",
        "edit_layout_hint": "Mode édition — fais glisser les cartes pour les réordonner. Clique à nouveau sur ✎ pour quitter.",
    },
    "de": {
        "category_storage_one": "Datenträger", "category_storage_many": "Datenträger",
        "category_network_one": "Netzwerk", "category_network_many": "Netzwerke",
        "category_motherboard_one": "Mainboard", "category_motherboard_many": "Mainboards",
        "category_fans_one": "Lüfter", "category_fans_many": "Lüfter",
        "category_other_one": "Andere", "category_other_many": "Andere",
        "custom_disk_usage": "Nutzung", "custom_disk_free": "Freier Speicher",
        "custom_disk_total": "Gesamtkapazität", "custom_disk_temp": "Temperatur",
        "custom_disk_activity": "Aktivität", "custom_network_download": "Download",
        "custom_network_upload": "Upload", "custom_network_util": "Auslastung",
        "custom_network_down": "Empfangene Daten", "custom_network_up": "Gesendete Daten",
        "disk_c_path": "Volume C:\\", "disk_c_used": "Belegter Speicher",
        "sensors_show_other_adapters": "Weitere Adapter",
        "disk_letter_title": "Datenträger {letter}:", "disk_no_letter": "Datenträger",
        "disk_volume_details": "Details von Volume C:\\",
        "custom_disk_life": "Restlebensdauer", "custom_disk_transfer": "Lesen / Schreiben",
        "disk_volume_details_letter": "Details von Volume {letter}:\\", "disk_volume_details_generic": "Volume-Details",
        "menu_arrange": "Karten anordnen", "menu_move_up": "Nach oben", "menu_move_down": "Nach unten",
        "menu_move_top": "Ganz nach oben", "menu_move_bottom": "Ganz nach unten",
        "menu_move_left": "In die linke Spalte", "menu_move_right": "In die rechte Spalte",
        "menu_reset_order": "Automatische Reihenfolge zurücksetzen",
        "edit_layout_tooltip": "Kartenanordnung bearbeiten (Karten zum Sortieren ziehen)",
        "edit_layout_hint": "Bearbeitungsmodus — Karten ziehen, um sie neu anzuordnen. Erneut auf ✎ klicken zum Beenden.",
    },
    "es": {
        "category_storage_one": "Disco", "category_storage_many": "Discos",
        "category_network_one": "Red", "category_network_many": "Redes",
        "category_motherboard_one": "Placa base", "category_motherboard_many": "Placas base",
        "category_fans_one": "Ventilador", "category_fans_many": "Ventiladores",
        "category_other_one": "Otro", "category_other_many": "Otros",
        "custom_disk_usage": "Uso", "custom_disk_free": "Espacio libre",
        "custom_disk_total": "Capacidad total", "custom_disk_temp": "Temperatura",
        "custom_disk_activity": "Actividad", "custom_network_download": "Descarga",
        "custom_network_upload": "Subida", "custom_network_util": "Uso",
        "custom_network_down": "Datos recibidos", "custom_network_up": "Datos enviados",
        "disk_c_path": "Volumen C:\\", "disk_c_used": "Espacio usado",
        "sensors_show_other_adapters": "Otros adaptadores",
        "disk_letter_title": "Disco {letter}:", "disk_no_letter": "Disco",
        "disk_volume_details": "Detalles del volumen C:\\",
        "custom_disk_life": "Vida restante", "custom_disk_transfer": "Lectura / Escritura",
        "disk_volume_details_letter": "Detalles del volumen {letter}:\\", "disk_volume_details_generic": "Detalles del volumen",
        "menu_arrange": "Ordenar tarjetas", "menu_move_up": "Subir", "menu_move_down": "Bajar",
        "menu_move_top": "Al principio", "menu_move_bottom": "Al final",
        "menu_move_left": "A la columna izquierda", "menu_move_right": "A la columna derecha",
        "menu_reset_order": "Restablecer orden automático",
        "edit_layout_tooltip": "Editar disposición de las tarjetas (arrastrar para ordenar)",
        "edit_layout_hint": "Modo edición — arrastra las tarjetas para reordenarlas. Pulsa ✎ de nuevo para salir.",
    },
}
for _lang, _values in _CATEGORY_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

_LED_SPEED_STATUS_TRANSLATIONS = {
    "en": {
        "debug_led_preview_only": "DEBUG mode: speed changes affect the preview only; no command was sent to the physical Kraken.",
        "led_device_unavailable": "LED setting saved, but no controllable Kraken was detected.",
        "led_speed_applied": "Kraken animation speed applied: {speed}.",
        "led_settings_applied": "Kraken lighting settings applied.",
        "led_apply_error": "Kraken did not accept the lighting command: {error}",
        "unknown_led_error": "Unknown liquidctl error.",
        "speed_not_supported": "This lighting mode is static and has no animation speed."
    },
    "pt": {
        "debug_led_preview_only": "Modo DEBUG: a velocidade altera apenas a pré-visualização; não foi enviado nenhum comando ao Kraken físico.",
        "led_device_unavailable": "Definição LED guardada, mas não foi detetado um Kraken controlável.",
        "led_speed_applied": "Velocidade da animação aplicada ao Kraken: {speed}.",
        "led_settings_applied": "Definições de iluminação aplicadas ao Kraken.",
        "led_apply_error": "O Kraken não aceitou o comando de iluminação: {error}",
        "unknown_led_error": "Erro desconhecido do liquidctl.",
        "speed_not_supported": "Este modo de iluminação é estático e não tem velocidade de animação."
    },
    "fr": {
        "debug_led_preview_only": "Mode DEBUG : la vitesse ne modifie que l’aperçu ; aucune commande n’a été envoyée au Kraken physique.",
        "led_device_unavailable": "Réglage LED enregistré, mais aucun Kraken contrôlable n’a été détecté.",
        "led_speed_applied": "Vitesse d’animation appliquée au Kraken : {speed}.",
        "led_settings_applied": "Paramètres d’éclairage appliqués au Kraken.",
        "led_apply_error": "Le Kraken a refusé la commande d’éclairage : {error}",
        "unknown_led_error": "Erreur liquidctl inconnue.",
        "speed_not_supported": "Ce mode d’éclairage est statique et ne possède pas de vitesse d’animation."
    },
    "de": {
        "debug_led_preview_only": "DEBUG-Modus: Die Geschwindigkeit ändert nur die Vorschau; es wurde kein Befehl an den physischen Kraken gesendet.",
        "led_device_unavailable": "LED-Einstellung gespeichert, aber kein steuerbarer Kraken wurde erkannt.",
        "led_speed_applied": "Kraken-Animationsgeschwindigkeit angewendet: {speed}.",
        "led_settings_applied": "Kraken-Beleuchtungseinstellungen angewendet.",
        "led_apply_error": "Der Kraken hat den Beleuchtungsbefehl nicht akzeptiert: {error}",
        "unknown_led_error": "Unbekannter liquidctl-Fehler.",
        "speed_not_supported": "Dieser Beleuchtungsmodus ist statisch und hat keine Animationsgeschwindigkeit."
    },
    "es": {
        "debug_led_preview_only": "Modo DEBUG: la velocidad solo cambia la vista previa; no se envió ningún comando al Kraken físico.",
        "led_device_unavailable": "Ajuste LED guardado, pero no se detectó un Kraken controlable.",
        "led_speed_applied": "Velocidad de animación aplicada al Kraken: {speed}.",
        "led_settings_applied": "Ajustes de iluminación aplicados al Kraken.",
        "led_apply_error": "El Kraken no aceptó el comando de iluminación: {error}",
        "unknown_led_error": "Error desconocido de liquidctl.",
        "speed_not_supported": "Este modo de iluminación es estático y no tiene velocidad de animación."
    }
}
for _lang, _values in _LED_SPEED_STATUS_TRANSLATIONS.items():
    EXTRA_TRANSLATIONS.setdefault(_lang, {}).update(_values)

def tr(config,key):
    lang=config.get("_ui_language") or detect_ui_language(config)
    base=TRANSLATIONS.get(lang,TRANSLATIONS["en"])
    extra=EXTRA_TRANSLATIONS.get(lang,EXTRA_TRANSLATIONS["en"])
    return base.get(key,extra.get(key,key))




class KrakenMonitor:
    """Backend de hardware (liquidctl/Kraken e simulação DEBUG).

    A interface gráfica atual é a NexusPreview (Qt). Esta classe mantém apenas
    a lógica usada pela BackendRuntime; a antiga UI tkinter foi removida.
    """

    def __init__(self):
        self.config = load_config()
        self.config["_ui_language"] = detect_ui_language(self.config)
        apply_theme(self.config.get("theme", {}))
        self.root = type("HeadlessRoot", (), {"after": lambda *_args, **_kwargs: None})()
        self._splash_update = lambda *_args, **_kwargs: None
        self._refresh_section_titles = lambda: None
        self._update_lighting_preview_labels = lambda: None
        self.set_status = lambda *_args, **_kwargs: None
        self._save_config = lambda: _persist_qt_config(self.config)
        self.detected_components = {"cpu": "", "gpu": ""}
        self.kraken_available = False
        self.cooling_mode = "detecting"
        self.kraken_description = ""
        self.kraken_display_name = "NZXT Kraken"
        self.kraken_hardware_hint = False
        self.liquidctl_error = ""
        self.liquidctl_executable = None
        self.liquidctl_python = None
        self.liquidctl_pythonpath = None
        self.kraken_capabilities = {"pump": False, "fan": False, "ring": False, "logo": False, "sync": False}
        self.core_kinds = {}
        self.last_temp_names = []
        self.last_clock_names = []
        self.last_usage_names = []
        self.physical_dimm_count = None
        self.physical_cpu_core_count = None
        self.detected_dimm_count = 2
        self.last_liquidctl_result = None
        self.last_led_apply_error = ""


    def _detect_nzxt_usb(self):
        """Deteta NZXT/Kraken sem liquidctl (PnP no Windows, sysfs USB no Linux)."""
        try:
            if _IS_LINUX:
                devices = LINUX_USB_DEVICES_PATH
                if not os.path.isdir(devices):
                    return False
                for entry in os.listdir(devices):
                    vendor = os.path.join(devices, entry, "idVendor")
                    try:
                        with open(vendor, "r", encoding="utf-8", errors="replace") as handle:
                            if handle.read().strip().lower() == "1e71":
                                return True
                    except OSError:
                        continue
                return False
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                       "Get-PnpDevice -PresentOnly | Where-Object {($_.FriendlyName -match 'NZXT|Kraken') -or ($_.InstanceId -match 'VID_1E71')} | ForEach-Object { $_.FriendlyName; $_.InstanceId }"]
            out = self.run_command(command)
            return bool(re.search(r"nzxt|kraken|vid_1e71", out or "", flags=re.I))
        except Exception:
            return False

    def _set_liquidctl_runner(self, executable=None, pythonpath=None):
        self.liquidctl_executable = executable
        self.liquidctl_pythonpath = pythonpath

    def _ensure_liquidctl(self, allow_install=True):
        # 1) Instalação existente no PATH.
        executable = shutil.which("liquidctl") or shutil.which("liquidctl.exe")
        if executable:
            self._set_liquidctl_runner(executable=executable)
            return True

        if getattr(sys, "frozen", False):
            # Em builds empacotadas sys.executable é a própria app, não um Python:
            # não é possível correr "python -m pip/liquidctl".
            return False

        # 2) Instalação incorporada junto do programa.
        local_targets = [APP_DEPENDENCY_DIR, LOCAL_DEPENDENCY_DIR]
        for target in local_targets:
            main_py = os.path.join(target, "liquidctl", "__main__.py")
            if os.path.isfile(main_py):
                self.liquidctl_python = sys.executable
                self._set_liquidctl_runner(pythonpath=target)
                return True

        if not allow_install:
            return False
        try:
            os.makedirs(APP_DEPENDENCY_DIR, exist_ok=True)
            target = APP_DEPENDENCY_DIR
        except Exception:
            os.makedirs(LOCAL_DEPENDENCY_DIR, exist_ok=True)
            target = LOCAL_DEPENDENCY_DIR

        python_exe = sys.executable
        if not python_exe or not os.path.isfile(python_exe):
            return False
        self._splash_update(tr(self.config,"installing_liquidctl"),tr(self.config,"liquidctl_folder"),28)
        try:
            result = subprocess.run(
                [python_exe, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade",
                 "--target", target, "liquidctl"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                **_hidden_subprocess_kwargs()
            )
        except Exception:
            result = None
        if result is None or result.returncode != 0:
            # Algumas instalações portáteis de Python não vêm com pip.
            try:
                subprocess.run([python_exe, "-m", "ensurepip", "--upgrade"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=120,
                               **_hidden_subprocess_kwargs())
                result = subprocess.run(
                    [python_exe, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade",
                     "--target", target, "liquidctl"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                    **_hidden_subprocess_kwargs()
                )
            except Exception as exc:
                _write_runtime_log("Reinstalar liquidctl com ensurepip", exc)
        main_py = os.path.join(target, "liquidctl", "__main__.py")
        if result is not None and result.returncode == 0 and os.path.isfile(main_py):
            self.liquidctl_python = sys.executable
            self._set_liquidctl_runner(pythonpath=target)
            return True
        return False

    def run_liquidctl(self, args, timeout=15):
        """Executa liquidctl isolado e conserva o resultado para validação do comando."""
        self.last_liquidctl_result = None
        try:
            if self.liquidctl_executable:
                cmd = [self.liquidctl_executable] + list(args)
                env = os.environ.copy()
            elif self.liquidctl_pythonpath and self.liquidctl_python:
                cmd = [self.liquidctl_python, "-m", "liquidctl"] + list(args)
                env = os.environ.copy()
                env["PYTHONPATH"] = self.liquidctl_pythonpath + os.pathsep + env.get("PYTHONPATH", "")
            elif self.liquidctl_pythonpath:
                cmd = [sys.executable, "-m", "liquidctl"] + list(args)
                env = os.environ.copy()
                env["PYTHONPATH"] = self.liquidctl_pythonpath + os.pathsep + env.get("PYTHONPATH", "")
            else:
                self.last_liquidctl_result = {
                    "args": list(args), "returncode": None,
                    "stdout": "", "stderr": "",
                    "error": "Nenhum executor liquidctl está configurado."
                }
                return ""
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            result = subprocess.run(cmd, cwd=self.liquidctl_pythonpath or None, capture_output=True,
                                    text=True, timeout=timeout, encoding="utf-8", errors="replace",
                                    env=env, **_hidden_subprocess_kwargs())
            self.last_liquidctl_result = {
                "args": list(args), "returncode": int(result.returncode),
                "stdout": result.stdout or "", "stderr": result.stderr or "", "error": ""
            }
            return (result.stdout or "") + (result.stderr or "")
        except Exception as e:
            self.last_liquidctl_result = {
                "args": list(args), "returncode": None,
                "stdout": "", "stderr": "", "error": str(e)
            }
            return tr(self.config,"liquidctl_run_error").format(error=e)

    def _parse_liquidctl_json(self, output):
        try:
            start = output.find("[")
            if start >= 0:
                return json.loads(output[start:])
        except Exception:
            return None
        return None

    def _detect_kraken(self):
        # Primeiro tentar aproveitar liquidctl já instalado.
        self.kraken_hardware_hint = False
        self.liquidctl_error = ""
        has_runner = self._ensure_liquidctl(allow_install=False)
        if has_runner:
            out = self.run_liquidctl(["list", "--json"])
            data = self._parse_liquidctl_json(out)
            if isinstance(data, list):
                devices = [d for d in data if "kraken" in str(d.get("description", "")).lower()]
                if devices:
                    self._set_kraken_capabilities(devices[0].get("description", ""))
                    return True
            if "kraken" in out.lower():
                return True

        # Só instala/descarrega liquidctl quando existe uma pista real de NZXT/Kraken.
        self.kraken_hardware_hint = self._detect_nzxt_usb()
        if self.kraken_hardware_hint:
            if self._ensure_liquidctl(allow_install=True):
                out = self.run_liquidctl(["list", "--json"])
                data = self._parse_liquidctl_json(out)
                if isinstance(data, list):
                    devices = [d for d in data if "kraken" in str(d.get("description", "")).lower()]
                    if devices:
                        self._set_kraken_capabilities(devices[0].get("description", ""))
                        return True
                if "kraken" in out.lower():
                    return True
            self.liquidctl_error = tr(self.config,"liquidctl_unavailable")
        return False

    def _set_kraken_capabilities(self, description):
        desc = str(description or "")
        low = desc.lower()
        self.kraken_description = desc
        override = str(self.config.get("cooling", {}).get("name", "") or "").strip()
        matched_models = [m for m in ("X42", "X52", "X62", "X72") if m.lower() in low]
        if override:
            # O utilizador definiu o modelo manualmente em Definições — a
            # descrição do liquidctl (ex: "NZXT Kraken X (X42, X52, X62 or
            # X72)") é genérica e não permite saber o submodelo exato.
            self.kraken_display_name = override
        elif len(matched_models) == 1:
            self.kraken_display_name = f"NZXT Kraken {matched_models[0]}"
        elif matched_models:
            # A descrição lista vários modelos possíveis ao mesmo tempo (o
            # driver não os distingue por USB) — antes isto escolhia sempre
            # "X42" por ser o primeiro da lista, o que estava errado para
            # quem tem outro modelo. Em vez de adivinhar, pede para definir
            # o nome manualmente em Definições > Componentes.
            self.kraken_display_name = "NZXT Kraken (define o modelo em Definições)"
        else:
            self.kraken_display_name = desc or "NZXT Kraken"
        # X42/X52/X62/X72 (Kraken2 driver): pump + fan + ring/logo/sync.
        is_x2 = any(token in low for token in ("x42", "x52", "x62", "x72", "kraken x ("))
        is_x3 = "kraken x3" in low
        is_z = "kraken z" in low
        self.kraken_capabilities = {
            "pump": True,
            "fan": is_x2 or is_z or "kraken 2023" in low or "2024" in low,
            "ring": True,
            "logo": True,
            "sync": True
        }
        if is_x3:
            self.kraken_capabilities["fan"] = False
        if "m22" in low:
            self.kraken_capabilities["pump"] = False
            self.kraken_capabilities["fan"] = False
            self.kraken_capabilities["ring"] = False
            self.kraken_capabilities["logo"] = False
            self.kraken_capabilities["sync"] = False

    def _apply_led_configuration(self):
        """Aplica o estado LED completo e confirma se o liquidctl o aceitou."""
        self.last_led_apply_error = ""
        try:
            mode = str(self.config.get("led_mode", "spectrum-wave") or "spectrum-wave").lower()
            channel = str(self.config.get("led_channel", "sync") or "sync").lower()
            speed = str(self.config.get("led_speed", "normal") or "normal").lower()
            if speed not in LED_SPEED_VALUES:
                speed = "normal"
                self.config["led_speed"] = speed
            if mode not in LED_COLOR_LIMITS:
                raise ValueError(f"Modo LED não reconhecido pelo driver Kraken X2: {mode}")
            if channel not in ("sync", "ring", "logo"):
                raise ValueError(f"Canal LED inválido: {channel}")

            cmd = ["--match", "kraken", "set", channel, "color", mode]
            min_colors, max_colors = LED_COLOR_LIMITS[mode]
            colors = list(self.config.get("led_colors", []))
            if max_colors == 0:
                colors = []
            else:
                fallback = DEFAULT_CONFIG["led_colors"]
                while len(colors) < min_colors:
                    colors.append(fallback[len(colors) % len(fallback)])
                colors = colors[:max_colors]
            cmd.extend(str(c).lstrip("#") for c in colors)
            if self.config.get("led_direction", "forward") == "backward" and led_direction_supported(mode):
                cmd += ["--direction", "backward"]
            # liquidctl/kraken2 aceita os cinco níveis slowest..fastest no X62.
            # Reenviar o modo completo é necessário: o firmware recebe a velocidade
            # no mesmo pacote USB que define o efeito, não como um comando separado.
            cmd += ["--speed", speed]
            output = self.run_liquidctl(cmd)
            result = getattr(self, "last_liquidctl_result", None) or {}
            returncode = result.get("returncode")
            if returncode is None or returncode != 0:
                detail = (result.get("error") or result.get("stderr") or
                          result.get("stdout") or output or
                          f"liquidctl terminou com código {returncode}")
                raise RuntimeError(str(detail).strip()[:1200])
            return True
        except Exception as e:
            self.last_led_apply_error = str(e)
            _write_runtime_log("Aplicação da iluminação Kraken", e)
            try:
                root = getattr(self, "root", None)
                if root is not None and hasattr(root, "after"):
                    root.after(0, lambda message=str(e): self.set_status(
                        f"{tr(self.config, 'lighting_error')}: {message}"))
            except Exception:
                pass
            return False

    def _apply_fan_configuration_live(self):
        """Aplica imediatamente o modo de ventoinha atual ao Kraken.

        Ao guardar uma nova curva, inicializamos o dispositivo e enviamos
        apenas a configuração da fan, evitando a necessidade de reiniciar
        a aplicação e sem alterar a iluminação ou a bomba.
        """
        if not self.kraken_available or (not self.liquidctl_pythonpath and not self.liquidctl_executable):
            return
        try:
            prefix = ["--match", "kraken"]
            self.run_liquidctl(prefix + ["initialize"], timeout=20)
            ctrl = self.config.get("kraken_control", {})
            if ctrl.get("fan_mode", "curve") == "fixed":
                duty = max(25, min(100, int(self.config.get("fan_fixed_speed", 60))))
                self.run_liquidctl(prefix + ["set", "fan", "speed", str(duty)])
            else:
                curve_args = []
                for temp, duty in self.config.get("fan_curve", DEFAULT_CONFIG["fan_curve"]):
                    curve_args += [str(max(0, min(50, float(temp)))), str(max(0, min(100, float(duty))))]
                self.run_liquidctl(prefix + ["set", "fan", "speed", *curve_args])
            self.root.after(0, lambda:self.set_status(tr(self.config,"curve_applied")))
        except Exception as e:
            self.root.after(0, lambda:self.set_status(f"{tr(self.config,"fan_curve_error")}: {e}"))

    def _apply_kraken_configuration(self, skip_initialize=False):
        if not self.kraken_available or not self.liquidctl_pythonpath and not self.liquidctl_executable:
            return
        try:
            prefix = ["--match", "kraken"]
            if not skip_initialize:
                self.run_liquidctl(prefix + ["initialize"], timeout=15)
            ctrl = self.config.get("kraken_control", {})
            if self.kraken_capabilities.get("pump", True):
                self.run_liquidctl(prefix + ["set", "pump", "speed", str(int(self.config.get("pump_speed", 100)))])
            if self.kraken_capabilities.get("fan", True):
                if ctrl.get("fan_mode", "curve") == "fixed":
                    self.run_liquidctl(prefix + ["set", "fan", "speed", str(int(self.config.get("fan_fixed_speed", 60)))])
                else:
                    curve_args = []
                    for temp, duty in self.config.get("fan_curve", DEFAULT_CONFIG["fan_curve"]):
                        curve_args += [str(max(0, min(50, float(temp)))), str(max(0, min(100, float(duty))))]
                    self.run_liquidctl(prefix + ["set", "fan", "speed", *curve_args])
            channel = self.config.get("led_channel", "sync")
            if self.kraken_capabilities.get(channel, True):
                mode = self.config.get("led_mode", "spectrum-wave")
                cmd = prefix + ["set", channel, "color", mode]
                min_colors, max_colors = led_color_limits(mode)
                colors = list(self.config.get("led_colors", []))
                if max_colors == 0:
                    colors = []
                else:
                    fallback_colors = DEFAULT_CONFIG["led_colors"]
                    while len(colors) < min_colors:
                        colors.append(fallback_colors[len(colors) % len(fallback_colors)])
                    colors = colors[:max_colors]
                cmd.extend(c.lstrip("#") for c in colors)
                if self.config.get("led_direction", "forward") == "backward" and led_direction_supported(mode):
                    cmd += ["--direction", "backward"]
                cmd += ["--speed", self.config.get("led_speed", "normal")]
                self.run_liquidctl(cmd)
            self.root.after(0, self._update_lighting_preview_labels)
        except Exception as e:
            self.root.after(0, lambda:self.set_status(f"{tr(self.config,"kraken_error")}: {e}"))

    def run_command(self, args):
        try:
            env = os.environ.copy()
            # Força o liquidctl (e o Python interno dele) a escrever em UTF-8,
            # em vez do charmap/cp1252 do Windows que não sabe os caracteres
            # de desenho de caixas (├── etc.) que o liquidctl usa.
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"

            cwd = LIQUIDCTL_PATH if os.path.isdir(LIQUIDCTL_PATH) else None
            result = subprocess.run(
                args, cwd=cwd, capture_output=True,
                text=True, timeout=10,
                encoding="utf-8", errors="replace",
                env=env,
                **_hidden_subprocess_kwargs()
            )
            return result.stdout + result.stderr
        except Exception as e:
            return tr(self.config,"command_run_error").format(error=e)

    def _debug_cpu_spec(self):
        presets = {
            "ryzen_7_5800x": {"name": "AMD Ryzen 7 5800X", "p": 0, "e": 0, "standard": 8},
            "xeon_8c16t": {"name": "Intel Xeon — 8C/16T", "p": 0, "e": 0, "standard": 8},
            "intel_i9_13900k": {"name": "Intel Core i9 — 8 P-Cores + 16 E-Cores", "p": 8, "e": 16, "standard": 0},
        }
        dbg = self.config.get("debug", {})
        preset = dbg.get("cpu_preset", "ryzen_7_5800x")
        if preset == "custom":
            p = max(0, int(dbg.get("custom_p_cores", 8)))
            e = max(0, int(dbg.get("custom_e_cores", 16)))
            c = max(0, int(dbg.get("custom_standard_cores", 8)))
            if p or e:
                name = f"{tr(self.config,'debug_custom_summary')} — {p}P + {e}E" + (f" + {c}C" if c else "")
                return {"name": name, "p": p, "e": e, "standard": c}
            return {"name": f"{tr(self.config,'debug_custom_summary')} — {c} {tr(self.config,'cores')}", "p": 0, "e": 0, "standard": c or 8}
        return presets.get(preset, presets["ryzen_7_5800x"])

    def _make_debug_snapshot(self):
        dbg = self.config.get("debug", {})
        spec = self._debug_cpu_spec()
        tm = time.monotonic()
        total = spec["p"] + spec["e"] + spec["standard"]
        freq = {}
        usage = {}
        kinds = {}
        if spec["p"] or spec["e"]:
            for i in range(spec["p"]):
                key = f"P{i}"; kinds[key] = "P"
                usage[key] = max(2, min(100, 35 + 30 * math.sin(tm * 0.8 + i * 0.37) + (i % 4) * 3))
                freq[key] = 4900 + 130 * math.sin(tm * 0.55 + i)
            for i in range(spec["e"]):
                key = f"E{i}"; kinds[key] = "E"
                usage[key] = max(2, min(100, 20 + 28 * math.sin(tm * 0.65 + i * 0.21)))
                freq[key] = 3600 + 100 * math.sin(tm * 0.48 + i)
        else:
            for i in range(spec["standard"]):
                key = f"C{i}"; kinds[key] = "C"
                usage[key] = max(2, min(100, 28 + 36 * math.sin(tm * 0.75 + i * 0.27)))
                freq[key] = 4300 + 170 * math.sin(tm * 0.5 + i * 0.16)
        avg_usage = sum(usage.values()) / max(1, total)
        cpu_temp = 43 + avg_usage * 0.20 + 5 * math.sin(tm * 0.35)
        cpu_power = 32 + avg_usage * 0.7
        fan_rpm = 850 + avg_usage * 8
        ram_n = max(1, min(8, int(dbg.get("ram_modules", 2))))
        ram_temps = [(f"DIMM {i+1}", 35 + 3 * math.sin(tm * 0.35 + i)) for i in range(ram_n)]
        ram_total_gb = 32.0
        ram_usage_pct = max(5.0, min(95.0, float(dbg.get("ram_usage_pct", 45)) + 8.0 * math.sin(tm * 0.22)))
        ram_used_gb = ram_total_gb * ram_usage_pct / 100.0
        # A GPU não faz parte da simulação DEBUG. O card continua visível para
        # testarmos o layout, mas as leituras ficam N/A até existir uma GPU real.
        gpu = {
            "temp": None, "hotspot": None, "vram_temp": None, "usage": None, "clock": None,
            "vram_usage": None, "vram_clock": None, "power": None,
            "tgp": None, "vram_unit": None
        }
        kraken = {}
        if self.cooling_mode == "kraken":
            liquid = 27.2 + 3.5 * math.sin(tm * 0.25)
            fan = 700 + avg_usage * 11
            pump = int(self.config.get("pump_speed", 100) * self.config.get("pump_max_rpm", 3200) / 100)
            kraken = {"liquid": liquid, "fan": fan, "pump": pump}
        self.core_kinds = kinds
        return cpu_temp, freq, usage, ram_temps, ram_used_gb, ram_total_gb, ram_usage_pct, cpu_power, None, fan_rpm, gpu, kraken, None, spec["name"]

    def _get_display_core_entries(self, core_freqs, core_usage, core_thread_usage=None):
        """Prepara a apresentação dos cores, incluindo modos P/E e médias."""
        core_thread_usage = core_thread_usage or {}
        rank = {"P": 0, "E": 1, "C": 2}
        keys = sorted(set(core_freqs) | set(core_usage) | set(core_thread_usage), key=lambda k: (rank.get(self.core_kinds.get(k, "C"), 2), int(re.sub(r"\D", "", str(k)) or 0)))
        if not keys:
            return []
        kinds = {k: self.core_kinds.get(k, str(k)[0] if str(k)[:1] in ("P", "E") else "C") for k in keys}
        if (not self.config.get("debug", {}).get("enabled", False)
                and self.physical_cpu_core_count and all(kinds[k] == "C" for k in keys)
                and len(keys) > self.physical_cpu_core_count):
            # Alguns sensores podem enumerar os processadores lógicos como se
            # fossem cores físicos. Num CPU não híbrido, limitar pelos IDs
            # físicos detetados remove, por exemplo, Core 8–15 num 8C/16T.
            keys = [k for k in keys if int(re.sub(r"\D", "", str(k)) or 0) < self.physical_cpu_core_count]
            kinds = {k: kinds[k] for k in keys}
        if not keys:
            return []
        has_hybrid = any(v in ("P", "E") for v in kinds.values())
        requested = self.config.get("cpu_view", self.config.get("debug", {}).get("core_view", "auto"))
        if has_hybrid and requested == "auto":
            requested = "all" if len(keys) <= 16 else "p_plus_e_avg"

        def _norm_threads(value):
            if not isinstance(value, (list, tuple)):
                return None
            vals = [float(v) for v in value if v is not None]
            return vals if vals else None

        def make_item(key, label=None, usage=None, freq=None, kind=None, members=None, threads=None):
            if members is None and key in core_freqs.keys() | core_usage.keys() | core_thread_usage.keys():
                members = [{
                    "key": key,
                    "usage": core_usage.get(key),
                    "freq": core_freqs.get(key),
                    "kind": kind or kinds.get(key, "C"),
                    "threads": _norm_threads(core_thread_usage.get(key)),
                }]
            item = {"key": key, "label": label or str(key), "usage": usage, "freq": freq,
                    "kind": kind or kinds.get(key, "C"), "members": list(members or [])}
            t = _norm_threads(threads if threads is not None else core_thread_usage.get(key))
            if t:
                item["threads"] = t
            elif item["members"] and isinstance(item["members"][0], dict) and item["members"][0].get("threads"):
                item["threads"] = list(item["members"][0]["threads"])
            return item

        if has_hybrid and requested == "p_only":
            selected = [k for k in keys if kinds[k] == "P"]
            return [make_item(k, f"{tr(self.config,'p_core')} {int(re.sub(r'\D','',k) or 0)}", core_usage.get(k), core_freqs.get(k), "P") for k in selected]
        if has_hybrid and requested == "e_only":
            selected = [k for k in keys if kinds[k] == "E"]
            return [make_item(k, f"{tr(self.config,'e_core')} {int(re.sub(r'\D','',k) or 0)}", core_usage.get(k), core_freqs.get(k), "E") for k in selected]
        if has_hybrid and requested in ("p_plus_e_avg", "p_avg_e_avg"):
            pkeys = [k for k in keys if kinds[k] == "P"]
            ekeys = [k for k in keys if kinds[k] == "E"]
            normal = [k for k in keys if kinds[k] == "C"]
            out = []
            if requested == "p_plus_e_avg":
                out.extend(make_item(k, f"{tr(self.config,'p_core')} {int(re.sub(r'\D','',k) or 0)}", core_usage.get(k), core_freqs.get(k), "P") for k in pkeys)
                if ekeys:
                    euse = [core_usage.get(k) for k in ekeys if k in core_usage]
                    efreq = [core_freqs.get(k) for k in ekeys if k in core_freqs]
                    out.append(make_item("EAVG", tr(self.config,"e_core_average"), sum(euse)/len(euse) if euse else None,
                                        sum(efreq)/len(efreq) if efreq else None, "E",
                                        [{"key": k, "usage": core_usage.get(k), "freq": core_freqs.get(k), "kind": "E", "threads": _norm_threads(core_thread_usage.get(k))} for k in ekeys]))
                out.extend(make_item(k, f"{tr(self.config,'core')} {int(re.sub(r'\D','',k) or 0)}", core_usage.get(k), core_freqs.get(k), "C") for k in normal)
                return out
            if pkeys:
                puse = [core_usage.get(k) for k in pkeys if k in core_usage]
                pfreq = [core_freqs.get(k) for k in pkeys if k in core_freqs]
                out.append(make_item("PAVG", tr(self.config,"p_core_average"), sum(puse)/len(puse) if puse else None,
                                    sum(pfreq)/len(pfreq) if pfreq else None, "P",
                                    [{"key": k, "usage": core_usage.get(k), "freq": core_freqs.get(k), "kind": "P", "threads": _norm_threads(core_thread_usage.get(k))} for k in pkeys]))
            if ekeys:
                euse = [core_usage.get(k) for k in ekeys if k in core_usage]
                efreq = [core_freqs.get(k) for k in ekeys if k in core_freqs]
                out.append(make_item("EAVG", tr(self.config,"e_core_average_label"), sum(euse)/len(euse) if euse else None,
                                    sum(efreq)/len(efreq) if efreq else None, "E",
                                    [{"key": k, "usage": core_usage.get(k), "freq": core_freqs.get(k), "kind": "E", "threads": _norm_threads(core_thread_usage.get(k))} for k in ekeys]))
            out.extend(make_item(k, f"{tr(self.config,'core')} {int(re.sub(r'\D','',k) or 0)}", core_usage.get(k), core_freqs.get(k), "C") for k in normal)
            return out

        out = []
        for k in keys:
            kind = kinds[k]
            digits = int(re.sub(r"\D", "", str(k)) or 0)
            label = f"{tr(self.config,'p_core')} {digits}" if kind == "P" else f"{tr(self.config,'e_core')} {digits}" if kind == "E" else f"{tr(self.config,'core')} {digits}"
            out.append(make_item(k, label, core_usage.get(k), core_freqs.get(k), kind))
        return out

    @staticmethod
    def _average(values):
        vals = [float(v) for v in (values or []) if v is not None]
        return (sum(vals) / len(vals)) if vals else None

    def _read_kraken_status(self):
        if not self.kraken_available:
            return {}
        if self.config.get("debug", {}).get("enabled", False):
            return self._make_debug_snapshot()[11]
        out = self.run_liquidctl(["--match", "kraken", "status", "--json"], timeout=12)
        data = self._parse_liquidctl_json(out)
        if not isinstance(data, list) or not data:
            return {}
        device = data[0]
        if device.get("description") and not self.kraken_description:
            self._set_kraken_capabilities(device.get("description"))
        parsed = {}
        for item in device.get("status", []) or []:
            key = str(item.get("key", "")).lower()
            value = item.get("value")
            if "liquid temperature" in key:
                parsed["liquid"] = float(value)
            elif "pump speed" in key:
                parsed["pump"] = float(value)
            elif "pump duty" in key:
                parsed["pump_duty"] = float(value)
            elif "fan speed" in key:
                parsed["fan"] = float(value)
            elif "fan duty" in key:
                parsed["fan_duty"] = float(value)
        return parsed


# PySide6 dashboard constants retained alongside the original sensor/control engine.
CARD = CARD_BG
BAR_BG = "#2a2a38"
# Aumento global da tipografia da interface (aplicado a QSS e fontes dos cards).
UI_FONT_BOOST = 1.2

_SPIN_ARROW_CACHE = {}

def spin_arrow_paths(color="#e8e8f0"):
    """Gera (uma vez) as setas ▲/▼ dos spinboxes. O stylesheet com border/padding
    deixava a área do botão ▲ sem resposta ao clique; ao definir os sub-controlos
    explicitamente (posição, tamanho e seta) os dois botões voltam a funcionar."""
    color = str(color or "#e8e8f0")
    if color in _SPIN_ARROW_CACHE:
        return _SPIN_ARROW_CACHE[color]
    paths = {}
    try:
        directory = os.path.join(LOCAL_DATA_DIR, "ui")
        os.makedirs(directory, exist_ok=True)
        shapes = {"up": [(1.0, 6.0), (5.0, 1.0), (9.0, 6.0)],
                  "down": [(1.0, 1.0), (5.0, 6.0), (9.0, 1.0)]}
        for name, points in shapes.items():
            path = os.path.join(directory, f"spin_{name}_{color.lstrip('#')}.png")
            pix = QtGui.QPixmap(10, 7)
            pix.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(pix)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(color))
            painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points]))
            painter.end()
            if pix.save(path, "PNG"):
                paths[name] = path.replace("\\", "/")
    except Exception:
        paths = {}
    _SPIN_ARROW_CACHE[color] = paths
    return paths



def _temperature_unit(config):
    return "fahrenheit" if (config or {}).get("temperature_unit") == "fahrenheit" else "celsius"


def _temperature_from_celsius(value, unit):
    return value * 9.0 / 5.0 + 32.0 if unit == "fahrenheit" else value


def _temperature_to_celsius(value, unit):
    return (value - 32.0) * 5.0 / 9.0 if unit == "fahrenheit" else value


def _format_temperature(value, config, decimals=1):
    unit = _temperature_unit(config)
    converted = _temperature_from_celsius(value, unit)
    suffix = "°F" if unit == "fahrenheit" else "°C"
    return f"{converted:.{decimals}f} {suffix}"


def _format_memory_mb(value_mb):
    """Memória em MB abaixo de 1 GB (evita "0.1 GB")."""
    try:
        value = float(value_mb)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "0 MB"
    if value < 1024:
        return f"{value:.0f} MB" if value >= 10 else f"{value:.1f} MB"
    text = f"{value / 1024:.2f}".rstrip("0").rstrip(".")
    return f"{text} GB"


def _format_rate(value):
    """Taxa em bytes/s legivel (B/s, KB/s, MB/s, GB/s)."""
    if value is None:
        return "—"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(numeric) or numeric < 0:
        return "—"
    if numeric < 1024:
        return f"{numeric:.0f} B/s"
    if numeric < 1024 ** 2:
        return f"{numeric / 1024:.1f} KB/s"
    if numeric < 1024 ** 3:
        return f"{numeric / 1024 ** 2:.1f} MB/s"
    return f"{numeric / 1024 ** 3:.2f} GB/s"


def _format_gb(value):
    if value is None:
        return "—"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(numeric) or numeric < 0:
        return "—"
    if numeric < 1.0:
        return _format_memory_mb(numeric * 1024.0)
    return f"{numeric:.1f} GB"


def _config_without_collapsed(config):
    """Cópia da config sem ui.collapsed (para detetar mudanças só de colapso)."""
    cleaned = copy.deepcopy(config or {})
    ui = cleaned.get("ui") if isinstance(cleaned, dict) else None
    if isinstance(ui, dict):
        ui.pop("collapsed", None)
    return cleaned


def _disk_c_values(path=None):
    """Espaço usado/livre/total do disco do sistema (C: no Windows, / no Linux)."""
    if path:
        target = path
    elif _IS_WINDOWS:
        target = os.environ.get("SystemDrive", "C:") + os.sep
    else:
        target = os.sep
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        _write_runtime_log(f"Uso do disco {target}", exc)
        return {}
    if not usage.total:
        return {}
    gigabyte = float(1024 ** 3)
    return {
        "total_gb": usage.total / gigabyte,
        "used_gb": usage.used / gigabyte,
        "free_gb": usage.free / gigabyte,
        "percent": usage.used * 100.0 / usage.total,
    }


_STORAGE_DRIVE_MAP_CACHE = {"time": 0.0, "entries": []}
_LINUX_SKIP_BLOCK_PREFIXES = ("loop", "ram", "zram", "sr", "dm-", "md", "nbd", "fd", "mtdblock")


def _linux_read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except (OSError, ValueError):
        return None


def _linux_base_disk_name(name):
    """Reduz uma partição (nvme0n1p5, sda1, mmcblk0p2) ao disco físico."""
    text = os.path.basename(str(name or "").strip())
    if not text:
        return ""
    if re.match(r"^(?:nvme\d+n\d+|mmcblk\d+|loop\d+|md\d+|bcache\d+)p\d+$", text):
        return re.sub(r"p\d+$", "", text)
    if re.match(r"^(?:sd|vd|hd|xvd|sr|nbd)[a-z]+\d+$", text):
        return re.sub(r"\d+$", "", text)
    return text


def _linux_root_disk_name(sys_root=None, proc_root=None):
    """Descobre o disco físico que contém a raiz '/' via mountinfo + sysfs/dev."""
    sysroot = sys_root or LINUX_SYS_ROOT
    procroot = proc_root or LINUX_PROC_ROOT
    text = (_linux_read_text(os.path.join(procroot, "self", "mountinfo"))
            or _linux_read_text(os.path.join(procroot, "mountinfo"))
            or _linux_read_text(os.path.join(procroot, "mounts"))
            or "")
    for line in text.splitlines():
        if " - " in line:
            left, _sep, right = line.partition(" - ")
            left_fields = left.split()
            right_fields = right.split()
            if len(left_fields) < 5 or left_fields[4] != "/":
                continue
            source = right_fields[1] if len(right_fields) > 1 else ""
            base = _linux_base_disk_name(source)
            if re.match(r"^(?:sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+|nvme\d+n\d+|"
                        r"mmcblk\d+|md\d+|dm-\d+)$", base):
                return base
            if len(left_fields) >= 3:
                link = os.path.join(sysroot, "dev", "block", left_fields[2])
                resolved = os.path.realpath(link)
                resolved_name = os.path.basename(resolved)
                if resolved_name and resolved_name != left_fields[2]:
                    if os.path.isfile(os.path.join(resolved, "partition")):
                        resolved_name = os.path.basename(os.path.dirname(resolved))
                    return _linux_base_disk_name(resolved_name)
        else:
            fields = line.split()
            if len(fields) >= 2 and fields[1] == "/":
                base = _linux_base_disk_name(fields[0])
                if re.match(r"^(?:sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+|nvme\d+n\d+|"
                            r"mmcblk\d+|md\d+|dm-\d+)$", base):
                    return base
    return ""


def _linux_block_model(name, sys_root=None):
    sysroot = sys_root or LINUX_SYS_ROOT
    for rel in (("class", "block", name, "device", "model"),
                ("class", "block", name, "device", "name"),
                ("block", name, "device", "model")):
        value = _linux_read_text(os.path.join(sysroot, *rel))
        if value:
            return value
    return ""


def _linux_block_size(name, sys_root=None):
    sysroot = sys_root or LINUX_SYS_ROOT
    for rel in (("class", "block", name, "size"), ("block", name, "size")):
        try:
            text = _linux_read_text(os.path.join(sysroot, *rel))
            if text:
                return int(text.split()[0]) * 512
        except (TypeError, ValueError):
            continue
    return None


def _linux_lsblk_disks():
    """Discos físicos reportados pelo lsblk (opcional) com pontos de montagem."""
    commands = (
        ["lsblk", "-J", "-b", "-o", "NAME,MODEL,SIZE,TYPE,MOUNTPOINTS"],
        ["lsblk", "-J", "-b", "-o", "NAME,MODEL,SIZE,TYPE,MOUNTPOINT"],
    )
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=8,
                                    **_hidden_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode != 0 or not (result.stdout or "").strip():
            continue
        try:
            data = json.loads(result.stdout)
        except ValueError:
            continue
        nodes = data.get("blockdevices") if isinstance(data, dict) else None
        if not isinstance(nodes, list):
            continue

        def mountpoints(node):
            raw = node.get("mountpoints")
            if raw is None:
                raw = node.get("mountpoint")
            if isinstance(raw, str):
                return [raw]
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, str)]
            return []

        def collect(node, inherited):
            points = inherited + mountpoints(node)
            children = node.get("children")
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict):
                        points.extend(collect(child, []))
            return points

        disks = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            name = str(node.get("name") or "").strip()
            kind = str(node.get("type") or "disk").strip().lower()
            if not name or kind != "disk" or name.startswith(_LINUX_SKIP_BLOCK_PREFIXES):
                continue
            sys_model = _linux_block_model(name)
            model = sys_model or str(node.get("model") or "").strip() or f"Disk {name}"
            size = _linux_block_size(name)
            if size is None:
                try:
                    size = int(node.get("size"))
                except (TypeError, ValueError):
                    size = None
            disks.append({
                "name": name,
                "model": model,
                "size": size,
                "mounts": collect(node, []),
            })
        return disks
    return None


def _linux_sysfs_disks():
    """Fallback sem lsblk: lê /sys/class/block (ou /sys/block)."""
    base = os.path.join(LINUX_SYS_ROOT, "class", "block")
    if not os.path.isdir(base):
        base = os.path.join(LINUX_SYS_ROOT, "block")
    if not os.path.isdir(base):
        return []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    disks = []
    for name in names:
        if name.startswith(_LINUX_SKIP_BLOCK_PREFIXES):
            continue
        if _linux_read_text(os.path.join(base, name, "partition")) is not None:
            continue
        if not os.path.exists(os.path.join(base, name, "device")) and not re.match(
                r"^(?:sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$", name):
            continue
        model = _linux_block_model(name) or f"Disk {name}"
        disks.append({
            "name": name,
            "model": model,
            "size": _linux_block_size(name),
            "mounts": [],
        })
    return disks


def _linux_storage_drive_entries():
    """Atribui letras sintéticas aos discos Linux: C para a raiz, depois D, E, ..."""
    disks = _linux_lsblk_disks()
    if disks is None:
        disks = _linux_sysfs_disks()
    root_disk = _linux_root_disk_name()
    if not root_disk:
        for disk in disks:
            if "/" in (disk.get("mounts") or []):
                root_disk = disk["name"]
                break
    # Se a raiz está em LVM/dm/md, o nome descoberto no mountinfo pode não ser
    # o disco físico listado pelo lsblk; nesse caso usa o disco com ponto de
    # montagem "/" propagado pelo lsblk, ou o primeiro disco como último recurso.
    disk_by_name = {disk["name"]: disk for disk in disks}
    if root_disk not in disk_by_name:
        root_disk = next(
            (name for name in sorted(disk_by_name)
             if "/" in (disk_by_name[name].get("mounts") or [])),
            "",
        )
    if root_disk not in disk_by_name and disks:
        root_disk = sorted(disk_by_name)[0]
    extra_letters = [chr(code) for code in range(ord("D"), ord("Z") + 1)] + list("AB")
    entries = []
    if root_disk in disk_by_name:
        root = disk_by_name[root_disk]
        entries.append({"letter": "C", "model": root["model"], "size": root.get("size")})
    letter_index = 0
    for name in sorted(disk_by_name):
        if name == root_disk:
            continue
        if letter_index >= len(extra_letters):
            break
        disk = disk_by_name[name]
        entries.append({"letter": extra_letters[letter_index],
                        "model": disk["model"], "size": disk.get("size")})
        letter_index += 1
    return entries


def _storage_drive_entries(refresh=False):
    """Mapeia letra de unidade -> modelo físico, com cache (Windows e Linux)."""
    cache = _STORAGE_DRIVE_MAP_CACHE
    now = time.time()
    if not refresh and cache["time"]:
        age = now - cache["time"]
        if (cache["entries"] and age < 120) or (not cache["entries"] and age < 10):
            return cache["entries"]
    entries = []
    if os.name == "nt":
        script = (
            "$ErrorActionPreference='SilentlyContinue'; "
            "Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object { "
            "$d = Get-Disk -Number $_.DiskNumber; "
            "[pscustomobject]@{ letter=[string]$_.DriveLetter; "
            "model=[string]$d.FriendlyName; size=[int64]$d.Size } } | ConvertTo-Json -Compress"
        )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=8, **_hidden_subprocess_kwargs())
            raw = (result.stdout or "").strip()
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                for item in parsed or []:
                    if not isinstance(item, dict):
                        continue
                    letter = str(item.get("letter") or "").strip().upper()[:1]
                    model = str(item.get("model") or "").strip()
                    if letter and model:
                        entries.append({"letter": letter, "model": model,
                                        "size": item.get("size")})
        except Exception as exc:
            _write_runtime_log("Mapear letras dos discos", exc)
    elif _IS_LINUX:
        try:
            entries = _linux_storage_drive_entries()
        except Exception as exc:
            _write_runtime_log("Mapear discos Linux", exc)
            entries = []
    cache["time"] = now
    cache["entries"] = entries
    return entries


def _normalize_disk_model(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _disk_letter_for_model(model):
    """Letra da unidade correspondente ao modelo físico (prefere C: se existir)."""
    wanted = _normalize_disk_model(model)
    if not wanted:
        return ""
    entries = _storage_drive_entries()
    letters = sorted({entry["letter"] for entry in entries
                      if _normalize_disk_model(entry["model"]) == wanted})
    if not letters:
        letters = sorted({entry["letter"] for entry in entries
                          if _normalize_disk_model(entry["model"])
                          and (wanted in _normalize_disk_model(entry["model"])
                               or _normalize_disk_model(entry["model"]) in wanted)})
    if not letters:
        return ""
    return "C" if "C" in letters else letters[0]


def _disk_model_for_letter(letter):
    wanted = str(letter or "").strip().upper()[:1]
    if not wanted:
        return ""
    for entry in _storage_drive_entries():
        if entry["letter"] == wanted:
            return entry["model"]
    return ""


_COLLAPSED_SUMMARY_LABELS = {
    "en": {"temp": "Temp.", "usage": "Usage", "clock_avg": "Avg clock",
           "clock": "Clock", "power": "Power", "vram": "VRAM", "vram_temp": "VRAM temp.",
           "vram_clock": "VRAM clock", "hotspot": "Hotspot", "ram": "RAM",
           "liquid": "Liquid", "cpu_fan": "CPU fan", "no_readings": "No readings"},
    "pt": {"temp": "Temp.", "usage": "Util.", "clock_avg": "Clock méd.",
           "clock": "Clock", "power": "Consumo", "vram": "VRAM", "vram_temp": "Temp. VRAM",
           "vram_clock": "Clock VRAM", "hotspot": "Hotspot", "ram": "RAM",
           "liquid": "Líquido", "cpu_fan": "Ventoinha CPU", "no_readings": "Sem leituras"},
    "fr": {"temp": "Temp.", "usage": "Util.", "clock_avg": "Fréq. moy.",
           "clock": "Fréq.", "power": "Puissance", "vram": "VRAM", "vram_temp": "Temp. VRAM",
           "vram_clock": "Fréq. VRAM", "hotspot": "Hotspot", "ram": "RAM",
           "liquid": "Liquide", "cpu_fan": "Ventilateur CPU", "no_readings": "Aucune mesure"},
    "de": {"temp": "Temp.", "usage": "Auslastung", "clock_avg": "Ø-Takt",
           "clock": "Takt", "power": "Leistung", "vram": "VRAM", "vram_temp": "VRAM-Temp.",
           "vram_clock": "VRAM-Takt", "hotspot": "Hotspot", "ram": "RAM",
           "liquid": "Flüssigkeit", "cpu_fan": "CPU-Lüfter", "no_readings": "Keine Messwerte"},
    "es": {"temp": "Temp.", "usage": "Uso", "clock_avg": "Reloj prom.",
           "clock": "Reloj", "power": "Consumo", "vram": "VRAM", "vram_temp": "Temp. VRAM",
           "vram_clock": "Reloj VRAM", "hotspot": "Hotspot", "ram": "RAM",
           "liquid": "Líquido", "cpu_fan": "Ventilador CPU", "no_readings": "Sin lecturas"},
}


def _collapsed_summary_label(config, key):
    language = config.get("_ui_language") or detect_ui_language(config)
    labels = _COLLAPSED_SUMMARY_LABELS.get(language, _COLLAPSED_SUMMARY_LABELS["en"])
    return labels.get(key, key)


class BrandMark(QtWidgets.QWidget):
    """Pequeno selo Nexus (quadrado arredondado com gradiente e um N)."""

    def __init__(self, size=30, parent=None):
        super().__init__(parent)
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        size = self._size
        rect = QtCore.QRectF(0.5, 0.5, size - 1, size - 1)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, size * 0.30, size * 0.30)
        gradient = QtGui.QLinearGradient(0, 0, size, size)
        gradient.setColorAt(0.0, QtGui.QColor(ACCENT))
        gradient.setColorAt(1.0, QtGui.QColor(ACCENT_2))
        painter.fillPath(path, QtGui.QBrush(gradient))
        pen = QtGui.QPen(QtGui.QColor("#f8f8ff"), max(1.8, size * 0.075))
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        a, b = size * 0.30, size * 0.70
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(a, b), QtCore.QPointF(a, a),
            QtCore.QPointF(b, b), QtCore.QPointF(b, a)]))
        painter.end()


class Sparkline(QtWidgets.QWidget):
    """Mini-gráfico de histórico: linha com brilho e preenchimento degradê."""

    def __init__(self, color=ACCENT_2, capacity=90, minimum=None, maximum=None,
                 style="line", parent=None):
        super().__init__(parent)
        self._color = QtGui.QColor(color)
        self._values = deque(maxlen=max(2, int(capacity)))
        self._minimum = minimum
        self._maximum = maximum
        self._style = style
        self.setMinimumHeight(26)
        self.setMaximumHeight(38)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_range(self, minimum=None, maximum=None):
        self._minimum, self._maximum = minimum, maximum
        self.update()

    def push(self, value, color=None):
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return
        if not math.isfinite(numeric):
            return
        self._values.append(numeric)
        if color:
            candidate = QtGui.QColor(color)
            if candidate.isValid() and candidate != self._color:
                self._color = candidate
        self.update()

    def clear(self):
        self._values.clear()
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        panel = QtGui.QPainterPath()
        panel.addRoundedRect(rect, 8, 8)
        painter.fillPath(panel, QtGui.QColor(6, 6, 11, 165))
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 18), 1))
        painter.drawPath(panel)
        painter.save()
        painter.setClipPath(panel)

        values = list(self._values)
        top = rect.top() + 4
        bottom = rect.bottom() - 3
        fixed = self._minimum is not None and self._maximum is not None
        if fixed:
            low, high = float(self._minimum), float(self._maximum)
            if high <= low:
                high = low + 1.0
        elif len(values) >= 2:
            low, high = min(values), max(values)
            span = high - low
            if span < 1e-6:
                span = max(1.0, abs(high) * 0.1)
            low -= span * 0.14
            high += span * 0.14
        else:
            low, high = 0.0, 100.0

        # Guias de 25/50/75% quando a escala é fixa.
        if fixed:
            for level in (25.0, 50.0, 75.0):
                y = bottom - (level - low) / (high - low) * (bottom - top)
                painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 14), 1,
                                          QtCore.Qt.PenStyle.DotLine))
                painter.drawLine(QtCore.QPointF(rect.left() + 5, y),
                                 QtCore.QPointF(rect.right() - 5, y))

        if len(values) < 2:
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 30), 1,
                                      QtCore.Qt.PenStyle.DashLine))
            painter.drawLine(QtCore.QPointF(rect.left() + 6, bottom),
                             QtCore.QPointF(rect.right() - 6, bottom))
            painter.restore()
            painter.end()
            return

        span = max(1e-6, high - low)

        if self._style == "bars":
            slot = rect.width() / len(values)
            bar_width = max(1.6, slot * 0.62)
            base = QtGui.QColor(self._color)
            for index, value in enumerate(values):
                held = max(low, min(high, value))
                height = (held - low) / span * (bottom - top)
                bar = QtCore.QRectF(rect.left() + index * slot + (slot - bar_width) / 2,
                                    bottom - height, bar_width, max(1.0, height))
                base.setAlpha(205 if index == len(values) - 1 else 150)
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(base)
                painter.drawRoundedRect(bar, 1.4, 1.4)
            painter.restore()
            painter.end()
            return

        step = rect.width() / (len(values) - 1)
        points = [QtCore.QPointF(rect.left() + index * step,
                                 bottom - (max(low, min(high, value)) - low) / span * (bottom - top))
                  for index, value in enumerate(values)]

        line = QtGui.QPainterPath()
        line.moveTo(points[0])
        for point in points[1:]:
            line.lineTo(point)
        fill = QtGui.QPainterPath(line)
        fill.lineTo(points[-1].x(), bottom)
        fill.lineTo(points[0].x(), bottom)
        fill.closeSubpath()

        gradient = QtGui.QLinearGradient(0, top, 0, bottom)
        glow = QtGui.QColor(self._color)
        glow.setAlpha(85)
        clear = QtGui.QColor(self._color)
        clear.setAlpha(0)
        gradient.setColorAt(0.0, glow)
        gradient.setColorAt(1.0, clear)
        painter.fillPath(fill, QtGui.QBrush(gradient))

        glow_pen = QtGui.QPen(QtGui.QColor(self._color.red(), self._color.green(),
                                           self._color.blue(), 55), 4)
        glow_pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        painter.setPen(glow_pen)
        painter.drawPath(line)

        pen = QtGui.QPen(self._color, 1.7)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(line)

        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(points[-1], 2.4, 2.4)
        painter.restore()
        painter.end()


_METRIC_UNIT_RE = re.compile(r"^(?P<number>[-+]?\d[\d.,]*)\s*(?P<unit>°[CF]|RPM|MHz|GHz|W|%|GB)$")


def _metric_value_html(text):
    """Número grande e unidade discreta (o QLabel é rich text)."""
    raw = str(text)
    match = _METRIC_UNIT_RE.match(raw.strip())
    if not match:
        return html.escape(raw)
    number = html.escape(match.group("number"))
    unit = html.escape(match.group("unit"))
    return (f"<span style='font-weight:700;'>{number}</span>"
            f"<span style='font-size:10px; font-weight:600; color:{MUTED};'> {unit}</span>")


BACKGROUND_TEMPLATES = {
    "dark_tech": {"base": "#0f0f14", "secondary": "#171725", "accent": "#5f3ca8"},
    "cyber": {"base": "#090d14", "secondary": "#171226", "accent": "#00bcd4"},
    "neon": {"base": "#100913", "secondary": "#211025", "accent": "#d946ef"},
    "matrix": {"base": "#07100b", "secondary": "#0e1d13", "accent": "#2ca45b"},
}


class BackgroundSurface(QtWidgets.QWidget):
    """Paints the wallpaper texture behind ordinary, alpha-tinted child cards."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.background_opacity = 80
        self.background_image = QtGui.QPixmap()
        self.background_preset = "dark_tech"
        self._background_image_path = ""
        self._background_cache = QtGui.QPixmap()
        self._background_cache_key = None
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, False)
        # O fundo ocupa toda a área e é desenhado por nós: evita o erase
        # intermédio do Qt (uma das causas de flicker).
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def invalidate_background(self):
        self._background_cache = QtGui.QPixmap()
        self._background_cache_key = None
        self.update()

    def set_background_image(self, path):
        path = str(path or "")
        if path == getattr(self, "_background_image_path", None):
            return
        self._background_image_path = path
        self.background_image = QtGui.QPixmap(path) if path else QtGui.QPixmap()
        self.invalidate_background()

    def _render_background(self, painter):
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        preset = BACKGROUND_TEMPLATES.get(self.background_preset, BACKGROUND_TEMPLATES["dark_tech"])
        gradient = QtGui.QLinearGradient(0, 0, 0, max(1, self.height()))
        gradient.setColorAt(0, QtGui.QColor(preset["base"]))
        gradient.setColorAt(1, QtGui.QColor(preset["secondary"]))
        painter.fillRect(self.rect(), gradient)
        painter.setOpacity(max(0, min(100, self.background_opacity)) / 100.0)

        if not self.background_image.isNull():
            scaled = self.background_image.scaled(
                self.size(), QtCore.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                QtCore.Qt.TransformationMode.SmoothTransformation)
            source = QtCore.QRect((scaled.width() - self.width()) // 2,
                                  (scaled.height() - self.height()) // 2,
                                  self.width(), self.height())
            painter.drawPixmap(self.rect(), scaled, source)
            return

        accent = QtGui.QColor(preset["accent"])
        accent.setAlpha(145)
        painter.setPen(QtGui.QPen(accent, 1))
        spacing = 46
        x = -self.height()
        while x < self.width() + self.height():
            painter.drawLine(x, 0, x + self.height(), self.height())
            x += spacing

        ring_color = QtGui.QColor(preset["accent"])
        ring_color.setAlpha(115)
        painter.setPen(QtGui.QPen(ring_color, 1))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        circles = [
            (0.16, 0.25, 54), (0.49, 0.57, 43), (0.82, 0.25, 50),
            (0.33, 0.83, 46), (0.70, 0.78, 35),
        ]
        for px, py, radius in circles:
            cx = int(self.width() * px)
            cy = int(self.height() * py)
            painter.drawEllipse(QtCore.QPoint(cx, cy), radius, radius)

    def paintEvent(self, event):
        key = (self.width(), self.height(), self._background_image_path,
               self.background_opacity, self.background_preset,
               self.devicePixelRatioF())
        if (self._background_cache.isNull() or key != self._background_cache_key):
            ratio = max(1.0, self.devicePixelRatioF())
            cache = QtGui.QPixmap(int(self.width() * ratio), int(self.height() * ratio))
            cache.setDevicePixelRatio(ratio)
            cache.fill(QtCore.Qt.GlobalColor.transparent)
            cache_painter = QtGui.QPainter(cache)
            cache_painter.scale(ratio, ratio)
            self._render_background(cache_painter)
            cache_painter.end()
            self._background_cache = cache
            self._background_cache_key = key
        painter = QtGui.QPainter(self)
        painter.drawPixmap(0, 0, self._background_cache)
        painter.end()


class Card(QtWidgets.QFrame):
    config_requested = QtCore.Signal(str)
    collapsed_changed = QtCore.Signal(str, bool)
    clicked = QtCore.Signal(str)
    hide_requested = QtCore.Signal(str)
    edit_requested = QtCore.Signal(str)

    _GLYPHS = {"cooling": "❄", "cpu": "▦", "gpu": "▧", "memory": "▤"}

    def __init__(self, key, title, parent=None):
        super().__init__(parent)
        self.key = key
        self._collapsed = False
        self._edit_mode = False
        self._drag_start = None
        self.setObjectName("card")
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Maximum)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(14, 11, 14, 13)
        outer.setSpacing(9)

        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.glyph_label = QtWidgets.QLabel("●")
        self.glyph_label.setObjectName("cardGlyph")
        self.glyph_label.setStyleSheet(f"color: {ACCENT}; font-size: 12px;")
        header.addWidget(self.glyph_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setObjectName("cardTitle")
        self.title_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                                       QtWidgets.QSizePolicy.Policy.Preferred)
        title_col = QtWidgets.QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        title_col.addWidget(self.title_label)
        self.subtitle_label = QtWidgets.QLabel("")
        self.subtitle_label.setObjectName("cardSubtitle")
        self.subtitle_label.setVisible(False)
        title_col.addWidget(self.subtitle_label)
        header.addLayout(title_col, 1)

        self.minimize_button = QtWidgets.QPushButton("−")
        self.minimize_button.setObjectName("cardAction")
        self.minimize_button.setFixedSize(30, 28)
        self.minimize_button.setToolTip("")
        self.settings_button = QtWidgets.QPushButton("⚙")
        self.settings_button.setObjectName("cardAction")
        self.settings_button.setFixedSize(30, 28)
        self.hide_button = QtWidgets.QPushButton("✕")
        self.hide_button.setObjectName("cardAction")
        self.hide_button.setFixedSize(30, 28)
        self.hide_button.setToolTip("")
        self.edit_button = QtWidgets.QPushButton("✎")
        self.edit_button.setObjectName("cardAction")
        self.edit_button.setFixedSize(30, 28)
        self.edit_button.setToolTip("")
        self.edit_button.setVisible(False)
        header.addWidget(self.minimize_button)
        header.addWidget(self.settings_button)
        header.addWidget(self.hide_button)
        header.addWidget(self.edit_button)
        outer.addLayout(header)

        self.summary_label = QtWidgets.QLabel("A aguardar leituras…")
        self.summary_label.setObjectName("collapsedSummary")
        self.summary_label.setWordWrap(True)
        self.summary_label.setVisible(False)
        outer.addWidget(self.summary_label)

        self.body = QtWidgets.QWidget()
        self.body.setObjectName("cardBody")
        self.body_layout = QtWidgets.QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 2, 0, 0)
        self.body_layout.setSpacing(7)
        outer.addWidget(self.body)

        self.minimize_button.clicked.connect(self.toggle_body)
        self.settings_button.clicked.connect(lambda: self.config_requested.emit(self.key))
        self.hide_button.clicked.connect(lambda: self.hide_requested.emit(self.key))
        self.edit_button.clicked.connect(lambda: self.edit_requested.emit(self.key))
        if self.key == "cooling":
            self.hide_button.hide()
            self.hide_button.setEnabled(False)

    def _refresh_geometry(self):
        self.updateGeometry()
        layout = self.layout()
        if layout is not None:
            layout.invalidate()
            try:
                layout.activate()
            except Exception:
                pass
        parent = self.parentWidget()
        if parent is not None:
            parent_layout = parent.layout()
            if parent_layout is not None:
                parent_layout.invalidate()
                try:
                    parent_layout.activate()
                except Exception:
                    pass
            parent.updateGeometry()

    def apply_collapse_visual(self, collapsed=None):
        """Aplica o aspeto minimizado/expandido sem alterar a flag guardada."""
        if collapsed is None:
            collapsed = self._collapsed
        collapsed = bool(collapsed)
        self.body.setVisible(not collapsed)
        self.summary_label.setVisible(collapsed)
        self.minimize_button.setText("+" if collapsed else "−")
        if collapsed:
            hint = max(24, self.sizeHint().height())
            self.setMaximumHeight(hint)
        else:
            self.setMaximumHeight(16777215)
        self._refresh_geometry()

    def set_focused_display(self, focused=True):
        """Numa aba focada o card está sempre expandido (o colapso é só da Visão geral)."""
        if focused:
            self.setMaximumHeight(16777215)
            self.body.setVisible(True)
            self.summary_label.setVisible(False)
            self._refresh_geometry()
        else:
            self.apply_collapse_visual(self._collapsed)

    def set_subtitle(self, text):
        text = str(text or "").strip()
        changed = False
        if self.subtitle_label.text() != text:
            self.subtitle_label.setText(text)
            changed = True
        desired_hidden = not bool(text)
        if self.subtitle_label.isHidden() != desired_hidden:
            self.subtitle_label.setVisible(bool(text))
            changed = True
        if changed:
            self._refresh_geometry()

    def toggle_body(self):
        if self.minimize_button.isHidden():
            return
        visible = self._collapsed
        self._collapsed = not visible
        self.apply_collapse_visual(not visible)
        self.collapsed_changed.emit(self.key, not visible)

    def set_collapsed(self, collapsed, notify=False):
        collapsed = bool(collapsed)
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        self.apply_collapse_visual(collapsed)
        if notify:
            self.collapsed_changed.emit(self.key, collapsed)

    def set_edit_mode(self, enabled):
        enabled = bool(enabled)
        self._edit_mode = enabled
        self._drag_start = None
        self.body.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, enabled)
        try:
            self.body.setCursor(QtCore.Qt.CursorShape.SizeAllCursor if enabled
                                else QtCore.Qt.CursorShape.ArrowCursor)
        except Exception:
            pass
        self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor if enabled
                       else QtCore.Qt.CursorShape.PointingHandCursor)
        if enabled:
            for button in (self.minimize_button, self.settings_button,
                           self.hide_button, self.edit_button):
                button.hide()

    def _start_edit_drag(self):
        if not getattr(self, "_edit_mode", False):
            return
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setText("nexus-card:" + str(self.key))
        drag.setMimeData(mime)
        try:
            pixmap = self.grab()
            scaled = pixmap.scaled(max(80, pixmap.width() // 2),
                                   max(40, pixmap.height() // 2),
                                   QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                   QtCore.Qt.TransformationMode.SmoothTransformation)
            drag.setPixmap(scaled)
            drag.setHotSpot(QtCore.QPoint(max(0, scaled.width() // 2), 16))
        except Exception:
            pass
        self._drag_start = None
        drag.exec(QtCore.Qt.DropAction.MoveAction)

    def mousePressEvent(self, event):
        if (getattr(self, "_edit_mode", False)
                and event.button() == QtCore.Qt.MouseButton.LeftButton):
            self._drag_start = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (getattr(self, "_edit_mode", False) and self._drag_start is not None
                and (event.buttons() & QtCore.Qt.MouseButton.LeftButton)):
            delta = event.position().toPoint() - self._drag_start
            if delta.manhattanLength() >= QtWidgets.QApplication.startDragDistance():
                self._start_edit_drag()
                return
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if getattr(self, "_edit_mode", False):
            self._drag_start = None
            event.accept()
            return
        if (event.button() == QtCore.Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)

    def set_summary(self, text):
        text = str(text or "A aguardar leituras…")
        if self.summary_label.text() != text:
            self.summary_label.setText(text)
        if self.summary_label.isHidden() == self._collapsed:
            self.summary_label.setVisible(self._collapsed)


class UsageBar(QtWidgets.QWidget):
    """Barra de utilização desenhada à mão (cantos redondos mesmo a 1%)."""

    default_color = QtGui.QColor(ACCENT)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._format = "%p%"
        self._text_visible = True
        self.setFixedHeight(14)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)

    def setRange(self, _minimum, _maximum):
        pass

    def setValue(self, value):
        value = max(0, min(100, int(value)))
        if value != self._value:
            self._value = value
            self.update()

    def value(self):
        return self._value

    def setFormat(self, value):
        value = str(value or "")
        if value != self._format:
            self._format = value
            self.update()

    def format(self):
        return self._format

    def setTextVisible(self, visible):
        self._text_visible = bool(visible)
        self.update()

    def setAlignment(self, _alignment):
        pass

    def _label(self):
        return self._format.replace("%p%", str(self._value))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect())
        radius = min(4.0, rect.height() / 2)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(255, 255, 255, 16))
        painter.drawRoundedRect(rect, radius, radius)
        if self._value > 0:
            width = max(3.0, rect.width() * self._value / 100.0)
            fill = QtCore.QRectF(0, 0, width, rect.height())
            painter.setBrush(self.default_color)
            fill_radius = min(radius, width / 2)
            painter.drawRoundedRect(fill, fill_radius, fill_radius)
        if self._text_visible and rect.height() >= 10:
            painter.setPen(QtGui.QColor("#f4f4ff"))
            font = self.font()
            font.setPointSize(max(6, int(font.pointSize() * 0.85)))
            painter.setFont(font)
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, self._label())
        painter.end()


class QtStatRow(QtWidgets.QWidget):
    def __init__(self, icon, label, value="--", progress=None, value_color=TEXT, parent=None):
        super().__init__(parent)
        self.setObjectName("statRow")
        self._value_text = str(value)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(3)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.name_label = QtWidgets.QLabel(label)
        self.name_label.setObjectName("statLabel")
        self.name_label.setWordWrap(True)
        top.addWidget(self.name_label, 1)
        self.value_label = QtWidgets.QLabel(_metric_value_html(value))
        self.value_label.setObjectName("metricValue")
        self.value_label.setFont(QtGui.QFont(UI_DISPLAY_FONT, 11))
        self.value_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.value_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                                      QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.value_label.setStyleSheet(f"color: {value_color};")
        self._value_color = value_color
        top.addWidget(self.value_label)
        layout.addLayout(top)

        self.progress = None
        if progress is not None:
            self.progress = QtWidgets.QProgressBar()
            self.progress.setRange(0, 100)
            self.progress.setValue(int(progress))
            self.progress.setTextVisible(False)
            self.progress.setFixedHeight(6)
            layout.addWidget(self.progress)

    def set_value(self, value, color=None):
        text = str(value)
        if self._value_text != text:
            self._value_text = text
            rich = _metric_value_html(text)
            if self.value_label.text() != rich:
                self.value_label.setText(rich)
        if color and color != self._value_color:
            self.value_label.setStyleSheet(f"color: {color};")
            self._value_color = color

    def set_progress(self, value, color=None):
        if self.progress is not None:
            value = 0 if value is None else max(0, min(100, int(value)))
            if self.progress.value() != value:
                self.progress.setValue(value)
            if color and color != getattr(self, "_progress_color", None):
                self._progress_color = color
                self.progress.setStyleSheet(
                    f"QProgressBar::chunk {{ background: {color}; border-radius: 3px; }}")


class QtLightingPreview(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Keep the preview geometry stable when the card grid changes shape.
        self.setFixedSize(174, 164)
        self.colors = ["#ff006e", "#fb5607", "#ffbe0b", "#80ff00",
                       "#00f5d4", "#008cff", "#3a0ca3", "#d000ff"]
        self.zone = "sync"
        self.mode = "spectrum-wave"
        self.speed = "normal"
        self.direction = "forward"
        self.phase = 0.0
        self.preview_font_px = 8
        self.preview_caption = "LED ring  •  NZXT logo"
        self.animation = QtCore.QTimer(self)
        self.animation.timeout.connect(self._advance)
        self._sync_animation()

    def set_state(self, *, zone=None, colors=None, mode=None, speed=None, direction=None):
        changed = False
        for attribute, value in (("zone", zone), ("colors", colors), ("mode", mode),
                                 ("speed", speed), ("direction", direction)):
            if value is not None and getattr(self, attribute) != value:
                setattr(self, attribute, list(value) if attribute == "colors" else value)
                changed = True
        if changed:
            self._sync_animation()
            self.update()

    # Segundos por ciclo completo de cada velocidade (mais lento que antes: o
    # "normal" demorava ~0,9 s por volta, o que parecia muito rápido).
    _PERIODS = {"slowest": 7.0, "slower": 4.5, "normal": 3.0, "faster": 1.9, "fastest": 1.1}
    _TICK_MS = 40

    def _sync_animation(self):
        if self.mode in ("off", "fixed", "super-fixed"):
            self.animation.stop()
            self.phase = 0.0
            return
        self.animation.setInterval(self._TICK_MS)
        if not self.animation.isActive():
            self.animation.start()

    def _advance(self):
        period = self._PERIODS.get(self.speed, 3.0)
        step = (self._TICK_MS / 1000.0) / period
        direction = self.direction if led_direction_supported(self.mode) else "forward"
        self.phase = (self.phase + (step if direction == "forward" else -step)) % 1.0
        self.update()

    def _mode_palette(self):
        """Mesmas cores que o comando real envia ao Kraken (limite por modo)."""
        defaults = [QtGui.QColor(c) for c in DEFAULT_CONFIG["led_colors"]]
        low, high = led_color_limits(self.mode)
        if high == 0:
            return []
        palette = [QtGui.QColor(c) for c in self.colors if QtGui.QColor(c).isValid()]
        while len(palette) < low:
            palette.append(defaults[len(palette) % len(defaults)])
        return palette[:high]

    @staticmethod
    def _scaled(color, factor):
        factor = max(0.0, min(1.0, factor))
        return QtGui.QColor(round(color.red() * factor), round(color.green() * factor),
                            round(color.blue() * factor))

    @staticmethod
    def _mix(first, second, amount):
        amount = max(0.0, min(1.0, amount))
        return QtGui.QColor(round(first.red() * (1 - amount) + second.red() * amount),
                            round(first.green() * (1 - amount) + second.green() * amount),
                            round(first.blue() * (1 - amount) + second.blue() * amount))

    def _led_color(self, index):
        dark = QtGui.QColor("#282833")
        mode = self.mode
        if mode == "off":
            return dark
        if mode == "spectrum-wave":
            return QtGui.QColor.fromHsv(int((index * 360 / 8 - self.phase * 360) % 360), 225, 255)
        if mode == "water-cooler":
            hue = int((185 + index * 9 + self.phase * 70) % 360)
            return QtGui.QColor.fromHsv(hue, 210, 255)
        palette = self._mode_palette()
        if not palette:
            return dark
        n = len(palette)
        shift = int(self.phase * 8) % 8
        # Posição dentro do ciclo de cores (todos os LEDs em uníssono nestes modos).
        cycle = self.phase * n
        k = int(cycle) % n
        frac = cycle - int(cycle)

        if mode == "fixed":
            return palette[0]
        if mode == "super-fixed":
            return palette[index % n]
        if mode == "fading":
            # Transição suave entre as cores, igual em todo o anel.
            return self._mix(palette[k], palette[(k + 1) % n], frac)
        if mode == "breathing":
            return self._scaled(palette[k], 0.08 + 0.92 * math.sin(math.pi * frac))
        if mode == "super-breathing":
            return self._scaled(palette[index % n], 0.08 + 0.92 * math.sin(math.pi * self.phase))
        if mode == "pulse":
            return self._scaled(palette[k], (1.0 - frac) ** 2)
        if mode == "super-wave":
            wave = 0.30 + 0.70 * ((1 + math.sin(2 * math.pi * (index / 8 - self.phase))) / 2)
            return self._scaled(palette[index % n], wave)
        if mode.startswith("marquee"):
            match = re.search(r"(\d+)$", mode)
            length = int(match.group(1)) if match else 3
            return palette[0] if ((index - shift) % 8) < length else dark
        if mode == "covering-marquee":
            progress = self.phase if self.direction == "forward" else (-self.phase) % 1.0
            progress_cycle = progress * n
            progress_index = int(progress_cycle) % n
            progress_fraction = progress_cycle - int(progress_cycle)
            filled = int(progress_fraction * 8) + 1
            active = index < filled if self.direction == "forward" else index >= 8 - filled
            return palette[progress_index] if active else palette[(progress_index - 1) % n]
        if mode == "alternating":
            return palette[(index + int(self.phase * 2)) % 2 % n]
        if mode == "moving-alternating":
            return palette[(((index - shift) // 2) % 2) % n]
        if mode == "tai-chi":
            return palette[0] if ((index - shift) % 8) < 4 else palette[min(1, n - 1)]
        if mode == "loading":
            return palette[0] if ((index - shift) % 8) < 3 else dark
        if mode == "wings":
            active = int(self.phase * 4) % 4
            return palette[0] if index in (active, (7 - active) % 8) else dark
        return palette[index % n]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        cx = self.width() // 2
        cy = 69
        ring_radius = 49
        dot_radius = 8
        ring_enabled = self.zone != "logo"
        logo_enabled = self.zone != "ring"
        for i in range(8):
            angle = (2 * math.pi * i / 8) - math.pi / 2
            x = cx + math.cos(angle) * ring_radius
            y = cy + math.sin(angle) * ring_radius
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(self._led_color(i) if ring_enabled else QtGui.QColor("#282833"))
            painter.drawEllipse(QtCore.QPointF(x, y), dot_radius, dot_radius)

        logo_color = self._led_color(0) if logo_enabled else QtGui.QColor("#353542")
        painter.setBrush(QtGui.QColor("#0b0b10"))
        painter.setPen(QtGui.QPen(logo_color, 2))
        painter.drawEllipse(QtCore.QPoint(cx, cy), 27, 27)
        painter.setPen(logo_color)
        painter.setFont(QtGui.QFont(UI_DISPLAY_FONT, 8, QtGui.QFont.Weight.Bold))
        painter.drawText(QtCore.QRect(cx - 22, cy - 10, 44, 20),
                         QtCore.Qt.AlignmentFlag.AlignCenter, "NZXT")
        painter.setPen(QtGui.QColor(MUTED))
        painter.setFont(QtGui.QFont(UI_TEXT_FONT, max(7, int(self.preview_font_px))))
        painter.drawText(QtCore.QRect(0, 142, self.width(), 16),
                         QtCore.Qt.AlignmentFlag.AlignCenter,
                         self.preview_caption)
        painter.end()


def _sensor_category(reading):
    """Categoria visual de um sensor, a partir do tipo de hardware/sensor."""
    metadata = reading.get("metadata") or {}
    hardware_type = str(metadata.get("hardware_type") or "").casefold()
    sensor_type = str(metadata.get("sensor_type") or "").casefold()
    if sensor_type in ("fan", "control"):
        return "fans"
    if hardware_type == "cpu":
        return "cpu"
    if hardware_type.startswith("gpu"):
        return "gpu"
    if hardware_type in ("motherboard", "superio"):
        return "motherboard"
    if hardware_type == "memory":
        return "memory"
    if hardware_type == "storage":
        return "storage"
    if hardware_type == "network":
        return "network"
    if hardware_type in ("cooler", "cooling"):
        return "cooling"
    return "other"


def _sensor_category_match(category, reading):
    if category == "all":
        return True
    metadata = reading.get("metadata") or {}
    hardware_type = str(metadata.get("hardware_type") or "").casefold()
    actual = _sensor_category(reading)
    if category == "cooling":
        if actual == "cooling":
            return True
        # Ventoinhas da motherboard/SuperIO fazem sentido em Arrefecimento;
        # as ventoinhas da GPU pertencem à aba GPU.
        return actual == "fans" and not hardware_type.startswith("gpu")
    if category == "gpu":
        return actual == "gpu" or (actual == "fans" and hardware_type.startswith("gpu"))
    return actual == category


CUSTOM_CATEGORY_KEYS = ("network", "storage", "motherboard", "fans", "other")


def _device_category(hardware_type, name=""):
    """Categoria genérica/localizada de um dispositivo a partir do hardware_type."""
    kind = str(hardware_type or "").casefold()
    if kind in ("storage", "disk", "nvme", "ssd", "hdd"):
        return "storage"
    if kind == "network":
        return "network"
    if kind in ("motherboard", "superio"):
        return "motherboard"
    if kind.startswith("gpu"):
        return "gpu"
    if kind in ("cpu", "processor"):
        return "cpu"
    if kind in ("memory", "ram"):
        return "memory"
    if kind in ("cooler", "cooling", "fan", "fans"):
        return "fans"
    return "other"


def _sensor_is_useful(reading):
    """Remove ruído: SPD timings, limites, D3D por motor e memória virtual."""
    metadata = reading.get("metadata") or {}
    hardware_type = str(metadata.get("hardware_type") or "").casefold()
    hardware_name = str(metadata.get("hardware_name") or "").casefold()
    sensor_type = str(metadata.get("sensor_type") or "").casefold()
    full_name = str(reading.get("name") or "").casefold()
    name = full_name.split(" — ")[-1].strip()
    if hardware_name == "virtual memory" or "fullscreen fps" in name:
        return False
    if hardware_type == "memory":
        if hardware_name == "total memory":
            return False
        if sensor_type == "temperature":
            # Limites/resolução do sensor não são temperaturas reais.
            if any(token in name for token in ("limit", "resolution", "critical", "warning")):
                return False
            return True
        if "capacity" in name:
            return True
        return False
    if hardware_type.startswith("gpu"):
        if sensor_type == "load" and name not in ("gpu core", "gpu memory"):
            return False
        if sensor_type in ("data", "smalldata"):
            return False
    return True


_SENSOR_GROUP_KEYS = {
    "temperature": ("group_temperatures", 0),
    "fan": ("group_fans", 1),
    "control": ("group_fans", 1),
    "load": ("group_loads", 2),
    "clock": ("group_clocks", 3),
    "power": ("group_power", 4),
    "voltage": ("group_voltage", 5),
    "data": ("group_data", 7),
    "smalldata": ("group_data", 7),
}


def _sensor_group(reading):
    sensor_type = str((reading.get("metadata") or {}).get("sensor_type") or "").casefold()
    return _SENSOR_GROUP_KEYS.get(sensor_type, ("group_other", 6))


def _natural_key(value):
    """Ordena "Core #2" antes de "Core #10"."""
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r"(\d+)", str(value or ""))]



def _sensor_number_and_unit(value, unit):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "—", str(unit or "")
    if not math.isfinite(numeric):
        return "—", str(unit or "")
    unit = str(unit or "").strip()
    if unit == "%":
        return f"{numeric:.0f}", unit
    if unit == "RPM":
        return f"{numeric:.0f}", unit
    if unit == "MHz":
        return f"{numeric:.0f}", unit
    if unit == "GHz":
        return f"{numeric:.2f}", unit
    if unit == "V":
        return f"{numeric:.3f}", unit
    if unit == "W":
        return f"{numeric:.1f}", unit
    if unit == "GB":
        return f"{numeric:.1f}", unit
    if unit == "°C":
        return f"{numeric:.1f}", unit
    return f"{numeric:.2f}", unit


_SENSOR_STATE_BADGES = {
    "SUSPECT": ("suspect", "SUSP"),
    "STALE": ("stale", "STALE"),
    "ERROR": ("error", "ERR"),
    "UNSUPPORTED": ("unsupported", "N/S"),
    "UNAVAILABLE": ("unavailable", "N/D"),
    "NOT_DETECTED": ("notdetected", "N/D"),
}


def _sensor_state_badge(status, available):
    """Selo curto para o estado de uma leitura; vazio quando esta disponivel."""
    if available:
        return "", ""
    code = str(status or "").strip().upper()
    return _SENSOR_STATE_BADGES.get(code, ("unavailable", "N/D"))


class ElidedLabel(QtWidgets.QLabel):
    """QLabel de linha única que elide com '…' e mostra o texto completo no tooltip."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self.updateGeometry()
        self.update()

    def text(self):
        return self._full_text

    def sizeHint(self):
        metrics = self.fontMetrics()
        return QtCore.QSize(min(150, metrics.horizontalAdvance(self._full_text) + 4),
                            metrics.height() + 4)

    def minimumSizeHint(self):
        metrics = self.fontMetrics()
        return QtCore.QSize(24, metrics.height() + 4)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        self.ensurePolished()
        metrics = self.fontMetrics()
        text = metrics.elidedText(self._full_text, QtCore.Qt.TextElideMode.ElideRight,
                                  max(0, self.width() - 2))
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(),
                         QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                         text)
        painter.end()


class SensorGroupGrid(QtWidgets.QWidget):
    """Grelha adaptativa de grupos de sensores, com altura própria (sem sobreposição)."""

    MIN_COLUMN_WIDTH = 220
    GAP = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._widgets = []
        self._columns = 0
        self._total_height = 0
        self._reflowing = False
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(0)

    def set_widgets(self, widgets):
        self._widgets = list(widgets or [])
        for widget in self._widgets:
            widget.setParent(self)
            widget.setMinimumWidth(200)
            widget.show()
        self._columns = 0
        self._reflow(force=True)

    def _layout_for_width(self, width):
        count = len(self._widgets)
        if not count:
            return 1, [], 0
        columns = max(1, min(count, max(1, (width + self.GAP) // (self.MIN_COLUMN_WIDTH + self.GAP))))
        col_width = max(120.0, (width - self.GAP * (columns - 1)) / columns)
        placements = []
        y = 4
        for start in range(0, count, columns):
            row = self._widgets[start:start + columns]
            heights = []
            for widget in row:
                hint = widget.sizeHint()
                minimum = widget.minimumSizeHint()
                heights.append(max(60, hint.height(), minimum.height()))
            row_height = max(heights)
            for index, widget in enumerate(row):
                x = int(round(index * (col_width + self.GAP)))
                placements.append((widget, x, y, int(round(col_width)), row_height))
            y += row_height + self.GAP
        return columns, placements, max(0, y - self.GAP)

    def _reflow(self, force=False):
        if self._reflowing:
            return
        width = max(1, self.width())
        columns, placements, total_height = self._layout_for_width(width)
        if not force and columns == self._columns and total_height == self._total_height:
            if all(widget.width() == item_width for widget, _x, _y, item_width, _h in placements):
                return
        self._reflowing = True
        try:
            self._columns = columns
            self._total_height = total_height
            for widget, x, y, item_width, item_height in placements:
                widget.setGeometry(x, y, item_width, item_height)
            if self.minimumHeight() != total_height or self.maximumHeight() != total_height:
                self.setFixedHeight(total_height)
            self.updateGeometry()
            parent = self.parentWidget()
            if parent is not None:
                parent.updateGeometry()
        finally:
            self._reflowing = False

    def sizeHint(self):
        return QtCore.QSize(max(240, self.width()), self._total_height)

    def minimumSizeHint(self):
        return QtCore.QSize(200, self._total_height)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._layout_for_width(max(1, int(width)))[2]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()


class SensorExplorer(QtWidgets.QWidget):
    """Sensores da engine em painéis compactos, distribuídos por duas colunas."""

    add_card_requested = QtCore.Signal(str)
    content_changed = QtCore.Signal()

    CATEGORIES = ("all", "cpu", "gpu", "motherboard", "fans", "memory",
                  "storage", "network", "cooling")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._config = DEFAULT_CONFIG
        self._category = "all"
        self._search = ""
        self._readings = {}
        self._signature = None
        self._value_labels = {}
        self._unit_labels = {}
        self._state_labels = {}
        self._items = self._value_labels
        self._total = 0
        self._chips_visible = True
        self._rpm_only = False
        self._device_filter = ""
        self._matched = 0
        self._added_devices = set()
        self._embedded = False
        self._show_other_adapters = False
        self._device_columns_last = 0

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)
        layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(10)
        self.title = QtWidgets.QLabel("")
        self.title.setObjectName("sectionTitle")
        head.addWidget(self.title)
        self.count_label = QtWidgets.QLabel("")
        self.count_label.setObjectName("secondaryLabel")
        head.addWidget(self.count_label)
        head.addStretch(1)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("sensorSearch")
        self.search.setFixedWidth(250)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        head.addWidget(self.search)
        layout.addLayout(head)

        self.chip_host = QtWidgets.QWidget()
        chip_layout = QtWidgets.QHBoxLayout(self.chip_host)
        chip_layout.setContentsMargins(0, 0, 0, 0)
        chip_layout.setSpacing(6)
        self.chip_group = QtWidgets.QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.chips = {}
        for category in self.CATEGORIES:
            chip = QtWidgets.QPushButton("")
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _checked=False, value=category: self.set_category(value))
            self.chip_group.addButton(chip)
            chip_layout.addWidget(chip)
            self.chips[category] = chip
        self.other_adapters_button = QtWidgets.QPushButton("")
        self.other_adapters_button.setObjectName("chip")
        self.other_adapters_button.setCheckable(True)
        self.other_adapters_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.other_adapters_button.toggled.connect(self._toggle_other_adapters)
        self.other_adapters_button.hide()
        chip_layout.addWidget(self.other_adapters_button)
        chip_layout.addStretch(1)
        layout.addWidget(self.chip_host)
        self.chips["all"].setChecked(True)

        self.body = QtWidgets.QWidget()
        self.body.setObjectName("sensorBody")
        self.body_layout = QtWidgets.QHBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 2, 0, 2)
        self.body_layout.setSpacing(10)
        self.left_col = QtWidgets.QVBoxLayout()
        self.left_col.setSpacing(4)
        self.right_col = QtWidgets.QVBoxLayout()
        self.right_col.setSpacing(4)
        self.body_layout.addLayout(self.left_col, 1)
        self.body_layout.addLayout(self.right_col, 1)
        layout.addWidget(self.body, 1)

        self.empty_label = QtWidgets.QLabel("")
        self.empty_label.setObjectName("secondaryLabel")
        self.empty_label.hide()
        layout.addWidget(self.empty_label)

        self._search_timer = QtCore.QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._rebuild)
        self.set_config(DEFAULT_CONFIG)

    # ---------------------------------------------------------------- config/texts
    def set_config(self, config):
        self._config = config or DEFAULT_CONFIG
        self.title.setText(tr(self._config, "sensors_title"))
        self.search.setPlaceholderText(tr(self._config, "sensors_search"))
        self.empty_label.setText(tr(self._config, "sensors_empty"))
        self.other_adapters_button.setText(tr(self._config, "sensors_show_other_adapters"))
        labels = {
            "all": "sensors_all", "cpu": "nav_cpu", "gpu": "nav_gpu",
            "motherboard": "cat_motherboard", "fans": "cat_fans",
            "memory": "nav_memory", "storage": "cat_storage",
            "network": "cat_network", "cooling": "nav_cooling",
        }
        for category, chip in self.chips.items():
            text = tr(self._config, labels[category])
            if chip.text() != text:
                chip.setText(text)
        if self._readings:
            self._rebuild()
        else:
            self._update_count()

    def set_chips_visible(self, visible):
        visible = bool(visible)
        if visible == self._chips_visible:
            return
        self._chips_visible = visible
        self.chip_host.setVisible(visible)

    def set_rpm_only(self, enabled):
        enabled = bool(enabled)
        if enabled == self._rpm_only:
            return
        self._rpm_only = enabled
        self._rebuild()

    def set_embedded(self, embedded=True):
        """Painel de detalhe dentro de uma aba (sem botões 'Adicionar card')."""
        embedded = bool(embedded)
        if embedded == self._embedded:
            return
        self._embedded = embedded
        self._rebuild()

    def set_added_devices(self, devices):
        devices = {str(d).strip().casefold() for d in (devices or []) if str(d).strip()}
        if devices == self._added_devices:
            return
        self._added_devices = devices
        self._rebuild()

    def set_device_filter(self, name):
        """Mostra apenas os sensores de um dispositivo (ex.: uma GPU)."""
        name = str(name or "").strip()
        if name == self._device_filter:
            return
        self._device_filter = name
        self._rebuild()

    def set_compact(self, compact=True):
        """Esconde cabeçalho, contador, pesquisa e filtros (painel de GPU)."""
        compact = bool(compact)
        self.title.setVisible(not compact)
        self.count_label.setVisible(not compact)
        self.search.setVisible(not compact)
        self.chip_host.setVisible(not compact and self._chips_visible)

    def _toggle_other_adapters(self, checked):
        self._show_other_adapters = bool(checked)
        self._rebuild()

    def _device_columns(self):
        """Duas colunas iguais em janela larga; uma em janela estreita."""
        return 1 if self.width() < 760 else 2

    def minimumSizeHint(self):
        # Largura flexível (reflow 2->1 coluna), mas altura mínima = conteúdo
        # completo para o QScrollArea do dashboard fazer scroll em vez de cortar.
        hint = super().minimumSizeHint()
        return QtCore.QSize(240, hint.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._readings and self._device_columns() != self._device_columns_last:
            QtCore.QTimer.singleShot(0, self._rebuild_if_columns_changed)

    def set_category(self, category):
        category = category if category in self.chips else "all"
        if category == self._category and self.chips[category].isChecked():
            return
        self._category = category
        self.chips[category].setChecked(True)
        self._rebuild()

    def _on_search(self, text):
        self._search = str(text or "").strip().casefold()
        self._search_timer.start()

    def _rebuild_if_columns_changed(self):
        if self._readings and self._device_columns() != self._device_columns_last:
            self._device_columns_last = self._device_columns()
            self._rebuild()

    # ---------------------------------------------------------------- data
    def update_snapshot(self, snapshot):
        if not isinstance(snapshot, dict):
            return
        readings = snapshot.get("readings") or {}
        self._readings = readings
        signature = (len(readings), hash(tuple(sorted(readings))))
        if signature != self._signature:
            self._signature = signature
            self._rebuild()
        else:
            self._refresh_values()
        self._update_count()

    def _device_info(self, reading):
        metadata = reading.get("metadata") or {}
        device_id = str(metadata.get("hardware_device_id") or reading.get("device_id") or "")
        name = str(metadata.get("hardware_name") or "").strip()
        hardware_type = str(metadata.get("hardware_type") or "").strip()
        return device_id or name, name or device_id or "—", hardware_type

    @staticmethod
    def _short_sensor_name(name, device_name):
        text = str(name or "")
        prefix = f"{device_name} — "
        if device_name and text.startswith(prefix):
            return text[len(prefix):]
        return text

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            child = item.layout()
            if child is not None:
                SensorExplorer._clear_layout(child)

    def _rebuild(self):
        self._clear_layout(self.left_col)
        self._clear_layout(self.right_col)
        self._value_labels = {}
        self._unit_labels = {}
        self._state_labels = {}
        self._items = self._value_labels

        readings = self._readings
        self._total = sum(1 for reading in readings.values() if _sensor_is_useful(reading))
        # Adaptadores virtuais/filtros e NICs totalmente inativos não vão para a
        # lista de sensores (evita encher a aba com Ethernet-VirtualBox/WAN/etc.).
        physical_network = {}
        for reading in readings.values():
            if not _sensor_is_useful(reading):
                continue
            meta = reading.get("metadata") or {}
            if str(meta.get("hardware_type") or "").casefold() != "network":
                continue
            name = str(meta.get("hardware_name") or "").strip()
            if not name or is_virtual_network_name(name):
                continue
            physical_network.setdefault(name, []).append(reading)

        def _nonzero(reading):
            try:
                return abs(float(reading.get("value") or 0.0)) > 1e-12
            except (TypeError, ValueError):
                return False

        active_networks = {name for name, items in physical_network.items()
                           if any(_nonzero(item) for item in items)}
        if not active_networks and physical_network:
            active_networks = {next(iter(physical_network))}
        useful = {}
        noise_skipped = False
        for sensor_id, reading in readings.items():
            if not _sensor_is_useful(reading):
                continue
            metadata = reading.get("metadata") or {}
            if str(metadata.get("hardware_type") or "").casefold() == "network":
                network_name = str(metadata.get("hardware_name") or "").strip()
                dev_key, _dn, _dt = self._device_info(reading)
                explicitly_filtered = bool(self._device_filter) and (
                    self._device_filter.casefold() in (
                        network_name.casefold(), str(dev_key or "").casefold()))
                if not explicitly_filtered and not self._show_other_adapters:
                    if (is_virtual_network_name(network_name)
                            or network_name not in active_networks):
                        noise_skipped = True
                        continue
            if not _sensor_category_match(self._category, reading):
                continue
            if self._rpm_only:
                sensor_type = str((reading.get("metadata") or {}).get("sensor_type") or "").casefold()
                if sensor_type != "fan":
                    continue
            if self._search:
                haystack = (str(reading.get("name") or "") + " " +
                            str((reading.get("metadata") or {}).get("hardware_name") or "")).casefold()
                if self._search not in haystack:
                    continue
            if self._device_filter:
                wanted = self._device_filter.casefold()
                hardware_name = str((reading.get("metadata") or {}).get("hardware_name") or "").strip()
                dev_key, _dev_name, _dev_type = self._device_info(reading)
                if (hardware_name.casefold() != wanted
                        and str(dev_key or "").casefold() != wanted):
                    continue
            useful[sensor_id] = reading

        devices = {}
        for sensor_id, reading in useful.items():
            device_key, device_name, hardware_type = self._device_info(reading)
            device = devices.setdefault(device_key, {
                "name": device_name, "type": hardware_type, "groups": {}})
            label_key, order = _sensor_group(reading)
            device["groups"].setdefault((order, label_key), []).append((sensor_id, reading))

        type_order = {"cpu": 0, "gpu": 1, "motherboard": 2, "superio": 2, "memory": 3,
                      "storage": 4, "network": 5, "cooler": 6, "cooling": 6}
        device_panels = []
        for device_key in sorted(devices, key=lambda key: (
                type_order.get(str(devices[key]["type"]).casefold(), 8),
                str(devices[key]["name"]).casefold())):
            device = devices[device_key]
            groups = []
            for (_order, label_key), items in sorted(device["groups"].items()):
                items.sort(key=lambda pair: _natural_key(pair[1].get("name")))
                groups.append((tr(self._config, label_key), items))
            device_panels.append((device_key, device["name"], groups))

        columns = self._device_columns()
        self._device_columns_last = columns
        left_load = right_load = 0
        panels = []
        for device_key, device_name, groups in device_panels:
            panel = self._make_device_panel(device_key, device_name, groups)
            weight = sum(len(items) for _, items in groups) + 2
            panels.append((panel, weight))
        if columns == 1:
            for panel, weight in panels:
                self.left_col.addWidget(panel)
                left_load += weight
        else:
            for panel, weight in panels:
                if left_load <= right_load:
                    self.left_col.addWidget(panel)
                    left_load += weight
                else:
                    self.right_col.addWidget(panel)
                    right_load += weight
        if panels:
            self.left_col.addStretch(1)
            if columns == 2 and right_load:
                self.right_col.addStretch(1)
        self.body_layout.setStretch(0, 1)
        self.body_layout.setStretch(1, 1 if (columns == 2 and right_load) else 0)

        show_toggle = (not self._embedded) and self._chips_visible
        toggle_relevant = self._category in ("all", "network", "cooling")
        self.other_adapters_button.setVisible(
            show_toggle and toggle_relevant and (noise_skipped or self._show_other_adapters))
        self.empty_label.setVisible(not device_panels)
        self.body.setVisible(bool(device_panels))
        self._matched = len(useful)
        self._refresh_values()
        self._update_count(len(useful))
        try:
            self.content_changed.emit()
        except Exception:
            pass

    def _make_device_panel(self, device_key, device_name, groups):
        panel = QtWidgets.QFrame()
        panel.setObjectName("sensorGroup")
        panel.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                            QtWidgets.QSizePolicy.Policy.Preferred)
        panel.setMinimumWidth(280)
        panel_layout = QtWidgets.QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 9, 12, 10)
        panel_layout.setSpacing(6)

        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        device_label = ElidedLabel(device_name)
        device_label.setObjectName("sensorDeviceName")
        device_label.setToolTip(device_name)
        device_label.setStyleSheet("font-weight: 600;")
        head.addWidget(device_label, 1)
        already_added = (
            str(device_name).strip().casefold() in getattr(self, "_added_devices", set())
            or str(device_key or "").strip().casefold() in getattr(self, "_added_devices", set())
        )
        if not self._embedded and not already_added:
            add_btn = QtWidgets.QPushButton(tr(self._config, "add_card_button"))
            add_btn.setObjectName("cardAction")
            add_btn.setFixedSize(118, 28)
            add_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            add_btn.clicked.connect(lambda _checked=False, name=device_name: self.add_card_requested.emit(name))
            head.addWidget(add_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        panel_layout.addLayout(head)

        groups_host = SensorGroupGrid()
        group_widgets = []
        for group_title, items in groups:
            group_box = QtWidgets.QFrame()
            group_box.setObjectName("sensorGroup")
            group_box.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                                    QtWidgets.QSizePolicy.Policy.Preferred)
            group_box_layout = QtWidgets.QVBoxLayout(group_box)
            group_box_layout.setContentsMargins(8, 5, 8, 6)
            group_box_layout.setSpacing(2)
            caption = QtWidgets.QLabel(str(group_title).upper())
            caption.setObjectName("sensorGroupTitle")
            group_box_layout.addWidget(caption)
            rows = QtWidgets.QGridLayout()
            rows.setContentsMargins(0, 2, 0, 0)
            rows.setHorizontalSpacing(4)
            rows.setVerticalSpacing(2)
            rows.setColumnStretch(0, 1)
            rows.setColumnStretch(1, 0)
            rows.setColumnStretch(2, 0)
            rows.setColumnStretch(3, 0)
            seen_names = set()
            for index, (sensor_id, reading) in enumerate(items):
                name = self._short_sensor_name(reading.get("name"), device_name)
                if name in seen_names:
                    suffix = str(reading.get("unit") or "").strip()
                    original_name = name
                    name = f"{name} ({suffix or '2'})"
                else:
                    original_name = name
                seen_names.add(original_name)
                name_label = ElidedLabel(name)
                name_label.setObjectName("sensorName")
                name_label.setWordWrap(False)
                name_label.setToolTip(f"{original_name}  —  {name}" if name != original_name else original_name)
                value_label = QtWidgets.QLabel("—")
                value_label.setObjectName("sensorValue")
                value_label.setWordWrap(False)
                value_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                                        QtCore.Qt.AlignmentFlag.AlignVCenter)
                value_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                                          QtWidgets.QSizePolicy.Policy.Preferred)
                unit_label = QtWidgets.QLabel("")
                unit_label.setObjectName("sensorUnit")
                unit_label.setWordWrap(False)
                unit_label.setMinimumWidth(28)
                state_label = QtWidgets.QLabel("")
                state_label.setObjectName("sensorState")
                state_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                state_label.setMinimumWidth(0)
                state_label.hide()
                rows.addWidget(name_label, index, 0)
                rows.addWidget(value_label, index, 1)
                rows.addWidget(unit_label, index, 2)
                rows.addWidget(state_label, index, 3)
                self._value_labels[sensor_id] = value_label
                self._unit_labels[sensor_id] = unit_label
                self._state_labels[sensor_id] = state_label
            group_box_layout.addLayout(rows)
            group_box_layout.addStretch(1)
            group_widgets.append(group_box)
        groups_host.set_widgets(group_widgets)
        panel_layout.addWidget(groups_host)
        return panel

    def _refresh_values(self):
        accent = QtGui.QColor(self._config.get("theme", {}).get("accent", ACCENT)).name()
        warning = self._config.get("theme", {}).get("warn", WARN)
        critical = self._config.get("theme", {}).get("crit", CRIT)
        muted = self._config.get("theme", {}).get("muted", MUTED)
        for sensor_id, label in self._value_labels.items():
            reading = self._readings.get(sensor_id)
            if not reading:
                continue
            number, unit = _sensor_number_and_unit(reading.get("value"), reading.get("unit"))
            status = str(reading.get("status") or "").upper()
            available = bool(reading.get("available"))
            color = accent if available else (
                critical if status in ("ERROR", "STALE") else warning)
            if label.text() != number:
                label.setText(number)
            if label.property("valueColor") != color:
                label.setStyleSheet(f"color: {color};")
                label.setProperty("valueColor", color)
            unit_label = self._unit_labels.get(sensor_id)
            if unit_label is not None and unit_label.text() != unit:
                unit_label.setText(unit)
            badge = self._state_labels.get(sensor_id)
            if badge is not None:
                kind, badge_text = _sensor_state_badge(status, available)
                if kind:
                    if badge.text() != badge_text:
                        badge.setText(badge_text)
                    color = {"suspect": warning, "stale": critical,
                             "error": critical}.get(kind, muted)
                    if badge.property("stateKind") != kind:
                        badge.setStyleSheet(f"color: {color};")
                        badge.setProperty("stateKind", kind)
                    if badge.isHidden():
                        badge.show()
                elif not badge.isHidden():
                    badge.hide()
            reason = str((reading.get("metadata") or {}).get("validation_warning") or "").strip()
            tip = ""
            if not available:
                tip = status.lower() or "n/d"
                if reason:
                    tip = f"{tip}: {reason}"
            if label.toolTip() != tip:
                label.setToolTip(tip)
            if badge is not None and badge.toolTip() != tip:
                badge.setToolTip(tip)

    def _update_count(self, shown=None):
        if shown is None:
            shown = len(self._value_labels)
        text = tr(self._config, "sensors_count").format(shown=shown, total=self._total)
        if self.count_label.text() != text:
            self.count_label.setText(text)


LED_EFFECT_MODES = (
    "off", "fixed", "super-fixed", "fading", "spectrum-wave", "super-wave",
    "marquee-3", "marquee-4", "marquee-5", "marquee-6", "covering-marquee",
    "alternating", "moving-alternating", "breathing", "super-breathing",
    "pulse", "tai-chi", "water-cooler", "loading", "wings",
)

LED_EFFECT_FAMILIES = {
    "off": "off",
    "fixed": "static", "super-fixed": "static",
    "fading": "fade",
    "spectrum-wave": "spectrum", "water-cooler": "water",
    "super-wave": "wave",
    "marquee-3": "marquee", "marquee-4": "marquee",
    "marquee-5": "marquee", "marquee-6": "marquee",
    "covering-marquee": "covering",
    "alternating": "alternating", "moving-alternating": "alternating",
    "breathing": "breathing", "super-breathing": "breathing",
    "pulse": "pulse",
    "tai-chi": "taichi",
    "loading": "loading",
    "wings": "wings",
}


def _effect_dot_colors(mode, colors):
    palette = [QtGui.QColor(c) for c in (colors or []) if QtGui.QColor(c).isValid()]
    if not palette:
        palette = [QtGui.QColor(c) for c in DEFAULT_CONFIG["led_colors"]]
    n = len(palette)
    dark = QtGui.QColor("#232330")
    mode = str(mode or "off")
    out = []
    for index in range(8):
        if mode == "off":
            out.append(dark)
        elif mode == "fixed":
            out.append(palette[0])
        elif mode == "super-fixed":
            out.append(palette[index % n])
        elif mode == "spectrum-wave":
            out.append(QtGui.QColor.fromHsv((index * 45) % 360, 225, 255))
        elif mode == "water-cooler":
            out.append(QtGui.QColor.fromHsv((185 + index * 9) % 360, 210, 255))
        elif mode == "fading":
            amount = index / 7.0
            first, second = palette[0], palette[min(1, n - 1)]
            out.append(QtGui.QColor(
                round(first.red() * (1 - amount) + second.red() * amount),
                round(first.green() * (1 - amount) + second.green() * amount),
                round(first.blue() * (1 - amount) + second.blue() * amount)))
        elif mode == "super-wave":
            factor = 0.35 + 0.65 * abs(1 - index / 4.0)
            base = palette[index % n]
            out.append(QtGui.QColor(round(base.red() * factor),
                                    round(base.green() * factor),
                                    round(base.blue() * factor)))
        elif mode.startswith("marquee"):
            length = int(re.search(r"(\d+)$", mode).group(1)) if re.search(r"(\d+)$", mode) else 3
            out.append(palette[0] if index < length else dark)
        elif mode == "covering-marquee":
            out.append(palette[0] if index < 5 else dark)
        elif mode == "alternating":
            out.append(palette[(index % 2) % n])
        elif mode == "moving-alternating":
            out.append(palette[((index // 2) % 2) % n])
        elif mode in ("breathing", "super-breathing"):
            base = palette[0] if mode == "breathing" else palette[index % n]
            factor = 0.55 + 0.45 * math.sin(index / 7 * math.pi)
            out.append(QtGui.QColor(round(base.red() * factor),
                                    round(base.green() * factor),
                                    round(base.blue() * factor)))
        elif mode == "pulse":
            factor = max(0.15, 1 - index / 8.0)
            base = palette[0]
            out.append(QtGui.QColor(round(base.red() * factor),
                                    round(base.green() * factor),
                                    round(base.blue() * factor)))
        elif mode == "tai-chi":
            out.append(palette[0] if index < 4 else palette[min(1, n - 1)])
        elif mode == "loading":
            out.append(palette[0] if 2 <= index <= 4 else dark)
        elif mode == "wings":
            out.append(palette[0] if index in (1, 6) else dark)
        else:
            out.append(palette[index % n])
    return out


class EffectThumbnail(QtWidgets.QWidget):
    """Miniatura estática de um efeito (8 LEDs)."""

    def __init__(self, mode, colors=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.colors = list(colors or [])
        self.setFixedSize(46, 46)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_colors(self, colors):
        self.colors = list(colors or [])
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(6, 6, 11, 170))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        colors = _effect_dot_colors(self.mode, self.colors)
        cx = self.width() / 2
        cy = self.height() / 2
        radius = 14.5
        for index, color in enumerate(colors):
            angle = (2 * math.pi * index / 8) - math.pi / 2
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            painter.setBrush(color)
            painter.drawEllipse(QtCore.QPointF(x, y), 3.2, 3.2)
        painter.setBrush(QtGui.QColor("#0b0b12"))
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 28), 1))
        painter.drawEllipse(QtCore.QPointF(cx, cy), 6.5, 6.5)
        painter.end()


class EffectCard(QtWidgets.QFrame):
    clicked = QtCore.Signal(str)

    def __init__(self, mode, config, colors=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.setObjectName("effectCard")
        self.setProperty("selected", False)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(60)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(9, 8, 10, 8)
        layout.setSpacing(9)
        self.thumbnail = EffectThumbnail(mode, colors)
        layout.addWidget(self.thumbnail, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        text = QtWidgets.QVBoxLayout()
        text.setSpacing(1)
        self.name = QtWidgets.QLabel(led_mode_label(mode))
        self.name.setObjectName("effectName")
        self.name.setWordWrap(True)
        self.meta = QtWidgets.QLabel("")
        self.meta.setObjectName("effectMeta")
        text.addWidget(self.name)
        text.addWidget(self.meta)
        layout.addLayout(text, 1)
        self.set_config(config, colors)

    def set_config(self, config, colors=None):
        self.name.setText(led_mode_label(self.mode))
        limit = led_color_limits(self.mode)[1]
        if self.mode == "off":
            meta = tr(config, "effect_off_short")
        elif limit == 0:
            meta = tr(config, "effect_auto")
        elif limit == 1:
            meta = tr(config, "effect_colors_one")
        else:
            meta = tr(config, "effect_colors_short").format(count=limit)
        self.meta.setText(meta)
        self.thumbnail.set_colors(colors)

    def set_selected(self, selected):
        selected = bool(selected)
        if self.property("selected") == selected:
            return
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit(self.mode)
        super().mouseReleaseEvent(event)


class EffectGrid(QtWidgets.QWidget):
    effect_selected = QtCore.Signal(str)

    def __init__(self, config, colors=None, parent=None):
        super().__init__(parent)
        self._config = config
        self._colors = list(colors or [])
        self.grid = QtWidgets.QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        self.cards = {}
        for mode in LED_EFFECT_MODES:
            card = EffectCard(mode, config, self._colors)
            card.clicked.connect(self.effect_selected)
            self.cards[mode] = card
        self._columns = 0
        self._reflow(4)

    def set_config(self, config, colors=None):
        self._config = config
        if colors is not None:
            self._colors = list(colors)
        for card in self.cards.values():
            card.set_config(config, self._colors)

    def set_selected(self, mode):
        for key, card in self.cards.items():
            card.set_selected(key == mode)

    def _columns_for_width(self):
        width = self.width()
        if width >= 980:
            return 4
        if width >= 720:
            return 3
        return 2

    def _reflow(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for card in self.cards.values():
            self.grid.removeWidget(card)
        for index, mode in enumerate(LED_EFFECT_MODES):
            self.grid.addWidget(self.cards[mode], index // columns, index % columns)
        for column in range(columns):
            self.grid.setColumnStretch(column, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow(self._columns_for_width())


class AdaptiveStack(QtWidgets.QStackedWidget):
    """QStackedWidget whose size follows the visible page (compact detail view)."""

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()


def _pawnio_available():
    """True quando o driver PawnIO (LHM 0.9.6+, apenas Windows) está instalado."""
    if not _IS_WINDOWS:
        return False
    base = os.environ.get("ProgramFiles") or r"C:\Program Files"
    return os.path.isfile(os.path.join(base, "PawnIO", "PawnIOLib.dll"))


class GridColumn(QtWidgets.QWidget):
    """Coluna do Estilo Grelha: largura igual à da outra coluna (ignora sizeHint horizontal)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        hint = super().sizeHint()
        return QtCore.QSize(0, hint.height())

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QtCore.QSize(0, hint.height())


class Dashboard(BackgroundSurface):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 0)
        self.setObjectName("dashboardSurface")
        self.edit_mode = False
        self.setAcceptDrops(True)
        self._edit_banner = QtWidgets.QLabel("", self)
        self._edit_banner.setObjectName("editModeBanner")
        self._edit_banner.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._edit_banner.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._edit_banner.hide()
        # R21: a Visão geral usa duas colunas verticais independentes
        # ("Estilo Grelha"); as restantes vistas continuam na grelha normal.
        self._page_stack = QtWidgets.QStackedLayout(self)
        self._page_stack.setContentsMargins(0, 0, 0, 0)
        self._grid_host = QtWidgets.QWidget(self)
        self._grid_host.setObjectName("dashboardPage")
        self.grid = QtWidgets.QGridLayout(self._grid_host)
        self.grid.setContentsMargins(4, 4, 4, 12)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        self.grid.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self._page_stack.addWidget(self._grid_host)

        self._masonry_host = QtWidgets.QWidget(self)
        self._masonry_host.setObjectName("dashboardPage")
        self._masonry_layout = QtWidgets.QHBoxLayout(self._masonry_host)
        self._masonry_layout.setContentsMargins(4, 4, 4, 12)
        self._masonry_layout.setSpacing(8)
        self._masonry_left = GridColumn(self._masonry_host)
        self._masonry_left.setObjectName("dashboardColumn")
        self._masonry_right = GridColumn(self._masonry_host)
        self._masonry_right.setObjectName("dashboardColumn")
        self._masonry_left_layout = QtWidgets.QVBoxLayout(self._masonry_left)
        self._masonry_left_layout.setContentsMargins(0, 0, 0, 0)
        self._masonry_left_layout.setSpacing(8)
        self._masonry_right_layout = QtWidgets.QVBoxLayout(self._masonry_right)
        self._masonry_right_layout.setContentsMargins(0, 0, 0, 0)
        self._masonry_right_layout.setSpacing(8)
        self._masonry_layout.addWidget(self._masonry_left, 1)
        self._masonry_layout.addWidget(self._masonry_right, 1)
        self._page_stack.addWidget(self._masonry_host)
        self._page_stack.setCurrentWidget(self._grid_host)

        self.cooling_card = Card("cooling", "NZXT Kraken")
        self.cpu_card = Card("cpu", "CPU")
        self.gpu_card = Card("gpu", "GPU")
        self.memory_card = Card("memory", "Memória")
        self.network_card = Card("network", "Rede")
        self.disk_card = Card("disk_c", "Disco C:")
        self.network_card.settings_button.hide()
        self.disk_card.settings_button.hide()
        self.gpu_cards = []
        self._current_gpus = []
        self._card_style = ""
        self._focus = "all"
        self._cooling_is_kraken = True
        # Cache do último valor válido para evitar "N/D" em falhas transitórias
        # de leitura (MSR do CPU / RAM).
        self._last_valid = {}
        self.cards = [self.cooling_card, self.cpu_card, self.memory_card,
                      self.network_card, self.disk_card]
        # Arrefecimento é sempre visível: nunca começa escondido.
        self.cooling_card._hidden_by_user = False
        self.custom_cards = []
        # Arrefecimento is always available: un-hide if previously hidden.
        self.cooling_card._hidden_by_user = False

        self._build_cooling()
        self._build_cpu()
        self._build_gpu()
        self._build_memory()
        self._build_network()
        self._build_disk()
        self._build_effects_card()
        self._ensure_gpu_cards(1)
        self.sensor_panel = SensorExplorer()
        self.sensor_panel.hide()
        self.sensor_panel.add_card_requested.connect(self.add_custom_card)
        self.sensor_panel.content_changed.connect(self._sync_content_min_height)
        self.network_panel = SensorExplorer()
        self.network_panel.set_embedded(True)
        self.network_panel.set_chips_visible(False)
        self.network_panel.search.hide()
        self.network_panel.set_category("network")
        self.network_panel.hide()
        self.network_panel.content_changed.connect(self._sync_content_min_height)
        self.storage_panel = SensorExplorer()
        self.storage_panel.set_embedded(True)
        self.storage_panel.set_chips_visible(False)
        self.storage_panel.search.hide()
        self.storage_panel.set_category("storage")
        self.storage_panel.hide()
        self.storage_panel.content_changed.connect(self._sync_content_min_height)
        self.disk_detail_widget = self._build_disk_detail()
        self.disk_detail_widget.hide()
        for _card in (self.cooling_card, self.cpu_card, self.memory_card,
                      self.network_card, self.disk_card, self.effects_card):
            try:
                _card.hide_requested.connect(self._hide_card)
            except Exception as exc:
                _write_runtime_log("Ligação hide_requested do cartão", exc)
            try:
                _card.edit_requested.connect(self._open_metric_visibility)
            except Exception as exc:
                _write_runtime_log("Ligação edit_requested do cartão", exc)
            try:
                _card.collapsed_changed.connect(self._on_card_collapsed_changed)
            except Exception as exc:
                _write_runtime_log("Ligação collapsed_changed do cartão", exc)
        self.gpu_panels = []
        self.grid.addWidget(self.sensor_panel, 30, 0, 1, 2)
        self.memory_panel = self._build_memory_panel()
        if hasattr(self.memory_panel, "content_changed"):
            self.memory_panel.content_changed.connect(self._sync_content_min_height)
        self.memory_panel.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                                        QtWidgets.QSizePolicy.Policy.Maximum)
        self.memory_panel.hide()
        self.grid.addWidget(self.memory_panel, 31, 0, 1, 2,
                            QtCore.Qt.AlignmentFlag.AlignTop)
        self._place_cards()
        self._apply_focus_visibility()

    def _focused_cards(self):
        focus = getattr(self, "_focus", "all")
        if focus == "gpu":
            return [entry["card"] for entry in self.gpu_cards]
        if focus in ("cooling", "cpu", "memory"):
            return [card for card in self.cards if self._card_category(card) == focus]
        return list(self.cards)

    def _card_category(self, card):
        if card is self.cooling_card or card.key == "cooling":
            return "cooling"
        if card is getattr(self, "effects_card", None) or card.key == "effects":
            return "effects"
        if card is self.cpu_card or card.key == "cpu":
            return "cpu"
        if card is self.memory_card or card.key == "memory":
            return "memory"
        if card is self.network_card or card.key == "network":
            return "network"
        if card is self.disk_card or card.key == "disk_c":
            return "storage"
        if str(card.key).startswith("gpu"):
            return "gpu"
        for entry in getattr(self, "custom_cards", []):
            if entry["card"] is card:
                return entry.get("category", "other")
        return getattr(card, "_category", "other")

    def _hidden_card_keys(self):
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        return {str(value) for value in
                ((config.get("ui", {}) or {}).get("hidden_cards") or [])}

    def _is_card_hidden(self, card):
        if getattr(card, "_hidden_by_user", False):
            return True
        hidden_cards = self._hidden_card_keys()
        key = "gpu" if str(card.key).startswith("gpu") else card.key
        if key in hidden_cards:
            return True
        return card.key == "effects" and "cooling" in hidden_cards

    def _visible_category_cards(self, category):
        result = []
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            if any(existing is card for existing in result):
                continue
            if self._is_card_hidden(card):
                continue
            if self._card_category(card) == category:
                result.append(card)
        return result

    def _detail_widgets(self):
        widgets = [getattr(self, "memory_panel", None),
                   getattr(self, "sensor_panel", None),
                   getattr(self, "network_panel", None),
                   getattr(self, "storage_panel", None),
                   getattr(self, "disk_detail_widget", None)]
        widgets += list(getattr(self, "gpu_panels", []))
        widgets += [entry.get("panel") for entry in getattr(self, "custom_cards", [])]
        widgets += [entry.get("detail_widget") for entry in getattr(self, "custom_cards", [])]
        return [widget for widget in widgets if widget is not None]

    def _clear_masonry_columns(self):
        for layout in (self._masonry_left_layout, self._masonry_right_layout):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.hide()

    def _reflow_masonry_columns_local(self):
        """Recalcula só a geometria das colunas do Estilo Grelha (sem reordenar)."""
        if getattr(self, "_focus", "all") != "all":
            return
        stack = getattr(self, "_page_stack", None)
        if stack is None or stack.currentWidget() is not self._masonry_host:
            return
        for layout in (self._masonry_left_layout, self._masonry_right_layout):
            cards = []
            for index in range(layout.count()):
                widget = layout.itemAt(index).widget()
                if widget is not None:
                    cards.append(widget)
            if not cards:
                continue
            while layout.count():
                layout.takeAt(0)
            for card in cards:
                layout.addWidget(card, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            layout.addStretch(1)
            layout.invalidate()
            try:
                layout.activate()
            except Exception:
                pass
            parent = layout.parentWidget()
            if parent is not None:
                parent.updateGeometry()
        self._masonry_host.updateGeometry()

    def _on_card_collapsed_changed(self, _key="", _collapsed=False):
        # O colapso é local: mantém a ordem/colunas e só ajusta a geometria.
        self._reflow_masonry_columns_local()
        self._sync_content_min_height()

    def _style_edit_banner(self, config=None):
        config = config or getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        accent = (config.get("theme", {}) or {}).get("accent", ACCENT)
        color = QtGui.QColor(accent)
        if not color.isValid():
            color = QtGui.QColor(ACCENT)
        self._edit_banner.setStyleSheet(
            f"QLabel#editModeBanner {{ background: rgba({color.red()},{color.green()},{color.blue()},58);"
            f" color: #ffffff; border: 1px solid rgba({color.red()},{color.green()},{color.blue()},190);"
            f" border-radius: 10px; padding: 7px 16px; font-weight: 600; font-size: 13px; }}")

    def _position_edit_banner(self):
        banner = getattr(self, "_edit_banner", None)
        if banner is None or not self.edit_mode:
            return
        banner.adjustSize()
        x = max(8, (self.width() - banner.width()) // 2)
        banner.move(x, 10)
        banner.raise_()

    def set_overview_edit_mode(self, enabled):
        enabled = bool(enabled)
        if enabled and getattr(self, "_focus", "all") != "all":
            enabled = False
        self.edit_mode = enabled
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        self._edit_banner.setText(tr(config, "edit_layout_hint"))
        self._style_edit_banner(config)
        self._edit_banner.setVisible(enabled)
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            card.set_edit_mode(enabled and card in self._overview_cards())
        if enabled:
            self._position_edit_banner()
            self._edit_banner.raise_()
        self._apply_focus_visibility_inner()
        self.update()

    @staticmethod
    def _drag_card_key(event):
        mime = event.mimeData()
        try:
            if mime is not None and mime.hasText():
                text = mime.text()
                if text.startswith("nexus-card:"):
                    return text.split(":", 1)[1]
        except Exception:
            pass
        return ""

    def dragEnterEvent(self, event):
        if self.edit_mode and self._drag_card_key(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.edit_mode and self._drag_card_key(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        key = self._drag_card_key(event)
        if not (self.edit_mode and key and getattr(self, "_focus", "all") == "all"):
            event.ignore()
            return
        pos = event.position().toPoint()
        target = None
        column = 0
        split = self._masonry_split(self._overview_cards())
        for col, cards in enumerate(split):
            for card in cards:
                origin = card.mapTo(self, QtCore.QPoint(0, 0))
                if QtCore.QRect(origin, card.size()).contains(pos):
                    target = card
                    column = col
                    break
            if target is not None:
                break
        before = True
        if target is not None:
            origin = target.mapTo(self, QtCore.QPoint(0, 0))
            before = pos.y() < origin.y() + target.height() // 2
        elif self._page_stack.currentWidget() is self._masonry_host:
            mid = self._masonry_left.geometry().right() + self._masonry_layout.spacing() // 2
            column = 0 if pos.x() < mid else 1
        self._overview_drop(key, target.key if target is not None else None, before, column)
        event.acceptProposedAction()

    def _overview_drop(self, key, target_key=None, before=True, column=0):
        key = str(key or "").strip()
        cards = self._overview_cards()
        keys = [str(card.key) for card in cards]
        if key not in keys:
            return
        order, saved_columns = self._saved_overview_layout()
        base_order = [k for k in order if k in keys]
        base_order += [k for k in keys if k not in base_order]
        left, right = self._masonry_split(cards)
        explicit = {}
        for card in left:
            explicit[str(card.key)] = 0
        for card in right:
            explicit[str(card.key)] = 1
        for saved_key, saved_column in saved_columns.items():
            if saved_key in keys:
                explicit[saved_key] = saved_column
        target_key = str(target_key or "").strip()
        if target_key == key:
            return
        base_order = [k for k in base_order if k != key]
        if target_key and target_key in base_order:
            explicit[key] = explicit.get(target_key, column if column in (0, 1) else 0)
            position = base_order.index(target_key)
            if not before:
                position += 1
            base_order.insert(position, key)
        else:
            target_column = column if column in (0, 1) else 0
            explicit[key] = target_column
            target_keys = [str(card.key) for card in (left if target_column == 0 else right)
                           if str(card.key) != key and str(card.key) in base_order]
            if target_keys:
                last = target_keys[-1]
                base_order.insert(base_order.index(last) + 1, key)
            else:
                base_order.append(key)
        self._persist_overview_layout(base_order, explicit)

    def paintEvent(self, event):
        super().paintEvent(event)
        if getattr(self, "edit_mode", False):
            painter = QtGui.QPainter(self)
            painter.fillRect(self.rect(), QtGui.QColor(3, 5, 14, 135))
            painter.end()

    def _sync_content_min_height(self):
        """Mantém a altura mínima do dashboard = conteúdo, para o scroll funcionar."""
        stack = getattr(self, "_page_stack", None)
        if stack is None:
            return
        if stack.currentWidget() is self._masonry_host:
            self._masonry_layout.invalidate()
            try:
                self._masonry_layout.activate()
            except Exception:
                pass
            column_height = max(self._masonry_left.sizeHint().height(),
                                self._masonry_right.sizeHint().height())
            margins = self._masonry_layout.contentsMargins()
            new_min = max(0, column_height + margins.top() + margins.bottom())
        else:
            for name in ("sensor_panel", "memory_panel", "network_panel",
                         "storage_panel", "disk_detail_widget"):
                panel = getattr(self, name, None)
                if panel is None or panel.isHidden():
                    continue
                layout = panel.layout()
                if layout is not None:
                    layout.invalidate()
                    try:
                        layout.activate()
                    except Exception:
                        pass
                body = getattr(panel, "body", None)
                if body is not None and body.layout() is not None:
                    body.layout().invalidate()
                    try:
                        body.layout().activate()
                    except Exception:
                        pass
            self.grid.invalidate()
            try:
                self.grid.activate()
            except Exception:
                pass
            new_min = max(0, self.grid.minimumSize().height())
        if self.minimumHeight() != new_min:
            self.setMinimumHeight(new_min)

    def _estimated_card_height(self, card):
        """Peso estável por tipo de card para equilibrar as colunas do Estilo Grelha.

        Não depende do tamanho atual da janela/ecrã, para a ordem não mudar ao
        mover a janela entre monitores com escalas diferentes.
        """
        if getattr(card, "_collapsed", False):
            return 84.0
        key = str(card.key)
        if key.startswith("gpu"):
            key = "gpu"
        base = {"cooling": 420.0, "cpu": 320.0, "gpu": 210.0,
                "memory": 230.0, "network": 280.0, "disk_c": 180.0}.get(key)
        if base is not None:
            return base
        for entry in getattr(self, "custom_cards", []):
            if entry["card"] is card:
                category = entry.get("category", "other")
                return {"storage": 200.0, "network": 260.0, "memory": 230.0,
                        "fans": 220.0, "motherboard": 230.0}.get(category, 190.0)
        return 190.0

    def _saved_overview_layout(self):
        config = getattr(self, "_metric_config", None)
        if not isinstance(config, dict):
            window = self.window() if callable(getattr(self, "window", None)) else None
            config = getattr(window, "current_config", None)
        ui = (config or {}).get("ui", {}) if isinstance(config, dict) else {}
        order = []
        raw_order = ui.get("card_order") if isinstance(ui, dict) else None
        if isinstance(raw_order, (list, tuple)):
            order = [str(item) for item in raw_order if str(item).strip()]
        columns = {}
        raw_columns = ui.get("card_columns") if isinstance(ui, dict) else None
        if isinstance(raw_columns, dict):
            for key, value in raw_columns.items():
                try:
                    number = int(value)
                except (TypeError, ValueError):
                    continue
                if number in (0, 1):
                    columns[str(key)] = number
        return order, columns

    def _apply_card_order(self, cards):
        order, _columns = self._saved_overview_layout()
        if not order:
            return list(cards)
        rank = {key: index for index, key in enumerate(order)}
        indexed = list(enumerate(cards))
        indexed.sort(key=lambda pair: ((0, rank[str(pair[1].key)])
                                       if str(pair[1].key) in rank else (1, pair[0])))
        return [card for _index, card in indexed]

    def _masonry_split(self, cards):
        """Distribui os cards pelas colunas (manual persistido ou equilíbrio automático)."""
        _order, saved_columns = self._saved_overview_layout()
        if saved_columns:
            columns = ([], [])
            unassigned = []
            for card in cards:
                column = saved_columns.get(str(card.key))
                if column in (0, 1):
                    columns[column].append(card)
                else:
                    unassigned.append(card)
            loads = [sum(self._estimated_card_height(card) for card in column)
                     for column in columns]
            for card in unassigned:
                index = 0 if loads[0] <= loads[1] else 1
                columns[index].append(card)
                loads[index] += self._estimated_card_height(card)
            return columns[0], columns[1]
        columns = ([], [])
        loads = [0.0, 0.0]
        for card in cards:
            index = 0 if loads[0] <= loads[1] else 1
            columns[index].append(card)
            loads[index] += self._estimated_card_height(card)
        return columns[0], columns[1]

    def _overview_cards(self):
        """Cards visíveis na Visão geral, pela ordem guardada (ou predefinida)."""
        ordered = ([self.cooling_card]
                   if not getattr(self.cooling_card, "_hidden_by_user", False) else [])
        ordered += [entry["card"] for entry in self.gpu_cards
                    if not self._is_card_hidden(entry["card"])]
        ordered += [card for card in (self.cpu_card, self.memory_card,
                                      self.network_card, self.disk_card)
                    if not self._is_card_hidden(card)]
        ordered += [entry["card"] for entry in self.custom_cards
                    if not self._is_card_hidden(entry["card"])]
        return self._apply_card_order(ordered)

    def _persist_overview_layout(self, order, columns):
        config = copy.deepcopy(getattr(self, "_metric_config", None)
                               or getattr(self.window(), "current_config", None) or {})
        ui = config.setdefault("ui", {})
        ui["card_order"] = list(order)
        ui["card_columns"] = dict(columns)
        self._metric_config = config
        main = self.window()
        if main is not None:
            main.current_config = config
        self._place_cards()
        self._apply_focus_visibility()
        self._persist_config_change(config)

    def _overview_move(self, key, action):
        key = str(key or "").strip()
        if not key:
            return
        cards = self._overview_cards()
        keys = [str(card.key) for card in cards]
        if key not in keys:
            return
        order, saved_columns = self._saved_overview_layout()
        base_order = [k for k in order if k in keys]
        base_order += [k for k in keys if k not in base_order]
        left, right = self._masonry_split(cards)
        explicit = {}
        for card in left:
            explicit[str(card.key)] = 0
        for card in right:
            explicit[str(card.key)] = 1
        for saved_key, saved_column in saved_columns.items():
            if saved_key in keys:
                explicit[saved_key] = saved_column
        if action == "reset":
            self._persist_overview_layout([], {})
            return
        in_left = key in {str(card.key) for card in left}
        col_keys = [str(card.key) for card in (left if in_left else right)]
        current_column = explicit.get(key, 0)
        if action in ("up", "down", "top", "bottom"):
            index = col_keys.index(key) if key in col_keys else 0
            if action == "up":
                target_index = max(0, index - 1)
            elif action == "down":
                target_index = min(len(col_keys) - 1, index + 1)
            elif action == "top":
                target_index = 0
            else:
                target_index = len(col_keys) - 1
            if target_index == index:
                return
            other = col_keys[target_index]
            first, second = base_order.index(key), base_order.index(other)
            base_order[first], base_order[second] = base_order[second], base_order[first]
        elif action in ("left", "right"):
            target = 0 if action == "left" else 1
            if target == current_column:
                return
            explicit[key] = target
            target_keys = [str(card.key) for card in (left if target == 0 else right)
                           if str(card.key) != key]
            base_order = [k for k in base_order if k != key]
            if target_keys:
                last = target_keys[-1]
                position = base_order.index(last) + 1 if last in base_order else len(base_order)
                base_order.insert(position, key)
            else:
                base_order.append(key)
        else:
            return
        self._persist_overview_layout(base_order, explicit)

    def _place_cards(self):
        self.setUpdatesEnabled(False)
        try:
            self._place_cards_inner()
        finally:
            self.setUpdatesEnabled(True)
            self.update()

    def _place_cards_inner(self):
        focus = getattr(self, "_focus", "all")
        wide = self.width() >= 800
        masonry = (focus == "all" and wide
                   and getattr(self, "layout_mode", "2x2") != "single")
        masonry_cards = None
        self._clear_masonry_columns()
        positions = []  # (card, row, col, rowspan, colspan)
        panels_to_place = []  # (widget, row, col, rowspan, colspan)
        side_by_side_cards = set()

        def add_panel(widget, row):
            if widget is not None:
                panels_to_place.append((widget, row, 0, 1, 2))
                return row + 1
            return row

        if focus == "sensors":
            add_panel(getattr(self, "sensor_panel", None), 0)
        elif focus == "gpu":
            row = 0
            for index, entry in enumerate(self.gpu_cards):
                card = entry["card"]
                if getattr(card, "_hidden_by_user", False) or self._is_card_hidden(card):
                    continue
                positions.append((card, row, 0, 1, 2))
                row += 1
                gpu_panels = getattr(self, "gpu_panels", [])
                painel = gpu_panels[index] if index < len(gpu_panels) else None
                row = add_panel(painel, row)
            for entry in self.custom_cards:
                if entry.get("category") != "gpu" or self._is_card_hidden(entry["card"]):
                    continue
                positions.append((entry["card"], row, 0, 1, 2))
                row += 1
                row = add_panel(entry.get("panel"), row)
        elif focus == "cooling":
            row = 0
            self.cooling_card._hidden_by_user = False
            for card in self._visible_category_cards("cooling"):
                positions.append((card, row, 0, 1, 2))
                row += 1
            if (getattr(self, "_cooling_is_kraken", True)
                    and not getattr(self.effects_card, "_hidden_by_user", False)
                    and not self._is_card_hidden(self.effects_card)):
                positions.append((self.effects_card, row, 0, 1, 2))
                row += 1
            if not getattr(self, "_cooling_is_kraken", True):
                row = add_panel(getattr(self, "sensor_panel", None), row)
            for entry in self.custom_cards:
                if (entry.get("category") == "cooling"
                        and not self._is_card_hidden(entry["card"])):
                    row = add_panel(entry.get("panel"), row)
        elif focus in ("cpu", "memory"):
            row = 0
            for card in self._visible_category_cards(focus):
                positions.append((card, row, 0, 1, 2))
                row += 1
            if focus == "cpu":
                row = add_panel(getattr(self, "sensor_panel", None), row)
            else:
                row = add_panel(getattr(self, "memory_panel", None), row)
            for entry in self.custom_cards:
                if (entry.get("category") == focus
                        and not self._is_card_hidden(entry["card"])):
                    row = add_panel(entry.get("panel"), row)
        elif focus == "storage":
            cards = self._visible_category_cards("storage")
            paired = []
            for card in cards:
                detail = None
                if card is self.disk_card:
                    if not self._is_card_hidden(self.disk_card):
                        detail = getattr(self, "disk_detail_widget", None)
                else:
                    for entry in self.custom_cards:
                        if entry["card"] is card:
                            detail = entry.get("detail_widget")
                            break
                paired.append((card, detail))
            if wide and len(paired) > 1:
                columns = ([], [])
                loads = [0.0, 0.0]
                for card, detail in paired:
                    index = 0 if loads[0] <= loads[1] else 1
                    columns[index].append(card)
                    if detail is not None:
                        columns[index].append(detail)
                    loads[index] += self._estimated_card_height(card) + 220.0
                masonry_cards = (columns[0], columns[1])
            else:
                row = 0
                for card, detail in paired:
                    positions.append((card, row, 0, 1, 2))
                    row += 1
                    if detail is not None:
                        panels_to_place.append((detail, row, 0, 1, 2))
                        row += 1
        elif focus in CUSTOM_CATEGORY_KEYS:
            cards = self._visible_category_cards(focus)
            row = 0
            if wide and len(cards) > 1:
                for index, card in enumerate(cards):
                    col = index % 2
                    line = index // 2
                    last_odd = (index == len(cards) - 1 and len(cards) % 2 == 1)
                    colspan = 2 if last_odd else 1
                    positions.append((card, line, 0 if last_odd else col, 1, colspan))
                    side_by_side_cards.add(card)
                row = (len(cards) + 1) // 2
            else:
                for card in cards:
                    positions.append((card, row, 0, 1, 2))
                    row += 1
            if focus == "network":
                row = add_panel(getattr(self, "network_panel", None), row)
            else:
                for entry in self.custom_cards:
                    if (entry.get("category") == focus
                            and not self._is_card_hidden(entry["card"])):
                        row = add_panel(entry.get("panel"), row)
        elif focus == "all":
            ordered = self._overview_cards()
            if masonry:
                masonry_cards = self._masonry_split(ordered)
            else:
                for index, card in enumerate(ordered):
                    positions.append((card, index, 0, 1, 2))
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            self.grid.removeWidget(card)
            horizontal = (QtWidgets.QSizePolicy.Policy.Ignored
                          if card in side_by_side_cards
                          else QtWidgets.QSizePolicy.Policy.Expanding)
            card.setSizePolicy(horizontal, QtWidgets.QSizePolicy.Policy.Maximum)
            if focus != "all":
                card.set_focused_display(True)
            else:
                card.apply_collapse_visual(card._collapsed)
        side_by_side_panels = {widget for widget, _row, _col, _rs, cs in panels_to_place
                               if cs == 1}
        for widget in self._detail_widgets():
            self.grid.removeWidget(widget)
            horizontal = (QtWidgets.QSizePolicy.Policy.Ignored
                          if widget in side_by_side_panels
                          else QtWidgets.QSizePolicy.Policy.Expanding)
            widget.setSizePolicy(horizontal, QtWidgets.QSizePolicy.Policy.Maximum)
        if masonry_cards is not None:
            margins = self.grid.contentsMargins()
            self._masonry_layout.setContentsMargins(
                margins.left(), margins.top(), margins.right(), margins.bottom())
            for layout, widgets in ((self._masonry_left_layout, masonry_cards[0]),
                                    (self._masonry_right_layout, masonry_cards[1])):
                for widget in widgets:
                    layout.addWidget(widget, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                layout.addStretch(1)
            self._page_stack.setCurrentWidget(self._masonry_host)
        else:
            for card, row, col, rowspan, colspan in positions:
                self.grid.addWidget(card, row, col, rowspan, colspan,
                                    QtCore.Qt.AlignmentFlag.AlignTop)
            max_row = max((row for _card, row, _col, _rs, _cs in positions), default=-1)
            for widget, row, col, rowspan, colspan in panels_to_place:
                self.grid.addWidget(widget, row, col, rowspan, colspan)
                max_row = max(max_row, row)
            for row in range(40):
                self.grid.setRowStretch(row, 0)
            self.grid.setColumnStretch(0, 1)
            self.grid.setColumnStretch(1, 1)
            self.grid.setRowStretch(max(0, max_row + 1), 1)
            self._page_stack.setCurrentWidget(self._grid_host)
        self._apply_focus_visibility_inner()
        self._sync_content_min_height()
        self._position_edit_banner()

    def set_focus(self, section="all"):
        """Modo de navegação: mostra todas as secções ou apenas uma."""
        nav_buttons = getattr(getattr(self, "window", lambda: None)(), "_nav_buttons", {}) if callable(getattr(self, "window", None)) else {}
        if section not in ("all", "cooling", "cpu", "gpu", "memory", "sensors") and section not in nav_buttons:
            section = "all"
        if section == getattr(self, "_focus", "all"):
            return
        self._focus = section
        self._place_cards()
        self._apply_focus_visibility()

    def _apply_focus_visibility(self):
        self.setUpdatesEnabled(False)
        try:
            self._apply_focus_visibility_inner()
        finally:
            self.setUpdatesEnabled(True)
            self.update()

    def _apply_focus_visibility_inner(self):
        focus = getattr(self, "_focus", "all")
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        hidden_cards = self._hidden_card_keys()
        custom_cards = [entry["card"] for entry in getattr(self, "custom_cards", [])]
        for card in list(self.cards) + custom_cards:
            key = "gpu" if str(card.key).startswith("gpu") else card.key
            if key in ("network", "disk_c") and not getattr(card, "_missing", False):
                card._hidden_by_user = key in hidden_cards
            if getattr(card, "_hidden_by_user", False):
                card.setVisible(False)
                continue
            blocked = key in hidden_cards or (key == "effects" and "cooling" in hidden_cards)
            category = self._card_category(card)
            if key == "effects":
                visible = (focus == "cooling" and getattr(self, "_cooling_is_kraken", True)
                           and not blocked)
            elif focus == "all":
                visible = not blocked
            elif focus == "sensors":
                visible = False
            elif focus == "cooling":
                visible = category == "cooling" and not blocked
            elif focus in ("cpu", "gpu", "memory"):
                visible = category == focus and not blocked
            elif focus in CUSTOM_CATEGORY_KEYS:
                visible = category == focus and not blocked
            else:
                visible = False
            card.setVisible(visible)
            in_overview = (focus == "all")
            edit_mode = bool(getattr(self, "edit_mode", False)) and in_overview
            is_custom = any(entry["card"] is card for entry in getattr(self, "custom_cards", []))
            no_settings = card in (self.network_card, self.disk_card) or is_custom
            if edit_mode:
                card.set_edit_mode(True)
                card.minimize_button.setVisible(False)
                card.settings_button.setVisible(False)
                card.hide_button.setVisible(False)
                card.edit_button.setVisible(False)
            else:
                if getattr(card, "_edit_mode", False):
                    card.set_edit_mode(False)
                card.minimize_button.setVisible(in_overview and not getattr(card, "_missing", False))
                card.settings_button.setVisible(in_overview and not no_settings)
                card.hide_button.setVisible(in_overview)
                card.edit_button.setVisible(
                    not in_overview and not is_custom
                    and focus in ("cpu", "gpu", "memory") and category == focus)
            # O colapso é só da Visão geral; nas abas focadas está sempre expandido.
            if in_overview:
                card.apply_collapse_visual(card._collapsed)
            else:
                card.set_focused_display(True)
        memory_panel = getattr(self, "memory_panel", None)
        if memory_panel is not None:
            memory_panel.setVisible(focus == "memory")
        for gpu_panel in getattr(self, "gpu_panels", []):
            gpu_panel.setVisible(focus == "gpu" and getattr(gpu_panel, "_matched", 0) > 0)
        network_panel = getattr(self, "network_panel", None)
        if network_panel is not None:
            network_panel.setVisible(focus == "network")
        storage_panel = getattr(self, "storage_panel", None)
        if storage_panel is not None:
            # A aba Discos mostra apenas os discos adicionados à Visão geral,
            # cada um com o seu painel "Detalhes do volume X:\".
            storage_panel.setVisible(False)
        disk_detail = getattr(self, "disk_detail_widget", None)
        if disk_detail is not None:
            disk_detail.setVisible(
                focus == "storage" and not getattr(self.disk_card, "_hidden_by_user", False)
                and not self._is_card_hidden(self.disk_card))
        for entry in getattr(self, "custom_cards", []):
            detail = entry.get("detail_widget")
            if detail is not None:
                detail.setVisible(
                    focus == "storage"
                    and entry.get("category") == "storage"
                    and not getattr(entry["card"], "_hidden_by_user", False)
                    and not self._is_card_hidden(entry["card"]))
        for entry in getattr(self, "custom_cards", []):
            category = entry.get("category", "other")
            panel = entry.get("panel")
            if panel is None:
                continue
            if category in ("network", "storage"):
                # network_panel/storage_panel já mostram todos os dispositivos.
                visible = False
            else:
                visible = (focus == category
                           and not getattr(entry["card"], "_hidden_by_user", False))
            panel.setVisible(visible)
        panel = getattr(self, "sensor_panel", None)
        if panel is not None:
            air_cooling = focus == "cooling" and not getattr(self, "_cooling_is_kraken", True)
            panel_visible = focus in ("cpu", "sensors") or air_cooling
            panel.setVisible(panel_visible)
            if panel_visible:
                panel.set_chips_visible(focus == "sensors")
                if air_cooling:
                    panel.set_category("cooling")
                    panel.set_rpm_only(True)
                else:
                    panel.set_rpm_only(False)
                    panel.set_category({
                        "cpu": "cpu", "gpu": "gpu", "memory": "memory",
                        "sensors": "all",
                    }.get(focus, "all"))
        if focus == "all" and self._page_stack.currentWidget() is self._masonry_host:
            self._reflow_masonry_columns_local()
        self._sync_content_min_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        two_columns = self.width() >= 800 and getattr(self, "layout_mode", "2x2") != "single"
        if getattr(self, "_last_two_columns", None) != two_columns:
            self._last_two_columns = two_columns
            self._place_cards()
        self._position_edit_banner()

    def _build_cooling(self):
        card = self.cooling_card
        columns = QtWidgets.QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(10)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(3)

        self.pump_row = QtStatRow("", "Bomba", "A detetar…", 0, TEXT)
        pump_top = self.pump_row.layout().itemAt(0).layout()
        self.pump_mode = QtWidgets.QComboBox()
        self.pump_mode.addItems([f"{n}%" for n in (100, 90, 80, 70, 60, 50)])
        self.pump_mode.setFixedWidth(78)
        pump_top.addWidget(self.pump_mode)
        self.fan_row = QtStatRow("", "Ventoinha", "A detetar…", 0, TEXT)
        fan_top = self.fan_row.layout().itemAt(0).layout()
        self.fan_mode = QtWidgets.QComboBox()
        self.fan_mode.addItems(["Curva", "25%", "40%", "50%", "60%", "75%", "100%"])
        self.fan_mode.setFixedWidth(78)
        fan_top.addWidget(self.fan_mode)
        self.liquid_row = QtStatRow("", "Temperatura do líquido", "A detetar…", 0, TEXT)
        self.air_fan_row = QtStatRow("", "Ventoinha do CPU", "A detetar…", None, TEXT)
        self.air_fan_row.hide()
        left_layout.addWidget(self.pump_row)
        left_layout.addWidget(self.fan_row)
        left_layout.addWidget(self.liquid_row)
        left_layout.addWidget(self.air_fan_row)
        self.liquid_spark = Sparkline(ACCENT, capacity=90)
        self.liquid_spark.setFixedHeight(24)
        left_layout.addWidget(self.liquid_spark)

        self.lighting_controls_widget = QtWidgets.QWidget()
        selectors_host = QtWidgets.QVBoxLayout(self.lighting_controls_widget)
        selectors_host.setContentsMargins(0, 0, 0, 0)
        selectors = QtWidgets.QGridLayout()
        selectors.setContentsMargins(0, 6, 0, 0)
        selectors.setHorizontalSpacing(7)
        selectors.setVerticalSpacing(4)
        selector_defs = [
            ("Modo de iluminação", list(LED_EFFECT_MODES)),
            ("Seletor de zona", ["Ambos", "Anel de LEDs", "Logótipo"]),
            ("Velocidade", list(SPEED_LABELS["pt"].values())),
            ("Direção", list(DIRECTION_LABELS["pt"].values())),
        ]
        self.led_selectors = []
        self.led_selector_labels = []
        for row, (label, options) in enumerate(selector_defs):
            text = QtWidgets.QLabel(label)
            text.setObjectName("secondaryLabel")
            self.led_selector_labels.append(text)
            selector = QtWidgets.QComboBox()
            selector.addItems([led_mode_label(o) for o in options] if row == 0 else options)
            selectors.addWidget(text, row, 0)
            selectors.addWidget(selector, row, 1)
            self.led_selectors.append(selector)
        self.led_selectors[1].currentTextChanged.connect(self._set_preview_zone)
        selectors_host.addLayout(selectors)
        left_layout.addWidget(self.lighting_controls_widget)
        left_layout.addStretch(1)

        right = QtWidgets.QWidget()
        self.lighting_preview_widget = right
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 2, 0, 0)
        right_layout.setSpacing(2)
        self.lighting_preview = QtLightingPreview()
        right_layout.addStretch(1)
        right_layout.addWidget(self.lighting_preview, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        self.colors_button = QtWidgets.QPushButton("Cores (0)")
        right_layout.addWidget(self.colors_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        right_layout.addStretch(1)
        columns.addWidget(left, 3)
        columns.addWidget(right, 0)
        card.body_layout.addLayout(columns)

        self.cooling_air_note = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "air_cooling_note"))
        self.cooling_air_note.setObjectName("secondaryLabel")
        self.cooling_air_note.setWordWrap(True)
        self.cooling_air_note.hide()
        card.body_layout.addWidget(self.cooling_air_note)

    def _apply_cooling_visibility(self, is_kraken):
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        for row, key in ((self.pump_row, "pump"), (self.fan_row, "fan"),
                         (self.liquid_row, "liquid")):
            row.setVisible(is_kraken and metric_is_visible(config, "cooling", "expanded", key))
        self.liquid_spark.setVisible(is_kraken)
        self.lighting_controls_widget.setVisible(is_kraken)
        self.lighting_preview_widget.setVisible(is_kraken)
        self.colors_button.setVisible(is_kraken)
        self.air_fan_row.setVisible(False)
        self.cooling_air_note.setVisible(not is_kraken)

    def _set_cooling_mode(self, is_kraken, force=False):
        is_kraken = bool(is_kraken)
        if not force and is_kraken == getattr(self, "_cooling_is_kraken", None):
            return
        self._cooling_is_kraken = is_kraken
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        name = config.get("cooling", {}).get("name") or "NZXT Kraken"
        self.cooling_card.title_label.setText(
            name if is_kraken else tr(config, "generic_cooling"))
        self._apply_cooling_visibility(is_kraken)
        self._place_cards()
        self._apply_focus_visibility()

    def _build_effects_card(self):
        card = Card("effects", tr(DEFAULT_CONFIG, "effects_title"))
        card.minimize_button.hide()
        card.settings_button.hide()

        overview = QtWidgets.QWidget()
        overview_layout = QtWidgets.QVBoxLayout(overview)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        overview_layout.setSpacing(8)
        hint = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "effects_hint"))
        hint.setObjectName("secondaryLabel")
        hint.setWordWrap(True)
        self.effects_hint = hint
        overview_layout.addWidget(hint)
        self.effect_grid = EffectGrid(DEFAULT_CONFIG, DEFAULT_CONFIG["led_colors"])
        self.effect_grid.effect_selected.connect(self._show_effect_detail)
        overview_layout.addWidget(self.effect_grid)

        self.cooling_stack = AdaptiveStack()
        self.cooling_stack.addWidget(overview)
        self.cooling_detail = self._build_effect_detail()
        self.cooling_stack.addWidget(self.cooling_detail["widget"])
        card.body_layout.addWidget(self.cooling_stack)
        self.effects_card = card
        self.cards.append(card)

    # ---------------------------------------------------------------- custom cards
    def _custom_card_candidates(self):
        """Devolve dispositivos candidatos a terem card próprio (network/storage)."""
        panel = getattr(self, "sensor_panel", None)
        if panel is None:
            return []
        devices = {}
        for reading in (panel._readings or {}).values():
            device_key, device_name, hardware_type = panel._device_info(reading)
            if not device_name:
                continue
            entry = devices.setdefault(str(device_key or device_name).casefold(), {
                "name": device_name, "types": set()})
            if hardware_type:
                entry["types"].add(hardware_type.casefold())
        candidates = [entry for entry in devices.values()
                      if entry["types"] & {"network", "storage"}]
        candidates.sort(key=lambda entry: str(entry["name"]).casefold())
        return candidates

    @staticmethod
    def _normalized_custom_cards(config):
        raw = ((config.get("ui") or {}).get("custom_cards")
               if isinstance(config, dict) else None)
        result = []
        if not isinstance(raw, list):
            return result
        for item in raw:
            if isinstance(item, str):
                name = item.strip()
                if name:
                    result.append({"id": "", "device_id": "", "name": name, "category": ""})
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("device_name") or "").strip()
                if not name:
                    continue
                result.append({
                    "id": str(item.get("id") or item.get("key") or "").strip(),
                    "device_id": str(item.get("device_id") or "").strip(),
                    "name": name,
                    "category": str(item.get("category") or item.get("type") or "").strip(),
                })
        return result

    def _persist_config_change(self, config):
        main = self.window()
        if main is not None and hasattr(main, "save_settings_config"):
            try:
                main.save_settings_config(copy.deepcopy(config))
                return True
            except Exception as exc:
                _write_runtime_log("Guardar configuração dos cards", exc)
        return False

    def _infer_category_from_readings(self, device_id, device_name):
        panel = getattr(self, "sensor_panel", None)
        if panel is None:
            return ""
        wanted_id = str(device_id or "").strip().casefold()
        wanted_name = str(device_name or "").strip().casefold()
        for reading in (panel._readings or {}).values():
            device_key, found_name, hardware_type = panel._device_info(reading)
            key = str(device_key or "").strip().casefold()
            name = str(found_name or "").strip().casefold()
            if (wanted_id and key == wanted_id) or (wanted_name and name == wanted_name):
                return _device_category(hardware_type, found_name)
        return ""

    def _resolve_device_identity(self, label):
        label = str(label or "").strip()
        panel = getattr(self, "sensor_panel", None)
        if panel is not None:
            wanted = label.casefold()
            for reading in (panel._readings or {}).values():
                device_key, device_name, hardware_type = panel._device_info(reading)
                if wanted in (str(device_name).strip().casefold(),
                              str(device_key).strip().casefold()):
                    return (str(device_key or device_name), str(device_name or label),
                            _device_category(hardware_type, device_name))
        return label, label, "other"

    def _next_custom_key(self):
        used = {c.key for c in self.cards} | {e["card"].key for e in self.custom_cards}
        main = self.window()
        if main is not None:
            used |= set(getattr(main, "_nav_keys", []) or [])
        index = 1
        while f"custom_{index}" in used:
            index += 1
        return f"custom_{index}"

    def _update_added_devices(self):
        names = {c.title_label.text().strip().casefold()
                 for c in self.cards if not getattr(c, "_hidden_by_user", False)}
        model_c = _disk_model_for_letter("C")
        if model_c and not getattr(self.disk_card, "_hidden_by_user", False):
            names.add(model_c.casefold())
        for entry in self.custom_cards:
            if not getattr(entry["card"], "_hidden_by_user", False):
                names.add(str(entry.get("device_name") or "").strip().casefold())
                names.add(str(entry.get("device_id") or "").strip().casefold())
        if hasattr(self, "sensor_panel"):
            self.sensor_panel.set_added_devices(names)

    def _apply_storage_identity(self, card, model, config, letter=None):
        """Título 'Disco X:' + modelo pequeno por baixo (cards de armazenamento)."""
        model = str(model or "").strip()
        if letter is None:
            letter = _disk_letter_for_model(model)
        letter = str(letter or "").strip().upper()[:1]
        if letter:
            title = tr(config, "disk_letter_title").format(letter=letter)
        else:
            title = tr(config, "disk_no_letter")
        if card.title_label.text() != title:
            card.title_label.setText(title)
        card.set_subtitle(model)
        card._storage_letter = letter
        card._storage_model = model
        return title

    def _refresh_storage_identities(self, config):
        model_c = _disk_model_for_letter("C")
        if model_c:
            self.disk_card.set_subtitle(model_c)
        for entry in getattr(self, "custom_cards", []):
            if entry.get("category") == "storage":
                self._apply_storage_identity(entry["card"], entry.get("device_name", ""), config)

    def _storage_volume_title(self, config, letter=""):
        letter = str(letter or "").strip().upper()[:1]
        if letter:
            return tr(config, "disk_volume_details_letter").format(letter=letter)
        return tr(config, "disk_volume_details_generic")

    def _build_custom_storage_detail(self):
        host = QtWidgets.QFrame()
        host.setObjectName("sensorGroup")
        host.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Maximum)
        layout = QtWidgets.QVBoxLayout(host)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(6)
        title = QtWidgets.QLabel("")
        title.setObjectName("sensorGroupTitle")
        layout.addWidget(title)
        specs = (("used", "disk_c_used", None), ("free", "disk_c_free", None),
                 ("total", "disk_c_total", None), ("temp", "custom_disk_temp", None),
                 ("activity", "custom_disk_activity", 0), ("life", "custom_disk_life", None),
                 ("transfer", "custom_disk_transfer", None))
        rows = {}
        for key, label_key, progress in specs:
            row = QtStatRow("", tr(DEFAULT_CONFIG, label_key), "—", progress, TEXT)
            layout.addWidget(row)
            rows[key] = row
        return host, title, rows

    def _refresh_custom_storage_details_text(self, config):
        for entry in getattr(self, "custom_cards", []):
            if entry.get("category") != "storage":
                continue
            title = entry.get("detail_title")
            if title is not None:
                title.setText(self._storage_volume_title(
                    config, getattr(entry["card"], "_storage_letter", "")))
            rows = entry.get("detail_rows") or {}
            for key, label_key in (("used", "disk_c_used"), ("free", "disk_c_free"),
                                   ("total", "disk_c_total"), ("temp", "custom_disk_temp"),
                                   ("activity", "custom_disk_activity"), ("life", "custom_disk_life"),
                                   ("transfer", "custom_disk_transfer")):
                row = rows.get(key)
                if row is not None:
                    row.name_label.setText(tr(config, label_key))

    def _update_custom_storage_detail(self, entry, readings, config, used, free, total,
                                      temp, activity, life, read_rate, write_rate):
        widget = entry.get("detail_widget")
        if widget is None:
            return
        title = entry.get("detail_title")
        if title is not None:
            title.setText(self._storage_volume_title(
                config, getattr(entry["card"], "_storage_letter", "")))
        rows = entry.get("detail_rows") or {}
        unavailable = tr(config, "unavailable_reading")
        theme = config.get("theme", {}) or {}
        accent = theme.get("accent", ACCENT)
        warn = theme.get("warn", WARN)
        crit = theme.get("crit", CRIT)
        used_gb = None
        if total is not None and free is not None:
            used_gb = max(0.0, total - free)
        elif total is not None and used is not None:
            used_gb = total * used / 100.0
        if used_gb is not None:
            used_text = _format_gb(used_gb)
            if used is not None:
                used_text = f"{used_text}  ({used:.0f}%)"
            used_color = crit if (used or 0) >= 92 else warn if (used or 0) >= 85 else TEXT
            self._set_row_value(rows["used"], used_text, used_color)
        elif used is not None:
            self._set_row_value(rows["used"], f"{used:.0f}%", accent)
        else:
            self._set_row_value(rows["used"], "N/D", MUTED, unavailable)
        for key, value in (("free", free), ("total", total)):
            row = rows.get(key)
            if value is None:
                self._set_row_value(row, "N/D", MUTED, unavailable)
            else:
                self._set_row_value(row, _format_gb(value), TEXT)
        if temp is None:
            self._set_row_value(rows["temp"], "N/D", MUTED, unavailable)
        else:
            color = crit if temp >= 55 else warn if temp >= 45 else TEXT
            self._set_row_value(rows["temp"], _format_temperature(temp, config), color)
        activity_row = rows["activity"]
        if activity is not None:
            self._set_row_value(activity_row, f"{activity:.0f}%",
                                accent if activity >= 1 else TEXT)
            activity_row.set_progress(activity, accent)
        elif read_rate is not None or write_rate is not None:
            self._set_row_value(activity_row,
                                f"{_format_rate(read_rate)} / {_format_rate(write_rate)}", TEXT)
            activity_row.set_progress(None)
        else:
            self._set_row_value(activity_row, "N/D", MUTED, unavailable)
            activity_row.set_progress(None)
        if life is None:
            rows["life"].hide()
        else:
            rows["life"].show()
            self._set_row_value(rows["life"], f"{life:.0f}%",
                                crit if life <= 15 else warn if life <= 30 else TEXT)
        transfer_row = rows["transfer"]
        if read_rate is None and write_rate is None:
            transfer_row.hide()
        else:
            transfer_row.show()
            self._set_row_value(transfer_row,
                                f"{_format_rate(read_rate)} / {_format_rate(write_rate)}", TEXT)

    def _build_custom_summary(self, card, category, device_name):
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        if category == "storage":
            specs = (("usage", "custom_disk_usage", True),
                     ("free", "custom_disk_free", False),
                     ("total", "custom_disk_total", False),
                     ("temp", "custom_disk_temp", False),
                     ("activity", "custom_disk_activity", False))
        elif category == "network":
            specs = (("download", "custom_network_download", False),
                     ("upload", "custom_network_upload", False),
                     ("utilization", "custom_network_util", True),
                     ("downloaded", "custom_network_down", False),
                     ("uploaded", "custom_network_up", False))
        else:
            specs = tuple((f"item{index}", "", False) for index in range(5))
        rows = {}
        for key, label_key, has_progress in specs:
            label = tr(config, label_key) if label_key else ""
            row = QtStatRow("", label, "—", 0 if has_progress else None, TEXT)
            if key in ("temp", "activity") or key.startswith("item"):
                row.hide()
            card.body_layout.addWidget(row)
            rows[key] = row
        return rows

    @staticmethod
    def _reading_number(reading):
        if not isinstance(reading, dict):
            return None
        try:
            value = float(reading.get("value"))
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    @staticmethod
    def _reading_to_gb(reading):
        value = Dashboard._reading_number(reading)
        if value is None:
            return None
        unit = str(reading.get("unit") or "GB").strip().casefold()
        factors = {"kb": 1e-6, "mb": 1e-3, "gb": 1.0, "tb": 1e3,
                   "kib": 1.0 / (1024 ** 2), "mib": 1.0 / 1024.0, "gib": 1.0, "tib": 1024.0}
        return value * factors.get(unit, 1.0)

    @staticmethod
    def _reading_rate(reading):
        value = Dashboard._reading_number(reading)
        if value is None:
            return None
        unit = str(reading.get("unit") or "B/s").strip().casefold()
        factors = {"b/s": 1.0, "kb/s": 1e3, "mb/s": 1e6, "gb/s": 1e9,
                   "kib/s": 1024.0, "mib/s": 1024.0 ** 2, "gib/s": 1024.0 ** 3}
        return value * factors.get(unit, 1.0)

    def _device_readings(self, snapshot, device_id, device_name):
        result = {}
        if not isinstance(snapshot, dict):
            return result
        wanted_id = str(device_id or "").strip()
        wanted_name = str(device_name or "").strip().casefold()
        for reading in (snapshot.get("readings") or {}).values():
            if not isinstance(reading, dict):
                continue
            meta = reading.get("metadata") or {}
            dev_key = str(meta.get("hardware_device_id") or reading.get("device_id") or "")
            dev_name = str(meta.get("hardware_name") or "").strip()
            if wanted_id and dev_key and dev_key == wanted_id:
                matched = True
            elif wanted_name and dev_name.casefold() == wanted_name:
                matched = True
            elif wanted_id and not dev_key and wanted_id.casefold() == dev_name.casefold():
                matched = True
            else:
                matched = False
            if not matched:
                continue
            short = str(reading.get("name") or "").split(" — ")[-1].strip().casefold()
            result.setdefault(short, reading)
        return result

    def _update_custom_card_summary(self, entry, snapshot):
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        theme = config.get("theme", {}) or {}
        accent = theme.get("accent", ACCENT)
        warn = theme.get("warn", WARN)
        crit = theme.get("crit", CRIT)
        unavailable = tr(config, "unavailable_reading")
        rows = entry.get("summary_rows") or {}
        category = entry.get("category", "other")
        readings = self._device_readings(snapshot, entry.get("device_id"),
                                         entry.get("device_name"))
        card = entry["card"]

        def set_row(row, text, color=TEXT, tooltip=""):
            self._set_row_value(row, text, color, tooltip)

        def set_progress(row, value, color):
            row.set_progress(value, color)

        if category == "storage":
            self._apply_storage_identity(card, entry.get("device_name", ""), config)
            used = self._reading_number(readings.get("used space"))
            free = self._reading_to_gb(readings.get("free space"))
            total = self._reading_to_gb(readings.get("total space"))
            temp = self._storage_temperature_from_readings(readings)
            activity = self._storage_activity_from_readings(readings)
            life = self._reading_number(readings.get("life"))
            read_rate = self._reading_rate(readings.get("read rate"))
            write_rate = self._reading_rate(readings.get("write rate"))
            self._update_custom_storage_detail(
                entry, readings, config, used, free, total, temp, activity, life,
                read_rate, write_rate)
            usage_row = rows.get("usage")
            if used is None:
                set_row(usage_row, "N/D", MUTED, unavailable)
                set_progress(usage_row, None, accent)
            else:
                color = crit if used >= 92 else warn if used >= 85 else accent
                set_row(usage_row, f"{used:.0f}%", color)
                set_progress(usage_row, used, color)
            set_row(rows.get("free"), _format_gb(free),
                    TEXT if free is not None else MUTED,
                    "" if free is not None else unavailable)
            set_row(rows.get("total"), _format_gb(total),
                    TEXT if total is not None else MUTED,
                    "" if total is not None else unavailable)
            temp_row = rows.get("temp")
            if temp_row is not None:
                if temp is None:
                    temp_row.hide()
                else:
                    temp_row.show()
                    color = crit if temp >= 55 else warn if temp >= 45 else TEXT
                    set_row(temp_row, _format_temperature(temp, config), color)
            activity_row = rows.get("activity")
            if activity_row is not None:
                if activity is not None:
                    activity_row.show()
                    set_row(activity_row, f"{activity:.0f}%", accent if activity >= 1 else TEXT)
                    set_progress(activity_row, activity, accent)
                elif read_rate is not None or write_rate is not None:
                    activity_row.show()
                    set_row(activity_row, f"{_format_rate(read_rate)} / {_format_rate(write_rate)}", TEXT)
                    set_progress(activity_row, None, accent)
                else:
                    activity_row.hide()
            parts = []
            if used is not None:
                parts.append(f"{tr(config, 'custom_disk_usage')} {used:.0f}%")
            if free is not None:
                parts.append(f"{_format_gb(free)} {tr(config, 'custom_disk_free').lower()}")
            if temp is not None:
                parts.append(_format_temperature(temp, config))
            card.set_summary("  ·  ".join(parts) or "N/D")
            return

        if category == "network":
            download = self._reading_rate(readings.get("download speed"))
            upload = self._reading_rate(readings.get("upload speed"))
            utilization = self._reading_number(readings.get("network utilization"))
            downloaded = self._reading_to_gb(readings.get("data downloaded"))
            uploaded = self._reading_to_gb(readings.get("data uploaded"))
            set_row(rows.get("download"), _format_rate(download),
                    accent if download is not None else MUTED,
                    "" if download is not None else unavailable)
            set_row(rows.get("upload"), _format_rate(upload),
                    accent if upload is not None else MUTED,
                    "" if upload is not None else unavailable)
            utilization_row = rows.get("utilization")
            if utilization is None:
                set_row(utilization_row, "N/D", MUTED, unavailable)
                set_progress(utilization_row, None, accent)
            else:
                set_row(utilization_row, f"{utilization:.0f}%", accent)
                set_progress(utilization_row, utilization, accent)
            set_row(rows.get("downloaded"), _format_gb(downloaded),
                    TEXT if downloaded is not None else MUTED,
                    "" if downloaded is not None else unavailable)
            set_row(rows.get("uploaded"), _format_gb(uploaded),
                    TEXT if uploaded is not None else MUTED,
                    "" if uploaded is not None else unavailable)
            parts = []
            if download is not None:
                parts.append("↓ " + _format_rate(download))
            if upload is not None:
                parts.append("↑ " + _format_rate(upload))
            if utilization is not None:
                parts.append(f"{utilization:.0f}%")
            card.set_summary("  ·  ".join(parts) or "N/D")
            return

        # Genérico: 5 sensores mais relevantes disponíveis.
        priority = {"temperature": 0, "fan": 1, "power": 2, "load": 3,
                    "clock": 4, "voltage": 5, "data": 6, "throughput": 7,
                    "level": 8}
        candidates = []
        for reading in readings.values():
            if not isinstance(reading, dict) or not reading.get("available"):
                continue
            number = self._reading_number(reading)
            if number is None:
                continue
            meta = reading.get("metadata") or {}
            sensor_type = str(meta.get("sensor_type") or "").casefold()
            candidates.append((priority.get(sensor_type, 9),
                               str(reading.get("name") or ""), reading))
        candidates.sort(key=lambda item: (item[0], item[1]))
        summary_parts = []
        for index in range(5):
            row = rows.get(f"item{index}")
            if row is None:
                continue
            if index >= len(candidates):
                row.hide()
                continue
            reading = candidates[index][2]
            short_name = str(reading.get("name") or "").split(" — ")[-1].strip()
            if row.name_label.text() != short_name:
                row.name_label.setText(short_name)
                row.name_label.setToolTip(short_name)
            number, unit = _sensor_number_and_unit(reading.get("value"), reading.get("unit"))
            text = f"{number} {unit}".strip()
            row.show()
            set_row(row, text, accent)
            if index < 2:
                summary_parts.append(f"{short_name} {text}")
        card.set_summary("  ·  ".join(summary_parts) or "N/D")

    def _create_custom_card(self, device_id, device_name, key=None, category=None):
        config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
        key = str(key or "").strip() or self._next_custom_key()
        category = str(category or "other")
        card = Card(key, device_name or tr(config, "custom_card_default_title"))
        detail_widget = detail_title = detail_rows = None
        if category == "storage":
            self._apply_storage_identity(card, device_name, config)
            detail_widget, detail_title, detail_rows = self._build_custom_storage_detail()
            detail_widget.hide()
        card.settings_button.hide()
        card.edit_button.hide()
        summary_rows = self._build_custom_summary(card, category, device_name)
        panel = SensorExplorer(parent=self)
        panel.content_changed.connect(self._sync_content_min_height)
        panel.set_config(config)
        panel.set_embedded(True)
        panel.set_chips_visible(False)
        panel.search.hide()
        panel.set_added_devices({device_name, device_id})
        panel.set_device_filter(str(device_id or device_name))
        panel.hide()
        entry = {"card": card, "panel": panel, "device_name": device_name,
                 "device_id": str(device_id or ""), "category": category,
                 "summary_rows": summary_rows, "_category_auto": not bool(category),
                 "detail_widget": detail_widget, "detail_title": detail_title,
                 "detail_rows": detail_rows}
        self.cards.append(card)
        self.custom_cards.append(entry)
        snapshot = getattr(self, "_last_snapshot", None) or {}
        panel.update_snapshot(snapshot)
        self._update_custom_card_summary(entry, snapshot)
        try:
            card.hide_requested.connect(self._hide_card)
        except Exception as exc:
            _write_runtime_log("Ligação hide_requested do card personalizado", exc)
        try:
            card.collapsed_changed.connect(self._on_card_collapsed_changed)
        except Exception as exc:
            _write_runtime_log("Ligação collapsed_changed do card personalizado", exc)
        main = self.window()
        if main is not None:
            if hasattr(main, "persist_collapse"):
                try:
                    card.collapsed_changed.connect(main.persist_collapse)
                except Exception as exc:
                    _write_runtime_log("Ligação collapse do card personalizado", exc)
            if hasattr(main, "_focus_card"):
                try:
                    card.clicked.connect(main._focus_card)
                except Exception as exc:
                    _write_runtime_log("Ligação clicked do card personalizado", exc)
            if hasattr(main, "_install_card_menu"):
                try:
                    main._install_card_menu(card)
                except Exception as exc:
                    _write_runtime_log("Menu do card personalizado", exc)
        self._apply_card_style(card)
        self._font_signature = None
        self.apply_fonts(config)
        self._update_added_devices()
        return entry

    def _rebuild_custom_summary(self, entry, category):
        card = entry.get("card")
        if card is None:
            return
        for row in (entry.get("summary_rows") or {}).values():
            try:
                card.body_layout.removeWidget(row)
                row.setParent(None)
                row.deleteLater()
            except Exception:
                pass
        entry["category"] = str(category or "other")
        entry["summary_rows"] = self._build_custom_summary(card, entry["category"],
                                                           entry.get("device_name", ""))
        if entry["category"] == "storage" and entry.get("detail_widget") is None:
            detail_widget, detail_title, detail_rows = self._build_custom_storage_detail()
            detail_widget.hide()
            entry["detail_widget"] = detail_widget
            entry["detail_title"] = detail_title
            entry["detail_rows"] = detail_rows
        elif entry["category"] != "storage" and entry.get("detail_widget") is not None:
            widget = entry.get("detail_widget")
            try:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            except Exception:
                pass
            entry["detail_widget"] = None
            entry["detail_title"] = None
            entry["detail_rows"] = None

    def _refresh_custom_card_categories(self):
        snapshot = getattr(self, "_last_snapshot", None)
        changed = False
        for entry in self.custom_cards:
            if not entry.get("_category_auto"):
                continue
            inferred = self._infer_category_from_readings(entry.get("device_id"),
                                                           entry.get("device_name"))
            if not inferred:
                continue
            entry["_category_auto"] = False
            if inferred != entry.get("category"):
                self._rebuild_custom_summary(entry, inferred)
                self._update_custom_card_summary(entry, snapshot or {})
                changed = True
        if changed:
            main = self.window()
            base = copy.deepcopy(getattr(self, "_metric_config", None)
                                 or getattr(main, "current_config", None) or {})
            saved = self._normalized_custom_cards(base)
            for entry in self.custom_cards:
                category = str(entry.get("category") or "")
                if not category:
                    continue
                key = entry["card"].key
                for item in saved:
                    if (item.get("id") == key
                            or (item.get("device_id") == str(entry.get("device_id") or "")
                                and item["name"].casefold() == str(entry.get("device_name", "")).casefold())):
                        item["category"] = category
            base.setdefault("ui", {})["custom_cards"] = saved
            self._metric_config = base
            if main is not None:
                main.current_config = base
            self._persist_config_change(base)
            self._place_cards()
            self._apply_focus_visibility()
            if main is not None:
                try:
                    main._rebuild_nav()
                except Exception as exc:
                    _write_runtime_log("Atualizar categoria dos cards personalizados", exc)

    def _sync_custom_cards(self, config):
        """Materializa na UI os cards personalizados guardados em ui.custom_cards."""
        saved = self._normalized_custom_cards(config)
        saved_ids = []
        created = False
        for item in saved:
            item_id = item["id"]
            existing = None
            for entry in self.custom_cards:
                if item_id and entry["card"].key == item_id:
                    existing = entry
                    break
                if (not item_id
                        and entry.get("device_id") == item.get("device_id")
                        and entry.get("device_name", "").casefold() == item["name"].casefold()):
                    existing = entry
                    break
            if existing is None:
                if item_id and any(c.key == item_id for c in self.cards):
                    item_id = ""
                category = item.get("category") or ""
                auto = not bool(category)
                if not category:
                    category = self._infer_category_from_readings(
                        item.get("device_id"), item["name"]) or "other"
                existing = self._create_custom_card(item["device_id"], item["name"],
                                                    key=item_id or None,
                                                    category=category)
                existing["_category_auto"] = auto
                created = True
            saved_ids.append(existing["card"].key)
        stale = [entry for entry in list(self.custom_cards)
                 if entry["card"].key not in saved_ids]
        for entry in stale:
            key = entry["card"].key
            self.custom_cards = [e for e in self.custom_cards if e["card"].key != key]
            self.cards = [c for c in self.cards if c.key != key]
            for widget in (entry.get("card"), entry.get("panel"), entry.get("detail_widget")):
                if widget is not None:
                    try:
                        widget.hide()
                        widget.setParent(None)
                        widget.deleteLater()
                    except Exception:
                        pass
            main = self.window()
            if main is not None and key in getattr(main, "_nav_keys", []):
                main._nav_keys.remove(key)
        if created or stale:
            self._place_cards()
            self._apply_focus_visibility()
            self._update_added_devices()
            main = self.window()
            if main is not None:
                try:
                    main._rebuild_nav()
                except Exception as exc:
                    _write_runtime_log("Atualizar navegação dos cards personalizados", exc)

    def add_custom_card(self, device_name):
        config = (getattr(self, "_metric_config", None)
                  or getattr(self.window(), "current_config", None) or DEFAULT_CONFIG)
        raw_label = str(device_name or "").strip()
        if not raw_label:
            return None
        # Se for o arrefecimento (Kraken), restaurar o card existente em vez de duplicar.
        if raw_label in ("NZXT Kraken", tr(config, "generic_cooling")):
            for card in self.cards:
                if card.key == "cooling":
                    if getattr(card, "_hidden_by_user", False):
                        card._hidden_by_user = False
                        card.setVisible(True)
                        cfg = copy.deepcopy(getattr(self, "_metric_config", None)
                                            or getattr(self.window(), "current_config", {}) or {})
                        ui = cfg.setdefault("ui", {})
                        hidden = set(ui.get("hidden_cards") or [])
                        hidden.discard("cooling")
                        ui["hidden_cards"] = sorted(hidden)
                        self._metric_config = cfg
                        self._place_cards()
                        self._apply_focus_visibility()
                        self.window()._rebuild_nav()
                        self._persist_config_change(cfg)
                    self._update_added_devices()
                    return card
        device_id, resolved_name, category = self._resolve_device_identity(raw_label)
        for entry in self.custom_cards:
            same_id = entry.get("device_id") and entry.get("device_id") == device_id
            same_name = str(entry.get("device_name", "")).casefold() == resolved_name.casefold()
            if same_id or same_name:
                main = self.window()
                if main is not None and hasattr(main, "_select_section"):
                    main._select_section(entry.get("category", "other"))
                return entry["card"]
        for card in self.cards:
            if card.title_label.text().casefold() == resolved_name.casefold():
                return card
        entry = self._create_custom_card(device_id, resolved_name, category=category)
        key = entry["card"].key
        cfg = copy.deepcopy(config)
        ui = cfg.setdefault("ui", {})
        hidden = set(ui.get("hidden_cards") or [])
        hidden.discard(key)
        ui["hidden_cards"] = sorted(hidden)
        saved = [item for item in self._normalized_custom_cards(cfg)
                 if item.get("id") != key
                 and not (item.get("device_id") == str(device_id or "")
                          and item["name"].casefold() == resolved_name.casefold())]
        saved.append({"id": key, "device_id": str(device_id or ""),
                      "name": resolved_name, "category": category})
        ui["custom_cards"] = saved
        self._metric_config = cfg
        self._place_cards()
        self._apply_focus_visibility()
        self._update_added_devices()
        main = self.window()
        if main is not None:
            main._rebuild_nav()
            status = getattr(main, "status", None)
            if status is not None:
                status.setText(tr(cfg, "card_added_hint").format(name=resolved_name))
        self._persist_config_change(cfg)
        return entry["card"]

    def _open_metric_visibility(self, key):
        key = str(key or "").strip()
        if not key:
            return
        try:
            CardMetricVisibilityDialog(self.window(), key).exec()
        except Exception as exc:
            _write_runtime_log("Metric visibility", exc)

    def _hide_card(self, key):
        key = str(key or "").strip()
        if not key:
            return
        # O arrefecimento (Kraken) é sempre visível: não pode ser escondido.
        if key == "cooling":
            return
        config = copy.deepcopy(
            getattr(self, "_metric_config", None)
            or getattr(self.window(), "current_config", None) or {})
        self.current_config = config
        ui = config.setdefault("ui", {})
        custom_entry = next((e for e in self.custom_cards
                             if e["card"].key == key), None)
        is_custom = custom_entry is not None or key.startswith("custom_")
        if is_custom:
            ui["custom_cards"] = [
                item for item in self._normalized_custom_cards(config)
                if item.get("id") != key
            ]
            self.custom_cards = [e for e in self.custom_cards if e["card"].key != key]
            self.cards = [c for c in self.cards if c.key != key]
            if custom_entry is not None:
                for widget in (custom_entry.get("card"), custom_entry.get("panel"),
                               custom_entry.get("detail_widget")):
                    if widget is not None:
                        try:
                            widget.hide()
                            widget.setParent(None)
                            widget.deleteLater()
                        except Exception:
                            pass
            hidden = set(ui.get("hidden_cards") or [])
            hidden.discard(key)
            ui["hidden_cards"] = sorted(hidden)
        else:
            hidden = set(ui.get("hidden_cards") or [])
            hidden.add(key)
            ui["hidden_cards"] = sorted(hidden)
            for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
                if card.key == key:
                    card._hidden_by_user = True
                    card.setVisible(False)
            if key not in ("network", "disk_c"):
                # Os cards de rede/disco continuam na lista para poderem ser
                # reativados em Definições > Cartões; os restantes saem da aba.
                self.cards = [c for c in self.cards if c.key != key]
        self._metric_config = config
        self._place_cards()
        self._apply_focus_visibility()
        main = self.window()
        if is_custom:
            if key in getattr(main, "_nav_keys", []):
                main._nav_keys.remove(key)
            main._rebuild_nav()
        self._update_added_devices()
        self._persist_config_change(config)
        status = getattr(main, "status", None) if main is not None else None
        if status is not None:
            status.setText(tr(config, "card_removed_hint"))

    def _build_effect_detail(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        back = QtWidgets.QPushButton("← " + tr(DEFAULT_CONFIG, "effect_back"))
        back.setObjectName("ghostButton")
        back.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self._hide_effect_detail)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(back)
        top.addStretch(1)
        layout.addLayout(top)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(24)
        preview_box = QtWidgets.QVBoxLayout()
        preview_box.addStretch(1)
        preview = QtLightingPreview()
        preview_box.addWidget(preview, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        preview_box.addStretch(1)
        body.addLayout(preview_box, 0)

        info = QtWidgets.QVBoxLayout()
        info.setSpacing(8)
        title = QtWidgets.QLabel("")
        title.setObjectName("effectDetailTitle")
        desc = QtWidgets.QLabel("")
        desc.setObjectName("effectDetailText")
        desc.setWordWrap(True)
        info.addWidget(title)
        info.addWidget(desc)
        colors = QtWidgets.QLabel("")
        colors.setObjectName("secondaryLabel")
        colors.setWordWrap(True)
        speed = QtWidgets.QLabel("")
        speed.setObjectName("secondaryLabel")
        direction = QtWidgets.QLabel("")
        direction.setObjectName("secondaryLabel")
        info.addWidget(colors)
        info.addWidget(speed)
        info.addWidget(direction)
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        colors_button = QtWidgets.QPushButton(tr(DEFAULT_CONFIG, "colors"))
        colors_button.setObjectName("ghostButton")
        colors_button.setMinimumWidth(120)
        colors_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        colors_button.clicked.connect(self._open_detail_colors)
        apply_button = QtWidgets.QPushButton(tr(DEFAULT_CONFIG, "effect_apply"))
        apply_button.setObjectName("primaryButton")
        apply_button.setMinimumWidth(150)
        apply_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        apply_button.clicked.connect(self._apply_detail_effect)
        buttons.addWidget(colors_button)
        buttons.addWidget(apply_button)
        buttons.addStretch(1)
        info.addLayout(buttons)
        info.addStretch(1)
        body.addLayout(info, 1)

        side = QtWidgets.QFrame()
        side.setObjectName("sensorGroup")
        side.setFixedWidth(270)
        side_layout = QtWidgets.QVBoxLayout(side)
        side_layout.setContentsMargins(14, 12, 14, 12)
        side_layout.setSpacing(8)
        side_title = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "effect_controls").upper())
        side_title.setObjectName("sensorGroupTitle")
        side_layout.addWidget(side_title)
        side_values = {}
        for key, label_key in (("zone", "lighting_zone"), ("speed", "lighting_speed"),
                               ("direction", "lighting_direction")):
            row = QtWidgets.QHBoxLayout()
            label = QtWidgets.QLabel(tr(DEFAULT_CONFIG, label_key))
            label.setObjectName("sensorName")
            value = QtWidgets.QLabel("—")
            value.setObjectName("sensorValue")
            value.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                               QtCore.Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(label)
            row.addWidget(value, 1)
            side_layout.addLayout(row)
            side_values[key] = value
        color_caption = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "colors"))
        color_caption.setObjectName("sensorName")
        side_layout.addWidget(color_caption)
        color_value = QtWidgets.QLabel("")
        color_value.setObjectName("effectMeta")
        side_layout.addWidget(color_value)
        swatch_row = QtWidgets.QHBoxLayout()
        swatch_row.setSpacing(4)
        swatches = []
        for _index in range(9):
            swatch = QtWidgets.QLabel("")
            swatch.setFixedSize(14, 14)
            swatch.hide()
            swatch_row.addWidget(swatch)
            swatches.append(swatch)
        swatch_row.addStretch(1)
        side_layout.addLayout(swatch_row)
        side_layout.addStretch(1)
        body.addWidget(side, 0)
        layout.addLayout(body, 1)
        return {"widget": page, "preview": preview, "title": title, "desc": desc,
                "colors": colors, "speed": speed, "direction": direction,
                "colors_button": colors_button, "side": side_values,
                "color_value": color_value, "swatches": swatches}

    def _show_effect_detail(self, mode):
        if mode not in LED_EFFECT_MODES:
            return
        self._effect_detail_mode = mode
        self._update_effect_detail()
        self.cooling_stack.setCurrentIndex(1)
        detail_height = max(300, min(430, self.cooling_detail["widget"].sizeHint().height()))
        self.cooling_stack.setMaximumHeight(detail_height)
        self.effects_card.setMaximumHeight(detail_height + 80)
        self.cooling_stack.updateGeometry()
        self.cooling_card.updateGeometry()
        self.grid.invalidate()
        self.updateGeometry()

    def _hide_effect_detail(self):
        self.cooling_stack.setCurrentIndex(0)
        self.cooling_stack.setMaximumHeight(16777215)
        self.effects_card.setMaximumHeight(16777215)
        self.cooling_stack.updateGeometry()
        self.cooling_card.updateGeometry()
        self.grid.invalidate()
        self.updateGeometry()

    def _apply_detail_effect(self):
        self._apply_effect_mode(self._effect_detail_mode, open_colors=False)

    def _open_detail_colors(self):
        self._apply_effect_mode(self._effect_detail_mode, open_colors=True)

    def _apply_effect_mode(self, mode, open_colors=False):
        if not mode:
            return
        label = led_mode_label(mode)
        combo = self.led_selectors[0]
        if combo.currentText() != label:
            combo.setCurrentText(label)
        if open_colors:
            main = self.window()
            if hasattr(main, "open_led_colors"):
                main.open_led_colors()
        else:
            self._hide_effect_detail()

    def _update_effect_detail(self):
        if not hasattr(self, "cooling_detail"):
            return
        config = self._metric_config or DEFAULT_CONFIG
        mode = getattr(self, "_effect_detail_mode", config.get("led_mode", "spectrum-wave"))
        detail = self.cooling_detail
        detail["title"].setText(led_mode_label(mode))
        family = LED_EFFECT_FAMILIES.get(mode, "static")
        detail["desc"].setText(tr(config, f"effect_desc_{family}"))
        minimum, maximum = led_color_limits(mode)
        if mode == "off":
            color_text = tr(config, "effect_off_short")
        elif maximum == 0:
            color_text = tr(config, "effect_colors_none")
        elif minimum == maximum:
            color_text = (tr(config, "effect_colors_custom_one") if maximum == 1
                          else tr(config, "effect_colors_exact").format(count=maximum))
        elif maximum == 1:
            color_text = tr(config, "effect_colors_custom_one")
        else:
            color_text = tr(config, "effect_colors_custom").format(count=maximum)
        detail["colors"].setText(color_text)
        detail["speed"].setText(tr(config, "effect_speed_yes" if led_speed_supported(mode) else "effect_speed_no"))
        detail["direction"].setText(
            tr(config, "effect_direction_yes" if led_direction_supported(mode) else "effect_direction_no"))
        detail["colors_button"].setEnabled(led_colors_supported(mode) and mode != "off")
        channel = str(config.get("led_channel", "sync"))
        zone_labels = {"sync": "lighting_both", "ring": "lighting_ring", "logo": "lighting_logo"}
        detail["side"]["zone"].setText(tr(config, zone_labels.get(channel, "lighting_both")))
        detail["side"]["speed"].setText(
            get_speed_labels(config).get(str(config.get("led_speed", "normal")), "Normal"))
        detail["side"]["direction"].setText(
            get_direction_labels(config).get(str(config.get("led_direction", "forward")), "—"))
        if mode == "off" or maximum == 0:
            detail["color_value"].setText(tr(config, "effect_off_short" if mode == "off" else "effect_auto"))
            for swatch in detail["swatches"]:
                swatch.hide()
        else:
            source_colors = list(config.get("led_colors", DEFAULT_CONFIG["led_colors"]))[:maximum]
            detail["color_value"].setText(
                tr(config, "effect_colors_one") if len(source_colors) == 1
                else tr(config, "effect_colors_short").format(count=len(source_colors)))
            for index, swatch in enumerate(detail["swatches"]):
                if index < len(source_colors):
                    color = QtGui.QColor(source_colors[index])
                    swatch.setStyleSheet(
                        f"background: {color.name()}; border-radius: 4px;"
                        f" border: 1px solid rgba(255,255,255,0.25);")
                    swatch.show()
                else:
                    swatch.hide()
        preview = detail["preview"]
        preview.preview_caption = led_mode_label(mode)
        preview.set_state(
            zone=str(config.get("led_channel", "sync")),
            colors=list(config.get("led_colors", DEFAULT_CONFIG["led_colors"])),
            mode=str(mode),
            speed=str(config.get("led_speed", "normal")),
            direction=str(config.get("led_direction", "forward")))
        preview.update()

    def _set_preview_zone(self, zone):
        canonical = getattr(self, "_lighting_zone_map", {}).get(zone, "sync")
        self.lighting_preview.set_state(zone=canonical)

    def _choose_preview_color(self):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(ACCENT), self,
                                               "Cor do preview (sem hardware)")
        if color.isValid():
            colors = list(self.lighting_preview.colors)
            colors[0] = color.name()
            self.lighting_preview.set_state(colors=colors)

    def _build_cpu(self):
        card = self.cpu_card
        top = QtWidgets.QGridLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setHorizontalSpacing(12)
        self.cpu_temp = QtStatRow("", "Temperatura do CPU", "A detetar…", 0, TEXT)
        self.cpu_power = QtStatRow("", "Potência do CPU", "A detetar…", None, TEXT)
        top.addWidget(self.cpu_temp, 0, 0)
        top.addWidget(self.cpu_power, 0, 1)
        card.body_layout.addLayout(top)
        self.core_summary = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "waiting_cpu_sensors"))
        self.core_summary.setObjectName("secondaryLabel")
        card.body_layout.addWidget(self.core_summary)

        core_grid = QtWidgets.QGridLayout()
        core_grid.setContentsMargins(0, 0, 0, 0)
        core_grid.setHorizontalSpacing(10)
        core_grid.setVerticalSpacing(3)
        self.core_grid = core_grid
        self.core_rows = []
        for index in range(32):
            # Core cells must have an owning widget from creation. If they are
            # parentless, a later setVisible(True) in apply_config() turns each
            # one into an independent top-level window before the layout places it.
            cell = QtWidgets.QWidget(card.body)
            cell_layout = QtWidgets.QVBoxLayout(cell)
            cell_layout.setContentsMargins(0, 1, 0, 1)
            cell_layout.setSpacing(2)
            head = QtWidgets.QHBoxLayout()
            name = QtWidgets.QLabel(f"Núcleo {index}")
            name.setObjectName("coreLabel")
            freq = QtWidgets.QLabel("-- MHz")
            freq.setObjectName("frequencyLabel")
            head.addWidget(name)
            head.addStretch(1)
            head.addWidget(freq)
            bar = UsageBar()
            bar.setObjectName("coreUsageBar")
            bar.setFormat("--")
            bar.setTextVisible(True)
            bar.setFixedHeight(14)
            thread_wrap = QtWidgets.QWidget(cell)
            thread_layout = QtWidgets.QHBoxLayout(thread_wrap)
            thread_layout.setContentsMargins(0, 2, 0, 0)
            thread_layout.setSpacing(6)
            tbar0 = UsageBar()
            tbar1 = UsageBar()
            for tb in (tbar0, tbar1):
                tb.setObjectName("coreUsageBar")
                tb.setFormat("--")
                tb.setTextVisible(True)
                tb.setFixedHeight(14)
                tb.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            thread_layout.addWidget(tbar0, 1)
            thread_layout.addWidget(tbar1, 1)
            thread_wrap.hide()
            cell_layout.addLayout(head)
            cell_layout.addWidget(bar)
            cell_layout.addWidget(thread_wrap)
            self.core_rows.append((name, freq, bar, cell, thread_wrap, tbar0, tbar1))
            cell.hide()
        core_grid.setColumnStretch(0, 1)
        core_grid.setColumnStretch(1, 1)
        card.body_layout.addLayout(core_grid)
        # Utilização total logo abaixo dos núcleos, com histórico próprio.
        self.cpu_usage = QtStatRow("", tr(DEFAULT_CONFIG, "cpu_usage_label"), "A detetar…", None, ACCENT_2)
        card.body_layout.addWidget(self.cpu_usage)
        self.cpu_spark = Sparkline(ACCENT, capacity=90, minimum=0, maximum=100)
        self.cpu_spark.setFixedHeight(32)
        card.body_layout.addWidget(self.cpu_spark)
        # No core cells are displayable until the backend reports how many
        # readings actually exist. This also prevents settings changes made
        # before the first sensor refresh from revealing empty core widgets.
        self._displayed_core_count = 0

    def _layout_core_rows(self, count):
        count = max(0, min(len(self.core_rows), int(count)))
        left_count = (count + 1) // 2
        entries_visible = metric_is_visible(
            getattr(self, "_metric_config", DEFAULT_CONFIG), "cpu", "expanded", "core_entries")
        for index, row in enumerate(self.core_rows):
            cell = row[3]
            self.core_grid.removeWidget(cell)
            if index < count:
                column = 0 if index < left_count else 1
                row = index if index < left_count else index - left_count
                self.core_grid.addWidget(cell, row, column)
                cell.setVisible(entries_visible)
            else:
                cell.hide()

    def _build_gpu(self):
        entry = self._build_gpu_card(self.gpu_card)
        self.gpu_rows = entry["rows"]
        self.gpu_values = entry["values"]
        self.gpu_grid = entry["grid"]

    def _build_gpu_card(self, card):
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)
        rows = [
            ("temp", "Temperatura GPU", 0, 0, TEXT, False),
            ("hotspot", "Hotspot GPU", 1, 0, TEXT, False),
            ("vram_temp", "Temperatura da memória VRAM", 2, 0, TEXT, False),
            ("usage", "Utilização GPU", 3, 0, TEXT, True),
            ("vram_usage", "Utilização VRAM", 4, 0, TEXT, True),
            ("vram_shared", "VRAM partilhada", 5, 0, TEXT, True),
            ("vram_dedicated", "VRAM dedicada", 6, 0, TEXT, True),
            ("vram_clock", "Clock VRAM", 0, 1, TEXT, False),
            ("clock", "Clock GPU", 1, 1, TEXT, False),
            ("power", "Potência Total da GPU", 2, 1, TEXT, False),
        ]
        row_widgets = {}
        values = []
        for key, label, row, column, color, has_progress in rows:
            metric = QtStatRow("", label, "A detetar…", 0 if has_progress else None, color)
            if key == "vram_usage":
                metric.progress.hide()
            grid.addWidget(metric, row, column)
            row_widgets[key] = metric
            values.append(metric)
        card.body_layout.addLayout(grid)
        return {"card": card, "rows": row_widgets, "values": values, "grid": grid}

    def _ensure_gpu_cards(self, count):
        """Create/show one GPU card per detected device (max 4)."""
        count = max(1, min(4, int(count)))
        while len(self.gpu_cards) < count:
            index = len(self.gpu_cards)
            if index == 0:
                card = self.gpu_card
                entry = {"card": card, "rows": self.gpu_rows, "values": self.gpu_values,
                         "grid": getattr(self, "gpu_grid", None)}
                if card not in self.cards:
                    self.cards.append(card)
            else:
                card = Card(f"gpu{index + 1}", f"GPU {index + 1}")
                entry = self._build_gpu_card(card)
                self.cards.append(card)
                main = self.window()
                if main is not None:
                    if hasattr(main, "open_card_settings"):
                        try:
                            card.config_requested.connect(main.open_card_settings)
                        except Exception:
                            pass
                    if hasattr(main, "persist_collapse"):
                        try:
                            card.collapsed_changed.connect(main.persist_collapse)
                        except Exception:
                            pass
                try:
                    card.collapsed_changed.connect(self._on_card_collapsed_changed)
                except Exception:
                    pass
                    if hasattr(main, "_install_card_menu"):
                        try:
                            main._install_card_menu(card)
                        except Exception:
                            pass
                    if hasattr(main, "_focus_card"):
                        try:
                            card.clicked.connect(main._focus_card)
                        except Exception:
                            pass
                    if hasattr(main, "_hide_card"):
                        try:
                            card.hide_requested.connect(main._hide_card)
                        except Exception:
                            pass
                    if hasattr(main, "_open_metric_visibility"):
                        try:
                            card.edit_requested.connect(main._open_metric_visibility)
                        except Exception:
                            pass
            self.gpu_cards.append(entry)
            self._apply_card_style(entry["card"])
        gpu_visible = getattr(self, "_focus", "all") in ("all", "gpu")
        for entry in self.gpu_cards:
            entry["card"].setVisible(
                gpu_visible and not getattr(entry["card"], "_hidden_by_user", False))
            config = getattr(self, "_metric_config", None) or DEFAULT_CONFIG
            supported = entry.get("supported")
            for key, row in entry["rows"].items():
                visible = metric_is_visible(config, "gpu", "expanded", key)
                if supported is not None:
                    visible = visible and key in supported
                row.setVisible(visible)
        if self.gpu_cards:
            self.gpu_card = self.gpu_cards[0]["card"]
            self.gpu_rows = self.gpu_cards[0]["rows"]
            self.gpu_values = self.gpu_cards[0]["values"]
        return count

    def _build_memory_panel(self):
        host = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(host)
        row.setContentsMargins(0, 12, 0, 0)
        row.setSpacing(10)

        summary = QtWidgets.QFrame()
        summary.setObjectName("sensorGroup")
        summary_layout = QtWidgets.QVBoxLayout(summary)
        summary_layout.setContentsMargins(12, 10, 12, 10)
        summary_layout.setSpacing(4)
        self.memory_title = QtWidgets.QLabel("")
        self.memory_title.setObjectName("sensorGroupTitle")
        summary_layout.addWidget(self.memory_title)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        self.memory_values = {}
        for index, key in enumerate(("memory_total", "memory_used", "memory_free",
                                     "memory_type")):
            label = QtWidgets.QLabel("")
            label.setObjectName("sensorName")
            value = QtWidgets.QLabel("—")
            value.setObjectName("sensorValue")
            value.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                               QtCore.Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(label, index, 0)
            grid.addWidget(value, index, 1)
            self.memory_values[key] = (label, value)
        summary_layout.addLayout(grid)
        summary_layout.addStretch(1)
        row.addWidget(summary, 1)

        modules = QtWidgets.QFrame()
        modules.setObjectName("sensorGroup")
        modules_layout = QtWidgets.QVBoxLayout(modules)
        modules_layout.setContentsMargins(12, 10, 12, 10)
        modules_layout.setSpacing(4)
        self.memory_modules_title = QtWidgets.QLabel("")
        self.memory_modules_title.setObjectName("sensorGroupTitle")
        modules_layout.addWidget(self.memory_modules_title)
        module_grid = QtWidgets.QGridLayout()
        module_grid.setHorizontalSpacing(10)
        module_grid.setVerticalSpacing(4)
        module_grid.setColumnStretch(0, 1)
        self.memory_module_rows = []
        for index in range(8):
            name = QtWidgets.QLabel("")
            name.setObjectName("sensorName")
            temperature = QtWidgets.QLabel("—")
            temperature.setObjectName("sensorValue")
            temperature.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                                     QtCore.Qt.AlignmentFlag.AlignVCenter)
            capacity = QtWidgets.QLabel("")
            capacity.setObjectName("sensorUnit")
            module_grid.addWidget(name, index, 0)
            module_grid.addWidget(temperature, index, 1)
            module_grid.addWidget(capacity, index, 2)
            self.memory_module_rows.append((name, temperature, capacity))
        modules_layout.addLayout(module_grid)
        modules_layout.addStretch(1)
        row.addWidget(modules, 1)
        return host

    @staticmethod
    def _layout_gpu_rows(entry, visible_keys):
        """Reorganiza as linhas visíveis sem deixar buracos."""
        grid = entry.get("grid")
        if grid is None:
            return
        rows = entry.get("rows") or {}
        for row in rows.values():
            grid.removeWidget(row)
            row.setVisible(False)
        visible = set(visible_keys or ())
        ordenadas = (
            (0, ("temp", "hotspot", "vram_temp", "usage", "vram_usage",
                 "vram_shared", "vram_dedicated")),
            (1, ("vram_clock", "clock", "power")),
        )
        for column, keys in ordenadas:
            position = 0
            for key in keys:
                row = rows.get(key)
                if row is None or key not in visible:
                    continue
                grid.addWidget(row, position, column)
                row.setVisible(True)
                position += 1

    def _ensure_gpu_panels(self):
        """Um painel de sensores por GPU, mostrado sob o respetivo cartão."""
        while len(self.gpu_panels) < len(self.gpu_cards):
            panel = SensorExplorer(self)
            panel.set_compact(True)
            panel.set_category("gpu")
            panel.set_config(getattr(self, "_metric_config", None) or DEFAULT_CONFIG)
            panel.hide()
            self.gpu_panels.append(panel)

    def _update_gpu_panels(self, snapshot):
        if not self.gpu_panels:
            return
        focus = getattr(self, "_focus", "all")
        for index, panel in enumerate(self.gpu_panels):
            if index >= len(self.gpu_cards):
                panel.hide()
                continue
            entry = self.gpu_cards[index]
            name = str(entry.get("last_name") or "")
            if not name and index < len(getattr(self, "_current_gpus", [])):
                name = str(self._current_gpus[index].get("name") or "")
            panel.set_device_filter(name)
            panel.update_snapshot(snapshot)
            panel.setVisible(focus == "gpu" and bool(name)
                             and getattr(panel, "_matched", 0) > 0)

    def _build_memory(self):
        card = self.memory_card
        self.ram_usage = QtStatRow("", "Utilização de RAM", "A detetar…", 0, TEXT)
        card.body_layout.addWidget(self.ram_usage)
        self.ram_type_row = QtStatRow("", "Tipo de RAM", "—", None, TEXT)
        self.ram_type_row.hide()
        card.body_layout.addWidget(self.ram_type_row)
        self.ram_speed_row = QtStatRow("", "Velocidade da RAM", "—", None, TEXT)
        self.ram_speed_row.hide()
        card.body_layout.addWidget(self.ram_speed_row)
        self.dimm_rows = []
        for index in range(1, 9):
            row = QtStatRow("", f"DIMM {index}", "A detetar…", 0, TEXT)
            row.hide()
            card.body_layout.addWidget(row)
            self.dimm_rows.append(row)

    def _build_network(self):
        card = self.network_card
        self.network_adapter = QtWidgets.QLabel("—")
        self.network_adapter.setObjectName("secondaryLabel")
        self.network_adapter.setWordWrap(True)
        card.body_layout.addWidget(self.network_adapter)
        self.net_download = QtStatRow("", "Download", "—", None, TEXT)
        self.net_upload = QtStatRow("", "Upload", "—", None, TEXT)
        self.net_util = QtStatRow("", "Utilização da rede", "—", 0, TEXT)
        self.net_downloaded = QtStatRow("", "Dados recebidos", "—", None, TEXT)
        self.net_uploaded = QtStatRow("", "Dados enviados", "—", None, TEXT)
        for row in (self.net_download, self.net_upload, self.net_util,
                    self.net_downloaded, self.net_uploaded):
            card.body_layout.addWidget(row)

    def _build_disk(self):
        card = self.disk_card
        self.disk_usage = QtStatRow("", "Utilização do disco C:", "—", 0, TEXT)
        self.disk_free = QtStatRow("", "Espaço livre", "—", None, TEXT)
        self.disk_total = QtStatRow("", "Capacidade total", "—", None, TEXT)
        self.disk_temp = QtStatRow("", "Temperatura", "—", None, TEXT)
        self.disk_activity = QtStatRow("", "Atividade", "—", 0, TEXT)
        for row in (self.disk_usage, self.disk_free, self.disk_total,
                    self.disk_temp, self.disk_activity):
            card.body_layout.addWidget(row)

    def _build_disk_detail(self):
        host = QtWidgets.QFrame()
        host.setObjectName("sensorGroup")
        layout = QtWidgets.QVBoxLayout(host)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(6)
        self.disk_detail_title = QtWidgets.QLabel(
            tr(DEFAULT_CONFIG, "disk_volume_details_letter").format(letter="C"))
        self.disk_detail_title.setObjectName("sensorGroupTitle")
        layout.addWidget(self.disk_detail_title)
        self.disk_detail_used = QtStatRow("", "Espaço usado", "—", None, TEXT)
        self.disk_detail_free = QtStatRow("", "Espaço livre", "—", None, TEXT)
        self.disk_detail_total = QtStatRow("", "Capacidade total", "—", None, TEXT)
        self.disk_detail_temp = QtStatRow("", "Temperatura", "—", None, TEXT)
        self.disk_detail_activity = QtStatRow("", "Atividade", "—", 0, TEXT)
        self.disk_detail_life = QtStatRow("", "Vida restante", "—", None, TEXT)
        self.disk_detail_transfer = QtStatRow("", "Leitura / Escrita", "—", None, TEXT)
        self.disk_detail_life.hide()
        self.disk_detail_transfer.hide()
        for row in (self.disk_detail_used, self.disk_detail_free, self.disk_detail_total,
                    self.disk_detail_temp, self.disk_detail_activity,
                    self.disk_detail_life, self.disk_detail_transfer):
            layout.addWidget(row)
        return host

    def set_card_alpha(self, transparency, card_color=CARD, accent_color=ACCENT):
        alpha = round(255 * (1 - max(0, min(80, int(transparency))) / 100.0))
        color = QtGui.QColor(card_color)
        accent = QtGui.QColor(accent_color)
        if not color.isValid():
            color = QtGui.QColor(CARD_BG)
        if not accent.isValid():
            accent = QtGui.QColor(ACCENT)
        bottom = max(0, round(alpha * 0.82))
        border = f"rgba({accent.red()},{accent.green()},{accent.blue()},72)"
        hover = f"rgba({accent.red()},{accent.green()},{accent.blue()},150)"
        style = (
            f"QFrame#card {{ background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            f"stop:0 rgba({color.red()},{color.green()},{color.blue()},{alpha}), "
            f"stop:1 rgba({color.red()},{color.green()},{color.blue()},{bottom})); "
            f"border: 1px solid {border}; border-radius: {RADIUS}px; }}"
            f"QFrame#card:hover {{ border-color: {hover}; }}"
        )
        self._card_style = style
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            self._apply_card_style(card)

    def _apply_card_style(self, card):
        style = getattr(self, "_card_style", "")
        if style and card.styleSheet() != style:
            card.setStyleSheet(style)

    def apply_config(self, config):
        self._metric_config = config
        names = config.get("component_names", {})
        for row, key in ((self.pump_row, "pump"), (self.fan_row, "fan"),
                         (self.liquid_row, "liquid_temp"), (self.air_fan_row, "cpu_fan"),
                         (self.cpu_temp, "cpu_temp"), (self.cpu_power, "cpu_power"),
                         (self.cpu_usage, "cpu_usage_label"),
                         (self.ram_usage, "ram_usage_label"),
                         (self.ram_type_row, "ram_type_label"),
                         (self.ram_speed_row, "ram_speed_label"),
                         (self.net_download, "network_download"),
                         (self.net_upload, "network_upload"),
                         (self.net_util, "network_utilization"),
                         (self.net_downloaded, "network_downloaded"),
                         (self.net_uploaded, "network_uploaded"),
                         (self.disk_usage, "disk_c_usage"),
                         (self.disk_free, "disk_c_free"),
                         (self.disk_total, "disk_c_total"),
                         (self.disk_temp, "custom_disk_temp"),
                         (self.disk_activity, "custom_disk_activity"),
                         (self.disk_detail_used, "disk_c_used"),
                         (self.disk_detail_free, "disk_c_free"),
                         (self.disk_detail_total, "disk_c_total"),
                         (self.disk_detail_temp, "custom_disk_temp"),
                         (self.disk_detail_activity, "custom_disk_activity"),
                         (self.disk_detail_life, "custom_disk_life"),
                         (self.disk_detail_transfer, "custom_disk_transfer")):
            translated = tr(config, key)
            if row.name_label.text() != translated:
                row.name_label.setText(translated)
        gpu_translation_keys = {
            "temp": "gpu_temp", "hotspot": "gpu_hotspot", "usage": "gpu_usage",
            "vram_usage": "vram_usage", "vram_temp": "gpu_memory_temp", "vram_clock": "vram_clock",
            "power": "gpu_power", "clock": "gpu_clock",
            "vram_shared": "vram_shared_label", "vram_dedicated": "vram_dedicated_label",
        }
        for entry in getattr(self, "gpu_cards", []):
            for key, row in entry["rows"].items():
                translation_key = gpu_translation_keys[key]
                translated = tr(config, translation_key)
                if row.name_label.text() != translated:
                    row.name_label.setText(translated)
        if hasattr(self, "memory_title"):
            self.memory_title.setText(tr(config, "memory_details").upper())
            self.memory_modules_title.setText(tr(config, "memory_modules").upper())
            for key, (label, _value) in self.memory_values.items():
                label.setText(tr(config, key))
        if hasattr(self, "effect_grid"):
            self.effects_card.title_label.setText(tr(config, "effects_title"))
            self.effects_hint.setText(tr(config, "effects_hint"))
            self.effect_grid.set_config(config, config.get("led_colors", DEFAULT_CONFIG["led_colors"]))
            self.effect_grid.set_selected(str(config.get("led_mode", "spectrum-wave")))
            if getattr(self, "cooling_stack", None) is not None and self.cooling_stack.currentIndex() == 1:
                self._update_effect_detail()
        self.cooling_air_note.setText(tr(config, "air_cooling_note"))
        for label, key in zip(self.led_selector_labels,
                              ("lighting_mode", "lighting_zone", "lighting_speed", "lighting_direction")):
            translated = tr(config, key)
            if label.text() != translated:
                label.setText(translated)
        cooling = config.get("cooling", {}).get("name") or "NZXT Kraken"
        if not getattr(self, "_cooling_is_kraken", True):
            cooling = tr(config, "generic_cooling")
        for label, value in (
            (self.cooling_card.title_label, cooling),
            (self.cpu_card.title_label, names.get("cpu") or "CPU"),
            (self.memory_card.title_label, names.get("memory") or tr(config, "memory")),
            (self.network_card.title_label, tr(config, "network_title")),
            (self.disk_card.title_label, tr(config, "disk_c_title")),
        ):
            if label.text() != value:
                label.setText(value)
        self.disk_detail_title.setText(
            tr(config, "disk_volume_details_letter").format(letter="C"))
        self._refresh_storage_identities(config)
        self._refresh_custom_storage_details_text(config)
        for index, entry in enumerate(getattr(self, "gpu_cards", [])):
            detected = ""
            if index < len(getattr(self, "_current_gpus", [])):
                detected = str(self._current_gpus[index].get("name") or "")
            value = self._gpu_title(index, detected)
            if entry["card"].title_label.text() != value:
                entry["card"].title_label.setText(value)
        caption = tr(config, "preview_led_caption")
        if self.lighting_preview.preview_caption != caption:
            self.lighting_preview.preview_caption = caption
            self.lighting_preview.update()
        ui = config.get("ui", {})
        old_layout = getattr(self, "layout_mode", None)
        self.layout_mode = ui.get("layout", "2x2")
        hidden_signature = tuple(sorted(str(value) for value in (ui.get("hidden_cards") or [])))
        layout_changed = old_layout != self.layout_mode
        hidden_changed = getattr(self, "_hidden_cards_signature", None) != hidden_signature
        self._hidden_cards_signature = hidden_signature
        collapsed_map = ui.get("collapsed", {}) or {}
        in_overview = getattr(self, "_focus", "all") == "all"
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            if getattr(card, "_missing", False):
                continue
            card._collapsed = bool(collapsed_map.get(card.key, False))
            if in_overview:
                card.apply_collapse_visual(card._collapsed)
            else:
                card.set_focused_display(True)
        # The metric configuration controls the expanded body and compact summary independently.
        for row, card_key, metric_key in (
            (self.pump_row, "cooling", "pump"), (self.fan_row, "cooling", "fan"),
            (self.liquid_row, "cooling", "liquid"), (self.air_fan_row, "cooling", "cpu_fan"),
            (self.cpu_temp, "cpu", "temp"), (self.cpu_power, "cpu", "power"),
            (self.ram_usage, "memory", "ram_usage"),
        ):
            row.setVisible(metric_is_visible(config, card_key, "expanded", metric_key))
        self.core_summary.setVisible(metric_is_visible(config, "cpu", "expanded", "core_summary"))
        core_entries_visible = metric_is_visible(config, "cpu", "expanded", "core_entries")
        displayed_core_count = max(0, int(getattr(self, "_displayed_core_count", 0)))
        for index, row in enumerate(self.core_rows):
            cell = row[3]
            # Never show a core cell unless it has a reading and has been
            # inserted into the CPU card's layout by _layout_core_rows().
            cell.setVisible(index < displayed_core_count and core_entries_visible)
        for entry in getattr(self, "gpu_cards", []):
            supported = entry.get("supported")
            for key, row in entry["rows"].items():
                visible = metric_is_visible(config, "gpu", "expanded", key)
                if supported is not None:
                    visible = visible and key in supported
                row.setVisible(visible)
        module_count = int(getattr(self, "_memory_module_count", 0))
        for index, row in enumerate(self.dimm_rows):
            row.setVisible(index < module_count
                           and metric_is_visible(config, "memory", "expanded", "dimm_temps"))
        background = config.get("background", {})
        old_wallpaper = (self.background_opacity, self.background_preset)
        self.background_opacity = max(0, min(100, int(background.get("background_opacity", 80))))
        self.background_preset = background.get("preset", "dark_tech")
        self.set_background_image(background.get("path", "") if background.get("mode") == "custom" else "")
        theme = config.get("theme", {})
        accent_color = theme.get("accent", ACCENT)
        UsageBar.default_color = QtGui.QColor(accent_color)
        for row in self.core_rows:
            for bar in (row[2], row[5], row[6]):
                bar.update()
        self.set_card_alpha(background.get("card_transparency", 70), theme.get("card_bg", CARD), accent_color)
        if old_wallpaper != (self.background_opacity, self.background_preset):
            self.invalidate_background()
        self.cpu_spark._color = QtGui.QColor(accent_color)
        self.liquid_spark._color = QtGui.QColor(accent_color)
        spark_tip = tr(config, "sparkline_tooltip")
        sparks = [getattr(self, "cpu_spark", None), getattr(self, "liquid_spark", None)]
        for spark in sparks:
            if spark is not None and spark.toolTip() != spark_tip:
                spark.setToolTip(spark_tip)
        if hasattr(self, "_edit_banner"):
            self._style_edit_banner(config)
            self._edit_banner.setText(tr(config, "edit_layout_hint"))
            self._position_edit_banner()
        self._apply_focus_visibility()
        self._apply_cooling_visibility(getattr(self, "_cooling_is_kraken", True))
        if layout_changed or hidden_changed:
            self._place_cards()
        try:
            self._sync_custom_cards(config)
        except Exception as exc:
            _write_runtime_log("Sincronizar cards personalizados", exc)
        if hasattr(self, "sensor_panel"):
            self.sensor_panel.set_config(config)
        for panel_name in ("network_panel", "storage_panel"):
            panel = getattr(self, panel_name, None)
            if panel is not None:
                panel.set_config(config)
        for panel in getattr(self, "gpu_panels", []):
            panel.set_config(config)
        for entry in getattr(self, "custom_cards", []):
            entry["panel"].set_config(config)
        self.apply_fonts(config)

    def apply_collapsed_state(self, config):
        """Aplica apenas o estado minimizado/expandido sem recriar layout."""
        collapsed_map = ((config or {}).get("ui", {}) or {}).get("collapsed", {}) or {}
        in_overview = getattr(self, "_focus", "all") == "all"
        for card in list(self.cards) + [entry["card"] for entry in self.custom_cards]:
            if getattr(card, "_missing", False):
                continue
            collapsed = bool(collapsed_map.get(card.key, False))
            if in_overview:
                if card._collapsed != collapsed:
                    card.set_collapsed(collapsed, notify=False)
                else:
                    card.apply_collapse_visual(collapsed)
            else:
                # Guarda o estado para a Visão geral, mas mantém o card expandido na aba.
                card._collapsed = collapsed
                card.set_focused_display(True)
        if in_overview:
            self._reflow_masonry_columns_local()
            self._sync_content_min_height()

    def _gpu_title(self, index, detected_name=""):
        config = getattr(self, "_metric_config", None) or {}
        names = config.get("component_names", {}) or {}
        gpus = names.get("gpus") if isinstance(names.get("gpus"), dict) else {}
        custom = str(gpus.get(str(index + 1)) or "").strip()
        if not custom and index == 0:
            custom = str(names.get("gpu") or "").strip()
        if custom:
            return custom
        detected = str(detected_name or "").strip()
        return detected or f"GPU {index + 1}"

    def apply_fonts(self, config):
        try:
            fonts = _merge_card_fonts(config.get("ui", {}).get("card_fonts", {}))
        except Exception:
            fonts = {}
        scale = max(25, min(125, int(config.get("ui", {}).get("scale", 100)))) / 100.0
        theme = config.get("theme", {})
        signature = repr((fonts, scale, theme))
        if signature == getattr(self, "_font_signature", None):
            return
        self._font_signature = signature

        def apply_font(widget, size, *, bold=False, family=UI_TEXT_FONT, color=None):
            points = max(8, round((int(size) + 1) * scale * UI_FONT_BOOST))
            font = QtGui.QFont(family, points)
            font.setBold(bold)
            widget.setFont(font)
            style = f"font-size: {points}px;"
            if bold:
                style += " font-weight: 700;"
            if color:
                style += f" color: {color};"
            if widget.styleSheet() != style:
                widget.setStyleSheet(style)

        groups = {
            "cooling": [self.pump_row, self.fan_row, self.liquid_row, self.air_fan_row],
            "cpu": [self.cpu_temp, self.cpu_power],
            "memory": [self.ram_usage, self.ram_type_row, self.ram_speed_row,
                       *self.dimm_rows],
        }
        for key, card in (("cooling", self.cooling_card), ("cpu", self.cpu_card),
                          ("memory", self.memory_card)):
            values = fonts.get(key, {})
            apply_font(card.title_label, values.get("title", 14) + 3, bold=True,
                       family=UI_DISPLAY_FONT, color=theme.get("text", TEXT))
            for row in groups.get(key, []):
                apply_font(row.name_label, values.get("label", 11))
                apply_font(row.value_label, values.get("value", 12), bold=True,
                           family=UI_DISPLAY_FONT, color=row._value_color)
        for index, entry in enumerate(getattr(self, "gpu_cards", [])):
            font_key = "gpu" if index == 0 else f"gpu{index + 1}"
            values = fonts.get(font_key, fonts.get("gpu", {}))
            apply_font(entry["card"].title_label, values.get("title", 14) + 3, bold=True,
                       family=UI_DISPLAY_FONT, color=theme.get("text", TEXT))
            for row in entry["values"]:
                apply_font(row.name_label, values.get("label", 11))
                apply_font(row.value_label, values.get("value", 12), bold=True,
                           family=UI_DISPLAY_FONT, color=row._value_color)
        memory_fonts = fonts.get("memory", {})
        for row in (self.ram_type_row, self.ram_speed_row):
            apply_font(row.name_label, memory_fonts.get("label", 11))
            apply_font(row.value_label, memory_fonts.get("label", 11), bold=False,
                       family=UI_TEXT_FONT, color=theme.get("text", TEXT))
        for card_key, card, rows in (
            ("network", self.network_card,
             (self.net_download, self.net_upload, self.net_util,
              self.net_downloaded, self.net_uploaded)),
            ("disk_c", self.disk_card,
             (self.disk_usage, self.disk_free, self.disk_total,
              self.disk_temp, self.disk_activity,
              self.disk_detail_used, self.disk_detail_free, self.disk_detail_total,
              self.disk_detail_temp, self.disk_detail_activity,
              self.disk_detail_life, self.disk_detail_transfer)),
        ):
            values = fonts.get(card_key, {})
            apply_font(card.title_label, values.get("title", 14) + 3, bold=True,
                       family=UI_DISPLAY_FONT, color=theme.get("text", TEXT))
            for row in rows:
                apply_font(row.name_label, values.get("label", 11))
                apply_font(row.value_label, values.get("value", 12), bold=True,
                           family=UI_DISPLAY_FONT, color=row._value_color)
        for entry in getattr(self, "custom_cards", []):
            card = entry.get("card")
            if card is None:
                continue
            font_key = "disk_c" if entry.get("category") == "storage" else "custom"
            values = fonts.get(font_key, {})
            apply_font(card.title_label, values.get("title", 14) + 3, bold=True,
                       family=UI_DISPLAY_FONT, color=theme.get("text", TEXT))
            custom_rows = list((entry.get("summary_rows") or {}).values())
            custom_rows += list((entry.get("detail_rows") or {}).values())
            for row in custom_rows:
                apply_font(row.name_label, values.get("label", 11))
                apply_font(row.value_label, values.get("value", 12), bold=True,
                           family=UI_DISPLAY_FONT, color=row._value_color)
        apply_font(self.network_adapter, 9, color=theme.get("muted", MUTED))
        cpu_fonts = fonts.get("cpu", {})
        apply_font(self.core_summary, cpu_fonts.get("summary", 7) + 3,
                   color=theme.get("muted", MUTED))
        for row in self.core_rows:
            name, freq = row[0], row[1]
            apply_font(name, cpu_fonts.get("core_label", 9), bold=True,
                       color=theme.get("good", GOOD))
            apply_font(freq, cpu_fonts.get("core_clock", 10), family=UI_MONO_FONT)
        cooling_fonts = fonts.get("cooling", {})
        for label in self.led_selector_labels:
            apply_font(label, cooling_fonts.get("selector_label", 9),
                       color=theme.get("muted", MUTED))
        for selector in self.led_selectors:
            apply_font(selector, cooling_fonts.get("selector", 9))
        for selector in (self.pump_mode, self.fan_mode):
            apply_font(selector, cooling_fonts.get("selector", 9))
        apply_font(self.colors_button, cooling_fonts.get("button", 9))
        self.lighting_preview.preview_font_px = 7
        self.lighting_preview.update()

    @staticmethod
    def _set_row_value(row, text, color, tooltip=""):
        """Atualiza o valor e mantem o tooltip coerente com a disponibilidade."""
        row.set_value(text, color)
        if row.toolTip() != tooltip:
            row.setToolTip(tooltip)
        label = getattr(row, "value_label", None)
        if label is not None and label.toolTip() != tooltip:
            label.setToolTip(tooltip)

    def _sticky(self, key, value, max_age=20.0):
        """Mantém o último valor válido durante max_age segundos."""
        now = time.monotonic()
        if value is not None:
            self._last_valid[key] = (value, now)
            return value
        cached = self._last_valid.get(key)
        if cached is not None and (now - cached[1]) <= max_age:
            return cached[0]
        return None

    def apply_readings(self, data):
        thresholds = data.get("config", {}).get("thresholds", {})
        config = data.get("config", {})
        temperature_unit = _temperature_unit(config)
        accent = config.get("theme", {}).get("accent", ACCENT)
        accent_2 = accent

        def _limits(warn, crit):
            if isinstance(warn, str):
                warn = thresholds.get(warn, 75)
            if isinstance(crit, str):
                crit = thresholds.get(crit, 90)
            return warn, crit

        def color_for(value, warn, crit):
            """Texto: neutro no normal, âmbar/vermelho só em alerta."""
            if value is None:
                return MUTED
            warn, crit = _limits(warn, crit)
            return "#f44336" if value >= crit else "#ffb300" if value >= warn else accent

        def alert_for(value, warn, crit):
            """Barras/sparklines: ciano no normal, âmbar/vermelho em alerta."""
            if value is None:
                return MUTED
            warn, crit = _limits(warn, crit)
            return "#f44336" if value >= crit else "#ffb300" if value >= warn else accent_2

        cpu = self._sticky("cpu_temp", data.get("cpu_temp"))
        self._set_row_value(
            self.cpu_temp,
            "N/D" if cpu is None else _format_temperature(cpu, config),
            color_for(cpu, "cpu_warn", "cpu_crit"),
            "" if cpu is not None else tr(config, "unavailable_msr"),
        )
        self.cpu_temp.set_progress(None if cpu is None else min(100, cpu / 90 * 100),
                                   alert_for(cpu, "cpu_warn", "cpu_crit"))
        power = self._sticky("cpu_power", data.get("cpu_power"))
        self._set_row_value(
            self.cpu_power,
            "N/D" if power is None else f"{power:.1f} W",
            accent,
            "" if power is not None else tr(config, "unavailable_msr"),
        )
        usage_values = [float(value) for value in (data.get("core_usage") or {}).values()
                        if value is not None]
        cpu_usage = (sum(usage_values) / len(usage_values)) if usage_values else None
        cpu_usage = self._sticky("cpu_usage", cpu_usage)
        self._set_row_value(
            self.cpu_usage,
            "N/D" if cpu_usage is None else f"{cpu_usage:.0f}%",
            color_for(cpu_usage, "gpu_usage_warn", "gpu_usage_crit"),
            "" if cpu_usage is not None else tr(config, "unavailable_reading"),
        )
        if cpu_usage is not None:
            self.cpu_spark.push(cpu_usage)
        core_summary = data.get("core_summary") or tr(config, "waiting_cpu_sensors")
        if cpu is None and power is None and not _pawnio_available():
            core_summary = tr(config, "pawnio_missing")
            self.cpu_card.setToolTip(tr(config, "pawnio_missing_tip"))
        elif self.cpu_card.toolTip():
            self.cpu_card.setToolTip("")
        if self.core_summary.text() != core_summary:
            self.core_summary.setText(core_summary)
        entries = data.get("core_entries") or []
        if entries:
            self._sticky("core_entries", entries)
        else:
            # Mantém os últimos núcleos durante uma falha transitória.
            entries = self._sticky("core_entries", None) or []
        core_count = min(len(entries), len(self.core_rows))
        if core_count != self._displayed_core_count:
            self._layout_core_rows(core_count)
            self._displayed_core_count = core_count
        for index, row in enumerate(self.core_rows):
            name, freq, bar, cell = row[0], row[1], row[2], row[3]
            thread_wrap = row[4] if len(row) > 4 else None
            tbar0 = row[5] if len(row) > 5 else None
            tbar1 = row[6] if len(row) > 6 else None
            if index < len(entries):
                item = entries[index]
                label = str(item.get("label", item.get("key", f"Core {index}")))
                if name.text() != label:
                    name.setText(label)
                u, f = item.get("usage"), item.get("freq")
                freq_text = "-- MHz" if f is None else f"{f:.0f} MHz"
                if freq.text() != freq_text:
                    freq.setText(freq_text)
                threads = item.get("threads") if isinstance(item, dict) else None
                if threads and len(threads) >= 2 and thread_wrap is not None and tbar0 is not None and tbar1 is not None:
                    bar.hide()
                    thread_wrap.show()
                    vals = [max(0.0, min(100.0, float(v))) for v in threads[:2]]
                    for tb, tv in ((tbar0, vals[0]), (tbar1, vals[1])):
                        iv = int(tv)
                        if tb.value() != iv:
                            tb.setValue(iv)
                        txt = f"{tv:.0f}%"
                        if tb.format() != txt:
                            tb.setFormat(txt)
                else:
                    if thread_wrap is not None:
                        thread_wrap.hide()
                    bar.show()
                    bar_value = 0 if u is None else max(0, min(100, int(float(u))))
                    if bar.value() != bar_value:
                        bar.setValue(bar_value)
                    bar_text = "--" if u is None else "%p%"
                    if bar.format() != bar_text:
                        bar.setFormat(bar_text)
                cell.setVisible(metric_is_visible(config, "cpu", "expanded", "core_entries"))
            else:
                if thread_wrap is not None:
                    thread_wrap.hide()
                bar.show()
                if not cell.isHidden():
                    cell.hide()

        cooling = data.get("kraken") or {}
        self._set_cooling_mode(
            data.get("cooling_mode") == "kraken" if data.get("cooling_mode")
            else bool(cooling))
        self._set_row_value(
            self.pump_row,
            "N/D" if cooling.get("pump") is None else f"{cooling['pump']:.0f} RPM",
            accent,
            "" if cooling.get("pump") is not None else tr(config, "unavailable_reading"),
        )
        self._set_row_value(
            self.fan_row,
            "N/D" if cooling.get("fan") is None else f"{cooling['fan']:.0f} RPM",
            accent,
            "" if cooling.get("fan") is not None else tr(config, "unavailable_reading"),
        )
        pump_pct = cooling.get("pump_duty")
        if pump_pct is None and cooling.get("pump") is not None:
            pump_pct = cooling["pump"] / max(1, int(data.get("config", {}).get("pump_max_rpm", 3200))) * 100
        fan_pct = cooling.get("fan_duty")
        if fan_pct is None and cooling.get("fan") is not None:
            fan_pct = cooling["fan"] / max(1, int(data.get("config", {}).get("fan_max_rpm", 2000))) * 100
        self.pump_row.set_progress(pump_pct, accent_2)
        self.fan_row.set_progress(fan_pct, accent_2)
        liquid = cooling.get("liquid")
        liquid_crit = thresholds.get("liquid_crit", 42)
        try:
            liquid_crit = max(1.0, float(liquid_crit))
        except (TypeError, ValueError):
            liquid_crit = 42.0
        self._set_row_value(
            self.liquid_row,
            "N/D" if liquid is None else _format_temperature(liquid, config),
            color_for(liquid, "liquid_warn", "liquid_crit"),
            "" if liquid is not None else tr(config, "unavailable_reading"),
        )
        # liquidctl reports coolant temperature in Celsius; thresholds are also
        # persisted in Celsius, regardless of the display unit selected by user.
        self.liquid_row.set_progress(
            None if liquid is None else min(100, max(0, float(liquid) / liquid_crit * 100)),
            alert_for(liquid, "liquid_warn", "liquid_crit"))
        if liquid is not None:
            self.liquid_spark.push(liquid, alert_for(liquid, "liquid_warn", "liquid_crit"))
        air_fan = data.get("cpu_fan_rpm")
        self._set_row_value(
            self.air_fan_row,
            "N/D" if air_fan is None else f"{air_fan:.0f} RPM",
            accent,
            "" if air_fan is not None else tr(config, "unavailable_reading"),
        )

        gpu = data.get("gpu") or {}
        incoming = []
        for item in data.get("gpus") or []:
            values = item.get("values") or {}
            if values:
                incoming.append({
                    "device_id": str(item.get("device_id") or ""),
                    "name": str(item.get("name") or ""),
                    "values": values,
                })
        hidden_gpus = {str(value) for value in
                       ((config.get("ui", {}) or {}).get("hidden_gpus") or [])}
        if hidden_gpus:
            incoming = [item for item in incoming if item["device_id"] not in hidden_gpus]
        if not incoming and gpu and not hidden_gpus:
            # "vram_total_gb" is always present (possibly None), so only a
            # real metric counts as a live reading here.
            meaningful = {key: value for key, value in gpu.items()
                          if key not in ("vram_unit", "vram_total_gb") and value is not None}
            if meaningful:
                incoming.append({"device_id": "",
                                 "name": data.get("gpu_name") or "GPU", "values": gpu})
        if not incoming and not self.gpu_cards:
            incoming.append({"device_id": "", "name": data.get("gpu_name") or "GPU",
                             "values": {}})

        # Keep each physical GPU in its own card slot (matched by device id),
        # so disabling one GPU leaves its card in place instead of shifting
        # the remaining GPUs into other cards.
        assigned = {}
        by_device = {}
        for index, entry in enumerate(self.gpu_cards):
            device_id = str(entry.get("device_id") or "")
            if device_id:
                by_device[device_id] = index
        pending = []
        for item in incoming:
            device_id = item["device_id"]
            slot = by_device.get(device_id) if device_id else None
            if slot is not None and slot not in assigned:
                assigned[slot] = item
            else:
                pending.append(item)
        for item in pending:
            slot = next((i for i in range(len(self.gpu_cards)) if i not in assigned), None)
            if slot is None:
                if len(self.gpu_cards) >= 4:
                    continue
                slot = len(self.gpu_cards)
            assigned[slot] = item

        previous_card_count = len(self.gpu_cards)
        total_slots = max(1, previous_card_count, (max(assigned) + 1) if assigned else 1)
        total_slots = min(4, total_slots)
        self._ensure_gpu_cards(total_slots)
        cards_created = len(self.gpu_cards) != previous_card_count
        if cards_created:
            # A card created at runtime must receive the current style, fonts
            # and metric visibility without waiting for the next config change.
            self._font_signature = None
            self.apply_config(config)
            self._place_cards()

        # Live GPUs reset their slot. Missing ones are collapsed permanently
        # (with a warning) after a few consecutive misses, so a single bad
        # poll does not collapse a healthy card.
        for slot, item in assigned.items():
            entry = self.gpu_cards[slot]
            was_missing = bool(entry.get("missing"))
            entry["device_id"] = item["device_id"]
            entry["last_name"] = item["name"]
            entry["miss_cycles"] = 0
            entry["missing"] = False
            card = entry["card"]
            card._missing = False
            card.minimize_button.setEnabled(True)
            if was_missing:
                collapsed = bool((config.get("ui", {}) or {}).get("collapsed", {}).get(card.key, False))
                card.set_collapsed(collapsed)
        for slot, entry in enumerate(self.gpu_cards):
            if slot in assigned:
                entry["card"]._hidden_by_user = False
                continue
            if str(entry.get("device_id") or "") in hidden_gpus:
                entry["card"]._hidden_by_user = True
                entry["card"].setVisible(False)
                entry["miss_cycles"] = 0
                entry["missing"] = False
                continue
            entry["miss_cycles"] = int(entry.get("miss_cycles", 0)) + 1
            if entry["miss_cycles"] < 3:
                continue
            if not entry.get("missing"):
                entry["missing"] = True
                for row in entry["rows"].values():
                    self._set_row_value(
                        row, "N/D", MUTED, tr(config, "unavailable_reading"))
                    row.set_progress(None)
            card = entry["card"]
            card._missing = True
            card.set_collapsed(True)
            card.minimize_button.setEnabled(False)
            card.set_summary(tr(config, "gpu_not_detected"))

        slot_data = []
        for slot, entry in enumerate(self.gpu_cards):
            if slot in assigned:
                item = assigned[slot]
                slot_data.append({"name": item["name"], "values": item["values"],
                                  "device_id": item["device_id"], "missing": False})
            else:
                slot_data.append({"name": entry.get("last_name") or f"GPU {slot + 1}",
                                  "values": {}, "device_id": str(entry.get("device_id") or ""),
                                  "missing": bool(entry.get("missing"))})
        self._current_gpus = slot_data
        self._ensure_gpu_panels()
        self._update_gpu_panels(data.get("sensor_snapshot"))
        temp_suffix = "°F" if temperature_unit == "fahrenheit" else "°C"
        units = {"temp": temp_suffix, "vram_usage": "GB", "hotspot": temp_suffix,
                 "vram_temp": temp_suffix, "vram_clock": "MHz", "usage": "%", "power": "W",
                 "clock": "MHz", "vram_shared": "GB", "vram_dedicated": "GB"}
        metric_thresholds = {
            "temp": ("gpu_warn", "gpu_crit"),
            "hotspot": ("hotspot_warn", "hotspot_crit"),
            "vram_temp": ("vram_warn", "vram_crit"),
            "usage": ("gpu_usage_warn", "gpu_usage_crit"),
            "vram_usage": ("vram_usage_warn", "vram_usage_crit"),
        }
        for gpu_index, entry in enumerate(self.gpu_cards):
            if gpu_index not in assigned:
                continue
            gpu_data = assigned[gpu_index]["values"]
            entry["polls"] = int(entry.get("polls", 0)) + 1
            seen = entry.setdefault("seen", set())
            for key in entry["rows"]:
                if gpu_data.get(key) is not None:
                    seen.add(key)
            if entry["polls"] >= 3 and seen:
                supported = set(seen)
            else:
                supported = {key for key in entry["rows"] if key != "vram_temp"}
            if supported != entry.get("supported"):
                entry["supported"] = supported
                self._layout_gpu_rows(entry, supported)
            gpu_name = self._gpu_title(gpu_index, assigned[gpu_index]["name"])
            if entry["card"].title_label.text() != gpu_name:
                entry["card"].title_label.setText(gpu_name)
            for key, row in entry["rows"].items():
                if key not in entry.get("supported", entry["rows"]):
                    continue
                unit = units[key]
                value = gpu_data.get(key)
                if value is None:
                    if key == "vram_temp":
                        # Esta GPU (RX 6650 XT) não expõe sensor de VRAM; não
                        # vale a pena mostrar uma linha permanente "N/A".
                        row.setVisible(False)
                        continue
                    self._set_row_value(
                        row, "N/D", MUTED, tr(config, "unavailable_reading"))
                    row.set_progress(None)
                    if key == "vram_usage" and row.progress is not None:
                        row.progress.hide()
                    continue
                if key == "vram_temp":
                    row.setVisible(metric_is_visible(config, "gpu", "expanded", key))
                display_value = value
                progress_value = value if key == "usage" else None
                threshold_value = value
                if key == "vram_usage":
                    vram_unit = str(gpu_data.get("vram_unit") or "GB").lower()
                    if "%" in vram_unit:
                        progress_value = value
                        threshold_value = value
                        display_value = f"{value:.0f}%"
                    else:
                        used_mb = value if "mb" in vram_unit else value * 1024
                        total_gb = gpu_data.get("vram_total_gb")
                        total_mb = total_gb * 1024 if total_gb else None
                        if total_mb:
                            progress_value = min(100, used_mb / total_mb * 100)
                            threshold_value = progress_value
                            display_value = (f"{_format_memory_mb(used_mb)} / "
                                             f"{_format_memory_mb(total_mb)}  "
                                             f"({progress_value:.0f}%)")
                        else:
                            display_value = _format_memory_mb(used_mb)
                            threshold_value = None
                if key in ("vram_shared", "vram_dedicated"):
                    total_gb = gpu_data.get(f"{key}_total_gb")
                    used_mb = value
                    total_mb = total_gb * 1024 if total_gb else None
                    if total_mb:
                        progress_value = min(100, used_mb / total_mb * 100)
                        threshold_value = progress_value
                        display_value = (f"{_format_memory_mb(used_mb)} / "
                                         f"{_format_memory_mb(total_mb)}  "
                                         f"({progress_value:.0f}%)")
                    else:
                        display_value = _format_memory_mb(used_mb)
                        threshold_value = None
                threshold_keys = metric_thresholds.get(key)
                if threshold_keys and threshold_value is not None:
                    value_color = color_for(threshold_value, *threshold_keys)
                else:
                    value_color = accent
                if key in ("vram_usage", "vram_shared", "vram_dedicated"):
                    value_text = display_value
                elif key in ("temp", "hotspot", "vram_temp"):
                    value_text = _format_temperature(value, config)
                elif key == "power":
                    value_text = f"{value:.1f} {unit}"
                else:
                    value_text = f"{value:.0f} {unit}"
                self._set_row_value(row, value_text, value_color)
                row.set_progress(
                    progress_value,
                    alert_for(threshold_value, *threshold_keys) if threshold_keys and threshold_value is not None
                    else accent_2)
                if key == "vram_usage" and row.progress is not None:
                    row.progress.setVisible(progress_value is not None)


        used = self._sticky("ram_used", data.get("ram_used_gb"))
        total = self._sticky("ram_total", data.get("ram_total_gb"))
        pct = self._sticky("ram_pct", data.get("ram_usage_pct"))
        ram_text = "N/D" if pct is None else (f"{used:.1f} / {total:.1f} GB  ({pct:.0f}%)" if used is not None and total is not None else f"{pct:.0f}%")
        self._set_row_value(
            self.ram_usage,
            ram_text,
            color_for(pct, "ram_usage_warn", "ram_usage_crit"),
            "" if pct is not None else tr(config, "unavailable_reading"),
        )
        self.ram_usage.set_progress(pct, alert_for(pct, "ram_usage_warn", "ram_usage_crit"))
        if hasattr(self, "sensor_panel"):
            snapshot = data.get("sensor_snapshot")
            self._last_snapshot = snapshot
            self.sensor_panel.update_snapshot(snapshot)
            if getattr(self, "network_panel", None) is not None:
                self.network_panel.update_snapshot(snapshot)
            if getattr(self, "storage_panel", None) is not None:
                self.storage_panel.update_snapshot(snapshot)
            for entry in self.custom_cards:
                entry["panel"].update_snapshot(snapshot)
                self._update_custom_card_summary(entry, snapshot)
            self._refresh_custom_card_categories()
            self._sync_content_min_height()
        dimms = data.get("ram_temps") or []
        modules = data.get("memory_modules") or []
        self._memory_module_count = len(modules) or len(dimms)
        dimm_names = data.get("config", {}).get("component_names", {}).get("dimms", {})
        if hasattr(self, "memory_panel"):
            self.memory_values["memory_total"][1].setText(
                "—" if total is None else f"{total:.1f} GB")
            self.memory_values["memory_used"][1].setText(
                "—" if used is None else f"{used:.1f} GB")
            free = None if used is None or total is None else max(0.0, total - used)
            self.memory_values["memory_free"][1].setText(
                "—" if free is None else f"{free:.1f} GB")
            if modules:
                tipos = sorted({str(item.get("type") or "") for item in modules
                                if item.get("type")})
                velocidades = [int(item.get("speed") or 0) for item in modules
                               if item.get("speed")]
                texto_tipo = "-".join(tipos) if tipos else "—"
                if velocidades:
                    texto_tipo += f"-{max(velocidades)}"
                self.memory_values["memory_type"][1].setText(texto_tipo)
                for index, (name_label, temp_label, capacity_label) in enumerate(self.memory_module_rows):
                    if index >= len(modules):
                        for widget in (name_label, temp_label, capacity_label):
                            widget.hide()
                        continue
                    module = modules[index]
                    dimm_label = (dimm_names.get(str(index + 1))
                                  or str(module.get("locator") or f"DIMM {index + 1}"))
                    name_label.setText(dimm_label)
                    temperature_value = dimms[index][1] if index < len(dimms) else None
                    if temperature_value is None:
                        temp_label.setText("—")
                        temp_label.setStyleSheet("")
                        temp_label.setProperty("valueColor", "")
                    else:
                        temp_label.setText(_format_temperature(temperature_value, config))
                        temp_color = color_for(temperature_value, "ram_warn", "ram_crit")
                        if temp_label.property("valueColor") != temp_color:
                            temp_label.setStyleSheet(f"color: {temp_color};")
                            temp_label.setProperty("valueColor", temp_color)
                    capacity = module.get("capacity_gb")
                    capacity_label.setText("" if capacity is None else f"{capacity:.0f} GB")
                    for widget in (name_label, temp_label, capacity_label):
                        widget.show()
            else:
                self.memory_values["memory_type"][1].setText("—")
                per_module = (total / len(dimms)) if dimms and total else None
                for index, (name_label, temp_label, capacity_label) in enumerate(self.memory_module_rows):
                    if index < len(dimms):
                        _sensor_name, value = dimms[index]
                        dimm_label = dimm_names.get(str(index + 1)) or f"DIMM {index + 1}"
                        name_label.setText(dimm_label)
                        temp_label.setText(_format_temperature(value, config))
                        temp_color = color_for(value, "ram_warn", "ram_crit")
                        if temp_label.property("valueColor") != temp_color:
                            temp_label.setStyleSheet(f"color: {temp_color};")
                            temp_label.setProperty("valueColor", temp_color)
                        capacity_label.setText("" if per_module is None else f"{per_module:.0f} GB")
                        for widget in (name_label, temp_label, capacity_label):
                            widget.show()
                    else:
                        for widget in (name_label, temp_label, capacity_label):
                            widget.hide()
        if modules:
            tipos = sorted({str(item.get("type") or "") for item in modules
                            if item.get("type")})
            velocidades = [int(item.get("speed") or 0) for item in modules
                           if item.get("speed")]
            texto_tipo = " / ".join(tipos) if tipos else "—"
            texto_velocidade = f"{max(velocidades)} MT/s" if velocidades else "—"
            for row, texto in ((self.ram_type_row, texto_tipo),
                               (self.ram_speed_row, texto_velocidade)):
                if row.value_label.text() != texto:
                    row.set_value(texto, TEXT)
                row.setToolTip(tr(config, "ram_modules_count").format(count=len(modules)))
                row.setVisible(True)
        else:
            self.ram_type_row.setVisible(False)
            self.ram_speed_row.setVisible(False)

        for index, row in enumerate(self.dimm_rows):
            module = modules[index] if modules and index < len(modules) else None
            if module is not None:
                dimm_label = (dimm_names.get(str(index + 1))
                              or str(module.get("locator") or f"DIMM {index + 1}"))
                if row.name_label.text() != dimm_label:
                    row.name_label.setText(dimm_label)
                capacity = module.get("capacity_gb")
                temperature_value = dimms[index][1] if index < len(dimms) else None
                parts = []
                if capacity is not None:
                    parts.append(f"{capacity:.0f} GB")
                if temperature_value is not None:
                    parts.append(_format_temperature(temperature_value, config))
                row.set_value(" · ".join(parts) or "—", TEXT)
                row.set_progress(None)
                if getattr(row, "progress", None) is not None:
                    row.progress.setVisible(False)
                detalhes = " · ".join(
                    str(module.get(key) or "") for key in
                    ("type", "speed", "form_factor", "manufacturer", "part")
                    if module.get(key))
                if row.toolTip() != detalhes:
                    row.setToolTip(detalhes)
                row.setVisible(metric_is_visible(config, "memory", "expanded", "dimm_temps"))
            elif index < len(dimms):
                _sensor_name, value = dimms[index]
                dimm_label = dimm_names.get(str(index + 1)) or f"DIMM {index + 1}"
                if row.name_label.text() != dimm_label:
                    row.name_label.setText(dimm_label)
                row.set_value(_format_temperature(value, config), color_for(value, "ram_warn", "ram_crit"))
                row.set_progress(min(100, value / 100 * 100),
                                 alert_for(value, "ram_warn", "ram_crit"))
                if getattr(row, "progress", None) is not None:
                    row.progress.setVisible(True)
                row.setVisible(metric_is_visible(config, "memory", "expanded", "dimm_temps"))
            else:
                row.hide()

        is_kraken = data.get("cooling_mode") == "kraken"
        for row, metric in ((self.pump_row, "pump"), (self.fan_row, "fan"), (self.liquid_row, "liquid")):
            row.setVisible(is_kraken and metric_is_visible(config, "cooling", "expanded", metric))
        for widget in (self.lighting_controls_widget, self.lighting_preview_widget):
            widget.setVisible(is_kraken)
        self.air_fan_row.setVisible((not is_kraken) and metric_is_visible(config, "cooling", "expanded", "cpu_fan"))
        for label, value in (
            (self.cooling_card.title_label, data.get("cooling_name") or ("NZXT Kraken" if is_kraken else "Refrigeração")),
            (self.cpu_card.title_label, data.get("cpu_name") or "CPU"),
        ):
            if label.text() != value:
                label.setText(value)
        self._update_network_card(data.get("network") or {}, config)
        self._update_disk_card(data.get("disk_c") or {}, config, data.get("sensor_snapshot"))
        self._update_collapsed_summaries(data)
        self.status_message = data.get("status") or "A detetar sensores…"

    @staticmethod
    def _network_color(value, accent):
        return accent if value is not None else MUTED

    def _update_network_card(self, network, config):
        accent = (config.get("theme", {}) or {}).get("accent", ACCENT)
        unavailable = tr(config, "unavailable_reading")
        if not isinstance(network, dict) or not network:
            self.network_adapter.setText(tr(config, "network_unavailable"))
            for row in (self.net_download, self.net_upload, self.net_util,
                        self.net_downloaded, self.net_uploaded):
                self._set_row_value(row, "N/D", MUTED, unavailable)
                row.set_progress(None)
            return
        name = str(network.get("name") or "—")
        count = int(network.get("adapter_count") or 1)
        template = "network_adapter_multi" if count > 1 else "network_adapter"
        adapter_text = tr(config, template).format(
            name=name, count=max(0, count - 1))
        if self.network_adapter.text() != adapter_text:
            self.network_adapter.setText(adapter_text)
        self.network_adapter.setToolTip(", ".join(
            str(item) for item in (network.get("adapters") or [])))
        download = network.get("download_bps")
        upload = network.get("upload_bps")
        utilization = network.get("utilization_pct")
        downloaded = network.get("downloaded_gb")
        uploaded = network.get("uploaded_gb")
        self._set_row_value(self.net_download, _format_rate(download),
                            accent if download is not None else MUTED,
                            "" if download is not None else unavailable)
        self._set_row_value(self.net_upload, _format_rate(upload),
                            accent if upload is not None else MUTED,
                            "" if upload is not None else unavailable)
        if utilization is None:
            self._set_row_value(self.net_util, "N/D", MUTED, unavailable)
            self.net_util.set_progress(None)
        else:
            self._set_row_value(self.net_util, f"{float(utilization):.0f}%", accent)
            self.net_util.set_progress(min(100.0, float(utilization)), accent)
        self._set_row_value(self.net_downloaded, _format_gb(downloaded),
                            TEXT if downloaded is not None else MUTED,
                            "" if downloaded is not None else unavailable)
        self._set_row_value(self.net_uploaded, _format_gb(uploaded),
                            TEXT if uploaded is not None else MUTED,
                            "" if uploaded is not None else unavailable)
        parts = []
        if download is not None:
            parts.append("↓ " + _format_rate(download))
        if upload is not None:
            parts.append("↑ " + _format_rate(upload))
        if utilization is not None:
            parts.append(f"{float(utilization):.0f}%")
        self.network_card.set_summary("  ·  ".join(parts) or "N/D")

    @staticmethod
    def _match_storage_reading(readings, exact=(), contains=(), exclude=()):
        if not isinstance(readings, dict):
            return None
        for name in exact:
            reading = readings.get(name)
            if isinstance(reading, dict):
                number = Dashboard._reading_number(reading)
                if number is not None:
                    return number
        for name, reading in readings.items():
            if not isinstance(reading, dict):
                continue
            key = str(name or "").casefold()
            if any(token in key for token in contains) and not any(token in key for token in exclude):
                number = Dashboard._reading_number(reading)
                if number is not None:
                    return number
        return None

    @staticmethod
    def _storage_temperature_from_readings(readings):
        return Dashboard._match_storage_reading(
            readings, exact=("temperature", "composite temperature", "drive temperature"),
            contains=("temperature",),
            exclude=("critical", "warning", "limit", "resolution", "max", "min"))

    @staticmethod
    def _storage_activity_from_readings(readings):
        return Dashboard._match_storage_reading(
            readings, exact=("total activity", "activity"),
            contains=("activity",), exclude=("read", "write"))

    @staticmethod
    def _snapshot_storage_gauges(snapshot, model=""):
        """Temperatura/atividade do disco físico indicado (ou agregado se não houver modelo)."""
        temperature = None
        activity = None
        read_rate = None
        write_rate = None
        life = None
        if not isinstance(snapshot, dict):
            return temperature, activity, read_rate, write_rate, life
        wanted = _normalize_disk_model(model)
        matched = []
        every = []
        for reading in (snapshot.get("readings") or {}).values():
            if not isinstance(reading, dict) or not reading.get("available"):
                continue
            meta = reading.get("metadata") or {}
            if str(meta.get("hardware_type") or "").casefold() != "storage":
                continue
            every.append(reading)
            if wanted and _normalize_disk_model(meta.get("hardware_name")) == wanted:
                matched.append(reading)
        selected = matched or every
        by_name = {}
        for reading in selected:
            short = str(reading.get("name") or "").split(" — ")[-1].strip().casefold()
            by_name.setdefault(short, reading)
            number = Dashboard._reading_number(reading)
            if number is None:
                continue
            if short == "read rate":
                rate = Dashboard._reading_rate(reading)
                read_rate = rate if read_rate is None else read_rate + (rate or 0.0)
            elif short == "write rate":
                rate = Dashboard._reading_rate(reading)
                write_rate = rate if write_rate is None else write_rate + (rate or 0.0)
        temperature = Dashboard._storage_temperature_from_readings(by_name)
        activity = Dashboard._storage_activity_from_readings(by_name)
        life = Dashboard._match_storage_reading(
            by_name, exact=("life", "remaining life", "wear leveling count"),
            contains=("life",), exclude=("power on",))
        return temperature, activity, read_rate, write_rate, life

    def _update_disk_card(self, disk, config, snapshot=None):
        accent = (config.get("theme", {}) or {}).get("accent", ACCENT)
        warn = (config.get("theme", {}) or {}).get("warn", WARN)
        crit = (config.get("theme", {}) or {}).get("crit", CRIT)
        unavailable = tr(config, "unavailable_reading")
        model_c = _disk_model_for_letter("C")
        temperature, activity, read_rate, write_rate, life = self._snapshot_storage_gauges(
            snapshot, model_c)
        if model_c:
            self.disk_card.set_subtitle(model_c)
        if not isinstance(disk, dict) or not disk:
            for row in (self.disk_usage, self.disk_free, self.disk_total,
                        self.disk_temp, self.disk_activity,
                        self.disk_detail_used, self.disk_detail_free, self.disk_detail_total,
                        self.disk_detail_temp, self.disk_detail_activity):
                self._set_row_value(row, "N/D", MUTED, unavailable)
            self.disk_usage.set_progress(None)
            self.disk_activity.set_progress(None)
            self.disk_detail_activity.set_progress(None)
            self.disk_detail_life.hide()
            self.disk_detail_transfer.hide()
            return
        percent = disk.get("percent")
        used = disk.get("used_gb")
        total = disk.get("total_gb")
        free = disk.get("free_gb")
        if percent is None:
            self._set_row_value(self.disk_usage, "N/D", MUTED, unavailable)
            self.disk_usage.set_progress(None)
        else:
            value = float(percent)
            color = crit if value >= 92 else warn if value >= 85 else accent
            text = (f"{float(used):.1f} / {float(total):.1f} GB  ({value:.0f}%)"
                    if used is not None and total is not None else f"{value:.0f}%")
            self._set_row_value(self.disk_usage, text, color)
            self.disk_usage.set_progress(value, color)
        self._set_row_value(self.disk_free, _format_gb(free),
                            TEXT if free is not None else MUTED,
                            "" if free is not None else unavailable)
        self._set_row_value(self.disk_total, _format_gb(total),
                            TEXT if total is not None else MUTED,
                            "" if total is not None else unavailable)
        self._set_row_value(self.disk_detail_used, _format_gb(used),
                            TEXT if used is not None else MUTED,
                            "" if used is not None else unavailable)
        self._set_row_value(self.disk_detail_free, _format_gb(free),
                            TEXT if free is not None else MUTED,
                            "" if free is not None else unavailable)
        self._set_row_value(self.disk_detail_total, _format_gb(total),
                            TEXT if total is not None else MUTED,
                            "" if total is not None else unavailable)
        if temperature is None:
            temp_text, temp_color = "N/D", MUTED
        else:
            temp_text = _format_temperature(temperature, config)
            temp_color = crit if temperature >= 55 else warn if temperature >= 45 else TEXT
        for row in (self.disk_temp, self.disk_detail_temp):
            self._set_row_value(row, temp_text, temp_color,
                                "" if temperature is not None else unavailable)
        if activity is not None:
            activity_text, activity_color = f"{activity:.0f}%", (accent if activity >= 1 else TEXT)
            self._set_row_value(self.disk_activity, activity_text, activity_color)
            self._set_row_value(self.disk_detail_activity, activity_text, activity_color)
            self.disk_activity.set_progress(activity, accent)
            self.disk_detail_activity.set_progress(activity, accent)
        elif read_rate is not None or write_rate is not None:
            rate_text = f"{_format_rate(read_rate)} / {_format_rate(write_rate)}"
            self._set_row_value(self.disk_activity, rate_text, TEXT)
            self._set_row_value(self.disk_detail_activity, rate_text, TEXT)
            self.disk_activity.set_progress(None)
            self.disk_detail_activity.set_progress(None)
        else:
            self._set_row_value(self.disk_activity, "N/D", MUTED, unavailable)
            self._set_row_value(self.disk_detail_activity, "N/D", MUTED, unavailable)
            self.disk_activity.set_progress(None)
            self.disk_detail_activity.set_progress(None)
        if life is None:
            self.disk_detail_life.hide()
        else:
            self.disk_detail_life.show()
            self._set_row_value(self.disk_detail_life, f"{life:.0f}%",
                                crit if life <= 15 else warn if life <= 30 else TEXT)
        if read_rate is None and write_rate is None:
            self.disk_detail_transfer.hide()
        else:
            self.disk_detail_transfer.show()
            self._set_row_value(self.disk_detail_transfer,
                                f"{_format_rate(read_rate)} / {_format_rate(write_rate)}", TEXT)
        parts = []
        if used is not None and total is not None:
            parts.append(f"{float(used):.1f} / {float(total):.1f} GB")
        if percent is not None:
            parts.append(f"{float(percent):.0f}%")
        if temperature is not None:
            parts.append(_format_temperature(temperature, config))
        if activity is not None:
            parts.append(f"{activity:.0f}%")
        self.disk_card.set_summary("  ·  ".join(parts) or "N/D")

    def _update_collapsed_summaries(self, data):
        config = data.get("config", {})
        def number(value):
            try:
                parsed = float(value)
                return parsed if math.isfinite(parsed) else None
            except (TypeError, ValueError, OverflowError):
                return None

        labels = lambda key: _collapsed_summary_label(config, key)
        thresholds = config.get("thresholds", {})
        def marker(value, warn_key, crit_key, default_warn=75, default_crit=90):
            value = number(value)
            if value is None:
                return ""
            try:
                warn = float(thresholds.get(warn_key, default_warn))
                crit = float(thresholds.get(crit_key, default_crit))
                return "  ⛔" if value >= crit else "  ⚠" if value >= warn else ""
            except (TypeError, ValueError, OverflowError):
                return ""
        cpu_temp = number(data.get("cpu_temp"))
        entries = data.get("core_entries") or []
        core_members = core_entry_members(entries)
        usages = [value for item in core_members if (value := number(item.get("usage"))) is not None]
        frequencies = [value for item in core_members if (value := number(item.get("freq"))) is not None]
        cpu_usage = sum(usages) / len(usages) if usages else None
        cpu_clock = sum(frequencies) / len(frequencies) if frequencies else None
        cpu_power = number(data.get("cpu_power"))
        cpu_parts = []
        if cpu_temp is not None and metric_is_visible(config, "cpu", "collapsed", "temp"):
            cpu_parts.append(f"{labels('temp')} {_format_temperature(cpu_temp, config)}{marker(cpu_temp, 'cpu_warn', 'cpu_crit')}")
        if cpu_usage is not None and metric_is_visible(config, "cpu", "collapsed", "usage"):
            cpu_parts.append(f"{labels('usage')} {cpu_usage:.0f}%")
        if cpu_clock is not None and metric_is_visible(config, "cpu", "collapsed", "clock_avg"):
            cpu_parts.append(f"{labels('clock_avg')} {cpu_clock / 1000:.2f} GHz")
        if cpu_power is not None and metric_is_visible(config, "cpu", "collapsed", "power"):
            cpu_parts.append(f"{labels('power')} {cpu_power:.1f} W")
        self.cpu_card.set_summary("  ·  ".join(cpu_parts) or labels("no_readings"))

        gpus = getattr(self, "_current_gpus", None) or [
            {"name": data.get("gpu_name") or "GPU", "values": data.get("gpu") or {}}
        ]
        for index, entry in enumerate(getattr(self, "gpu_cards", [])):
            if entry.get("missing"):
                continue
            if index >= len(gpus):
                break
            gpu = gpus[index].get("values") or {}
            gpu_parts = []
            gpu_temp = number(gpu.get("temp"))
            gpu_hotspot = number(gpu.get("hotspot"))
            gpu_vram_temp = number(gpu.get("vram_temp"))
            gpu_usage = number(gpu.get("usage"))
            gpu_clock = number(gpu.get("clock"))
            gpu_vram_clock = number(gpu.get("vram_clock"))
            gpu_power = number(gpu.get("power"))
            if gpu_temp is not None and metric_is_visible(config, "gpu", "collapsed", "temp"):
                gpu_parts.append(f"{labels('temp')} {_format_temperature(gpu_temp, config)}{marker(gpu_temp, 'gpu_warn', 'gpu_crit')}")
            if gpu_hotspot is not None and metric_is_visible(config, "gpu", "collapsed", "hotspot"):
                gpu_parts.append(f"{labels('hotspot')} {_format_temperature(gpu_hotspot, config)}{marker(gpu_hotspot, 'hotspot_warn', 'hotspot_crit')}")
            if gpu_vram_temp is not None and metric_is_visible(config, "gpu", "collapsed", "vram_temp"):
                gpu_parts.append(f"{labels('vram_temp')} {_format_temperature(gpu_vram_temp, config)}{marker(gpu_vram_temp, 'vram_warn', 'vram_crit')}")
            if gpu_usage is not None and metric_is_visible(config, "gpu", "collapsed", "usage"):
                gpu_parts.append(f"{labels('usage')} {gpu_usage:.0f}%{marker(gpu_usage, 'gpu_usage_warn', 'gpu_usage_crit', 80, 95)}")
            if gpu_clock is not None and metric_is_visible(config, "gpu", "collapsed", "clock"):
                gpu_parts.append(f"{labels('clock')} {gpu_clock:.0f} MHz")
            if gpu_vram_clock is not None and metric_is_visible(config, "gpu", "collapsed", "vram_clock"):
                gpu_parts.append(f"{labels('vram_clock')} {gpu_vram_clock:.0f} MHz")
            if gpu_power is not None and metric_is_visible(config, "gpu", "collapsed", "power"):
                gpu_parts.append(f"{labels('power')} {gpu_power:.1f} W")
            vram_usage = number(gpu.get("vram_usage"))
            if vram_usage is not None and metric_is_visible(config, "gpu", "collapsed", "vram_usage"):
                vram_unit = str(gpu.get("vram_unit") or "GB").lower()
                if "%" in vram_unit:
                    gpu_parts.append(f"{labels('vram')} {vram_usage:.0f}%{marker(vram_usage, 'vram_usage_warn', 'vram_usage_crit', 80, 95)}")
                else:
                    used_gb = vram_usage / 1024 if "mb" in vram_unit else vram_usage
                    total_gb = number(gpu.get("vram_total_gb"))
                    if total_gb is not None and total_gb > 0:
                        vram_pct = used_gb / total_gb * 100
                        gpu_parts.append(f"{labels('vram')} {used_gb:.1f}/{total_gb:.1f} GB{marker(vram_pct, 'vram_usage_warn', 'vram_usage_crit', 80, 95)}")
                    else:
                        gpu_parts.append(f"{labels('vram')} {used_gb:.1f} GB")
            gpu_fallback = tr(config, "gpu_debug_unavailable") if config.get("debug", {}).get("enabled", False) else labels("no_readings")
            entry["card"].set_summary("  ·  ".join(gpu_parts) or gpu_fallback)

        cooling = data.get("kraken") or {}
        cooling_parts = []
        if data.get("cooling_mode") == "kraken":
            pump = number(cooling.get("pump"))
            fan = number(cooling.get("fan"))
            liquid = number(cooling.get("liquid"))
            if pump is not None and metric_is_visible(config, "cooling", "collapsed", "pump"):
                cooling_parts.append(f"{tr(config, 'pump')} {pump:.0f} RPM")
            if fan is not None and metric_is_visible(config, "cooling", "collapsed", "fan"):
                cooling_parts.append(f"{tr(config, 'fan')} {fan:.0f} RPM")
            if liquid is not None and metric_is_visible(config, "cooling", "collapsed", "liquid"):
                cooling_parts.append(f"{labels('liquid')} {_format_temperature(liquid, config)}{marker(liquid, 'liquid_warn', 'liquid_crit', 45, 50)}")
        else:
            cpu_fan_rpm = number(data.get("cpu_fan_rpm"))
            if cpu_fan_rpm is not None and metric_is_visible(config, "cooling", "collapsed", "cpu_fan"):
                cooling_parts.append(f"{labels('cpu_fan')} {cpu_fan_rpm:.0f} RPM")
            if cpu_temp is not None and metric_is_visible(config, "cpu", "collapsed", "temp"):
                cooling_parts.append(f"CPU {_format_temperature(cpu_temp, config)}{marker(cpu_temp, 'cpu_warn', 'cpu_crit')}")
        self.cooling_card.set_summary("  ·  ".join(cooling_parts) or labels("no_readings"))

        ram_used = number(data.get("ram_used_gb"))
        ram_total = number(data.get("ram_total_gb"))
        ram_pct = number(data.get("ram_usage_pct"))
        memory_parts = []
        if metric_is_visible(config, "memory", "collapsed", "ram_usage"):
            if ram_used is not None and ram_total is not None:
                suffix = f" ({ram_pct:.0f}%)" if ram_pct is not None else ""
                memory_parts.append(f"{labels('ram')} {ram_used:.1f}/{ram_total:.1f} GB{suffix}{marker(ram_pct, 'ram_usage_warn', 'ram_usage_crit', 80, 95)}")
            elif ram_pct is not None:
                memory_parts.append(f"{labels('ram')} {ram_pct:.0f}%{marker(ram_pct, 'ram_usage_warn', 'ram_usage_crit', 80, 95)}")
        ram_power = number(data.get("ram_power"))
        if ram_power is not None and metric_is_visible(config, "memory", "collapsed", "ram_power"):
            memory_parts.append(f"{labels('power')} {ram_power:.1f} W")
        dimm_names = config.get("component_names", {}).get("dimms", {})
        for index, (sensor_name, value) in enumerate(data.get("ram_temps") or []):
            value = number(value)
            if value is None:
                continue
            label = dimm_names.get(str(index + 1)) or f"DIMM {index + 1}"
            if metric_is_visible(config, "memory", "collapsed", "dimm_temps"):
                memory_parts.append(f"{label} {_format_temperature(value, config)}{marker(value, 'ram_warn', 'ram_crit', 55, 65)}")
        self.memory_card.set_summary("  ·  ".join(memory_parts) or labels("no_readings"))


def _dialog_header(title, subtitle=""):
    host = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    label = QtWidgets.QLabel(str(title))
    label.setObjectName("dialogTitle")
    layout.addWidget(label)
    if subtitle:
        hint = QtWidgets.QLabel(str(subtitle))
        hint.setObjectName("dialogSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)
    return host


def _section_label(text):
    label = QtWidgets.QLabel(str(text).upper())
    label.setObjectName("sectionTitle")
    return label


def _contrast_text(hex_color):
    color = QtGui.QColor(hex_color)
    if not color.isValid():
        return "#0b0b12"
    luminance = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return "#0b0b12" if luminance > 140 else "#ffffff"


def _color_button_style(color):
    return (f"background: {color}; color: {_contrast_text(color)};"
            " border: 1px solid rgba(255,255,255,0.28); border-radius: 10px;"
            " padding: 10px; font-weight: 700;")


def _style_dialog_buttons(primary=None, ghost=()):
    for button in ghost:
        button.setObjectName("ghostButton")
    if primary is not None:
        primary.setObjectName("primaryButton")
    for button in tuple(ghost) + ((primary,) if primary is not None else ()):
        button.setMinimumWidth(92)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)


class _SidebarTabs(QtWidgets.QWidget):
    """Navegação lateral de definições (lista + páginas empilhadas).

    Substitui o QTabWidget com separadores a oeste, cujo texto rodado e as
    setas de scroll ficavam ilegíveis no tema escuro.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("sideNav")
        self.list.setFixedWidth(188)
        self.list.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.list)
        layout.addWidget(self.stack, 1)
        self.list.currentRowChanged.connect(self._sync)

    def addTab(self, widget, label):
        self.stack.addWidget(widget)
        self.list.addItem(str(label))
        if self.list.count() == 1:
            self.list.setCurrentRow(0)

    def _sync(self, index):
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)

    # Compatibilidade com a API mínima de QTabWidget usada nestes diálogos.
    def setTabPosition(self, _position):
        pass

    def setDocumentMode(self, _enabled):
        pass

    def setCurrentIndex(self, index):
        self.list.setCurrentRow(index)

    def currentIndex(self):
        return self.list.currentRow()

    def count(self):
        return self.stack.count()


class OnboardingDialog(QtWidgets.QDialog):
    """Tour inicial curto, mostrado uma vez."""

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config or DEFAULT_CONFIG
        self._step = 0
        self._pages = [
            ("tour_step1_title", "tour_step1_text"),
            ("tour_step2_title", "tour_step2_text"),
            ("tour_step3_title", "tour_step3_text"),
            ("tour_step4_title", "tour_step4_text"),
        ]
        self.setWindowTitle(tr(self._config, "tour_title"))
        self.setMinimumSize(620, 390)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 22)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(BrandMark(42), 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        title_box = QtWidgets.QVBoxLayout()
        title_box.setSpacing(1)
        title = QtWidgets.QLabel(tr(self._config, "tour_title"))
        title.setObjectName("dialogTitle")
        subtitle = QtWidgets.QLabel(tr(self._config, "tour_intro"))
        subtitle.setObjectName("dialogSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        top.addLayout(title_box, 1)
        layout.addLayout(top)
        layout.addSpacing(6)

        self.step_label = QtWidgets.QLabel("")
        self.step_label.setObjectName("sectionTitle")
        layout.addWidget(self.step_label)
        self.page_title = QtWidgets.QLabel("")
        self.page_title.setObjectName("onboardingTitle")
        layout.addWidget(self.page_title)
        self.page_text = QtWidgets.QLabel("")
        self.page_text.setObjectName("onboardingText")
        self.page_text.setWordWrap(True)
        self.page_text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop |
                                    QtCore.Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.page_text, 1)
        self.art = QtWidgets.QLabel("")
        self.art.setObjectName("tourArt")
        self.art.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight |
                              QtCore.Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(self.art)

        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        self.skip_button = QtWidgets.QPushButton(tr(self._config, "tour_skip"))
        self.skip_button.setObjectName("ghostButton")
        self.skip_button.clicked.connect(self.reject)
        self.back_button = QtWidgets.QPushButton(tr(self._config, "tour_back"))
        self.back_button.setObjectName("ghostButton")
        self.back_button.clicked.connect(self._back)
        self.next_button = QtWidgets.QPushButton(tr(self._config, "tour_next"))
        self.next_button.setObjectName("primaryButton")
        self.next_button.clicked.connect(self._next)
        for button in (self.skip_button, self.back_button, self.next_button):
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setMinimumWidth(96)
        buttons.addWidget(self.skip_button)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)
        self._render()

    def _render(self):
        title_key, text_key = self._pages[self._step]
        self.step_label.setText(tr(self._config, "tour_step").format(
            current=self._step + 1, total=len(self._pages)))
        self.page_title.setText(tr(self._config, title_key))
        self.page_text.setText(tr(self._config, text_key))
        accent = QtGui.QColor(self._config.get("theme", {}).get("accent", ACCENT))
        self.art.setText(f"0{self._step + 1}")
        self.art.setStyleSheet(
            f"color: rgba({accent.red()},{accent.green()},{accent.blue()},55);"
            f" font-family: {UI_DISPLAY_FONT_CSS};"
            f" font-size: 64px; font-weight: 700; letter-spacing: -2px;")
        self.back_button.setEnabled(self._step > 0)
        last = self._step == len(self._pages) - 1
        self.next_button.setText(tr(self._config, "tour_finish" if last else "tour_next"))

    def _back(self):
        if self._step > 0:
            self._step -= 1
            self._render()

    def _next(self):
        if self._step < len(self._pages) - 1:
            self._step += 1
            self._render()
        else:
            self.accept()

_SETUP_TEXT = {'pt': {'title': 'Configuração inicial',
        'intro': 'Escolhe o essencial agora; podes mudar tudo depois nas Definições.',
        'step': 'Passo {current} de {total}',
        'look': 'Aparência e idioma',
        'gpus': 'Placas gráficas',
        'gpus_hint': 'Desmarca as que não queres ver no dashboard (por exemplo, a integrada num portátil com '
                     'dedicada).',
        'no_gpus': 'Nenhuma GPU detetada.', 'refresh_list': 'Atualizar lista',
        'display': 'Ecrã e leituras',
        'units': 'Unidades de temperatura',
        'cards': 'Cartões visíveis',
        'cards_hint': 'Desmarca os cartões que não usas.',
        'system': 'Sistema',
        'autostart': 'Abrir com o Windows',
        'autostart_linux': 'Iniciar automaticamente ao entrar',
        'tray': 'Ícone na bandeja do sistema',
        'tray_temp': 'Mostrar a temperatura do CPU na bandeja',
        'notify': 'Avisar quando o CPU passar do limite crítico',
        'diagnostics': 'Diagnóstico rápido',
        'diag_cpu': 'CPU: {value}',
        'diag_ram': 'RAM: {value}',
        'diag_gpus': 'GPUs: {value}',
        'pawnio_ok': 'PawnIO: instalado — temperatura, potência e relógios do CPU disponíveis.',
        'pawnio_missing': 'PawnIO: em falta — a temperatura e a potência do CPU ficam N/D até o instalares.',
        'install_pawnio': 'Instalar PawnIO',
        'open_sensors': 'Abrir sensores',
        'tray_show': 'Abrir Nexus Pulse',
        'tray_quit': 'Sair',
        'notify_title': 'Temperatura do CPU elevada',
        'notify_text': 'O CPU está a {value}. Verifica a refrigeração.'},
 'en': {'title': 'Initial setup',
        'intro': 'Pick the essentials now; everything can be changed later in Settings.',
        'step': 'Step {current} of {total}',
        'look': 'Appearance and language',
        'gpus': 'Graphics cards',
        'gpus_hint': 'Clear the ones you do not want on the dashboard (for example the integrated GPU on a '
                     'laptop with a dedicated one).',
        'no_gpus': 'No GPU detected.', 'refresh_list': 'Refresh list',
        'display': 'Display and readings',
        'units': 'Temperature units',
        'cards': 'Visible cards',
        'cards_hint': 'Clear the cards you do not use.',
        'system': 'System',
        'autostart': 'Start with Windows',
        'autostart_linux': 'Start automatically at login',
        'tray': 'System tray icon',
        'tray_temp': 'Show CPU temperature in the tray',
        'notify': 'Warn when the CPU exceeds the critical limit',
        'diagnostics': 'Quick diagnostics',
        'diag_cpu': 'CPU: {value}',
        'diag_ram': 'RAM: {value}',
        'diag_gpus': 'GPUs: {value}',
        'pawnio_ok': 'PawnIO: installed - CPU temperature, power and clocks available.',
        'pawnio_missing': 'PawnIO: missing - CPU temperature and power stay N/D until it is installed.',
        'install_pawnio': 'Install PawnIO',
        'open_sensors': 'Open sensors',
        'tray_show': 'Open Nexus Pulse',
        'tray_quit': 'Quit',
        'notify_title': 'High CPU temperature',
        'notify_text': 'The CPU is at {value}. Check the cooling.'},
 'fr': {'title': 'Configuration initiale',
        'intro': "Choisissez l'essentiel ; tout se règle ensuite dans les Paramètres.",
        'step': 'Étape {current} sur {total}',
        'look': 'Apparence et langue',
        'gpus': 'Cartes graphiques',
        'gpus_hint': "Décochez celles que vous ne voulez pas voir (par exemple l'iGPU d'un portable avec une "
                     'carte dédiée).',
        'no_gpus': 'Aucun GPU détecté.', 'refresh_list': 'Actualiser la liste',
        'display': 'Affichage et mesures',
        'units': 'Unités de température',
        'cards': 'Cartes visibles',
        'cards_hint': 'Décochez les cartes inutilisées.',
        'system': 'Système',
        'autostart': 'Démarrer avec Windows',
        'autostart_linux': "Démarrer automatiquement à l'ouverture de session",
        'tray': 'Icône dans la zone de notification',
        'tray_temp': 'Afficher la température du CPU dans la zone de notification',
        'notify': 'Avertir quand le CPU dépasse la limite critique',
        'diagnostics': 'Diagnostic rapide',
        'diag_cpu': 'CPU : {value}',
        'diag_ram': 'RAM : {value}',
        'diag_gpus': 'GPU : {value}',
        'pawnio_ok': 'PawnIO : installé - température, puissance et fréquences du CPU disponibles.',
        'pawnio_missing': 'PawnIO : absent - la température et la puissance du CPU restent N/D.',
        'install_pawnio': 'Installer PawnIO',
        'open_sensors': 'Ouvrir les capteurs',
        'tray_show': 'Ouvrir Nexus Pulse',
        'tray_quit': 'Quitter',
        'notify_title': 'Température du CPU élevée',
        'notify_text': 'Le CPU est à {value}. Vérifiez le refroidissement.'},
 'de': {'title': 'Erste Einrichtung',
        'intro': 'Jetzt das Wichtigste wählen; alles lässt sich später ändern.',
        'step': 'Schritt {current} von {total}',
        'look': 'Aussehen und Sprache',
        'gpus': 'Grafikkarten',
        'gpus_hint': 'Deaktivierte Karten werden nicht angezeigt (z. B. die integrierte GPU bei einem Laptop '
                     'mit dedizierter Karte).',
        'no_gpus': 'Keine GPU erkannt.', 'refresh_list': 'Liste aktualisieren',
        'display': 'Anzeige und Messwerte',
        'units': 'Temperatureinheit',
        'cards': 'Sichtbare Karten',
        'cards_hint': 'Nicht benötigte Karten abwählen.',
        'system': 'System',
        'autostart': 'Mit Windows starten',
        'autostart_linux': 'Automatisch bei der Anmeldung starten',
        'tray': 'Symbol im Infobereich',
        'tray_temp': 'CPU-Temperatur im Infobereich anzeigen',
        'notify': 'Warnen, wenn die CPU das kritische Limit überschreitet',
        'diagnostics': 'Schnelldiagnose',
        'diag_cpu': 'CPU: {value}',
        'diag_ram': 'RAM: {value}',
        'diag_gpus': 'GPUs: {value}',
        'pawnio_ok': 'PawnIO: installiert - CPU-Temperatur, Leistung und Takte verfügbar.',
        'pawnio_missing': 'PawnIO: fehlt - CPU-Temperatur und Leistung bleiben N/D.',
        'install_pawnio': 'PawnIO installieren',
        'open_sensors': 'Sensoren öffnen',
        'tray_show': 'Nexus Pulse öffnen',
        'tray_quit': 'Beenden',
        'notify_title': 'Hohe CPU-Temperatur',
        'notify_text': 'Die CPU ist bei {value}. Kühlung prüfen.'},
 'es': {'title': 'Configuración inicial',
        'intro': 'Elige lo esencial; todo se puede cambiar después en Ajustes.',
        'step': 'Paso {current} de {total}',
        'look': 'Aspecto e idioma',
        'gpus': 'Tarjetas gráficas',
        'gpus_hint': 'Desmarca las que no quieras ver (por ejemplo la integrada en un portátil con '
                     'dedicada).',
        'no_gpus': 'No se detectó ninguna GPU.', 'refresh_list': 'Actualizar lista',
        'display': 'Pantalla y lecturas',
        'units': 'Unidades de temperatura',
        'cards': 'Tarjetas visibles',
        'cards_hint': 'Desmarca las tarjetas que no uses.',
        'system': 'Sistema',
        'autostart': 'Abrir con Windows',
        'autostart_linux': 'Iniciar automáticamente al iniciar sesión',
        'tray': 'Icono en la bandeja del sistema',
        'tray_temp': 'Mostrar la temperatura de la CPU en la bandeja',
        'notify': 'Avisar cuando la CPU supere el límite crítico',
        'diagnostics': 'Diagnóstico rápido',
        'diag_cpu': 'CPU: {value}',
        'diag_ram': 'RAM: {value}',
        'diag_gpus': 'GPUs: {value}',
        'pawnio_ok': 'PawnIO: instalado - temperatura, potencia y frecuencias de la CPU disponibles.',
        'pawnio_missing': 'PawnIO: falta - la temperatura y la potencia de la CPU siguen en N/D.',
        'install_pawnio': 'Instalar PawnIO',
        'open_sensors': 'Abrir sensores',
        'tray_show': 'Abrir Nexus Pulse',
        'tray_quit': 'Salir',
        'notify_title': 'Temperatura de la CPU alta',
        'notify_text': 'La CPU está a {value}. Revisa la refrigeración.'}}


def _setup_lang(config):
    code = str((config or {}).get("language") or "auto").lower()
    if code in _SETUP_TEXT:
        return code
    name = QtCore.QLocale.system().name().lower()
    for candidate in ("pt", "en", "fr", "de", "es"):
        if name.startswith(candidate):
            return candidate
    return "en"


def _setup_tr(config, key, **fmt):
    tabela = _SETUP_TEXT.get(_setup_lang(config), _SETUP_TEXT["en"])
    texto = tabela.get(key) or _SETUP_TEXT["en"].get(key) or key
    return texto.format(**fmt) if fmt else texto


class SetupWizardDialog(QtWidgets.QDialog):
    """Assistente de configuração inicial, reabrível nas Definições."""

    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.config = copy.deepcopy(main_window.current_config)
        self.setWindowTitle(_setup_tr(self.config, "title"))
        self.setMinimumSize(660, 500)
        self.resize(720, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 16)
        root.setSpacing(10)
        root.addWidget(_dialog_header(_setup_tr(self.config, "title"),
                                      _setup_tr(self.config, "intro")))

        self.stack = QtWidgets.QStackedWidget()
        root.addWidget(self.stack, 1)
        self.accent = str(self.config.get("theme", {}).get("accent", ACCENT))
        self.accent_buttons = {}
        self.gpu_boxes = {}
        self.card_boxes = {}
        self.diag_labels = {}
        for page in (self._page_look(), self._page_gpus(), self._page_display(),
                     self._page_system(), self._page_diagnostics()):
            self.stack.addWidget(page)
        # Se o assistente abrir antes de a bridge enumerar as GPUs, tenta de novo.
        self._gpu_timer = QtCore.QTimer(self)
        self._gpu_timer.setInterval(2500)
        self._gpu_timer.timeout.connect(self._auto_fill_gpus)
        self._gpu_timer.start()

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        self.step_label = QtWidgets.QLabel("")
        self.step_label.setObjectName("secondaryLabel")
        self.skip_button = QtWidgets.QPushButton(tr(self.config, "tour_skip"))
        self.skip_button.setObjectName("ghostButton")
        self.skip_button.clicked.connect(self.reject)
        self.back_button = QtWidgets.QPushButton(tr(self.config, "tour_back"))
        self.back_button.setObjectName("ghostButton")
        self.back_button.clicked.connect(self._back)
        self.next_button = QtWidgets.QPushButton(tr(self.config, "tour_next"))
        self.next_button.setObjectName("primaryButton")
        self.next_button.clicked.connect(self._next)
        for button in (self.skip_button, self.back_button, self.next_button):
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setMinimumWidth(96)
        footer.addWidget(self.step_label, 1)
        footer.addWidget(self.skip_button)
        footer.addWidget(self.back_button)
        footer.addWidget(self.next_button)
        root.addLayout(footer)
        self._render()

    # ---------------------------------------------------------- páginas
    def _page_look(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(_section_label(_setup_tr(self.config, "look")))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)

        self.language = QtWidgets.QComboBox()
        for code, label in (("auto", tr(self.config, "auto")), ("pt", "Português"),
                            ("en", "English"), ("fr", "Français"),
                            ("de", "Deutsch"), ("es", "Español")):
            self.language.addItem(label, code)
        self.language.setCurrentIndex(max(0, self.language.findData(
            str(self.config.get("language", "auto")))))
        form.addRow(tr(self.config, "language"), self.language)

        self.preset = QtWidgets.QComboBox()
        for code, label in (("dark_tech", "Dark Tech"), ("cyber", "Cyber"),
                            ("neon", "Neon"), ("matrix", "Matrix")):
            self.preset.addItem(label, code)
        self.preset.setCurrentIndex(max(0, self.preset.findData(
            str((self.config.get("background", {}) or {}).get("preset", "dark_tech")))))
        form.addRow(tr(self.config, "background_theme"), self.preset)
        layout.addLayout(form)

        layout.addWidget(QtWidgets.QLabel(tr(self.config, "accent")))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        for color in ("#8b5cf6", "#22d3ee", "#34d399", "#fbbf24", "#f472b6", "#60a5fa"):
            button = QtWidgets.QPushButton("")
            button.setFixedSize(34, 24)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, value=color: self._set_accent(value))
            row.addWidget(button)
            self.accent_buttons[color] = button
        row.addStretch(1)
        layout.addLayout(row)
        self._refresh_accent()
        layout.addStretch(1)
        return page

    def _page_gpus(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(_section_label(_setup_tr(self.config, "gpus")))
        hint = QtWidgets.QLabel(_setup_tr(self.config, "gpus_hint"))
        hint.setWordWrap(True)
        hint.setObjectName("secondaryLabel")
        layout.addWidget(hint)

        refresh = QtWidgets.QPushButton(_setup_tr(self.config, "refresh_list"))
        refresh.setObjectName("ghostButton")
        refresh.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        refresh.clicked.connect(self._fill_gpus)
        layout.addWidget(refresh)

        self.gpu_list_host = QtWidgets.QWidget()
        self.gpu_list_layout = QtWidgets.QVBoxLayout(self.gpu_list_host)
        self.gpu_list_layout.setContentsMargins(0, 0, 0, 0)
        self.gpu_list_layout.setSpacing(4)
        layout.addWidget(self.gpu_list_host)
        self.gpu_empty = QtWidgets.QLabel(_setup_tr(self.config, "no_gpus"))
        self.gpu_empty.setObjectName("secondaryLabel")
        layout.addWidget(self.gpu_empty)
        layout.addStretch(1)
        self._fill_gpus()
        return page

    def _auto_fill_gpus(self):
        if self.gpu_boxes:
            self._gpu_timer.stop()
            return
        self._fill_gpus()

    def _fill_gpus(self):
        """(Re)constrói a lista a partir do inventário da engine."""
        estados = {key: box.isChecked() for key, box in self.gpu_boxes.items()}
        hidden = {str(value) for value in
                  ((self.config.get("ui", {}) or {}).get("hidden_gpus") or [])}
        inventario = list(getattr(self.main_window, "_gpu_inventory", []) or [])
        if not inventario:
            dash = getattr(self.main_window, "dashboard", None)
            inventario = [
                {"device_id": str(item.get("device_id") or item.get("name") or ""),
                 "name": str(item.get("name") or "")}
                for item in (getattr(dash, "_current_gpus", []) or [])
            ]
        while self.gpu_list_layout.count():
            item = self.gpu_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.gpu_boxes = {}
        for index, item in enumerate(inventario):
            name = str(item.get("name") or f"GPU {index + 1}").strip()
            ident = str(item.get("device_id") or name)
            box = QtWidgets.QCheckBox(name)
            box.setChecked(estados.get(ident, ident not in hidden))
            self.gpu_list_layout.addWidget(box)
            self.gpu_boxes[ident] = box
        self.gpu_empty.setVisible(not self.gpu_boxes)

    def _page_display(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(_section_label(_setup_tr(self.config, "display")))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        ui = self.config.get("ui", {}) or {}

        self.layout_choice = QtWidgets.QComboBox()
        self.layout_choice.addItem(tr(self.config, "adaptive_layout"), "2x2")
        self.layout_choice.addItem(tr(self.config, "one_column"), "single")
        self.layout_choice.setCurrentIndex(max(0, self.layout_choice.findData(
            str(ui.get("layout", "2x2")))))
        form.addRow(tr(self.config, "layout"), self.layout_choice)

        self.scale_control = QtWidgets.QSpinBox()
        self.scale_control.setRange(25, 125)
        self.scale_control.setSuffix(" %")
        self.scale_control.setValue(int(ui.get("scale", 100)))
        form.addRow(tr(self.config, "interface_scale"), self.scale_control)

        self.units = QtWidgets.QComboBox()
        self.units.addItem("°C", "celsius")
        self.units.addItem("°F", "fahrenheit")
        self.units.setCurrentIndex(max(0, self.units.findData(
            str(self.config.get("temperature_unit", "celsius")))))
        form.addRow(_setup_tr(self.config, "units"), self.units)
        layout.addLayout(form)

        layout.addWidget(QtWidgets.QLabel(_setup_tr(self.config, "cards")))
        cards_hint = QtWidgets.QLabel(_setup_tr(self.config, "cards_hint"))
        cards_hint.setObjectName("secondaryLabel")
        layout.addWidget(cards_hint)
        hidden_cards = {str(value) for value in (ui.get("hidden_cards") or [])}
        for key, label_key in (("cpu", "cpu_label"), ("gpu", "gpu_label"),
                               ("cooling", "cooling_label"), ("memory", "memory_label"),
                               ("network", "network_title"), ("disk_c", "disk_c_title")):
            if label_key in ("network_title", "disk_c_title"):
                label_text = tr(self.config, label_key)
            else:
                label_text = _setup_tr(self.config, label_key)
            box = QtWidgets.QCheckBox(label_text)
            box.setChecked(key not in hidden_cards)
            layout.addWidget(box)
            self.card_boxes[key] = box
        layout.addStretch(1)
        return page

    def _page_system(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(_section_label(_setup_tr(self.config, "system")))
        ui = self.config.get("ui", {}) or {}
        self.autostart = QtWidgets.QCheckBox(_setup_tr(
            self.config, "autostart_linux" if _IS_LINUX else "autostart"))
        self.autostart.setChecked(bool(self.config.get("start_with_windows")))
        self.tray = QtWidgets.QCheckBox(_setup_tr(self.config, "tray"))
        self.tray.setChecked(bool(ui.get("tray_enabled")))
        self.tray_temp = QtWidgets.QCheckBox(_setup_tr(self.config, "tray_temp"))
        self.tray_temp.setChecked(bool(ui.get("tray_temperature")))
        self.notify = QtWidgets.QCheckBox(_setup_tr(self.config, "notify"))
        self.notify.setChecked(bool(ui.get("notify_critical")))
        for box in (self.autostart, self.tray, self.tray_temp, self.notify):
            layout.addWidget(box)
        self.tray_temp.setEnabled(self.tray.isChecked())
        self.notify.setEnabled(self.tray.isChecked())
        self.tray.toggled.connect(self.tray_temp.setEnabled)
        self.tray.toggled.connect(self.notify.setEnabled)
        layout.addStretch(1)
        return page

    def _page_diagnostics(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(_section_label(_setup_tr(self.config, "diagnostics")))
        for key in ("cpu", "ram", "gpus", "pawnio"):
            label = QtWidgets.QLabel("")
            label.setWordWrap(True)
            layout.addWidget(label)
            self.diag_labels[key] = label
        row = QtWidgets.QHBoxLayout()
        install = QtWidgets.QPushButton(_setup_tr(self.config, "install_pawnio"))
        install.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(
            QtCore.QUrl("https://pawnio.eu")))
        sensors = QtWidgets.QPushButton(_setup_tr(self.config, "open_sensors"))
        sensors.clicked.connect(self._open_sensors)
        row.addWidget(install)
        row.addWidget(sensors)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def showEvent(self, event):
        super().showEvent(event)
        self._fill_gpus()
        self._refresh_diag()

    def _refresh_diag(self):
        diag = getattr(self.main_window, "_last_diag", {}) or {}
        cpu = diag.get("cpu") or (self.config.get("component_names", {}) or {}).get("cpu") or "—"
        ram = diag.get("ram")
        gpus = [str(name) for name in (diag.get("gpus") or []) if name]
        self.diag_labels["cpu"].setText(_setup_tr(self.config, "diag_cpu").format(value=cpu))
        self.diag_labels["ram"].setText(_setup_tr(self.config, "diag_ram").format(
            value=(f"{float(ram):.1f} GB" if ram else "—")))
        self.diag_labels["gpus"].setText(_setup_tr(self.config, "diag_gpus").format(
            value=(", ".join(gpus) if gpus else _setup_tr(self.config, "no_gpus"))))
        self.diag_labels["pawnio"].setText(
            _setup_tr(self.config, "pawnio_ok") if _pawnio_available()
            else _setup_tr(self.config, "pawnio_missing"))

    def _open_sensors(self):
        self.accept()
        self.main_window._select_section("sensors")

    def _set_accent(self, color):
        self.accent = color
        self._refresh_accent()

    def _refresh_accent(self):
        for color, button in self.accent_buttons.items():
            selected = str(color).lower() == str(self.accent).lower()
            border = "#ffffff" if selected else "rgba(255,255,255,0.20)"
            width = 3 if selected else 1
            button.setStyleSheet(
                f"QPushButton {{ background: {color}; border: {width}px solid {border};"
                f" border-radius: 7px; padding: 0; }}")

    # ------------------------------------------------------------ navegação
    def _render(self):
        total = self.stack.count()
        current = self.stack.currentIndex() + 1
        self.step_label.setText(_setup_tr(self.config, "step").format(
            current=current, total=total))
        self.back_button.setEnabled(current > 1)
        self.next_button.setText(tr(self.config, "tour_finish" if current == total else "tour_next"))

    def _back(self):
        if self.stack.currentIndex() > 0:
            self.stack.setCurrentIndex(self.stack.currentIndex() - 1)
            self._render()

    def _next(self):
        if self.stack.currentIndex() < self.stack.count() - 1:
            self.stack.setCurrentIndex(self.stack.currentIndex() + 1)
            self._render()
        else:
            self._finish()

    def _finish(self):
        config = copy.deepcopy(self.main_window.current_config)
        ui = config.setdefault("ui", {})
        config["language"] = str(self.language.currentData())
        config.setdefault("theme", {})["accent"] = self.accent
        config.setdefault("background", {})["preset"] = str(self.preset.currentData())
        ui["layout"] = str(self.layout_choice.currentData())
        ui["scale"] = int(self.scale_control.value())
        config["temperature_unit"] = str(self.units.currentData())
        ui["hidden_cards"] = [key for key, box in self.card_boxes.items() if not box.isChecked()]
        ui["hidden_gpus"] = [ident for ident, box in self.gpu_boxes.items() if not box.isChecked()]
        ui["tray_enabled"] = bool(self.tray.isChecked())
        ui["tray_temperature"] = bool(self.tray_temp.isChecked())
        ui["notify_critical"] = bool(self.notify.isChecked())
        ui["setup_completed"] = True
        config["start_with_windows"] = bool(self.autostart.isChecked())
        self.main_window.save_settings_config(config)
        self.main_window._apply_autostart()
        self.main_window._apply_tray()
        self.accept()


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self._baseline_config = copy.deepcopy(main_window.current_config)
        self.accent_value = main_window.current_config.get("theme", {}).get("accent", ACCENT)
        self.setWindowTitle(tr(main_window.current_config, "settings_title"))
        self.setMinimumSize(720, 460)
        self.resize(790, 540)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header_host = QtWidgets.QWidget()
        header = QtWidgets.QHBoxLayout(header_host)
        header.setContentsMargins(22, 18, 22, 8)
        header.addWidget(_dialog_header(
            tr(main_window.current_config, "settings_title"),
            tr(main_window.current_config, "settings_subtitle")))
        header.addStretch(1)
        root.addWidget(header_host)

        body = QtWidgets.QWidget()
        body_layout = QtWidgets.QVBoxLayout(body)
        body_layout.setContentsMargins(12, 4, 18, 4)
        self.tabs = _SidebarTabs()
        body_layout.addWidget(self.tabs)
        root.addWidget(body, 1)

        appearance = QtWidgets.QWidget()
        appearance_layout = QtWidgets.QVBoxLayout(appearance)
        appearance_layout.setContentsMargins(14, 8, 10, 8)
        appearance_layout.setSpacing(9)
        self.card_slider = self._add_slider(appearance_layout, tr(main_window.current_config, "card_transparency"), 0, 80,
                                            main_window.card_transparency)
        self.bg_slider = self._add_slider(appearance_layout, tr(main_window.current_config, "background_opacity"), 0, 100,
                                          main_window.dashboard.background_opacity)
        bg_row = QtWidgets.QHBoxLayout()
        self.background_path = QtWidgets.QLineEdit(main_window.background_path)
        self.background_path.setPlaceholderText(tr(main_window.current_config, "background_image_optional"))
        browse = QtWidgets.QPushButton(tr(main_window.current_config, "choose_image"))
        browse.clicked.connect(self._choose_background)
        bg_row.addWidget(self.background_path, 1)
        bg_row.addWidget(browse)
        appearance_layout.addLayout(bg_row)
        preset_row = QtWidgets.QHBoxLayout()
        preset_label = QtWidgets.QLabel(tr(main_window.current_config, "background_theme"))
        self.background_preset = QtWidgets.QComboBox()
        for code, label in (("dark_tech", "Dark Tech"), ("cyber", "Cyber"),
                            ("neon", "Neon"), ("matrix", "Matrix")):
            self.background_preset.addItem(label, code)
        initial_preset = main_window.current_config.get("background", {}).get("preset", "dark_tech")
        self.background_preset.setCurrentIndex(max(0, self.background_preset.findData(initial_preset)))
        preset_row.addWidget(preset_label)
        preset_row.addWidget(self.background_preset, 1)
        appearance_layout.addLayout(preset_row)
        self.card_slider.valueChanged.connect(self._change_card_alpha)
        self.bg_slider.valueChanged.connect(self._change_bg_opacity)
        self.background_preset.currentIndexChanged.connect(self._change_background_preset)

        accent_label = QtWidgets.QLabel(tr(main_window.current_config, "accent"))
        appearance_layout.addWidget(accent_label)
        accent_row = QtWidgets.QHBoxLayout()
        accent_row.setSpacing(8)
        self.accent_buttons = {}
        for color in ("#8b5cf6", "#22d3ee", "#34d399", "#fbbf24", "#f472b6", "#60a5fa"):
            button = QtWidgets.QPushButton("")
            button.setFixedSize(34, 24)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, value=color: self._set_accent(value))
            accent_row.addWidget(button)
            self.accent_buttons[color] = button
        accent_row.addStretch(1)
        accent_hint = QtWidgets.QLabel(tr(main_window.current_config, "accent_hint"))
        accent_hint.setObjectName("secondaryLabel")
        accent_row.addWidget(accent_hint)
        appearance_layout.addLayout(accent_row)
        self._refresh_accent_buttons()

        note = QtWidgets.QLabel(tr(main_window.current_config, "settings_advanced_note"))
        note.setWordWrap(True)
        note.setObjectName("secondaryLabel")
        appearance_layout.addWidget(note)
        advanced = QtWidgets.QPushButton(tr(main_window.current_config, "advanced_settings"))
        advanced.clicked.connect(self._open_advanced)
        appearance_layout.addWidget(advanced)
        appearance_layout.addStretch(1)
        self.tabs.addTab(appearance, tr(main_window.current_config, "appearance_tab"))

        components = QtWidgets.QWidget()
        components_root = QtWidgets.QVBoxLayout(components)
        components_note = QtWidgets.QLabel(tr(main_window.current_config, "component_names_help"))
        components_note.setWordWrap(True)
        components_note.setObjectName("secondaryLabel")
        components_root.addWidget(components_note)
        names = main_window.current_config.get("component_names", {})
        self.component_fields = {}
        self.dimm_fields = {}
        form_widget = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(form_widget)
        self.component_form = form
        cooling = QtWidgets.QLineEdit(main_window.current_config.get("cooling", {}).get("name", ""))
        form.addRow(tr(main_window.current_config, "cooling_label"), cooling)
        self.component_fields["cooling"] = cooling
        for key, label_key in (("cpu", "cpu_label"), ("memory", "memory_label")):
            field = QtWidgets.QLineEdit(names.get(key, ""))
            form.addRow(tr(main_window.current_config, label_key), field)
            self.component_fields[key] = field
        gpu_names = names.get("gpus") if isinstance(names.get("gpus"), dict) else {}
        detected_gpu_count = max(1, min(4, int(getattr(main_window, "detected_gpu_count", 1) or 1)))
        self.detected_gpu_count = detected_gpu_count
        self.gpu_fields = {}
        self.gpu_form_rows = {}
        for index in range(1, detected_gpu_count + 1):
            value = gpu_names.get(str(index))
            if not value and index == 1:
                value = names.get("gpu", "")
            field = QtWidgets.QLineEdit(value or "")
            field.setMaximumWidth(320)
            label = tr(main_window.current_config, "gpu_label")
            if detected_gpu_count > 1:
                label = f"{label} {index}"
            detected_names = getattr(getattr(main_window, "dashboard", None), "_current_gpus", []) or []
            if index - 1 < len(detected_names):
                hint = str(detected_names[index - 1].get("name") or "").strip()
                if hint:
                    label = f"{label} — {hint}"
            form.addRow(label, field)
            self.gpu_fields[str(index)] = field
            self.gpu_form_rows[str(index)] = field
        dimms = names.get("dimms", {})
        detected_dimm_count = max(0, min(8, int(getattr(main_window, "detected_dimm_count", 0))))
        self.detected_dimm_count = detected_dimm_count
        self.dimm_note = None
        self.dimm_form_rows = {}
        for index in range(1, detected_dimm_count + 1):
            field = QtWidgets.QLineEdit(dimms.get(str(index), ""))
            field.setMaximumWidth(320)
            form.addRow(f"DIMM {index}", field)
            self.dimm_fields[str(index)] = field
            self.dimm_form_rows[str(index)] = field
        if detected_dimm_count == 0:
            self.dimm_note = QtWidgets.QLabel(tr(main_window.current_config, "dimms_not_detected"))
            self.dimm_note.setObjectName("secondaryLabel")
            form.addRow(self.dimm_note)
        for field in self.component_fields.values():
            field.setMaximumWidth(320)
        form_widget.setMaximumWidth(520)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_widget)
        components_root.addWidget(scroll, 1)
        self.component_status = QtWidgets.QLabel("")
        self.component_status.setObjectName("secondaryLabel")
        self.tabs.addTab(components, tr(main_window.current_config, "components_tab"))

        interface = QtWidgets.QWidget()
        interface_layout = QtWidgets.QVBoxLayout(interface)
        interface_layout.setContentsMargins(14, 8, 10, 8)
        interface_layout.setSpacing(12)
        interface_layout.addWidget(_section_label(tr(main_window.current_config, "interface_tab")))
        interface_form = QtWidgets.QFormLayout()
        interface_form.setSpacing(10)
        self.language = QtWidgets.QComboBox()
        for code, label in (("auto", tr(main_window.current_config, "auto")), ("pt", "Português"),
                            ("en", "English"), ("fr", "Français"), ("de", "Deutsch"), ("es", "Español")):
            self.language.addItem(label, code)
        self.language.setCurrentIndex(max(0, self.language.findData(
            main_window.current_config.get("language", "auto"))))
        self.layout_choice = QtWidgets.QComboBox()
        self.layout_choice.addItem(tr(main_window.current_config, "adaptive_layout"), "2x2")
        self.layout_choice.addItem(tr(main_window.current_config, "one_column"), "single")
        ui_config = main_window.current_config.get("ui", {})
        self.layout_choice.setCurrentIndex(max(0, self.layout_choice.findData(
            ui_config.get("layout", "2x2"))))
        self.scale_control = QtWidgets.QSpinBox()
        self.scale_control.setRange(25, 125)
        self.scale_control.setSuffix(" %")
        self.scale_control.setValue(int(ui_config.get("scale", 100)))
        self.refresh_control = QtWidgets.QDoubleSpinBox()
        self.refresh_control.setRange(0.5, 30.0)
        self.refresh_control.setSingleStep(0.5)
        self.refresh_control.setSuffix(" s")
        self.refresh_control.setValue(float(main_window.current_config.get("refresh_seconds", 2)))
        interface_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft |
                                         QtCore.Qt.AlignmentFlag.AlignVCenter)
        interface_form.setFieldGrowthPolicy(
            QtWidgets.QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        for control in (self.language, self.layout_choice,
                        self.scale_control, self.refresh_control):
            control.setFixedWidth(300)
        interface_form.addRow(tr(main_window.current_config, "language"), self.language)
        interface_form.addRow(tr(main_window.current_config, "layout"), self.layout_choice)
        interface_form.addRow(tr(main_window.current_config, "interface_scale"), self.scale_control)
        interface_form.addRow(tr(main_window.current_config, "refresh_interval"), self.refresh_control)
        interface_layout.addLayout(interface_form)
        interface_layout.addStretch(1)
        self.tabs.addTab(interface, tr(main_window.current_config, "interface_tab"))

        system = QtWidgets.QWidget()
        system_layout = QtWidgets.QVBoxLayout(system)
        system_layout.setContentsMargins(14, 8, 10, 8)
        system_layout.setSpacing(12)
        system_layout.addWidget(_section_label(tr(main_window.current_config, "system_tab")))
        about = QtWidgets.QLabel(
            f"<b>Nexus Pulse</b> · v{APP_DISPLAY_VERSION}<br>"
            f"{tr(main_window.current_config, 'about_engine')}")
        about.setObjectName("secondaryLabel")
        about.setWordWrap(True)
        system_layout.addWidget(about)
        for label_key, callback in (
                ("setup_menu", main_window.open_setup),
                ("menu_updates", main_window._check_updates),
                ("menu_whats_new", main_window.open_whats_new),
                ("menu_advanced", lambda: self._open_advanced()),
                ("menu_logs", main_window._open_log_folder)):
            button = QtWidgets.QPushButton(tr(main_window.current_config, label_key))
            button.setObjectName("ghostButton")
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(callback)
            system_layout.addWidget(button)
        system_layout.addStretch(1)
        self.tabs.addTab(system, tr(main_window.current_config, "system_tab"))

        footer_host = QtWidgets.QWidget()
        footer = QtWidgets.QHBoxLayout(footer_host)
        footer.setContentsMargins(22, 8, 22, 16)
        footer.setSpacing(8)
        footer.addWidget(self.component_status, 1)
        self.cancel_button = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "cancel"))
        self.apply_button = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "apply"))
        self.save_button = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "save"))
        _style_dialog_buttons(self.save_button, (self.cancel_button, self.apply_button))
        self.cancel_button.clicked.connect(self._cancel)
        self.apply_button.clicked.connect(self._apply_changes)
        self.save_button.clicked.connect(self._save_and_close)
        self.rejected.connect(self._restore_preview)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.apply_button)
        footer.addWidget(self.save_button)
        root.addWidget(footer_host)

    def _add_slider(self, layout, title, minimum, maximum, value):
        label = QtWidgets.QLabel(f"{title}: {value}%")
        layout.addWidget(label)
        slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(value)
        slider.valueChanged.connect(lambda v, lbl=label, t=title: lbl.setText(f"{t}: {v}%"))
        layout.addWidget(slider)
        return slider

    def _change_card_alpha(self, value):
        self.main_window.card_transparency = value
        self.main_window._visual_settings_pending["card_transparency"] = int(value)
        self.main_window.dashboard.set_card_alpha(value, self.main_window.theme.get("card_bg", CARD), self.main_window.theme.get("accent", ACCENT))

    def _change_bg_opacity(self, value):
        self.main_window.dashboard.background_opacity = value
        self.main_window._visual_settings_pending["background_opacity"] = int(value)
        self.main_window.dashboard.update()

    def _change_background_preset(self, _index):
        preset = self.background_preset.currentData()
        if not preset:
            return
        self.main_window.dashboard.background_preset = preset
        self.main_window.dashboard.update()
        self.main_window._visual_settings_pending["preset"] = preset
        if self.background_path.text():
            self.background_path.clear()
            self.main_window.background_path = ""
            self.main_window.dashboard.set_background_image("")
        self.main_window._visual_settings_pending["path"] = ""
        self.main_window._visual_settings_pending["mode"] = "theme"

    def _set_accent(self, color):
        self.accent_value = color
        self._refresh_accent_buttons()
        config = copy.deepcopy(self.main_window.current_config)
        config.setdefault("theme", {})["accent"] = color
        self.main_window.current_config = config
        self.main_window._sync_config(config)

    def _refresh_accent_buttons(self):
        for color, button in self.accent_buttons.items():
            selected = str(color).lower() == str(self.accent_value).lower()
            border = "#ffffff" if selected else "rgba(255,255,255,0.20)"
            width = 3 if selected else 1
            button.setStyleSheet(
                f"QPushButton {{ background: {color}; border: {width}px solid {border};"
                f" border-radius: 7px; padding: 0; }}")

    def _choose_background(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr(self.main_window.current_config, "choose_background_title"), self.background_path.text(),
            tr(self.main_window.current_config, "image_filter"))
        if path:
            self.background_path.setText(path)
            self.main_window.background_path = path
            self.main_window._visual_settings_pending["path"] = path
            self.main_window._visual_settings_pending["mode"] = "custom"
            self.main_window.dashboard.set_background_image(path)

    def _make_config(self):
        config = copy.deepcopy(self.main_window.current_config)
        names = config.setdefault("component_names", {})
        saved_dimms = dict(names.get("dimms", {}))
        saved_dimms.update({key: field.text().strip() for key, field in self.dimm_fields.items()})
        names["dimms"] = saved_dimms
        config.setdefault("cooling", {})["name"] = self.component_fields["cooling"].text().strip()
        for key in ("cpu", "memory"):
            names[key] = self.component_fields[key].text().strip()
        saved_gpus = dict(names.get("gpus", {})) if isinstance(names.get("gpus"), dict) else {}
        saved_gpus.update({key: field.text().strip() for key, field in self.gpu_fields.items()})
        names["gpus"] = saved_gpus
        names["gpu"] = saved_gpus.get("1", "")
        config.setdefault("theme", {})["accent"] = self.accent_value
        background = config.setdefault("background", {})
        path = self.background_path.text().strip()
        background.update({
            "mode": "custom" if path else "theme", "path": path,
            "preset": self.background_preset.currentData() or "dark_tech",
            "card_transparency": self.card_slider.value(),
            "background_opacity": self.bg_slider.value(),
        })
        ui = config.setdefault("ui", {})
        ui["layout"] = self.layout_choice.currentData() or "2x2"
        ui["scale"] = max(25, min(125, int(self.scale_control.value())))
        config["language"] = self.language.currentData() or "auto"
        config["refresh_seconds"] = float(self.refresh_control.value())
        return config

    def _apply_changes(self):
        if self.main_window._settings_save_timer.isActive():
            self.main_window._settings_save_timer.stop()
        config = self._make_config()
        self.main_window._visual_settings_pending.update(config.get("background", {}))
        self.main_window.save_settings_config(config)
        self._baseline_config = copy.deepcopy(config)
        self.component_status.setText(tr(self.main_window.current_config, "applied"))

    def _save_and_close(self):
        self._apply_changes()
        self.accept()

    def _cancel(self):
        self.reject()

    def _restore_preview(self):
        self.main_window._settings_save_timer.stop()
        self.main_window._visual_settings_pending.clear()
        self.main_window._sync_config(self._baseline_config)

    def update_detected_dimm_count(self, count):
        count = max(0, min(8, int(count or 0)))
        if count == self.detected_dimm_count:
            return
        dimms = self.main_window.current_config.get("component_names", {}).get("dimms", {})
        for key, field in list(self.dimm_form_rows.items()):
            if int(key) > count:
                self.component_form.removeRow(field)
                self.dimm_form_rows.pop(key, None)
                self.dimm_fields.pop(key, None)
        if count == 0:
            if self.dimm_note is None:
                self.dimm_note = QtWidgets.QLabel(tr(self.main_window.current_config, "dimms_not_detected"))
                self.dimm_note.setObjectName("secondaryLabel")
                self.component_form.addRow(self.dimm_note)
        else:
            if self.dimm_note is not None:
                self.component_form.removeRow(self.dimm_note)
                self.dimm_note.deleteLater()
                self.dimm_note = None
            for index in range(1, count + 1):
                key = str(index)
                if key not in self.dimm_form_rows:
                    field = QtWidgets.QLineEdit(dimms.get(key, ""))
                    field.setMaximumWidth(320)
                    self.component_form.addRow(f"DIMM {index}", field)
                    self.dimm_form_rows[key] = field
                    self.dimm_fields[key] = field
        self.detected_dimm_count = count

    def update_detected_gpu_count(self, count):
        count = max(1, min(4, int(count or 1)))
        if count == self.detected_gpu_count:
            return
        names = self.main_window.current_config.get("component_names", {})
        gpu_names = names.get("gpus") if isinstance(names.get("gpus"), dict) else {}
        for key, field in list(self.gpu_form_rows.items()):
            if int(key) > count:
                self.component_form.removeRow(field)
                self.gpu_form_rows.pop(key, None)
                self.gpu_fields.pop(key, None)
        for index in range(1, count + 1):
            key = str(index)
            if key not in self.gpu_form_rows:
                value = gpu_names.get(key)
                if not value and index == 1:
                    value = names.get("gpu", "")
                field = QtWidgets.QLineEdit(value or "")
                field.setMaximumWidth(320)
                label = tr(self.main_window.current_config, "gpu_label")
                if count > 1:
                    label = f"{label} {index}"
                detected_names = getattr(getattr(self.main_window, "dashboard", None), "_current_gpus", []) or []
                if index - 1 < len(detected_names):
                    hint = str(detected_names[index - 1].get("name") or "").strip()
                    if hint:
                        label = f"{label} — {hint}"
                self.component_form.addRow(label, field)
                self.gpu_form_rows[key] = field
                self.gpu_fields[key] = field
        detected_names = getattr(getattr(self.main_window, "dashboard", None), "_current_gpus", []) or []
        for key, field in self.gpu_form_rows.items():
            label_widget = self.component_form.labelForField(field)
            if label_widget is not None:
                label = tr(self.main_window.current_config, "gpu_label")
                if count > 1:
                    label = f"{label} {key}"
                index = int(key) - 1
                if index < len(detected_names):
                    hint = str(detected_names[index].get("name") or "").strip()
                    if hint:
                        label = f"{label} — {hint}"
                label_widget.setText(label)
        self.detected_gpu_count = count

    def _open_advanced(self):
        self._apply_changes()
        AdvancedSettingsDialog(self.main_window).exec()
        self._baseline_config = copy.deepcopy(self.main_window.current_config)

_UPDATE_HELPER_SCRIPT = r"""
param(
    [Parameter(Mandatory = $true)][string]$Zip,
    [Parameter(Mandatory = $true)][string]$AppDir,
    [Parameter(Mandatory = $true)][string]$Pythonw,
    [Parameter(Mandatory = $true)][string]$Script,
    [string]$Sha256 = '',
    [int]$WaitSeconds = 90,
    [switch]$NoRestart
)
$ErrorActionPreference = 'Stop'

# Em Program Files a pasta não é gravável por um processo normal: relança elevado.
function Test-AppDirWritable([string]$Dir) {
    try {
        $probe = Join-Path $Dir ('.nexus-write-' + [guid]::NewGuid().ToString('N') + '.tmp')
        [IO.File]::WriteAllText($probe, 'x')
        Remove-Item -LiteralPath $probe -Force
        return $true
    } catch { return $false }
}
if (-not (Test-AppDirWritable $AppDir)) {
    # Start-Process joins -ArgumentList with spaces; quote values that contain spaces.
    function Quote-Arg([string]$Value) {
        if ($Value -match '[\s"]') { return '"' + ($Value -replace '"', '\"') + '"' }
        return $Value
    }
    $argumentos = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Quote-Arg $PSCommandPath),
                    '-Zip', (Quote-Arg $Zip), '-AppDir', (Quote-Arg $AppDir),
                    '-Pythonw', (Quote-Arg $Pythonw), '-Script', (Quote-Arg $Script),
                    '-Sha256', $Sha256, '-WaitSeconds', $WaitSeconds)
    if ($NoRestart) { $argumentos += '-NoRestart' }
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $argumentos
    exit 0
}

$logDir = Join-Path $env:LOCALAPPDATA 'NexusSystemMonitor'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logPath = Join-Path $logDir 'update.log'
function Write-Log([string]$Message) {
    Add-Content -LiteralPath $logPath -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $Message) -Encoding UTF8
}
Write-Log "Atualização iniciada: $Zip"
if (-not (Test-Path -LiteralPath $Zip)) { Write-Log 'Zip não encontrado.'; exit 1 }
if ($Sha256) {
    $actualHash = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $Sha256.ToLowerInvariant()) {
        Write-Log 'SHA256 do zip não corresponde ao esperado; atualização cancelada.'
        exit 2
    }
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    $running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$AppDir*" }
    if (-not $running) { break }
    Start-Sleep -Milliseconds 700
}
Write-Log 'Aplicação fechada (ou tempo de espera esgotado).'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $AppDir "backup-update-$stamp"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach ($pattern in @('*.pyw', '*.py', '*.md', '*.txt', '*.vbs', '*.ico')) {
    Get-ChildItem -LiteralPath $AppDir -Filter $pattern -File -ErrorAction SilentlyContinue |
        Copy-Item -Destination $backup -Force
}
$temp = Join-Path $env:TEMP ("NexusPulseUpdate-" + $stamp)
if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
Expand-Archive -LiteralPath $Zip -DestinationPath $temp -Force
$source = $temp
$children = @(Get-ChildItem -LiteralPath $temp)
if ($children.Count -eq 1 -and $children[0].PSIsContainer) { $source = $children[0].FullName }
$robocopyArgs = @(
    $source, $AppDir, '/E',
    '/XF', 'nexus_config*.json', 'kraken_config*.json', '*.log', '*.pyc',
    '/XD', 'backup*', '__pycache__', '.git', 'tests', 'dependencies\librehardwaremonitor',
    '/NFL', '/NDL', '/NJH', '/NJS', '/NP'
)
& robocopy @robocopyArgs | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Log "robocopy falhou: $LASTEXITCODE"; exit 1 }
Get-ChildItem -LiteralPath $AppDir -Directory -Filter 'backup-*' -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -Skip 2 |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
if (-not $NoRestart) {
    Start-Process -FilePath $Pythonw -ArgumentList ('"' + $Script + '"') -WorkingDirectory $AppDir
    Write-Log 'Atualização concluída; aplicação reaberta.'
} else {
    Write-Log 'Atualização concluída (sem reinício).'
}
exit 0
"""


_UPDATE_HELPER_PY = r'''import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ALLOWED_FILES = {
    "NexusPulse.pyw", "nexus_sensor_engine.py", "nexus_update_crypto.py",
    "nexus_linux_sensors.py", "Nexus.ico",
}
ALLOWED_SUFFIXES = (".md", ".txt", ".vbs")
MAX_ENTRIES = 64
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024


def _log(log_dir, message):
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "update.log"), "a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except OSError:
        pass


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _trim_backups(app_dir, keep=2):
    try:
        names = sorted(
            (name for name in os.listdir(app_dir) if name.startswith("backup-update-")),
            reverse=True,
        )
    except OSError:
        return
    for name in names[keep:]:
        shutil.rmtree(os.path.join(app_dir, name), ignore_errors=True)


def main(argv):
    if len(argv) < 8:
        return 2
    zip_path, app_dir, python_exe, script_path, expected, log_dir, pid_text = argv[1:8]
    _log(log_dir, "Atualização iniciada: " + zip_path)
    if not os.path.isfile(zip_path):
        _log(log_dir, "Zip não encontrado.")
        return 1
    if expected and _sha256(zip_path) != expected.lower():
        _log(log_dir, "SHA256 do zip não corresponde ao esperado; atualização cancelada.")
        return 2
    try:
        pid = int(pid_text)
    except ValueError:
        pid = 0
    deadline = time.time() + 90
    while pid > 0 and time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            pass
        else:
            try:
                with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as handle:
                    fields = handle.read().split()
                if len(fields) > 2 and fields[2] == "Z":
                    break
            except OSError:
                break
            time.sleep(0.25)
    _log(log_dir, "Aplicação fechada (ou tempo de espera esgotado).")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            names = set()
            total = 0
            if not infos:
                raise ValueError("Zip de atualização vazio.")
            if len(infos) > MAX_ENTRIES:
                raise ValueError("Zip de atualização tem demasiados ficheiros.")
            for info in infos:
                name = info.filename
                if (not name or "/" in name or "\\" in name or ":" in name
                        or name.startswith(".")):
                    raise ValueError("Ficheiro fora da raiz do update: " + name)
                if name in names:
                    raise ValueError("Ficheiro duplicado no update: " + name)
                mode = (info.external_attr >> 16) & 0o170000
                if mode and mode != 0o100000:
                    raise ValueError("Tipo de ficheiro não permitido no update: " + name)
                if not (name in ALLOWED_FILES
                        or name.lower().endswith(ALLOWED_SUFFIXES)):
                    raise ValueError("Ficheiro não permitido no update: " + name)
                total += info.file_size
                if info.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    raise ValueError("Zip de atualização demasiado grande.")
                names.add(name)
            missing = {"NexusPulse.pyw", "nexus_sensor_engine.py"} - names
            if missing:
                raise ValueError("Zip de atualização sem ficheiros essenciais.")
            stamp = time.strftime("%Y%m%d-%H%M%S")
            backup_dir = os.path.join(app_dir, "backup-update-" + stamp)
            os.makedirs(backup_dir, exist_ok=True)
            for name in names:
                current = os.path.join(app_dir, name)
                if os.path.isfile(current):
                    shutil.copy2(current, os.path.join(backup_dir, name))
            staged = tempfile.mkdtemp(prefix=".nexus-update-", dir=app_dir)
            try:
                for info in infos:
                    target = os.path.join(staged, info.filename)
                    with archive.open(info) as source, open(target, "wb") as destination:
                        shutil.copyfileobj(source, destination)
                for info in infos:
                    os.replace(os.path.join(staged, info.filename),
                               os.path.join(app_dir, info.filename))
            finally:
                shutil.rmtree(staged, ignore_errors=True)
            _trim_backups(app_dir)
    except Exception as exc:
        _log(log_dir, "Falha ao aplicar atualização: " + str(exc))
        return 1
    try:
        subprocess.Popen(
            [python_exe, script_path], cwd=app_dir, close_fds=True,
            start_new_session=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        _log(log_dir, "Falha ao reabrir a aplicação: " + str(exc))
        return 1
    _log(log_dir, "Atualização concluída; aplicação reaberta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''


def _is_remote_url(value):
    return bool(re.match(r"^[a-z][a-z0-9+.-]*://", str(value or "").strip(), re.IGNORECASE))


def _update_manifest_source(config):
    """URL configurado ou update.json ao lado da app (testes locais)."""
    configured = str((config.get("update") or {}).get("manifest_url") or "").strip()
    if configured:
        return configured
    for candidate in (os.path.join(APP_DIR, "update.json"),
                      os.path.join(LOCAL_DATA_DIR, "update.json")):
        if os.path.isfile(candidate):
            return candidate
    return ""


def _load_update_manifest(source):
    source = str(source or "").strip()
    if _is_remote_url(source):
        if not source.lower().startswith("https://"):
            raise ValueError("O manifesto de atualizações remoto tem de usar HTTPS.")
        with urllib.request.urlopen(source, timeout=20) as response:
            manifest = json.loads(response.read().decode("utf-8-sig"))
    else:
        path = source[7:] if source.lower().startswith("file://") else source
        with open(path, "r", encoding="utf-8-sig") as handle:
            manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ValueError("Manifesto de atualização inválido.")
    return manifest


def _validate_update_manifest(manifest, source, public_key=None):
    """Valida sha256 e assinatura; devolve (version, sha256)."""
    if not isinstance(manifest, dict):
        raise ValueError("Manifesto de atualização inválido.")
    version = str(manifest.get("version") or "").strip()
    digest = str(manifest.get("sha256") or "").strip().lower()
    if not version:
        raise ValueError("Versão em falta no manifesto.")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Manifesto sem sha256 válido.")
    signature = str(manifest.get("signature") or "").strip().lower()
    remote = _is_remote_url(source)
    if remote and not signature:
        raise ValueError("Manifesto remoto sem assinatura.")
    if signature:
        key = UPDATE_SIGNING_PUBLIC_KEY if public_key is None else public_key
        if not key:
            raise ValueError("Chave pública de atualizações não configurada.")
        payload = update_signing_payload(version, digest)
        if not verify_update_signature(payload, signature, key):
            raise ValueError("Assinatura do manifesto inválida.")
    return version, digest


def _update_asset_url(manifest, source):
    url = str(manifest.get("url") or "").strip()
    if not url:
        return ""
    if _is_remote_url(url):
        if not url.lower().startswith("https://"):
            raise ValueError("O download de atualizações remotas tem de usar HTTPS.")
        return url
    if _is_remote_url(source):
        if not str(source).lower().startswith("https://"):
            raise ValueError("Manifesto remoto tem de usar HTTPS.")
        return str(source).rsplit("/", 1)[0] + "/" + url.lstrip("/")
    base = os.path.dirname(os.path.abspath(source[7:] if str(source).lower().startswith("file://") else source))
    candidate = os.path.abspath(os.path.join(base, url.replace("/", os.sep)))
    if os.path.commonpath([base, candidate]) != base:
        raise ValueError("URL local do update fora da pasta do manifesto.")
    return candidate


_UPDATE_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024


def _download_file(url, target, progress=None, max_bytes=_UPDATE_MAX_DOWNLOAD_BYTES):
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    text = str(url or "").strip()
    if _is_remote_url(text):
        if not text.lower().startswith("https://"):
            raise ValueError("O download remoto de atualizações tem de usar HTTPS.")
        with urllib.request.urlopen(text, timeout=45) as response, open(target, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            if max_bytes and total > max_bytes:
                raise ValueError("Atualização demasiado grande.")
            done = 0
            while True:
                chunk = response.read(262144)
                if not chunk:
                    break
                done += len(chunk)
                if max_bytes and done > max_bytes:
                    raise ValueError("Atualização demasiado grande.")
                handle.write(chunk)
                if progress is not None:
                    progress(done, total)
        return target
    # Manifesto/zip locais (testes e atualizações offline).
    source_path = text[7:] if text.lower().startswith("file://") else text
    total = os.path.getsize(source_path)
    if max_bytes and total > max_bytes:
        raise ValueError("Atualização demasiado grande.")
    done = 0
    with open(source_path, "rb") as source, open(target, "wb") as handle:
        while True:
            chunk = source.read(262144)
            if not chunk:
                break
            handle.write(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)
    return target


def _validate_update_zip(path, max_entries=64, max_total_bytes=_UPDATE_MAX_DOWNLOAD_BYTES):
    """Aceita apenas um zip plano com os ficheiros de app/documentação esperados."""
    names = set()
    total = 0
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if not infos:
                raise ValueError("Zip de atualização vazio.")
            if len(infos) > max_entries:
                raise ValueError("Zip de atualização com demasiados ficheiros.")
            for info in infos:
                name = info.filename
                if info.is_dir():
                    continue
                if "/" in name or "\\" in name or name.startswith(".") or ":" in name:
                    raise ValueError(f"Ficheiro fora da raiz do update: {name}")
                if name in names:
                    raise ValueError(f"Ficheiro duplicado no update: {name}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode and mode != 0o100000:
                    raise ValueError(f"Tipo de ficheiro não permitido no update: {name}")
                allowed = name in UPDATE_ALLOWED_FILES or name.lower().endswith(UPDATE_ALLOWED_SUFFIXES)
                if not allowed:
                    raise ValueError(f"Ficheiro não permitido no update: {name}")
                total += info.file_size
                if info.file_size > 16 * 1024 * 1024 or total > max_total_bytes:
                    raise ValueError("Zip de atualização demasiado grande.")
                names.add(name)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Zip de atualização inválido: {exc}") from exc
    missing = {"NexusPulse.pyw", "nexus_sensor_engine.py"} - names
    if missing:
        raise ValueError("Zip de atualização sem ficheiros essenciais: " + ", ".join(sorted(missing)))
    return sorted(names)


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _persist_qt_config(config):
    retention = max(1, min(10, int(config.get("backup_retention", 1))))
    config["backup_retention"] = retention
    os.makedirs(os.path.dirname(os.path.abspath(CONFIG_PATH)), exist_ok=True)
    _backup_config_file(CONFIG_PATH, retention)
    temp_path = CONFIG_PATH + ".writing"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, ensure_ascii=False)
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass
    os.replace(temp_path, CONFIG_PATH)
    _trim_config_backups(os.path.dirname(CONFIG_PATH), retention)


class BackendRuntime(QtCore.QThread):
    """Headless sensor/control worker; only the Qt window is user-visible."""
    bridge_ready = QtCore.Signal(object)
    bridge_readings = QtCore.Signal(object)
    bridge_status = QtCore.Signal(str)
    bridge_error = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.actions = queue.Queue()
        self._wake = threading.Event()
        self._stopping = False
        self.engine = None
        self._gpu_memory_target = ""
        self._gpu_memory_bytes = None
        self._gpu_sensor_signature = None
        self._sensor_diagnostic_signature = None
        self.sensor_engine = SensorEngine()
        self._sensor_providers_initialized = False

    def invoke(self, method, *args):
        self.actions.put((method, args))
        self._wake.set()

    def stop(self):
        self._stopping = True
        self._wake.set()

    def run(self):
        try:
            self.engine = self._create_engine()
            self.bridge_ready.emit({"config": copy.deepcopy(self.engine.config)})
            self._initialize_hardware(self.engine)
            self._process_actions()
            next_read = 0.0
            last_read_error = None
            while not self._stopping:
                self._process_actions()
                now = time.monotonic()
                if now >= next_read:
                    try:
                        self._read_and_emit()
                        last_read_error = None
                    except Exception as exc:
                        # Sensor polling is recoverable: a single bad HWiNFO/liquidctl
                        # cycle must not terminate the worker or produce modal popups.
                        message = f"{type(exc).__name__}: {exc}"
                        _write_runtime_log("Backend sensor refresh", exc)
                        if message != last_read_error:
                            self.bridge_status.emit(
                                f"{tr(self.engine.config, 'sensor_engine_prefix')}: {message} · {tr(self.engine.config, 'see_runtime_log')}"
                            )
                            last_read_error = message
                    interval = max(0.5, float(self.engine.config.get("refresh_seconds", 2)))
                    next_read = time.monotonic() + interval
                self._wake.wait(max(0.05, min(0.5, next_read - time.monotonic())))
                self._wake.clear()
        except Exception as exc:
            _write_runtime_log("Backend startup", exc)
            self.bridge_error.emit(f"{type(exc).__name__}: {exc} · {tr(getattr(self.engine, 'config', {}), 'see_runtime_log')}")
        finally:
            try:
                self.sensor_engine.close()
            except Exception as exc:
                _write_runtime_log("Sensor provider shutdown", exc)

    def _create_engine(self):
        engine = KrakenMonitor.__new__(KrakenMonitor)
        engine.config = load_config()
        engine.config["_ui_language"] = detect_ui_language(engine.config)
        apply_theme(engine.config.get("theme", {}))
        engine.root = type("HeadlessRoot", (), {"after": lambda *_args, **_kwargs: None})()
        engine._splash_update = lambda title, detail="", *_args: self.bridge_status.emit(f"{title}: {detail}".strip(": "))
        engine._refresh_section_titles = lambda: None
        engine._update_lighting_preview_labels = lambda: None
        engine.set_status = lambda message: self.bridge_status.emit(str(message))
        engine._save_config = lambda: _persist_qt_config(engine.config)
        engine.detected_components = {"cpu": "", "gpu": ""}
        engine.kraken_available = False
        engine.cooling_mode = "detecting"
        engine.kraken_description = ""
        engine.kraken_display_name = "NZXT Kraken"
        engine.kraken_hardware_hint = False
        engine.liquidctl_error = ""
        engine.liquidctl_executable = None
        engine.liquidctl_python = None
        engine.liquidctl_pythonpath = None
        engine.kraken_capabilities = {"pump": False, "fan": False, "ring": False, "logo": False, "sync": False}
        engine.hwinfo_installed = False
        engine.hwinfo_executable = None
        engine.hwinfo_shared_available = False
        engine.core_kinds = {}
        engine.last_temp_names = []
        engine.last_clock_names = []
        engine.last_usage_names = []
        engine.physical_dimm_count = None
        engine.physical_cpu_core_count = None
        engine.detected_dimm_count = 2
        return engine

    def _initialize_hardware(self, engine):
        debug = engine.config.get("debug", {})
        if debug.get("enabled", False):
            self._reset_sensor_providers()
            engine.cooling_mode = debug.get("cooling", "kraken")
            engine.kraken_available = engine.cooling_mode == "kraken"
            engine.kraken_description = "Kraken simulado" if engine.kraken_available else "Refrigeração simulada"
            engine.kraken_capabilities = {"pump": True, "fan": True, "ring": True, "logo": True, "sync": True}
            self.bridge_status.emit(tr(engine.config, "debug_status"))
            return

        self.bridge_status.emit(tr(engine.config, "detecting_sensors"))
        self._initialize_sensor_providers()
        # A primeira leitura acontece já durante o splash: inventário, nomes e
        # contagem de cores vêm exclusivamente do snapshot da engine Nexus.
        try:
            snapshot = self.sensor_engine.poll()
        except Exception as exc:
            snapshot = None
            _write_runtime_log("Primeira leitura da engine Nexus", exc)
        if snapshot is not None:
            self._apply_hardware_identity(snapshot, engine)
        self.bridge_status.emit(tr(engine.config, "engine_inventory"))
        mode = engine.config.get("cooling", {}).get("mode", "auto")
        if mode == "air":
            engine.cooling_mode = "air"
        elif mode == "kraken":
            engine.kraken_available = engine._ensure_liquidctl(allow_install=True)
            if engine.kraken_available:
                output = engine.run_liquidctl(["list", "--json"])
                devices = [item for item in (engine._parse_liquidctl_json(output) or [])
                           if "kraken" in str(item.get("description", "")).lower()]
                if devices:
                    engine._set_kraken_capabilities(devices[0].get("description", ""))
                else:
                    engine.kraken_available = False
                    engine.kraken_hardware_hint = True
            engine.cooling_mode = "kraken" if engine.kraken_available else "air"
        else:
            engine.kraken_available = engine._detect_kraken()
            engine.cooling_mode = "kraken" if engine.kraken_available else "air"

        if engine.kraken_available:
            engine.run_liquidctl(["--match", "kraken", "initialize"], timeout=20)
            if engine.config.get("kraken_control", {}).get("auto_apply", True):
                engine._apply_kraken_configuration(skip_initialize=True)
        self.bridge_status.emit(tr(engine.config, "sensors_ready"))

    def _reset_sensor_providers(self):
        """Fecha fornecedores reais quando o modo DEBUG simulado é ativado."""
        try:
            self.sensor_engine.close()
        except Exception as exc:
            _write_runtime_log("Sensor provider reset", exc)
        self.sensor_engine = SensorEngine()
        self._sensor_providers_initialized = False

    def _create_lhm_provider(self):
        """Prefere o serviço Windows; recai no processo elevado se ele não existir."""
        return create_lhm_provider(APP_DIR, log=_write_runtime_log)

    def _initialize_sensor_providers(self):
        """Inicia o fornecedor da engine Nexus (bridge/serviço LHM)."""
        if self._sensor_providers_initialized:
            return
        self.bridge_status.emit(tr(self.engine.config, "engine_connecting"))
        self.sensor_engine = SensorEngine()
        provider = self._create_lhm_provider()
        self.sensor_engine.register_provider(provider)
        snapshot = self.sensor_engine.initialize()
        self._sensor_providers_initialized = True
        try:
            transport = (provider.health() or {}).get("transport")
        except Exception:
            transport = None
        self._lhm_source_label = {
            "service-pipe": "LHM: serviço",
            "process": "LHM: processo",
        }.get(str(transport or ""), "LHM: —")
        for provider_id, status in snapshot.providers.items():
            if status.last_error:
                _write_runtime_log(f"Sensor provider {provider_id} indisponível: {status.last_error}")

    def _process_actions(self):
        while True:
            try:
                method, args = self.actions.get_nowait()
            except queue.Empty:
                break
            try:
                if callable(method):
                    method(self.engine, *args)
                elif method == "pump":
                    self._set_pump(args[0])
                elif method == "fan_fixed":
                    self._set_fan_fixed(args[0])
                elif method == "fan_curve":
                    self._set_fan_curve(args[0])
                elif method == "led":
                    self._set_led(*args)
                elif method == "settings":
                    self._save_settings(*args)
                elif method == "stop":
                    self._stopping = True
                else:
                    self.bridge_status.emit(f"Ação desconhecida: {method}")
            except Exception as exc:
                self.bridge_status.emit(f"{type(exc).__name__}: {exc}")

    def _save_settings(self, config):
        engine = self.engine
        old_debug = bool(engine.config.get("debug", {}).get("enabled", False))
        old_debug_cooling = engine.config.get("debug", {}).get("cooling", "kraken")
        old_cooling = engine.config.get("cooling", {}).get("mode", "auto")
        engine.config.update(copy.deepcopy(config))
        engine.config["_ui_language"] = detect_ui_language(engine.config)
        apply_theme(engine.config.get("theme", {}))
        engine._save_config()
        if (old_debug != bool(engine.config.get("debug", {}).get("enabled", False))
                or old_cooling != engine.config.get("cooling", {}).get("mode", "auto")
                or (engine.config.get("debug", {}).get("enabled", False)
                    and old_debug_cooling != engine.config.get("debug", {}).get("cooling", "kraken"))):
            self._initialize_hardware(engine)
        self.bridge_status.emit(tr(engine.config, "settings_saved_status"))

    def _set_pump(self, value):
        engine = self.engine
        speed = max(50, min(100, int(str(value).rstrip("%"))))
        engine.config["pump_speed"] = speed
        engine._save_config()
        if engine.kraken_available and engine.kraken_capabilities.get("pump", True) and not engine.config.get("debug", {}).get("enabled", False):
            engine.run_liquidctl(["--match", "kraken", "set", "pump", "speed", str(speed)])

    def _set_fan_fixed(self, value):
        engine = self.engine
        match = re.search(r"(\d+)", str(value))
        if not match:
            return
        duty = max(25, min(100, int(match.group(1))))
        engine.config.setdefault("kraken_control", {})["fan_mode"] = "fixed"
        engine.config["fan_fixed_speed"] = duty
        engine._save_config()
        if engine.kraken_available and engine.kraken_capabilities.get("fan", True) and not engine.config.get("debug", {}).get("enabled", False):
            engine.run_liquidctl(["--match", "kraken", "set", "fan", "speed", str(duty)])

    def _set_fan_curve(self, points):
        engine = self.engine
        engine.config["fan_curve"] = points
        engine.config.setdefault("kraken_control", {})["fan_mode"] = "curve"
        engine._save_config()
        if engine.kraken_available and not engine.config.get("debug", {}).get("enabled", False):
            engine._apply_fan_configuration_live()

    def _set_led(self, key, value):
        engine = self.engine
        if key == "led_speed":
            value = str(value or "normal").lower()
            if value not in LED_SPEED_VALUES:
                value = "normal"
        engine.config[key] = value
        engine._save_config()

        # DEBUG muda intencionalmente apenas a preview. Antes, a interface dava
        # a impressão de que a velocidade tinha sido aplicada ao cooler físico.
        if engine.config.get("debug", {}).get("enabled", False):
            self.bridge_status.emit(tr(engine.config, "debug_led_preview_only"))
            return
        if not engine.kraken_available:
            self.bridge_status.emit(tr(engine.config, "led_device_unavailable"))
            return

        applied = engine._apply_led_configuration()
        if applied:
            if key == "led_speed":
                label = get_speed_labels(engine.config).get(value, value)
                self.bridge_status.emit(tr(engine.config, "led_speed_applied").format(speed=label))
            else:
                self.bridge_status.emit(tr(engine.config, "led_settings_applied"))
        else:
            detail = (getattr(engine, "last_led_apply_error", "") or
                      tr(engine.config, "unknown_led_error"))
            self.bridge_status.emit(tr(engine.config, "led_apply_error").format(error=detail[:220]))

    def _read_and_emit(self):
        """Monta o payload do dashboard apenas com dados da engine Nexus."""
        engine = self.engine
        debug = engine.config.get("debug", {}).get("enabled", False)
        core_thread_usage = {}
        gpu_devices = []
        snapshot = None
        if debug:
            (cpu_temp, core_freqs, core_usage, ram_temps, ram_used, ram_total,
             ram_pct, cpu_power, ram_power, cpu_fan, gpu, kraken, _extra, cpu_name) = engine._make_debug_snapshot()
            engine.detected_components["cpu"] = cpu_name
            gpu_inventory = []
            memory_modules = []
            gpu_readings = dict(gpu or {})
            if any(value is not None for value in gpu_readings.values()):
                gpu_devices = [{"device_id": "debug",
                                "name": tr(engine.config, "gpu_not_simulated"),
                                "values": dict(gpu_readings)}]
            error = None
        else:
            # Fonte única: snapshot do fornecedor LHM gerido pela engine Nexus.
            snapshot = self.sensor_engine.poll()
            values = lhm_dashboard_values(snapshot)
            cpu_temp = values.get("cpu_temp")
            cpu_power = values.get("cpu_power")
            core_freqs = (lhm_core_frequencies(snapshot) or {}).get("core_freqs") or {}
            if not core_freqs:
                # Sem PawnIO o LHM não lê os MSR; a API do Windows ainda dá os MHz.
                try:
                    core_freqs = driverless_core_frequencies(
                        getattr(engine, "physical_cpu_core_count", 0) or None)
                except Exception as exc:
                    _write_runtime_log("Frequência sem driver", exc)
            usage = lhm_core_usage(snapshot)
            core_usage = usage.get("core_usage") or {}
            core_thread_usage = usage.get("core_thread_usage") or {}
            gpu_devices = lhm_gpu_values_by_device(snapshot)
            gpu_readings = lhm_gpu_values(snapshot)
            gpu_inventory = [
                {"device_id": str(getattr(device, "identifier", "") or device.device_id),
                 "name": device.name}
                for device in getattr(snapshot, "hardware", {}).values()
                if "gpu" in str(getattr(device, "hardware_type", "")).casefold()
            ]
            # O LHM não expõe algumas iGPUs (ex.: Intel Gen9); o Windows vê-as e
            # os contadores GPU Engine dão utilização e memória partilhada.
            try:
                extra_gpus = windows_gpu_devices([item["name"] for item in gpu_inventory])
            except Exception as exc:
                _write_runtime_log("GPUs do Windows", exc)
                extra_gpus = []
            for extra in extra_gpus:
                gpu_inventory.append({"device_id": extra["device_id"],
                                      "name": extra["name"]})
                gpu_devices.append({"device_id": extra["device_id"],
                                    "name": extra["name"],
                                    "values": extra.get("values") or {}})
            if extra_gpus and not gpu_readings:
                gpu_readings = dict(extra_gpus[0].get("values") or {})
            if not gpu_readings and gpu_devices:
                gpu_readings = dict(gpu_devices[0].get("values") or {})
            ram = lhm_ram_values(snapshot)
            ram_temps = ram.get("ram_temps") or []
            try:
                memory_modules = windows_memory_modules()
            except Exception as exc:
                _write_runtime_log("Módulos de RAM", exc)
                memory_modules = []
            ram_used = ram.get("ram_used_gb")
            ram_total = ram.get("ram_total_gb")
            ram_pct = ram.get("ram_usage_pct")
            ram_power = None
            cpu_fan = lhm_cpu_fan_rpm(snapshot)
            kraken = engine._read_kraken_status() if engine.kraken_available else {}
            error = None
            self._apply_hardware_identity(snapshot, engine)
            self._log_active_gpus(gpu_devices)
            self._log_sensor_inventory_changes(snapshot)
        gpu_readings.setdefault("vram_total_gb", None)
        gpu_readings.setdefault("vram_unit", None)
        try:
            entries = engine._get_display_core_entries(
                core_freqs or {}, core_usage or {}, core_thread_usage)
        except Exception as exc:
            _write_runtime_log("Core entries da engine Nexus", exc)
            entries = []

        names = engine.config.get("component_names", {})
        cooling = tr(engine.config, "kraken_status") if engine.cooling_mode == "kraken" else tr(engine.config, "air_cooler_status")
        status = f"{tr(engine.config, 'sensor_engine_prefix')} · {cooling} · {time.strftime('%H:%M:%S')}"
        source_label = getattr(self, "_lhm_source_label", None)
        if source_label:
            status = f"{status} · {source_label}"
        data = {
            "gpu_inventory": gpu_inventory,
            "memory_modules": memory_modules,
            "kraken": kraken or {}, "cpu_temp": cpu_temp, "core_freqs": core_freqs or {},
            "core_usage": core_usage or {}, "core_entries": entries,
            "core_summary": self._core_summary(engine, entries, core_freqs or {}),
            "ram_temps": ram_temps or [], "ram_used_gb": ram_used, "ram_total_gb": ram_total,
            "ram_usage_pct": ram_pct, "cpu_power": cpu_power, "ram_power": ram_power,
            "cpu_fan_rpm": cpu_fan, "gpu": gpu_readings, "gpus": gpu_devices,
            "core_thread_usage": core_thread_usage or {}, "error": error, "status": status,
            "config": copy.deepcopy(engine.config), "cooling_mode": engine.cooling_mode,
            "cooling_name": (names.get("cooling") or engine.config.get("cooling", {}).get("name") or engine.kraken_display_name if engine.cooling_mode == "kraken"
                             else names.get("cooling") or tr(engine.config, "air_cooler")),
            "cpu_name": names.get("cpu") or engine.detected_components.get("cpu") or "CPU",
            "gpu_name": names.get("gpu") or engine.detected_components.get("gpu") or "GPU",
            "memory_name": names.get("memory") or tr(engine.config, "memory"),
            "network": lhm_network_values(snapshot) if snapshot is not None else {},
            "disk_c": _disk_c_values(),
        }
        if snapshot is not None:
            try:
                data["sensor_snapshot"] = snapshot.to_dict()
            except Exception as exc:
                # O snapshot normalizado é apenas informativo; nunca interrompe
                # o payload do dashboard.
                _write_runtime_log("Snapshot normalizado da engine Nexus", exc)
                data["sensor_snapshot"] = None
        else:
            data["sensor_snapshot"] = None
        self.bridge_readings.emit(data)

    @staticmethod
    def _apply_hardware_identity(snapshot, engine):
        """Nomes e contagem de cores a partir do inventário da engine Nexus."""
        cpu_name = ""
        gpu_name = ""
        physical_cores = 0
        for device in snapshot.hardware.values():
            kind = str(device.hardware_type or "").casefold()
            name = str(device.name or "").strip()
            if not name:
                continue
            if kind == "cpu":
                cpu_name = cpu_name or name
            elif kind.startswith("gpu") and not gpu_name:
                gpu_name = name
        for reading in snapshot.readings.values():
            meta = reading.metadata or {}
            if str(meta.get("hardware_type", "")).casefold() != "cpu":
                continue
            if str(meta.get("sensor_type", "")).casefold() != "clock":
                continue
            short_name = str(reading.name).split(" — ")[-1].strip()
            if re.match(r"^core\s*#?\s*\d+$", short_name, re.IGNORECASE):
                physical_cores += 1
        if cpu_name:
            engine.detected_components["cpu"] = cpu_name
        if gpu_name:
            engine.detected_components["gpu"] = gpu_name
        if physical_cores:
            engine.physical_cpu_core_count = physical_cores

    def _log_active_gpus(self, devices):
        """Regista só quando o conjunto de GPUs vivas muda (evita spam)."""
        summary = []
        for item in devices or []:
            values = item.get("values") or {}
            summary.append({
                "device_id": str(item.get("device_id") or ""),
                "name": str(item.get("name") or ""),
                "metrics": sorted(values),
            })
        signature = tuple((item["device_id"], item["name"], tuple(item["metrics"]))
                          for item in summary)
        if signature == getattr(self, "_active_gpu_signature", None):
            return
        self._active_gpu_signature = signature
        _write_runtime_log("Nexus GPUs ativas: " + json.dumps(summary, ensure_ascii=False))

    def _log_sensor_inventory_changes(self, snapshot):
        """Log only changes in discovered hardware/capabilities/provider health."""
        signature = (
            tuple(sorted((item.name, item.hardware_type, item.sensor_count,
                          bool(item.parent_device_id), bool(item.related_device_id))
                         for item in snapshot.hardware.values())),
            tuple(sorted((key, value.status.value, value.sensor_count,
                          value.available_sensor_count, value.suspect_sensor_count,
                          value.stale_sensor_count, value.error_sensor_count)
                         for key, value in snapshot.capabilities.items())),
            tuple(sorted((key, value.initialized, value.available, value.last_error,
                          value.diagnostics[-1] if value.diagnostics else None)
                         for key, value in snapshot.providers.items())),
        )
        if signature == self._sensor_diagnostic_signature:
            return
        self._sensor_diagnostic_signature = signature
        summary = {
            "hardware": [
                {"name": item.name, "type": item.hardware_type,
                 "sensors": item.sensor_count,
                 "has_parent": bool(item.parent_device_id),
                 "related_device": bool(item.related_device_id)}
                for item in snapshot.hardware.values()
            ],
            "capabilities": {key: value.to_dict() for key, value in snapshot.capabilities.items()},
            "providers": {key: value.to_dict() for key, value in snapshot.providers.items()},
        }
        _write_runtime_log("Nexus hardware inventory: " + json.dumps(summary, ensure_ascii=False))

    @staticmethod
    def _core_summary(engine, entries, frequencies):
        members = core_entry_members(entries)
        if not members:
            return tr(engine.config, "no_core_sensors")
        selected_frequencies = [float(item["freq"]) for item in members if item.get("freq") is not None]
        selected_usage = [float(item["usage"]) for item in members if item.get("usage") is not None]
        peak = max(selected_frequencies) if selected_frequencies else None
        average = engine._average(selected_frequencies)
        average_usage = engine._average(selected_usage)
        count = len(members)
        parts = [f"{count} {tr(engine.config, 'cores')}"]
        if average is not None:
            parts.append(f"{tr(engine.config, 'cpu_average')} {average / 1000:.2f} GHz")
        if peak is not None:
            parts.append(f"{tr(engine.config, 'maximum')} {peak / 1000:.2f} GHz")
        if average_usage is not None:
            parts.append(f"{tr(engine.config, 'average')} {average_usage:.0f}%")
        return " · ".join(parts)

class _SplashBar(QtWidgets.QWidget):
    """Barra indeterminada desenhada à mão (gradiente violeta/ciano)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(7)
        self._phase = 0.0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        self._phase = (self._phase + 0.005) % 1.0
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect())
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(255, 255, 255, 20))
        painter.drawRoundedRect(rect, 3.5, 3.5)
        width = rect.width()
        chunk = max(64.0, width * 0.30)
        # Entra pela esquerda, atravessa e sai pela direita: nunca "aparece
        # inteira" de repente nem desaparece a meio.
        x = -chunk + (width + chunk) * self._phase
        chunk_rect = QtCore.QRectF(x, 0, chunk, rect.height())
        gradient = QtGui.QLinearGradient(x, 0, x + chunk, 0)
        start = QtGui.QColor(ACCENT)
        start.setAlpha(0)
        lead = QtGui.QColor(ACCENT)
        lead.setAlpha(235)
        trail = QtGui.QColor(ACCENT_2)
        trail.setAlpha(235)
        end = QtGui.QColor(ACCENT_2)
        end.setAlpha(0)
        gradient.setColorAt(0.0, start)
        gradient.setColorAt(0.16, lead)
        gradient.setColorAt(0.84, trail)
        gradient.setColorAt(1.0, end)
        painter.setBrush(QtGui.QBrush(gradient))
        painter.drawRoundedRect(chunk_rect, 3.5, 3.5)
        painter.end()


HISTORY_COLUMNS = (
    ("timestamp", "timestamp"),
    ("cpu_temp", "cpu_temp_c"),
    ("cpu_power", "cpu_power_w"),
    ("ram_usage_pct", "ram_usage_pct"),
    ("gpu_temp", "gpu_temp_c"),
    ("gpu_usage", "gpu_usage_pct"),
    ("gpu_power", "gpu_power_w"),
    ("gpu_hotspot", "gpu_hotspot_c"),
    ("liquid_temp", "liquid_temp_c"),
    ("cpu_fan_rpm", "cpu_fan_rpm"),
    ("net_download_bps", "net_download_bps"),
    ("net_upload_bps", "net_upload_bps"),
    ("disk_c_percent", "disk_c_percent"),
    ("disk_c_free_gb", "disk_c_free_gb"),
)


def _history_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class HistoryStore:
    """Amostras da sessão (~24 h a 2 s) para exportação CSV/JSON."""

    def __init__(self, max_samples=43200):
        self._samples = deque(maxlen=max(1, int(max_samples)))
        self._lock = threading.Lock()

    def record(self, data, timestamp=None):
        data = data or {}
        gpu = data.get("gpu") if isinstance(data.get("gpu"), dict) else {}
        kraken = data.get("kraken") if isinstance(data.get("kraken"), dict) else {}
        network = data.get("network") if isinstance(data.get("network"), dict) else {}
        disk_c = data.get("disk_c") if isinstance(data.get("disk_c"), dict) else {}
        sample = {
            "timestamp": float(timestamp if timestamp is not None else time.time()),
            "cpu_temp": _history_number(data.get("cpu_temp")),
            "cpu_power": _history_number(data.get("cpu_power")),
            "ram_usage_pct": _history_number(data.get("ram_usage_pct")),
            "gpu_temp": _history_number(gpu.get("temp")),
            "gpu_usage": _history_number(gpu.get("usage")),
            "gpu_power": _history_number(gpu.get("power")),
            "gpu_hotspot": _history_number(gpu.get("hotspot")),
            "liquid_temp": _history_number(kraken.get("liquid")),
            "cpu_fan_rpm": _history_number(data.get("cpu_fan_rpm")),
            "net_download_bps": _history_number(network.get("download_bps")),
            "net_upload_bps": _history_number(network.get("upload_bps")),
            "disk_c_percent": _history_number(disk_c.get("percent")),
            "disk_c_free_gb": _history_number(disk_c.get("free_gb")),
        }
        with self._lock:
            self._samples.append(sample)
        return sample

    def samples(self):
        with self._lock:
            return list(self._samples)

    def clear(self):
        with self._lock:
            self._samples.clear()

    def __len__(self):
        with self._lock:
            return len(self._samples)


def export_history_csv(samples, path):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in HISTORY_COLUMNS])
        for sample in samples:
            row = []
            for key, _label in HISTORY_COLUMNS:
                value = sample.get(key)
                if key == "timestamp":
                    row.append(time.strftime("%Y-%m-%d %H:%M:%S",
                                             time.localtime(float(value or 0))))
                elif value is None:
                    row.append("")
                else:
                    row.append(f"{float(value):g}")
            writer.writerow(row)
    return path


def export_history_json(samples, path, app_version=None):
    rows = []
    for sample in samples:
        row = {}
        for key, label in HISTORY_COLUMNS:
            value = sample.get(key)
            if key == "timestamp":
                row["time"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(float(value or 0)))
                row["timestamp"] = float(value or 0)
            else:
                row[label] = value
        rows.append(row)
    payload = {
        "app": "Nexus Pulse",
        "version": app_version or APP_DISPLAY_VERSION,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sample_count": len(rows),
        "columns": [label for _, label in HISTORY_COLUMNS],
        "samples": rows,
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    return path


class HistoryDialog(QtWidgets.QDialog):
    """Mostra as amostras da sessão e permite exportar CSV/JSON."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.config = main_window.current_config
        self.setWindowTitle(tr(self.config, "history_title"))
        self.resize(760, 500)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)
        layout.addWidget(_dialog_header(tr(self.config, "history_title"),
                                        tr(self.config, "history_subtitle")))
        self.summary = QtWidgets.QLabel("")
        self.summary.setObjectName("secondaryLabel")
        layout.addWidget(self.summary)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            tr(self.config, "history_col_time"), tr(self.config, "history_col_cpu"),
            tr(self.config, "history_col_gpu"), tr(self.config, "history_col_ram"),
            tr(self.config, "history_col_liquid"), tr(self.config, "history_col_power"),
        ])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        self.csv_button = QtWidgets.QPushButton(tr(self.config, "history_export_csv"))
        self.json_button = QtWidgets.QPushButton(tr(self.config, "history_export_json"))
        self.clear_button = QtWidgets.QPushButton(tr(self.config, "history_clear"))
        self.close_button = QtWidgets.QPushButton(tr(self.config, "history_close"))
        _style_dialog_buttons(self.csv_button, (self.json_button, self.clear_button, self.close_button))
        self.csv_button.clicked.connect(lambda: self._export("csv"))
        self.json_button.clicked.connect(lambda: self._export("json"))
        self.clear_button.clicked.connect(self._clear)
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.csv_button)
        buttons.addWidget(self.json_button)
        buttons.addStretch(1)
        buttons.addWidget(self.clear_button)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        self._refresh()

    @staticmethod
    def _fmt(value, decimals=1):
        if value is None:
            return "—"
        try:
            return f"{float(value):.{decimals}f}"
        except (TypeError, ValueError):
            return "—"

    def _refresh(self):
        samples = self.main_window.history.samples()
        self.table.setRowCount(0)
        if not samples:
            self.summary.setText(tr(self.config, "history_empty"))
            return
        start = time.strftime("%H:%M:%S", time.localtime(samples[0]["timestamp"]))
        self.summary.setText(tr(self.config, "history_samples").format(
            count=len(samples), start=start))
        recent = list(reversed(samples[-200:]))
        self.table.setRowCount(len(recent))
        for row, sample in enumerate(recent):
            values = [
                time.strftime("%H:%M:%S", time.localtime(sample["timestamp"])),
                self._fmt(sample.get("cpu_temp")),
                self._fmt(sample.get("gpu_temp")),
                self._fmt(sample.get("ram_usage_pct"), 0),
                self._fmt(sample.get("liquid_temp")),
                self._fmt(sample.get("cpu_power")),
            ]
            for column, text in enumerate(values):
                self.table.setItem(row, column, QtWidgets.QTableWidgetItem(text))

    def _export(self, kind):
        extension = ".csv" if kind == "csv" else ".json"
        default = os.path.join(
            LOCAL_DATA_DIR,
            "nexus-historico-" + time.strftime("%Y%m%d-%H%M%S") + extension)
        title = tr(self.config, "history_export_csv" if kind == "csv" else "history_export_json")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, title, default, f"{kind.upper()} (*{extension})")
        if not path:
            return
        samples = self.main_window.history.samples()
        try:
            if kind == "csv":
                export_history_csv(samples, path)
            else:
                export_history_json(samples, path, APP_DISPLAY_VERSION)
            QtWidgets.QMessageBox.information(
                self, title, tr(self.config, "history_exported").format(path=path))
        except Exception as exc:
            _write_runtime_log("Exportar histórico", exc)
            QtWidgets.QMessageBox.warning(
                self, title, tr(self.config, "history_export_error").format(error=exc))

    def _clear(self):
        self.main_window.history.clear()
        self._refresh()


class MiniHud(QtWidgets.QWidget):
    """Overlay compacto sempre por cima com CPU/GPU/líquido/RAM."""

    def __init__(self, main_window):
        super().__init__(None, QtCore.Qt.WindowType.Tool |
                         QtCore.Qt.WindowType.FramelessWindowHint |
                         QtCore.Qt.WindowType.WindowStaysOnTopHint)
        self.main_window = main_window
        self._drag_offset = None
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Nexus Pulse HUD")
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QtWidgets.QFrame()
        frame.setObjectName("miniHudFrame")
        frame.setStyleSheet(
            "QFrame#miniHudFrame { background: rgba(12,12,20,235); "
            "border: 1px solid rgba(139,92,246,150); border-radius: 12px; }"
            "QLabel#miniHudLabel { color: #ffffff; font-weight: 600; padding: 2px 4px; }")
        frame_layout = QtWidgets.QHBoxLayout(frame)
        frame_layout.setContentsMargins(14, 8, 14, 8)
        self.label = QtWidgets.QLabel(tr(main_window.current_config, "mini_hud_no_data"))
        self.label.setObjectName("miniHudLabel")
        frame_layout.addWidget(self.label)
        outer.addWidget(frame)
        self.adjustSize()

    def update_data(self, data):
        config = self.main_window.current_config
        data = data or {}
        gpu = data.get("gpu") if isinstance(data.get("gpu"), dict) else {}
        kraken = data.get("kraken") if isinstance(data.get("kraken"), dict) else {}
        parts = []
        if data.get("cpu_temp") is not None:
            parts.append("CPU " + _format_temperature(data["cpu_temp"], config))
        if gpu.get("temp") is not None:
            parts.append("GPU " + _format_temperature(gpu["temp"], config))
        if kraken.get("liquid") is not None:
            parts.append(tr(config, "alert_liquid") + " " +
                         _format_temperature(kraken["liquid"], config))
        if data.get("ram_usage_pct") is not None:
            try:
                parts.append(f"RAM {float(data['ram_usage_pct']):.0f}%")
            except (TypeError, ValueError):
                pass
        self.label.setText("   ·   ".join(parts) if parts else tr(config, "mini_hud_no_data"))
        self.adjustSize()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.hide()


class NavBar(QtWidgets.QWidget):
    """Navegação com nomes completos: reduz padding e faz wrap se faltar largura."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buttons = []
        self._spacing = 3
        self._row_gap = 2
        self._last_rows = 1
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Minimum)
        self.setMinimumHeight(26)

    def spacing(self):
        return self._spacing

    def buttons(self):
        return list(self._buttons)

    def add_button(self, button):
        button.setParent(self)
        button.show()
        self._buttons.append(button)
        self._reflow()

    def clear_buttons(self):
        old = list(self._buttons)
        self._buttons = []
        return old

    def refresh(self):
        for button in self._buttons:
            button.updateGeometry()
        self._reflow()

    def _reflow(self):
        if not hasattr(self, "_buttons"):
            return
        width = max(1, self.width())
        x = 0
        y = 0
        row_height = 0
        for button in self._buttons:
            hint = button.sizeHint()
            min_hint = button.minimumSizeHint()
            bw = max(hint.width(), min_hint.width())
            bh = max(hint.height(), min_hint.height(), 24)
            if x > 0 and x + bw > width:
                x = 0
                y += row_height + self._row_gap
                row_height = 0
            button.setGeometry(QtCore.QRect(x, y, bw, bh))
            x += bw + self._spacing
            row_height = max(row_height, bh)
        total_height = (y + row_height) if self._buttons else 26
        if self.minimumHeight() != total_height:
            self.setMinimumHeight(total_height)
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def sizeHint(self):
        if not self._buttons:
            return QtCore.QSize(0, 26)
        widths = [b.sizeHint().width() for b in self._buttons]
        height = max(b.sizeHint().height() for b in self._buttons)
        return QtCore.QSize(sum(widths) + self._spacing * (len(widths) - 1), height)

    def minimumSizeHint(self):
        if not self._buttons:
            return QtCore.QSize(0, 26)
        hint = self.sizeHint()
        return QtCore.QSize(max(b.minimumSizeHint().width() for b in self._buttons),
                            hint.height())


class SplashWindow(QtWidgets.QWidget):
    """Janela de arranque: aparece antes da app e mostra o que esta a ser feito."""

    def __init__(self):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint)
        self.setFixedSize(540, 312)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("QLabel { background: transparent; border: none; }")

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(38, 30, 38, 26)
        layout.setSpacing(10)

        layout.addWidget(BrandMark(54), 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        title = QtWidgets.QLabel("Nexus Pulse")
        title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 21px; font-weight: 800; color: #ffffff; letter-spacing: 0.5px;")
        layout.addWidget(title)

        chip_row = QtWidgets.QHBoxLayout()
        chip_row.addStretch(1)
        chip = QtWidgets.QLabel(f"v{APP_DISPLAY_VERSION}")
        chip.setStyleSheet(
            f"color: {ACCENT_SOFT}; background: rgba(139,92,246,0.16);"
            f" border: 1px solid rgba(139,92,246,0.45); border-radius: 8px;"
            f" padding: 2px 10px; font-size: 10px; font-weight: 700;")
        chip_row.addWidget(chip)
        chip_row.addStretch(1)
        layout.addLayout(chip_row)

        layout.addSpacing(6)
        self.status = QtWidgets.QLabel("A iniciar…")
        self.status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.status.setStyleSheet(f"font-size: 12px; color: {TEXT};")
        layout.addWidget(self.status)

        self.bar = _SplashBar()
        layout.addWidget(self.bar)

        layout.addStretch(1)
        hint = QtWidgets.QLabel(tr(DEFAULT_CONFIG, "splash_hint"))
        hint.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet(f"font-size: 9px; color: {MUTED};")
        layout.addWidget(hint)

        screen = QtWidgets.QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            self.move(area.x() + (area.width() - self.width()) // 2,
                      area.y() + (area.height() - self.height()) // 2)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        panel = QtGui.QPainterPath()
        panel.addRoundedRect(rect, 20, 20)
        gradient = QtGui.QLinearGradient(0, 0, 0, rect.height())
        gradient.setColorAt(0.0, QtGui.QColor(SURFACE).lighter(126))
        gradient.setColorAt(1.0, QtGui.QColor(BG))
        painter.fillPath(panel, QtGui.QBrush(gradient))

        painter.save()
        painter.setClipPath(panel)
        top_glow = QtGui.QRadialGradient(rect.width() * 0.18, rect.height() * 0.02,
                                         rect.width() * 0.85)
        accent = QtGui.QColor(ACCENT)
        accent.setAlpha(80)
        clear = QtGui.QColor(ACCENT)
        clear.setAlpha(0)
        top_glow.setColorAt(0.0, accent)
        top_glow.setColorAt(1.0, clear)
        painter.fillRect(rect, QtGui.QBrush(top_glow))
        bottom_glow = QtGui.QRadialGradient(rect.width() * 0.95, rect.height() * 1.02,
                                            rect.width() * 0.6)
        cyan = QtGui.QColor(ACCENT_2)
        cyan.setAlpha(45)
        cyan_clear = QtGui.QColor(ACCENT_2)
        cyan_clear.setAlpha(0)
        bottom_glow.setColorAt(0.0, cyan)
        bottom_glow.setColorAt(1.0, cyan_clear)
        painter.fillRect(rect, QtGui.QBrush(bottom_glow))
        painter.restore()

        border = QtGui.QColor(ACCENT)
        border.setAlpha(95)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(QtGui.QPen(border, 1.2))
        painter.drawPath(panel)
        painter.end()

    def set_status(self, message):
        self.status.setText(message)
        QtWidgets.QApplication.processEvents()

    def finish(self):
        self.close()
        QtWidgets.QApplication.processEvents()


class NexusPreview(QtWidgets.QMainWindow):
    # Emitido na primeira leitura completa da engine; só então o splash fecha.
    first_reading_ready = QtCore.Signal()

    def __init__(self, progress=None):
        super().__init__()
        self._progress = progress or (lambda message: None)
        self._first_reading_ready = False
        self._progress(tr(DEFAULT_CONFIG, "splash_loading"))
        self.card_transparency = 70
        self.background_path = ""
        self.detected_dimm_count = 0
        self.detected_gpu_count = 1
        self._visual_settings_pending = {}
        self.theme = {"bg": BG, "card_bg": CARD, "text": TEXT, "muted": MUTED,
                      "good": GOOD, "warn": "#ffb300", "crit": "#f44336", "accent": ACCENT}
        self.current_config = copy.deepcopy(DEFAULT_CONFIG)
        self.ui_scale = int(self.current_config.get("ui", {}).get("scale", 100))
        self._closing = False
        self._tour_shown = False
        self._last_config_signature = None
        self.history = HistoryStore()
        self.mini_hud = None
        self._last_payload = None
        self._notify_last_by_key = {}
        self.setWindowTitle(f"Nexus Pulse v{APP_DISPLAY_VERSION}")
        self.setMinimumSize(650, 560)
        screen = QtWidgets.QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1366, 768)
        width = min(1260, max(650, int(area.width() * 0.78)))
        height = min(900, max(560, int(area.height() * 0.84)))
        self.resize(width, height)
        self.move(area.x() + max(0, (area.width() - width) // 2),
                  area.y() + max(0, (area.height() - height) // 2))
        self.setStyleSheet(self._stylesheet())

        root = QtWidgets.QWidget()
        root.setObjectName("appRoot")
        self.setCentralWidget(root)
        layout = QtWidgets.QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ---- Cabeçalho: marca, navegação por secções, estado e definições ----
        header_frame = QtWidgets.QFrame()
        header_frame.setObjectName("appHeader")
        header = QtWidgets.QHBoxLayout(header_frame)
        header.setContentsMargins(14, 10, 10, 10)
        header.setSpacing(8)

        brand = QtWidgets.QHBoxLayout()
        brand.setSpacing(10)
        brand.addWidget(BrandMark(31), 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self._brand_text_widget = QtWidgets.QWidget()
        brand_text = QtWidgets.QVBoxLayout(self._brand_text_widget)
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(0)
        brand_name = QtWidgets.QLabel("Nexus Pulse")
        brand_name.setObjectName("brandName")
        brand_sub = QtWidgets.QLabel(f"System Monitor  ·  v{APP_DISPLAY_VERSION}")
        brand_sub.setObjectName("brandSub")
        brand_text.addWidget(brand_name)
        brand_text.addWidget(brand_sub)
        brand.addWidget(self._brand_text_widget)
        header.addLayout(brand)

        self._section = "all"
        self._nav_buttons = {}
        self._nav_group = QtWidgets.QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._all_nav_keys = ["all", "cooling", "cpu", "gpu", "memory",
                              "network", "storage", "motherboard", "fans", "other", "sensors"]
        self._nav_keys = list(self._all_nav_keys)
        self._nav_bar = NavBar()
        self._nav_layout = self._nav_bar
        header.addWidget(self._nav_bar, 1)

        self._status_pill = QtWidgets.QFrame()
        self._status_pill.setObjectName("statusPill")
        pill_layout = QtWidgets.QHBoxLayout(self._status_pill)
        pill_layout.setContentsMargins(10, 4, 10, 4)
        pill_layout.setSpacing(6)
        self._status_dot = QtWidgets.QLabel("●")
        self._status_dot.setObjectName("statusDot")
        self._status_pill_text = QtWidgets.QLabel("")
        self._status_pill_text.setObjectName("statusPillText")
        pill_layout.addWidget(self._status_dot)
        pill_layout.addWidget(self._status_pill_text)
        header.addWidget(self._status_pill)

        self.edit_layout_button = QtWidgets.QPushButton("✎")
        self.edit_layout_button.setObjectName("settingsAction")
        self.edit_layout_button.setFixedSize(34, 32)
        self.edit_layout_button.setCheckable(True)
        self.edit_layout_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.edit_layout_button.setToolTip(tr(self.current_config, "edit_layout_tooltip"))
        self.edit_layout_button.clicked.connect(self.toggle_edit_layout)
        header.addWidget(self.edit_layout_button)

        self.more_button = QtWidgets.QPushButton("⋯")
        self.more_button.setObjectName("settingsAction")
        self.more_button.setFixedSize(34, 32)
        self.more_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.more_button.setToolTip(tr(self.current_config, "menu_settings"))
        settings_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+,"), self)
        settings_shortcut.activated.connect(self.open_settings)
        self._hud_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+H"), self)
        self._hud_shortcut.activated.connect(self.toggle_mini_hud)
        self.more_button.clicked.connect(self._show_more_menu)
        header.addWidget(self.more_button)

        layout.addWidget(header_frame)

        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setObjectName("dashboardScroll")
        self.scroll.viewport().setAutoFillBackground(False)
        self.dashboard = Dashboard()
        self.dashboard.grid.setContentsMargins(18, 16, 18, 18)
        self.scroll.setWidget(self.dashboard)
        layout.addWidget(self.scroll, 1)
        self._rebuild_nav()

        footer_frame = QtWidgets.QFrame()
        footer_frame.setObjectName("appFooter")
        footer = QtWidgets.QHBoxLayout(footer_frame)
        footer.setContentsMargins(18, 6, 18, 6)
        footer.setSpacing(12)
        self.status = QtWidgets.QLabel(tr(self.current_config, "startup_status"))
        self.status.setObjectName("statusText")
        self.status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                  QtWidgets.QSizePolicy.Policy.Preferred)
        self.clock = QtWidgets.QLabel("")
        self.clock.setObjectName("statusClock")
        self.version_label = QtWidgets.QLabel(f"v{APP_DISPLAY_VERSION}")
        self.version_label.setObjectName("statusText")
        footer.addWidget(self.status, 1)
        footer.addWidget(self.version_label)
        footer.addWidget(self.clock)
        layout.addWidget(footer_frame)

        for card in self.dashboard.cards:
            card.config_requested.connect(self.open_card_settings)
            card.collapsed_changed.connect(self.persist_collapse)
            card.clicked.connect(self._focus_card)
            self._install_card_menu(card)
        d = self.dashboard
        d.pump_mode.currentTextChanged.connect(lambda value: self.backend.invoke("pump", value))
        d.fan_mode.currentTextChanged.connect(self._change_fan_mode)
        d.led_selectors[0].currentTextChanged.connect(self._change_led_mode)
        d.led_selectors[1].currentTextChanged.connect(self._change_led_channel)
        d.led_selectors[2].currentTextChanged.connect(self._change_led_speed)
        d.led_selectors[3].currentTextChanged.connect(self._change_led_direction)
        d.colors_button.clicked.connect(self.open_led_colors)

        self.backend = BackendRuntime()
        self.backend.bridge_ready.connect(self._backend_ready)
        self.backend.bridge_readings.connect(self.on_backend_data)
        self.backend.bridge_status.connect(self._on_backend_status)
        self.backend.bridge_error.connect(self._backend_error)
        self._progress(tr(self.current_config, "engine_connecting"))
        self._set_live_state("connecting")
        self.backend.start()
        self.clock_timer = QtCore.QTimer(self)
        self.clock_timer.setInterval(500)
        self.clock_timer.timeout.connect(lambda: self.clock.setText(time.strftime("%H:%M:%S")))
        self.clock_timer.start()
        self._settings_save_timer = QtCore.QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(450)
        self._settings_save_timer.timeout.connect(self.save_visual_settings)

    def _stylesheet(self):
        scale = max(25, min(125, int(self.ui_scale))) / 100.0
        base_size = max(9, round(12 * scale))
        title_size = max(15, round(17 * scale))
        card_title_size = max(12, round(14 * scale))
        value_size = max(9, round(15 * scale))
        summary_size = max(9, round(11 * scale))
        arrows = spin_arrow_paths(self.theme.get("text", "#e8e8f0"))
        spin_arrow_css = ""
        if arrows.get("up") and arrows.get("down"):
            spin_arrow_css = (
                f"QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({arrows['up']}); width: 10px; height: 7px; }}\n"
                f"QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({arrows['down']}); width: 10px; height: 7px; }}")

        def tint(hex_value, alpha):
            color = QtGui.QColor(hex_value)
            if not color.isValid():
                color = QtGui.QColor("#8b5cf6")
            return f"rgba({color.red()},{color.green()},{color.blue()},{max(0, min(255, int(alpha)))})"

        bg = self.theme.get("bg", BG)
        card_bg = self.theme.get("card_bg", CARD_BG)
        text_color = self.theme.get("text", TEXT)
        muted = self.theme.get("muted", MUTED)
        good = self.theme.get("good", GOOD)
        warn = self.theme.get("warn", WARN)
        crit = self.theme.get("crit", CRIT)
        accent = self.theme.get("accent", ACCENT)
        bg_top = QtGui.QColor(bg).lighter(118).name()
        bg_bottom = QtGui.QColor(bg).darker(112).name()
        white_06 = "rgba(255,255,255,0.06)"
        white_10 = "rgba(255,255,255,0.10)"
        white_14 = "rgba(255,255,255,0.14)"
        accent_soft = QtGui.QColor(accent).lighter(145).name()
        input_bg = tint(card_bg, 235)
        stylesheet = f"""
            QWidget#appRoot {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {bg_top}, stop:0.45 {bg}, stop:1 {bg_bottom});
                color: {text_color};
            }}
            QWidget {{ color: {text_color}; font-family: {UI_TEXT_FONT_CSS}; font-size: {base_size}px; font-weight: 400; }}
            QLabel {{ background: transparent; }}
            QLabel#brandName {{ color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS}; font-size: {title_size}px; font-weight: 700; letter-spacing: 0.2px; }}
            QLabel#brandSub {{ color: {muted}; font-size: 10px; }}
            QLabel#versionChip {{
                color: {accent_soft}; background: {tint(accent, 36)};
                border: 1px solid {tint(accent, 90)}; border-radius: 7px;
                padding: 2px 8px; font-size: 10px; font-weight: 700;
            }}
            QLabel#mainTitle {{ color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS}; font-size: {title_size}px; font-weight: 700; }}
            QLabel#cardTitle {{ color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS}; font-size: {card_title_size}px; font-weight: 650; }}
            QLabel#cardSubtitle {{ color: {muted}; font-size: 10px; font-weight: 500; }}
            QLabel#cardGlyph {{ font-size: 13px; }}
            QLabel#metricValue {{ font-family: {UI_DISPLAY_FONT_CSS}; font-size: {value_size}px; font-weight: 650; letter-spacing: -0.2px; }}
            QLabel#secondaryLabel {{ color: {muted}; font-size: 10px; font-weight: 400; }}
            QLabel#statLabel {{ font-family: {UI_TEXT_FONT_CSS}; font-weight: 500; }}
            QLabel#collapsedSummary {{ color: {tint(text_color, 210)}; font-size: {summary_size}px; padding-top: 3px; }}
            QLabel#coreLabel {{ color: {text_color}; font-family: {UI_TEXT_FONT_CSS}; font-weight: 600; }}
            QLabel#frequencyLabel {{ color: {accent_soft}; font-family: {UI_DISPLAY_FONT_CSS}; font-weight: 600; font-size: 11px; }}
            QLabel#statusText {{ color: {muted}; font-size: 10px; }}
            QLabel#statusClock {{ color: {tint(text_color, 210)}; font-size: 11px; font-family: {UI_DISPLAY_FONT_CSS}; font-weight: 600; }}
            QLabel#dialogTitle {{ color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS}; font-size: 17px; font-weight: 700; }}
            QLabel#dialogSubtitle {{ color: {muted}; font-size: 10px; }}
            QLabel#onboardingTitle {{
                color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS};
                font-size: 20px; font-weight: 700;
            }}
            QLabel#onboardingText {{ color: {text_color}; font-size: 14px; font-weight: 400; }}
            QLabel#sectionTitle {{ color: {accent_soft}; font-family: {UI_TEXT_FONT_CSS}; font-size: 10px; font-weight: 700; letter-spacing: 1.1px; }}
            QWidget#cardBody, QWidget#dashboardSurface, QWidget#dashboardScroll,
            QWidget#dashboardPage, QWidget#dashboardColumn {{ background: transparent; }}
            QScrollArea#dashboardScroll {{ background: transparent; border: none; }}
            QScrollArea#dashboardScroll QWidget#qt_scrollarea_viewport {{ background: transparent; }}
            QFrame#appHeader {{
                background: {tint(card_bg, 150)};
                border: none; border-bottom: 1px solid {white_06};
            }}
            QFrame#appFooter {{
                background: {tint(card_bg, 110)};
                border: none; border-top: 1px solid {white_06};
            }}
            QPushButton {{
                background: {tint(card_bg, 240)}; color: {text_color};
                border: 1px solid {BORDER}; border-radius: {RADIUS_SMALL}px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{ background: #1d1d2b; border-color: #33334a; }}
            QPushButton:pressed {{ background: {accent}; color: #0b0b12; border-color: {accent}; }}
            QPushButton:disabled {{ color: {tint(muted, 150)}; background: transparent; border-color: {white_06}; }}
            QPushButton#primaryButton {{
                background: {accent}; color: #0b0b12; border: 1px solid {accent}; font-weight: 700;
            }}
            QPushButton#primaryButton:hover {{ background: {accent_soft}; border-color: {accent_soft}; }}
            QPushButton#ghostButton {{ background: transparent; border: 1px solid {BORDER}; }}
            QPushButton#ghostButton:hover {{ background: {white_06}; border-color: #3a3a52; }}
            QPushButton#dangerButton {{
                background: {tint(crit, 22)}; color: {crit}; border: 1px solid {tint(crit, 110)};
            }}
            QPushButton#dangerButton:hover {{ background: {tint(crit, 40)}; }}
            QPushButton#cardAction {{
                padding: 0; font-size: 13px; color: {muted};
                background: transparent; border: 1px solid transparent; border-radius: 7px;
            }}
            QPushButton#cardAction:hover {{ background: {white_10}; color: {text_color}; }}
            QPushButton#cardAction:disabled {{ color: {tint(muted, 90)}; }}
            QPushButton#settingsAction {{
                font-size: 16px; background: {white_06}; border: 1px solid {BORDER};
                border-radius: 11px;
            }}
            QPushButton#settingsAction:hover {{ background: {white_10}; border-color: {tint(accent, 120)}; }}
            QPushButton#settingsAction:checked {{
                background: {tint(accent, 90)}; border-color: {accent_soft}; color: #ffffff;
            }}
            QPushButton#navButton {{
                background: transparent; color: {muted}; border: 1px solid transparent;
                border-radius: 9px; padding: 5px 9px; font-weight: 600;
            }}
            QPushButton#navButton[compact="true"] {{ padding: 4px 5px; }}
            QPushButton#navButton:hover {{ color: {text_color}; background: {white_06}; }}
            QPushButton#navButton:checked {{
                color: #ffffff; background: {tint(accent, 46)}; border: 1px solid {tint(accent, 110)};
            }}
            QPushButton#linkButton {{
                background: transparent; border: none; padding: 4px 0;
                color: {accent_soft}; text-align: left; font-weight: 600;
            }}
            QPushButton#linkButton:hover {{ color: #ffffff; }}
            QPushButton#chip {{
                background: transparent; color: {muted}; border: 1px solid {BORDER};
                border-radius: 10px; padding: 5px 11px; font-size: 10px; font-weight: 600;
            }}
            QPushButton#chip:hover {{ color: {text_color}; background: {white_06}; }}
            QPushButton#chip:checked {{
                color: #ffffff; background: {tint(accent, 52)}; border-color: {tint(accent, 115)};
            }}
            QFrame#effectCard {{
                background: rgba(255,255,255,0.022); border: 1px solid {BORDER};
                border-radius: 10px;
            }}
            QFrame#effectCard:hover {{
                background: {tint(accent, 24)}; border-color: {tint(accent, 110)};
            }}
            QFrame#effectCard[selected="true"] {{
                background: {tint(accent, 48)}; border-color: {tint(accent, 150)};
            }}
            QLabel#effectName {{ color: {text_color}; font-size: 10px; font-weight: 600; }}
            QLabel#effectMeta {{ color: {muted}; font-size: 9px; }}
            QLabel#effectDetailTitle {{
                color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS};
                font-size: 21px; font-weight: 700;
            }}
            QLabel#effectDetailText {{ color: {text_color}; font-size: 13px; }}
            QLabel#sensorDeviceName {{ color: {muted}; font-size: 9px; font-weight: 600; }}
            QLabel#sensorDevice {{
                color: #ffffff; font-family: {UI_DISPLAY_FONT_CSS};
                font-size: 12px; font-weight: 650; padding-top: 6px;
            }}
            QFrame#sensorGroup {{
                background: rgba(255,255,255,0.025); border: 1px solid rgba(255,255,255,0.07);
                border-radius: 10px;
            }}
            QLabel#sensorGroupTitle {{
                color: {accent_soft}; font-size: 9px; font-weight: 700; letter-spacing: 1px;
            }}
            QLabel#sensorName {{ color: {muted}; font-size: 10px; font-weight: 500; }}
            QLabel#sensorValue {{
                font-family: {UI_DISPLAY_FONT_CSS};
                font-size: 12px; font-weight: 600;
            }}
            QLabel#sensorUnit {{ color: {muted}; font-size: 9px; }}
            QLabel#sensorState {{
                font-size: 8px; font-weight: 700; letter-spacing: 0.5px;
                background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10);
                border-radius: 7px; padding: 1px 5px;
            }}
            QTreeWidget#sensorTree {{
                background: rgba(6,6,11,150); border: 1px solid {BORDER};
                border-radius: 10px; padding: 4px; outline: none;
            }}
            QTreeWidget#sensorTree::item {{ padding: 2px 4px; border-radius: 5px; }}
            QTreeWidget#sensorTree::item:hover {{ background: {white_06}; }}
            QTreeWidget#sensorTree::item:selected {{ background: {tint(accent, 85)}; color: #ffffff; }}
            QLineEdit#sensorSearch {{ padding: 5px 9px; }}
            QDialog {{ background: {SURFACE}; }}
            QDialog QLabel {{ color: {text_color}; }}
            QListWidget#sideNav {{ background: transparent; border: none; padding: 2px; outline: none; }}
            QListWidget#sideNav::item {{
                color: {muted}; padding: 10px 12px; margin: 2px 0;
                border-radius: 9px; border: 1px solid transparent; font-weight: 600;
            }}
            QListWidget#sideNav::item:hover {{ background: {white_06}; color: {text_color}; }}
            QListWidget#sideNav::item:selected {{
                background: {tint(accent, 52)}; color: #ffffff; border: 1px solid {tint(accent, 105)};
            }}
            QTabWidget::pane {{ background: transparent; border: none; }}
            QTabBar::tab {{
                background: transparent; color: {muted}; border: none;
                padding: 9px 14px; margin: 2px; border-radius: 9px; font-weight: 600;
            }}
            QTabBar::tab:hover {{ color: {text_color}; background: {white_06}; }}
            QTabBar::tab:selected {{ color: #ffffff; background: {tint(accent, 46)}; }}
            QLineEdit, QTableWidget, QTextBrowser, QListWidget {{
                background: {input_bg}; color: {text_color}; border: 1px solid {BORDER};
                border-radius: {RADIUS_SMALL}px; padding: 6px 8px;
                selection-background-color: {tint(accent, 130)}; selection-color: #ffffff;
            }}
            QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
                border: 1px solid {tint(accent, 170)};
            }}
            QSpinBox, QDoubleSpinBox {{
                background: {input_bg}; color: {text_color}; border: 1px solid {BORDER};
                border-radius: {RADIUS_SMALL}px; padding: 4px 24px 4px 8px; min-height: 20px;
            }}
            QSpinBox::up-button, QDoubleSpinBox::up-button {{
                subcontrol-origin: border; subcontrol-position: top right;
                width: 20px; border-left: 1px solid {BORDER}; border-bottom: 1px solid {BORDER};
                background: transparent; border-top-right-radius: {RADIUS_SMALL}px;
            }}
            QSpinBox::down-button, QDoubleSpinBox::down-button {{
                subcontrol-origin: border; subcontrol-position: bottom right;
                width: 20px; border-left: 1px solid {BORDER};
                background: transparent; border-bottom-right-radius: {RADIUS_SMALL}px;
            }}
            QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
            QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {white_10}; }}
            QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
            QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{ background: {tint(accent, 150)}; }}
            {spin_arrow_css}
            QComboBox {{
                background: {input_bg}; color: {text_color}; border: 1px solid {BORDER};
                border-radius: {RADIUS_SMALL}px; padding: 4px 8px; min-height: 20px;
            }}
            QComboBox:hover {{ background: #1d1d2b; }}
            QComboBox:disabled {{ color: {tint(muted, 150)}; }}
            QComboBox QAbstractItemView {{
                background: {SURFACE_2}; color: {text_color}; border: 1px solid {BORDER};
                border-radius: 10px; padding: 4px;
                selection-background-color: {tint(accent, 120)}; selection-color: #ffffff;
                outline: none;
            }}
            QProgressBar {{ background: {white_10}; border: none; border-radius: 3px; }}
            QProgressBar::chunk {{ background: {ACCENT_2}; border-radius: 3px; }}
            QProgressBar#coreUsageBar {{
                color: #f4f4ff; font-size: 9px; text-align: center;
                background: rgba(255,255,255,0.07); border-radius: 4px;
            }}
            QProgressBar#coreUsageBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 {ACCENT_2});
                border-radius: 4px;
            }}
            QSlider::groove:horizontal {{ background: {white_10}; height: 5px; border-radius: 3px; }}
            QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 3px; }}
            QSlider::handle:horizontal {{
                background: #ffffff; width: 14px; height: 14px; margin: -5px 0;
                border-radius: 7px; border: 2px solid {accent};
            }}
            QCheckBox {{ spacing: 9px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 5px;
                border: 1px solid {BORDER}; background: {input_bg};
            }}
            QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
            QCheckBox::indicator:hover {{ border-color: {tint(accent, 170)}; }}
            QGroupBox {{
                border: 1px solid {BORDER}; border-radius: 12px; margin-top: 16px;
                padding: 12px 10px 8px 10px; font-weight: 600;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin; left: 12px; padding: 0 5px;
                color: {muted}; font-size: 10px; font-weight: 700; letter-spacing: 0.8px;
            }}
            QTableWidget {{ gridline-color: {white_06}; border-radius: 10px; }}
            QHeaderView::section {{
                background: transparent; color: {muted}; border: none;
                border-bottom: 1px solid {BORDER}; padding: 7px 6px; font-weight: 600;
            }}
            QTableWidget::item {{ padding: 5px; }}
            QTableWidget::item:selected {{ background: {tint(accent, 90)}; color: #ffffff; }}
            QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {white_14}; border-radius: 5px; min-height: 30px; }}
            QScrollBar::handle:vertical:hover {{ background: {tint(accent, 120)}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
            QScrollBar::handle:horizontal {{ background: {white_14}; border-radius: 5px; min-width: 30px; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
            QMenu {{
                background: {SURFACE_2}; border: 1px solid {BORDER};
                border-radius: 10px; padding: 6px;
            }}
            QMenu::item {{ padding: 7px 20px; border-radius: 6px; color: {text_color}; }}
            QMenu::item:selected {{ background: {tint(accent, 90)}; color: #ffffff; }}
            QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}
            QToolTip {{
                background: {SURFACE_2}; color: {text_color}; border: 1px solid {tint(accent, 110)};
                border-radius: 7px; padding: 5px 8px;
            }}
            QTextBrowser {{ padding: 10px; }}
        """

        def _boost_font_size(match):
            size = round(float(match.group(1)) * UI_FONT_BOOST)
            return f"font-size: {max(8, size)}px"

        return re.sub(r"font-size:\s*([0-9]+(?:\.[0-9]+)?)px",
                      _boost_font_size, stylesheet)

    def _retranslate_shell(self):
        """Cabeçalho e navegação acompanham a língua escolhida."""
        expected = self._compute_visible_nav_keys()
        if expected != list(getattr(self, "_nav_keys", [])):
            self._rebuild_nav()
        for index, key in enumerate(getattr(self, "_nav_keys", [])):
            button = self._nav_buttons.get(key)
            if button is None:
                continue
            text = self._nav_text(key)
            if button.text() != text:
                button.setText(text)
            tip = tr(self.current_config, "nav_tooltip").format(index=index + 1)
            if button.toolTip() != tip:
                button.setToolTip(tip)
        if hasattr(self, "more_button"):
            self.more_button.setToolTip(tr(self.current_config, "menu_settings"))
        if hasattr(self, "edit_layout_button"):
            self.edit_layout_button.setToolTip(tr(self.current_config, "edit_layout_tooltip"))
        if hasattr(self, "dashboard") and hasattr(self.dashboard, "_edit_banner"):
            self.dashboard._style_edit_banner(self.current_config)
            self.dashboard._edit_banner.setText(tr(self.current_config, "edit_layout_hint"))
            self.dashboard._position_edit_banner()
        if hasattr(self, "_live_state"):
            state = self._live_state
            self._live_state = None
            self._set_live_state(state)
        self._update_header_layout()

    def _set_live_state(self, state):
        """Pílula do cabeçalho: live / connecting / offline."""
        if getattr(self, "_live_state", None) == state:
            return
        self._live_state = state
        palette = {
            "live": self.theme.get("good", GOOD),
            "connecting": self.theme.get("warn", WARN),
            "offline": self.theme.get("crit", CRIT),
        }
        color = palette.get(state, self.theme.get("muted", MUTED))
        label_key = {"live": "badge_live", "connecting": "badge_connecting",
                     "offline": "badge_offline"}.get(state, "badge_offline")
        tint = QtGui.QColor(color)
        self._status_dot.setStyleSheet(f"color: {color}; font-size: 13px;")
        self._status_pill_text.setText(tr(self.current_config, label_key))
        self._status_pill_text.setStyleSheet(
            f"color: {color}; font-size: 12px; font-weight: 700; letter-spacing: 0.5px;")
        self._status_pill.setStyleSheet(
            f"QFrame#statusPill {{ background: rgba({tint.red()},{tint.green()},{tint.blue()},30);"
            f" border: 1px solid rgba({tint.red()},{tint.green()},{tint.blue()},95);"
            f" border-radius: 11px; }}")

    def _update_header_layout(self):
        """Esconde marca/texto da pílula por prioridade; as abas nunca são cortadas."""
        nav_bar = getattr(self, "_nav_bar", None)
        if nav_bar is None:
            return
        width = max(1, self.width())
        buttons = nav_bar.buttons()
        spacing = nav_bar.spacing()
        brand_text = getattr(self, "_brand_text_widget", None)
        pill_text = getattr(self, "_status_pill_text", None)
        pill = getattr(self, "_status_pill", None)
        brand_width = (brand_text.sizeHint().width() + 46) if brand_text is not None else 0
        pill_text_width = (pill_text.sizeHint().width() + 28) if pill_text is not None else 0
        pill_dot_width = 34 if pill is not None else 0
        more_width = self.more_button.width() or 34
        edit_button = getattr(self, "edit_layout_button", None)
        edit_width = (edit_button.width() or 34) if edit_button is not None else 0
        # margens 24 + ícone da marca 41 + botões ✎/⋯ + espaçamentos
        base = 24 + 41 + more_width + edit_width + 32
        normal_nav = sum(button.sizeHint().width() for button in buttons) + max(0, len(buttons) - 1) * spacing
        compact = width < base + normal_nav + pill_dot_width + 60
        for button in buttons:
            if bool(button.property("compact")) != compact:
                button.setProperty("compact", compact)
                button.style().unpolish(button)
                button.style().polish(button)
        nav_width = sum(button.sizeHint().width() for button in buttons) + max(0, len(buttons) - 1) * spacing
        remaining = width - base - nav_width
        show_brand = (brand_text is not None
                      and remaining >= brand_width + pill_text_width + pill_dot_width + 32)
        if brand_text is not None:
            brand_text.setVisible(show_brand)
        if show_brand:
            remaining -= brand_width
        show_pill_text = (pill_text is not None
                          and remaining >= pill_text_width + pill_dot_width + 16)
        if pill_text is not None:
            pill_text.setVisible(show_pill_text)
        if show_pill_text:
            remaining -= pill_text_width
        if pill is not None:
            pill.setVisible(remaining >= pill_dot_width + 8)
        nav_bar.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_header_layout()

    def _build_more_menu(self):
        menu = QtWidgets.QMenu(self)
        menu.addAction(tr(self.current_config, "menu_settings"), self.open_settings)
        menu.addAction(tr(self.current_config, "menu_advanced"), self.open_legacy_settings)
        menu.addAction(tr(self.current_config, "menu_whats_new"), self.open_whats_new)
        menu.addAction(tr(self.current_config, "menu_tour"), self.open_tour)
        menu.addAction(tr(self.current_config, "menu_history"), self.open_history)
        menu.addAction(tr(self.current_config, "menu_mini_hud"), self.toggle_mini_hud)
        menu.addAction(tr(self.current_config, "menu_updates"), self._check_updates)
        menu.addSeparator()
        menu.addAction(tr(self.current_config, "menu_overview"),
                        lambda: self._select_section("all"))
        menu.addAction(tr(self.current_config, "menu_logs"), self._open_log_folder)
        return menu

    def _show_more_menu(self):
        menu = self._build_more_menu()
        menu.exec(self.more_button.mapToGlobal(
            QtCore.QPoint(0, self.more_button.height() + 4)))

    def _check_updates(self):
        """Verifica o manifesto, descarrega e agenda a aplicação do update."""
        config = self.current_config
        source = _update_manifest_source(config)
        title = tr(config, "update_title")
        if _IS_LINUX and getattr(sys, "frozen", False):
            QtWidgets.QMessageBox.information(self, title, tr(config, "update_packaged"))
            return
        if not source:
            QtWidgets.QMessageBox.information(self, title, tr(config, "update_no_manifest"))
            return
        try:
            manifest = _load_update_manifest(source)
            version, expected = _validate_update_manifest(manifest, source)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        version = str(version or "").strip()
        if not version or _version_key(version) <= _version_key(APP_DISPLAY_VERSION):
            QtWidgets.QMessageBox.information(
                self, title, tr(config, "update_latest").format(version=APP_DISPLAY_VERSION))
            return
        notes = str(manifest.get("notes") or "").strip()
        message = tr(config, "update_available").format(version=version)
        if notes:
            message += "\n\n" + notes
        if QtWidgets.QMessageBox.question(
                self, title, message,
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            url = _update_asset_url(manifest, source)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        if not url:
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error="URL em falta no manifesto"))
            return
        slug = re.sub(r"[^0-9A-Za-z._-]+", "-", version).strip("-") or "update"
        target = os.path.join(LOCAL_DATA_DIR, "updates", f"NexusUpdate-{slug}.zip")
        progress = QtWidgets.QProgressDialog(
            tr(config, "update_downloading"), "", 0, 100, self)
        progress.setWindowTitle(title)
        progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.show()

        def update_progress(done, total):
            if total > 0:
                progress.setValue(min(100, int(done * 100 / total)))
            else:
                progress.setRange(0, 0)
            QtWidgets.QApplication.processEvents()

        try:
            _download_file(url, target, update_progress)
        except Exception as exc:
            progress.close()
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        progress.close()
        actual = _file_sha256(target)
        if expected != actual:
            try:
                os.remove(target)
            except OSError:
                pass
            QtWidgets.QMessageBox.warning(self, title, tr(config, "update_bad_hash"))
            return
        try:
            _validate_update_zip(target)
        except Exception as exc:
            try:
                os.remove(target)
            except OSError:
                pass
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        # O helper é escrito fora da pasta da app: as atualizações não precisam
        # de trazer scripts auxiliares.
        helper_dir = os.path.join(LOCAL_DATA_DIR, "updates")
        helper_name = "apply-update.py" if _IS_LINUX else "apply-update.ps1"
        helper = os.path.join(helper_dir, helper_name)
        try:
            os.makedirs(helper_dir, exist_ok=True)
            if _IS_LINUX:
                with open(helper, "w", encoding="utf-8") as handle:
                    handle.write(_UPDATE_HELPER_PY)
            else:
                with open(helper, "w", encoding="utf-8-sig") as handle:
                    handle.write(_UPDATE_HELPER_SCRIPT)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        QtWidgets.QMessageBox.information(self, title, tr(config, "update_ready"))
        try:
            if _IS_LINUX:
                subprocess.Popen(
                    [sys.executable, helper, target, APP_DIR, sys.executable,
                     os.path.abspath(__file__), actual, LOCAL_DATA_DIR, str(os.getpid())],
                    close_fds=True, start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", helper, "-Zip", target, "-AppDir", APP_DIR,
                     "-Pythonw", sys.executable, "-Script", os.path.abspath(__file__),
                     "-Sha256", actual],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    close_fds=True)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self, title, tr(config, "update_error").format(error=exc))
            return
        self.close()

    def _open_log_folder(self):
        try:
            if _IS_LINUX:
                os.makedirs(LOCAL_DATA_DIR, exist_ok=True)
                subprocess.Popen(["xdg-open", LOCAL_DATA_DIR],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True)
            else:
                os.startfile(LOCAL_DATA_DIR)
        except Exception as exc:
            _write_runtime_log("Abrir pasta de registos", exc)

    def open_whats_new(self):
        dialog = AdvancedSettingsDialog(self)
        dialog.tabs.setCurrentIndex(dialog.tabs.count() - 1)
        dialog.exec()

    def _install_card_menu(self, card):
        card.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        card.customContextMenuRequested.connect(
            lambda position, target=card: self._show_card_menu(target, position))

    def _build_card_menu(self, card):
        menu = QtWidgets.QMenu(card)
        menu.addAction(tr(self.current_config, "menu_configure_card"),
                       lambda: self.open_card_settings(card.key))
        section = "gpu" if str(card.key).startswith("gpu") else card.key
        menu.addAction(tr(self.current_config, "menu_focus"),
                       lambda: self._select_section(section))
        menu.addSeparator()
        in_overview = getattr(self.dashboard, "_focus", "all") == "all"
        label = ("menu_expand" if card._collapsed else "menu_collapse")
        if in_overview:
            menu.addAction(tr(self.current_config, label), card.toggle_body)
        if section != "all":
            menu.addAction(tr(self.current_config, "menu_overview"),
                           lambda: self._select_section("all"))
        overview_cards = self.dashboard._overview_cards() if in_overview else []
        if in_overview and card.key != "effects" and card in overview_cards:
            menu.addSeparator()
            arrange = menu.addMenu(tr(self.current_config, "menu_arrange"))
            for action, label_key in (("top", "menu_move_top"), ("up", "menu_move_up"),
                                      ("down", "menu_move_down"),
                                      ("bottom", "menu_move_bottom")):
                arrange.addAction(tr(self.current_config, label_key),
                                  lambda _checked=False, k=card.key, a=action:
                                  self.dashboard._overview_move(k, a))
            arrange.addSeparator()
            for action, label_key in (("left", "menu_move_left"),
                                      ("right", "menu_move_right")):
                arrange.addAction(tr(self.current_config, label_key),
                                  lambda _checked=False, k=card.key, a=action:
                                  self.dashboard._overview_move(k, a))
            arrange.addSeparator()
            arrange.addAction(tr(self.current_config, "menu_reset_order"),
                              lambda _checked=False, k=card.key:
                              self.dashboard._overview_move(k, "reset"))
        return menu

    def _show_card_menu(self, card, position):
        menu = self._build_card_menu(card)
        menu.exec(card.mapToGlobal(position))

    def _maybe_show_tour(self):
        if os.environ.get("NEXUS_NO_TOUR"):
            return
        if not self.isVisible():
            QtCore.QTimer.singleShot(600, self._maybe_show_tour)
            return
        ui = self.current_config.get("ui", {}) or {}
        if not ui.get("tour_completed") and not self._tour_shown:
            self._tour_shown = True
            OnboardingDialog(self.current_config, self).exec()
            self._mark_tour_completed()
            ui = self.current_config.get("ui", {}) or {}
        if not ui.get("setup_completed") and not getattr(self, "_setup_shown", False):
            self._setup_shown = True
            self.open_setup()

    def open_setup(self):
        """Abre o assistente de configuração (também disponível nas Definições)."""
        dialog = SetupWizardDialog(self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            return
        # Saltar conta como "já visto": não volta a aparecer em cada arranque.
        if (self.current_config.get("ui", {}) or {}).get("setup_completed"):
            return
        config = copy.deepcopy(self.current_config)
        config.setdefault("ui", {})["setup_completed"] = True
        self.save_settings_config(config)

    def _apply_autostart(self):
        """Liga/desliga a entrada de arranque (chave Run no Windows, .desktop no Linux)."""
        if DISABLE_SYSTEM_INTEGRATION:
            return
        enabled = bool(self.current_config.get("start_with_windows"))
        if _IS_LINUX:
            try:
                base = (os.environ.get("XDG_CONFIG_HOME")
                        or os.path.join(os.path.expanduser("~"), ".config"))
                autostart_dir = os.path.join(base, "autostart")
                desktop_file = os.path.join(autostart_dir, "nexus-pulse.desktop")
                if enabled:
                    os.makedirs(autostart_dir, exist_ok=True)
                    def _quote_arg(value):
                        text = (str(value).replace("\\", "\\\\").replace('"', '\\"')
                                .replace("`", "\\`").replace("$", "\\$"))
                        return f'"{text}"'
                    if getattr(sys, "frozen", False):
                        launcher = os.environ.get("APPIMAGE") or sys.executable
                        exec_parts = (launcher,)
                        exec_path = os.path.dirname(os.path.abspath(launcher))
                    else:
                        exec_parts = (sys.executable, os.path.join(APP_DIR, "NexusPulse.pyw"))
                        exec_path = APP_DIR
                    exec_line = " ".join(_quote_arg(part) for part in exec_parts)
                    content = (
                        "[Desktop Entry]\n"
                        "Type=Application\n"
                        "Name=Nexus Pulse\n"
                        "Comment=Nexus Pulse hardware monitor\n"
                        f"Exec={exec_line}\n"
                        f"Path={exec_path}\n"
                        "Terminal=false\n"
                        "X-GNOME-Autostart-enabled=true\n"
                    )
                    with open(desktop_file, "w", encoding="utf-8") as handle:
                        handle.write(content)
                else:
                    try:
                        os.remove(desktop_file)
                    except FileNotFoundError:
                        pass
            except Exception as exc:
                _write_runtime_log("Arranque automático (Linux)", exc)
            return
        try:
            import winreg
            path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                    if not os.path.isfile(pythonw):
                        pythonw = sys.executable
                    value = f'"{pythonw}" "{os.path.join(APP_DIR, "NexusPulse.pyw")}"'
                    winreg.SetValueEx(key, "Nexus Pulse", 0, winreg.REG_SZ, value)
                else:
                    try:
                        winreg.DeleteValue(key, "Nexus Pulse")
                    except FileNotFoundError:
                        pass
        except Exception as exc:
            _write_runtime_log("Arranque com o Windows", exc)

    def _apply_tray(self):
        """Cria ou remove o ícone da bandeja conforme a configuração."""
        if DISABLE_SYSTEM_INTEGRATION:
            return
        ui = self.current_config.get("ui", {}) or {}
        enabled = bool(ui.get("tray_enabled"))
        tray = getattr(self, "tray_icon", None)
        if not enabled:
            if tray is not None:
                tray.hide()
            return
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            return
        if tray is None:
            icon_path = os.path.join(APP_DIR, "Nexus.ico")
            icon = QtGui.QIcon(icon_path) if os.path.isfile(icon_path) else self.windowIcon()
            tray = QtWidgets.QSystemTrayIcon(icon, self)
            menu = QtWidgets.QMenu(self)
            menu.addAction(_setup_tr(self.current_config, "tray_show"), self._restore_from_tray)
            menu.addAction(_setup_tr(self.current_config, "tray_quit"), self.close)
            tray.setContextMenu(menu)
            tray.activated.connect(self._tray_activated)
            self.tray_icon = tray
        tray.show()
        tray.setToolTip("Nexus Pulse")

    def _tray_activated(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick:
            self._restore_from_tray()

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _update_tray(self, data):
        tray = getattr(self, "tray_icon", None)
        ui = self.current_config.get("ui", {}) or {}
        if tray is None or not tray.isVisible():
            return
        temp = data.get("cpu_temp")
        if temp is not None and ui.get("tray_temperature"):
            tray.setToolTip("Nexus Pulse — CPU " +
                            _format_temperature(temp, self.current_config))
        elif temp is None:
            tray.setToolTip("Nexus Pulse")
        if not ui.get("notify_critical"):
            return
        gpu = data.get("gpu") if isinstance(data.get("gpu"), dict) else {}
        kraken = data.get("kraken") if isinstance(data.get("kraken"), dict) else {}
        thresholds = self.current_config.get("thresholds", {}) or {}
        def _threshold(name, default):
            try:
                return float(thresholds.get(name, default))
            except (TypeError, ValueError):
                return float(default)
        checks = [
            ("cpu", data.get("cpu_temp"), _threshold("cpu_crit", 95), "alert_cpu", True),
            ("gpu", gpu.get("temp"), _threshold("gpu_crit", 90), "alert_gpu", True),
            ("hotspot", gpu.get("hotspot"), _threshold("hotspot_crit", 105), "alert_hotspot", True),
            ("liquid", kraken.get("liquid"), _threshold("liquid_crit", 50), "alert_liquid", True),
            ("ram_usage", data.get("ram_usage_pct"), _threshold("ram_usage_crit", 95), "alert_ram_usage", False),
        ]
        now = time.time()
        cooldown = 600.0
        for key, value, critical, label_key, is_temperature in checks:
            if value is None:
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if numeric < critical:
                continue
            if now - float(self._notify_last_by_key.get(key, 0.0)) < cooldown:
                continue
            self._notify_last_by_key[key] = now
            label = tr(self.current_config, label_key)
            if is_temperature:
                rendered = _format_temperature(numeric, self.current_config)
            else:
                rendered = f"{numeric:.0f}%"
            tray.showMessage(
                tr(self.current_config, "alert_title"),
                tr(self.current_config, "alert_value").format(label=label, value=rendered),
                QtWidgets.QSystemTrayIcon.MessageIcon.Warning, 8000)

    def open_history(self):
        HistoryDialog(self).exec()

    def toggle_mini_hud(self):
        if self.mini_hud is None:
            self.mini_hud = MiniHud(self)
        if self.mini_hud.isVisible():
            self.mini_hud.hide()
            return
        self.mini_hud.update_data(self._last_payload or {})
        self.mini_hud.show()
        self.mini_hud.raise_()

    def open_tour(self):
        OnboardingDialog(self.current_config, self).exec()
        self._mark_tour_completed()

    def _mark_tour_completed(self):
        if (self.current_config.get("ui", {}) or {}).get("tour_completed"):
            return
        config = copy.deepcopy(self.current_config)
        config.setdefault("ui", {})["tour_completed"] = True
        self.save_settings_config(config)

    def _focus_card(self, key):
        """Clique no fundo do cartão leva à secção/categoria correspondente."""
        key = str(key or "")
        section = "gpu" if key.startswith("gpu") else key
        if section.startswith("custom_"):
            section = "other"
            for entry in getattr(self.dashboard, "custom_cards", []):
                if entry["card"].key == key:
                    section = entry.get("category", "other")
                    break
        if section in self._nav_buttons:
            self._select_section(section)

    def _nav_label_key(self, key):
        mapping = {
            "all": "nav_overview",
            "cooling": "nav_cooling",
            "cpu": "nav_cpu",
            "gpu": "nav_gpu",
            "memory": "nav_memory",
            "sensors": "nav_sensors",
        }
        if key in mapping:
            return mapping[key]
        return key

    def _nav_text(self, key):
        """Texto localizado de uma entrada de navegação (singular/plural por categoria)."""
        if key in CUSTOM_CATEGORY_KEYS:
            try:
                count = len(self.dashboard._visible_category_cards(key))
            except Exception:
                count = 0
            suffix = "one" if count <= 1 else "many"
            return tr(self.current_config, f"category_{key}_{suffix}")
        return tr(self.current_config, self._nav_label_key(key))

    def _compute_visible_nav_keys(self):
        visible_keys = []
        for key in getattr(self, "_all_nav_keys", self._nav_keys):
            if key in ("all", "cooling", "sensors"):
                visible_keys.append(key)
            elif key in ("cpu", "gpu", "memory"):
                if any(c.key == key or c.key.startswith(key) for c in self.dashboard.cards):
                    visible_keys.append(key)
            elif key in CUSTOM_CATEGORY_KEYS:
                if self.dashboard._visible_category_cards(key):
                    visible_keys.append(key)
            else:
                if any(c.key == key for c in self.dashboard.cards):
                    visible_keys.append(key)
        return visible_keys

    def _rebuild_nav(self):
        # remove existing buttons and shortcuts
        for w in self._nav_bar.clear_buttons():
            self._nav_group.removeButton(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        for shortcut in list(getattr(self, "_nav_shortcuts", [])):
            try:
                shortcut.setParent(None)
                shortcut.deleteLater()
            except Exception:
                pass
        self._nav_shortcuts = []
        self._nav_buttons = {}
        if not hasattr(self, "_all_nav_keys"):
            self._all_nav_keys = list(self._nav_keys)
        visible_keys = self._compute_visible_nav_keys()
        self._nav_keys = visible_keys
        for index, key in enumerate(self._nav_keys):
            button = QtWidgets.QPushButton(self._nav_text(key))
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum,
                                 QtWidgets.QSizePolicy.Policy.Fixed)
            button.setToolTip(tr(self.current_config, "nav_tooltip").format(index=index + 1))
            button.clicked.connect(lambda _checked=False, section=key: self._select_section(section))
            self._nav_bar.add_button(button)
            self._nav_buttons[key] = button
            self._nav_group.addButton(button)
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(f"Ctrl+{index + 1}"), self)
            shortcut.activated.connect(lambda section=key: self._select_section(section))
            self._nav_shortcuts.append(shortcut)
        current = getattr(self, "_section", "all")
        if current not in self._nav_buttons:
            current = "all"
        if current in self._nav_buttons:
            self._nav_buttons[current].setChecked(True)
            if hasattr(self, "_section") and self._section != current:
                self._section = current
                try:
                    self.dashboard.set_focus(current)
                except Exception:
                    pass
        self._update_header_layout()


    def toggle_edit_layout(self, checked=None):
        if not hasattr(self, "edit_layout_button") or not hasattr(self, "dashboard"):
            return
        enabled = self.edit_layout_button.isChecked() if checked is None else bool(checked)
        if enabled and getattr(self.dashboard, "_focus", "all") != "all":
            self._select_section("all")
        self.edit_layout_button.setChecked(enabled)
        self.dashboard.set_overview_edit_mode(enabled)
        if enabled:
            self.status.setText(tr(self.current_config, "edit_layout_hint"))
        else:
            self.status.setText(getattr(self.dashboard, "status_message", ""))

    def _select_section(self, section):
        section = section if section in self._nav_buttons else "all"
        self._section = section
        button = self._nav_buttons.get(section)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        if section != "all":
            if getattr(self, "edit_layout_button", None) is not None:
                self.edit_layout_button.setVisible(False)
                if self.edit_layout_button.isChecked():
                    self.edit_layout_button.blockSignals(True)
                    self.edit_layout_button.setChecked(False)
                    self.edit_layout_button.blockSignals(False)
            if getattr(self.dashboard, "edit_mode", False):
                self.dashboard.set_overview_edit_mode(False)
        elif getattr(self, "edit_layout_button", None) is not None:
            self.edit_layout_button.setVisible(True)
        self.scroll.setUpdatesEnabled(False)
        try:
            self.dashboard.set_focus(section)
            self.scroll.verticalScrollBar().setValue(0)
        finally:
            self.scroll.setUpdatesEnabled(True)
            self.scroll.viewport().update()

    def _backend_ready(self, payload):
        config = payload.get("config", {})
        self._sync_config(config)
        self.status.setText(tr(self.current_config, "sensors_starting"))
        self._set_live_state("connecting")

    def _on_backend_status(self, message):
        """Progresso da engine: alimenta o rodapé e, no arranque, o splash."""
        self.status.setText(message)
        if not self._first_reading_ready:
            self._progress(message)

    def _sync_config(self, config):
        config = copy.deepcopy(config or {})
        background = config.setdefault("background", {})
        pending = getattr(self, "_visual_settings_pending", {})
        for key, value in list(pending.items()):
            if background.get(key) == value:
                pending.pop(key, None)
            else:
                background[key] = value
        signature = json.dumps(config, sort_keys=True, ensure_ascii=False, default=str)
        previous_config = self.current_config
        if signature == self._last_config_signature:
            self.current_config = config
            return
        if self._last_config_signature is not None:
            previous_signature = json.dumps(_config_without_collapsed(previous_config),
                                            sort_keys=True, ensure_ascii=False, default=str)
            new_signature = json.dumps(_config_without_collapsed(config),
                                       sort_keys=True, ensure_ascii=False, default=str)
            if previous_signature == new_signature:
                # Só mudou ui.collapsed: atualização leve, sem reconstruir a UI.
                self.current_config = config
                self._last_config_signature = signature
                self.dashboard.apply_collapsed_state(config)
                return
        self._last_config_signature = signature
        self.current_config = config
        previous_theme = dict(self.theme)
        previous_scale = self.ui_scale
        self.ui_scale = max(25, min(125, int(config.get("ui", {}).get("scale", 100))))
        self.theme.update(config.get("theme", {}))
        self.dashboard.setUpdatesEnabled(False)
        try:
            self.dashboard.apply_config(config)
        finally:
            self.dashboard.setUpdatesEnabled(True)
            self.dashboard.update()
        background = config.get("background", {})
        self.card_transparency = max(0, min(80, int(background.get("card_transparency", 70))))
        self.background_path = background.get("path", "") if background.get("mode") == "custom" else ""
        self.dashboard.set_card_alpha(self.card_transparency, self.theme.get("card_bg", CARD), self.theme.get("accent", ACCENT))
        if self.theme != previous_theme or self.ui_scale != previous_scale:
            self.setStyleSheet(self._stylesheet())
            live_state = getattr(self, "_live_state", None)
            if live_state:
                self._live_state = None
                self._set_live_state(live_state)
        controls = self.dashboard
        self.current_config = config
        self._retranslate_shell()
        def sync_items(combo, values):
            values = list(values)
            old_values = [combo.itemText(index) for index in range(combo.count())]
            if old_values != values:
                combo.blockSignals(True)
                combo.clear()
                combo.addItems(values)
                combo.blockSignals(False)
        def select_if_changed(combo, value):
            if combo.currentText() != str(value):
                combo.blockSignals(True)
                combo.setCurrentText(str(value))
                combo.blockSignals(False)
        pump = f"{int(config.get('pump_speed', 100))}%"
        select_if_changed(controls.pump_mode, pump)
        fan_cfg = config.get("kraken_control", {})
        curve_label = tr(config, "curve")
        fan = (curve_label if fan_cfg.get("fan_mode", "curve") == "curve" else
               f"{int(config.get('fan_fixed_speed', 60))}%")
        sync_items(controls.fan_mode, [curve_label] + [f"{n}%" for n in (25, 40, 50, 60, 75, 100)])
        select_if_changed(controls.fan_mode, fan)
        channel_values = [tr(config, "lighting_both"), tr(config, "lighting_ring"), tr(config, "lighting_logo")]
        controls._lighting_zone_map = dict(zip(channel_values, ("sync", "ring", "logo")))
        sync_items(controls.led_selectors[1], channel_values)
        channel_current = {"sync": channel_values[0], "ring": channel_values[1], "logo": channel_values[2]}.get(config.get("led_channel"), channel_values[0])
        speed_values = list(get_speed_labels(config).values())
        direction_values = list(get_direction_labels(config).values())
        for selector, values in ((controls.led_selectors[2], speed_values),
                                 (controls.led_selectors[3], direction_values)):
            sync_items(selector, values)
        for selector, value in zip(controls.led_selectors, (
                led_mode_label(config.get("led_mode", "spectrum-wave")),
                channel_current,
                get_speed_labels(config).get(config.get("led_speed", "normal"), "Normal"),
                get_direction_labels(config).get(config.get("led_direction", "forward"), "Para a frente"))):
            select_if_changed(selector, value)
        new_zone = config.get("led_channel", "sync")
        # Cores reais da configuração: o preview aplica os mesmos limites por modo
        # que o comando enviado ao Kraken (antes eram repetidas até 8 cores).
        preview_colors = list(config.get("led_colors", [])) or list(DEFAULT_CONFIG["led_colors"])
        controls.lighting_preview.set_state(
            zone=new_zone, colors=preview_colors,
            mode=str(config.get("led_mode", "spectrum-wave")),
            speed=str(config.get("led_speed", "normal")),
            direction=str(config.get("led_direction", "forward")))
        mode = str(config.get("led_mode", "off"))
        speed_enabled = led_speed_supported(mode)
        controls.led_selectors[2].setEnabled(speed_enabled)
        speed_tooltip = "" if speed_enabled else tr(config, "speed_not_supported")
        if controls.led_selectors[2].toolTip() != speed_tooltip:
            controls.led_selectors[2].setToolTip(speed_tooltip)
        limits = led_color_limits(mode)
        colors = config.get("led_colors", [])
        count = 0 if limits[1] == 0 else max(limits[0], min(limits[1], len(colors) or limits[0]))
        color_text = f"🎨 {tr(config, 'lighting_colors')} ({count})"
        if controls.colors_button.text() != color_text:
            controls.colors_button.setText(color_text)
        controls.colors_button.setEnabled(led_colors_supported(mode))
        color_tooltip = tr(config, "colors_customizable") if led_colors_supported(mode) else tr(config, "no_custom_colors")
        if controls.colors_button.toolTip() != color_tooltip:
            controls.colors_button.setToolTip(color_tooltip)
        direction_enabled = led_direction_supported(mode)
        controls.led_selectors[3].setEnabled(direction_enabled)
        direction_tooltip = "" if direction_enabled else tr(config, "direction_not_supported")
        if controls.led_selectors[3].toolTip() != direction_tooltip:
            controls.led_selectors[3].setToolTip(direction_tooltip)

    def on_backend_data(self, data):
        try:
            self._gpu_inventory = data.get("gpu_inventory") or []
            self._last_diag = {
                "cpu": data.get("cpu_name") or "",
                "ram": data.get("ram_total_gb"),
                "gpus": [item.get("name") for item in (data.get("gpus") or [])
                         if item.get("name")],
            }
            reported_dimm_count = max(0, min(8, len(data.get("ram_temps") or [])
                                            or len(data.get("memory_modules") or [])))
            if reported_dimm_count or not self.detected_dimm_count:
                self.detected_dimm_count = reported_dimm_count
            reported_gpu_count = len([item for item in (data.get("gpus") or [])
                                     if (item.get("values") or {})])
            if not reported_gpu_count and (data.get("gpu") or {}):
                reported_gpu_count = 1
            if reported_gpu_count or not self.detected_gpu_count:
                self.detected_gpu_count = max(1, min(4, reported_gpu_count or 1))
            settings_dialog = getattr(self, "_settings_dialog", None)
            if settings_dialog is not None and settings_dialog.isVisible():
                settings_dialog.update_detected_dimm_count(self.detected_dimm_count)
                if hasattr(settings_dialog, "update_detected_gpu_count"):
                    settings_dialog.update_detected_gpu_count(self.detected_gpu_count)
            self._sync_config(data.get("config", {}))
            self.dashboard.apply_readings(data)
            self._last_payload = data
            try:
                self.history.record(data)
            except Exception as exc:
                _write_runtime_log("Registar histórico", exc)
            if self.mini_hud is not None and self.mini_hud.isVisible():
                self.mini_hud.update_data(data)
            try:
                self._update_tray(data)
            except Exception as exc:
                _write_runtime_log("Bandeja do sistema", exc)
            if data.get("error") and not data.get("config", {}).get("debug", {}).get("enabled", False):
                self.status.setText(f"{tr(data.get('config', {}), 'sensor_engine_prefix')}: {data['error']}")
                self._set_live_state("offline")
            else:
                if data.get("status"):
                    self.status.setText(data["status"])
                self._set_live_state("live")
        except Exception as exc:
            _write_runtime_log("Dashboard sensor update", exc)
            self.status.setText(f"{tr(self.current_config, 'sensor_engine_prefix')}: {type(exc).__name__} · {tr(self.current_config, 'see_runtime_log')}")
        # A janela só aparece depois de a engine entregar o primeiro payload,
        # para que nenhum cartão chegue a mostrar "a detetar".
        if not self._first_reading_ready:
            self._first_reading_ready = True
            self._progress(tr(self.current_config, "engine_ready"))
            self.first_reading_ready.emit()
            # A bandeja não é criada pelo assistente em todos os arranques; refaz-se aqui.
            try:
                self._apply_tray()
                self._apply_autostart()
                self.dashboard.sensor_panel.set_added_devices(
                    {c.title_label.text() for c in self.dashboard.cards
                     if not getattr(c, "_hidden_by_user", False)})
            except Exception as exc:
                _write_runtime_log("Bandeja/arranque automático", exc)
            QtCore.QTimer.singleShot(900, self._maybe_show_tour)

    def _backend_error(self, message):
        self.status.setText(f"{tr(self.current_config, 'sensor_engine_prefix')}: {message}")
        self._set_live_state("offline")

    def _change_fan_mode(self, value):
        if value == tr(getattr(self, "current_config", {}), "curve"):
            FanCurveDialog(self).exec()
        else:
            self.backend.invoke("fan_fixed", value)

    def _update_led_setting(self, key, value):
        # Keep the preview, enabled controls and selected values in sync before
        # the backend's next hardware-reading cycle.
        config = copy.deepcopy(getattr(self, "current_config", DEFAULT_CONFIG))
        config[key] = value
        self._sync_config(config)
        self.backend.invoke("led", key, value)

    def _change_led_channel(self, label):
        config = getattr(self, "current_config", {})
        channel = {tr(config, "lighting_both"): "sync",
                   tr(config, "lighting_ring"): "ring",
                   tr(config, "lighting_logo"): "logo"}.get(label, "sync")
        self._update_led_setting("led_channel", channel)

    def _change_led_mode(self, label):
        self._update_led_setting("led_mode", led_mode_from_label(label))

    def _change_led_speed(self, label):
        labels = get_speed_labels(getattr(self, "current_config", {}))
        speed = next((key for key, text in labels.items() if text == label), "normal")
        self._update_led_setting("led_speed", speed)

    def _change_led_direction(self, label):
        labels = get_direction_labels(getattr(self, "current_config", {}))
        direction = next((key for key, text in labels.items() if text == label), "forward")
        self._update_led_setting("led_direction", direction)

    def open_settings(self):
        dialog = SettingsDialog(self)
        self._settings_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._settings_dialog = None

    def open_legacy_settings(self):
        AdvancedSettingsDialog(self).exec()

    def open_card_settings(self, key):
        CardFontDialog(self, key).exec()

    def open_led_colors(self):
        # Modes without user-selectable colours are disabled and explained by
        # the button tooltip; do not open a modal popup as a fallback.
        if not led_colors_supported(self.current_config.get("led_mode", "off")):
            return
        LedColorsDialog(self).exec()

    def save_settings_config(self, config):
        self.current_config = copy.deepcopy(config)
        self._sync_config(self.current_config)
        self.backend.invoke("settings", self.current_config)

    def persist_collapse(self, key, collapsed):
        def update(engine):
            engine.config.setdefault("ui", {}).setdefault("collapsed", {})[key] = bool(collapsed)
            engine._save_config()
        self.backend.invoke(update)

    def save_visual_settings(self):
        transparency = self.card_transparency
        opacity = self.dashboard.background_opacity
        path = self.background_path
        mode = "custom" if path else "theme"
        preset = self.dashboard.background_preset
        self._visual_settings_pending.update({
            "mode": mode, "path": path,
            "background_opacity": int(opacity),
            "card_transparency": int(transparency),
            "preset": preset,
        })
        def update(engine):
            background = engine.config.setdefault("background", {})
            background.update({"mode": mode, "path": path,
                               "background_opacity": int(opacity), "card_transparency": int(transparency),
                               "preset": preset})
            engine._save_config()
        self.backend.invoke(update)

    def schedule_visual_settings_save(self):
        self._settings_save_timer.start()

    def commit_visual_settings(self):
        self._settings_save_timer.stop()
        self.save_visual_settings()

    def closeEvent(self, event):
        if getattr(self, "mini_hud", None) is not None:
            try:
                self.mini_hud.close()
            except Exception:
                pass
        if self.backend.isRunning():
            if not self._closing:
                self._closing = True
                self.setEnabled(False)
                self.backend.finished.connect(self.close)
                self.backend.stop()
            event.ignore()
            return
        event.accept()

class CardMetricVisibilityDialog(QtWidgets.QDialog):
    def __init__(self, main_window, card_key):
        super().__init__(main_window)
        self.main_window = main_window
        self.card_key = "gpu" if str(card_key).startswith("gpu") else card_key
        config = main_window.current_config
        self.setWindowTitle(tr(config, "metric_visibility"))
        self.setMinimumWidth(440)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(10)
        root.addWidget(_dialog_header(tr(config, "metric_visibility")))
        help_label = QtWidgets.QLabel(tr(config, "metrics_help"))
        help_label.setWordWrap(True)
        help_label.setObjectName("secondaryLabel")
        root.addWidget(help_label)
        self.checks = {"expanded": {}, "collapsed": {}}
        current = _merge_metric_visibility(config.get("ui", {}).get("metric_visibility"))
        for view, title_key in (("expanded", "metrics_expanded"), ("collapsed", "metrics_collapsed")):
            group = QtWidgets.QGroupBox(tr(config, title_key))
            form = QtWidgets.QVBoxLayout(group)
            for metric_key, label_key in CARD_METRIC_OPTIONS.get(card_key, {}).get(view, []):
                checkbox = QtWidgets.QCheckBox(tr(config, label_key))
                checkbox.setChecked(bool(current.get(card_key, {}).get(view, {}).get(metric_key, True)))
                form.addWidget(checkbox)
                self.checks[view][metric_key] = checkbox
            root.addWidget(group)
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        cancel = QtWidgets.QPushButton(tr(config, "cancel2"))
        save = QtWidgets.QPushButton(tr(config, "save"))
        _style_dialog_buttons(save, (cancel,))
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        root.addLayout(buttons)

    def _save(self):
        config = copy.deepcopy(self.main_window.current_config)
        ui = config.setdefault("ui", {})
        visibility = _merge_metric_visibility(ui.get("metric_visibility"))
        for view, fields in self.checks.items():
            for key, checkbox in fields.items():
                visibility[self.card_key][view][key] = checkbox.isChecked()
        ui["metric_visibility"] = visibility
        self.main_window.save_settings_config(config)
        self.accept()


class CardFontDialog(QtWidgets.QDialog):
    def __init__(self, main_window, card_key):
        super().__init__(main_window)
        self.main_window = main_window
        self.card_key = card_key
        self._base_key = "gpu" if re.fullmatch(r"gpu[2-9]", str(card_key)) else card_key
        self.fields = [field for field in CARD_FONT_FIELDS.get(self._base_key, ()) if field != "icon"]
        self.setWindowTitle(tr(main_window.current_config, "card_size_title").format(card=card_key.upper()))
        self.setMinimumWidth(430)
        self.resize(450, 560)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)
        layout.addWidget(_dialog_header(
            tr(main_window.current_config, "card_size_title").format(card=card_key.upper()),
            tr(main_window.current_config, "card_settings_help")))
        self.spins = {}
        current = _merge_card_fonts(main_window.current_config.get("ui", {}).get("card_fonts", {})).get(card_key, {})
        form_host = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(form_host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        field_label_keys = {"title": "card_title_size", "label": "card_label_size", "value": "card_value_size",
                            "summary": "card_summary_size", "secondary": "card_secondary_size",
                            "selector_label": "card_selector_label_size", "selector": "card_selector_size",
                            "button": "card_button_size", "preview": "card_preview_size",
                            "core_label": "card_core_label_size", "core_clock": "card_core_clock_size",
                            "icon": "card_icon_size"}
        for field in self.fields:
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(10)
            label = QtWidgets.QLabel(tr(main_window.current_config, field_label_keys.get(field, field.replace("_", " ").capitalize())))
            spin = QtWidgets.QSpinBox()
            spin.setRange(7, 36)
            spin.setFixedWidth(78)
            spin.setValue(int(current.get(field, CARD_FONT_DEFAULTS.get(self._base_key, {}).get(field, 10))))
            row.addWidget(label, 1)
            row.addWidget(spin)
            form.addLayout(row)
            self.spins[field] = spin
        form.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(form_host)
        layout.addWidget(scroll, 1)
        metric_button = QtWidgets.QPushButton(tr(main_window.current_config, "metric_visibility"))
        metric_button.setObjectName("ghostButton")
        metric_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        metric_button.clicked.connect(lambda: CardMetricVisibilityDialog(self.main_window, self.card_key).exec())
        layout.addWidget(metric_button)
        buttons_host = QtWidgets.QWidget()
        buttons = QtWidgets.QHBoxLayout(buttons_host)
        buttons.setContentsMargins(0, 4, 0, 0)
        buttons.setSpacing(8)
        reset = QtWidgets.QPushButton(tr(main_window.current_config, "reset_normal"))
        reset.setObjectName("ghostButton")
        reset.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset)
        save = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "save"))
        save.clicked.connect(lambda: self._save(close=True))
        apply = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "apply"))
        apply.clicked.connect(lambda: self._save(close=False))
        cancel = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "cancel"))
        cancel.clicked.connect(self.reject)
        _style_dialog_buttons(save, (reset, cancel, apply))
        buttons.addWidget(reset)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        buttons.addWidget(save)
        layout.addWidget(buttons_host)

    def _reset(self):
        defaults = CARD_FONT_PRESETS["normal"][self._base_key]
        for field, spin in self.spins.items():
            spin.setValue(int(defaults.get(field, spin.value())))

    def _save(self, close=True):
        config = copy.deepcopy(self.main_window.current_config)
        ui = config.setdefault("ui", {})
        fonts = _merge_card_fonts(ui.get("card_fonts", {}))
        fonts.setdefault(self.card_key, dict(fonts.get(self._base_key, {})))
        fonts[self.card_key].update({field: spin.value() for field, spin in self.spins.items()})
        ui["card_fonts"] = fonts
        ui.setdefault("customized_cards", {})[self.card_key] = True
        ui["general_preset"] = "custom"
        self.main_window.save_settings_config(config)
        if close:
            self.accept()


class LedColorsDialog(QtWidgets.QDialog):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.setWindowTitle(tr(main_window.current_config, "led_colors_title"))
        self.setMinimumWidth(380)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(8)
        layout.addWidget(_dialog_header(tr(main_window.current_config, "led_colors_title")))
        self.color_buttons = []
        config = main_window.current_config
        mode = config.get("led_mode", "spectrum-wave")
        low, high = led_color_limits(mode)
        count = 0 if high == 0 else max(low, min(high, len(config.get("led_colors", [])) or low))
        colors = list(config.get("led_colors", []))[:count]
        while len(colors) < count:
            colors.append(DEFAULT_CONFIG["led_colors"][len(colors) % len(DEFAULT_CONFIG["led_colors"])])
        for index, color in enumerate(colors):
            button = QtWidgets.QPushButton(tr(config, "color_number").format(number=index + 1, color=color))
            button.setMinimumHeight(42)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(_color_button_style(color))
            button.clicked.connect(lambda _checked=False, i=index: self._choose(i))
            layout.addWidget(button)
            self.color_buttons.append(button)
        self.colors = colors
        if not colors:
            layout.addWidget(QtWidgets.QLabel(tr(config, "no_custom_led_colors")))
        footer = QtWidgets.QHBoxLayout()
        footer.setContentsMargins(0, 6, 0, 0)
        footer.setSpacing(8)
        footer.addStretch(1)
        cancel = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "cancel"))
        save = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "save"))
        apply = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "apply"))
        _style_dialog_buttons(save, (cancel, apply))
        cancel.clicked.connect(self.reject)
        save.clicked.connect(lambda: self._save(close=True))
        apply.clicked.connect(lambda: self._save(close=False))
        footer.addWidget(cancel)
        footer.addWidget(apply)
        footer.addWidget(save)
        layout.addLayout(footer)

    def _choose(self, index):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.colors[index]), self)
        if color.isValid():
            self.colors[index] = color.name()
            button = self.color_buttons[index]
            button.setText(tr(self.main_window.current_config, "color_number").format(number=index + 1, color=color.name()))
            button.setStyleSheet(_color_button_style(color.name()))

    def _save(self, close=True):
        config = copy.deepcopy(self.main_window.current_config)
        config["led_colors"] = self.colors
        self.main_window.current_config = config
        self.main_window.backend.invoke("led", "led_colors", self.colors)
        self.main_window._sync_config(config)
        if close:
            self.accept()


class FanCurveDialog(QtWidgets.QDialog):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.setWindowTitle(tr(main_window.current_config, "fan_curve_title"))
        self.resize(600, 440)
        self.temperature_unit = _temperature_unit(main_window.current_config)
        self.temperature_suffix = "°F" if self.temperature_unit == "fahrenheit" else "°C"
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(9)
        layout.addWidget(_dialog_header(tr(main_window.current_config, "fan_curve_title")))
        hint = QtWidgets.QLabel(tr(main_window.current_config, "fan_curve_help").format(unit=self.temperature_suffix))
        hint.setObjectName("secondaryLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([
            tr(main_window.current_config, "liquid_temperature").format(unit=self.temperature_suffix),
            tr(main_window.current_config, "fan_speed")])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        points = main_window.current_config.get("fan_curve", DEFAULT_CONFIG["fan_curve"])
        for temperature, speed in points:
            self._append_point(_temperature_from_celsius(float(temperature), self.temperature_unit), speed)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        add = QtWidgets.QPushButton(tr(main_window.current_config, "add_point"))
        remove = QtWidgets.QPushButton(tr(main_window.current_config, "remove_point"))
        add.setObjectName("ghostButton")
        remove.setObjectName("ghostButton")
        default_temp = _temperature_from_celsius(40, self.temperature_unit)
        add.clicked.connect(lambda: self._append_point(default_temp, 80))
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()) if self.table.currentRow() >= 0 else None)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        cancel = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "cancel"))
        apply = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "apply"))
        save = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "save"))
        _style_dialog_buttons(save, (cancel, apply))
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(lambda: self._save(close=False))
        save.clicked.connect(lambda: self._save(close=True))
        row.addWidget(cancel)
        row.addWidget(apply)
        row.addWidget(save)
        layout.addLayout(row)

    def _append_point(self, temperature, speed):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(f"{float(temperature):.1f}"))
        self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(speed)))

    def _save(self, close=True):
        points = []
        try:
            for row in range(self.table.rowCount()):
                shown_temperature = float(self.table.item(row, 0).text())
                temperature = max(0.0, min(50.0,
                    _temperature_to_celsius(shown_temperature, self.temperature_unit)))
                speed = max(0.0, min(100.0, float(self.table.item(row, 1).text())))
                points.append([temperature, speed])
        except Exception:
            QtWidgets.QMessageBox.warning(self, tr(self.main_window.current_config, "invalid_curve"), tr(self.main_window.current_config, "check_curve_values"))
            return
        unique = {round(temp, 2): round(speed, 2) for temp, speed in sorted(points)}
        points = [[temp, unique[temp]] for temp in sorted(unique)]
        if len(points) < 2:
            QtWidgets.QMessageBox.warning(self, tr(self.main_window.current_config, "invalid_curve"), tr(self.main_window.current_config, "curve_two_points"))
            return
        config = copy.deepcopy(self.main_window.current_config)
        config["fan_curve"] = points
        config.setdefault("kraken_control", {})["fan_mode"] = "curve"
        self.main_window.current_config = config
        self.main_window.backend.invoke("fan_curve", points)
        self.main_window._sync_config(config)
        if close:
            self.accept()


class AdvancedSettingsDialog(QtWidgets.QDialog):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.config = copy.deepcopy(main_window.current_config)
        self.setWindowTitle(tr(self.config, "advanced_settings_title"))
        self.resize(780, 660)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header_host = QtWidgets.QWidget()
        header = QtWidgets.QHBoxLayout(header_host)
        header.setContentsMargins(22, 18, 22, 8)
        header.addWidget(_dialog_header(tr(self.config, "advanced_settings_title")))
        header.addStretch(1)
        root.addWidget(header_host)
        body = QtWidgets.QWidget()
        body_layout = QtWidgets.QVBoxLayout(body)
        body_layout.setContentsMargins(12, 4, 18, 4)
        tabs = _SidebarTabs()
        self.tabs = tabs
        body_layout.addWidget(tabs)
        root.addWidget(body, 1)

        interface = QtWidgets.QWidget()
        interface_form = QtWidgets.QFormLayout(interface)
        self.language = QtWidgets.QComboBox()
        for code, label in (("auto", "Automático"), ("pt", "Português"), ("en", "English"), ("fr", "Français"), ("de", "Deutsch"), ("es", "Español")):
            self.language.addItem(label, code)
        self.language.setCurrentIndex(max(0, self.language.findData(self.config.get("language", "auto"))))
        self.layout_choice = QtWidgets.QComboBox()
        self.layout_choice.addItem(tr(self.config, "adaptive_layout"), "2x2")
        self.layout_choice.addItem(tr(self.config, "one_column"), "single")
        ui = self.config.setdefault("ui", {})
        self.layout_choice.setCurrentIndex(max(0, self.layout_choice.findData(ui.get("layout", "2x2"))))
        self.general_font_preset = QtWidgets.QComboBox()
        for code, label in (("normal", "Normal"), ("compact", tr(self.config, "compact")),
                            ("large", tr(self.config, "large")), ("custom", tr(self.config, "custom"))):
            self.general_font_preset.addItem(label, code)
        self.general_font_preset.setCurrentIndex(max(0, self.general_font_preset.findData(
            ui.get("general_preset", "normal"))))
        self.scale = QtWidgets.QSpinBox()
        self.scale.setRange(25, 125)
        self.scale.setValue(int(ui.get("scale", 100)))
        self.refresh = QtWidgets.QDoubleSpinBox()
        self.refresh.setRange(0.5, 30)
        self.refresh.setSingleStep(0.5)
        self.refresh.setValue(float(self.config.get("refresh_seconds", 2)))
        self.backup_retention = QtWidgets.QSpinBox()
        self.backup_retention.setRange(1, 10)
        self.backup_retention.setValue(max(1, min(10, int(self.config.get("backup_retention", 1)))))
        interface_form.addRow(tr(self.config, "language"), self.language)
        interface_form.addRow(tr(self.config, "layout"), self.layout_choice)
        interface_form.addRow(tr(self.config, "general_card_size"), self.general_font_preset)
        interface_form.addRow(tr(self.config, "interface_scale"), self.scale)
        interface_form.addRow(tr(self.config, "refresh_interval"), self.refresh)
        interface_form.addRow(tr(self.config, "backup_copies"), self.backup_retention)
        profile_buttons = QtWidgets.QWidget()
        profile_layout = QtWidgets.QHBoxLayout(profile_buttons)
        profile_layout.setContentsMargins(0, 0, 0, 0)
        export_profile = QtWidgets.QPushButton(tr(self.config, "export_profile"))
        import_profile = QtWidgets.QPushButton(tr(self.config, "import_profile"))
        export_profile.clicked.connect(self._export_layout_profile)
        import_profile.clicked.connect(self._import_layout_profile)
        profile_layout.addWidget(export_profile)
        profile_layout.addWidget(import_profile)
        profile_layout.addStretch(1)
        interface_form.addRow(tr(self.config, "layout_profile"), profile_buttons)
        tabs.addTab(interface, tr(self.config, "interface_tab"))

        theme_page = QtWidgets.QWidget()
        theme_form = QtWidgets.QFormLayout(theme_page)
        self.theme_buttons = {}
        theme_labels = {"accent": tr(self.config, "accent"), "bg": tr(self.config, "background"), "card_bg": tr(self.config, "cards"), "text": tr(self.config, "text"),
                        "muted": tr(self.config, "secondary_text"), "good": tr(self.config, "normal"), "warn": tr(self.config, "warning"), "crit": tr(self.config, "critical")}
        for key, label in theme_labels.items():
            color = self.config.get("theme", {}).get(key, DEFAULT_CONFIG["theme"][key])
            button = QtWidgets.QPushButton(color)
            button.setMinimumHeight(34)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(_color_button_style(color))
            button.clicked.connect(lambda _checked=False, k=key: self._choose_theme_color(k))
            self.theme_buttons[key] = button
            theme_form.addRow(_section_label(label), button)
        tabs.addTab(theme_page, tr(self.config, "theme_colors"))

        thresholds = QtWidgets.QWidget()
        threshold_form = QtWidgets.QFormLayout(thresholds)
        self.threshold_fields = {}
        self.temperature_unit = QtWidgets.QComboBox()
        self.temperature_unit.addItem(tr(self.config, "celsius"), "celsius")
        self.temperature_unit.addItem(tr(self.config, "fahrenheit"), "fahrenheit")
        initial_unit = _temperature_unit(self.config)
        self.temperature_unit.setCurrentIndex(max(0, self.temperature_unit.findData(initial_unit)))
        self._threshold_unit = initial_unit
        threshold_form.addRow(tr(self.config, "temperature_unit"), self.temperature_unit)
        labels = {
            "liquid_warn": tr(self.config, "liquid_notice"), "liquid_crit": tr(self.config, "liquid_critical"),
            "cpu_warn": tr(self.config, "cpu_notice"), "cpu_crit": tr(self.config, "cpu_critical"),
            "ram_warn": tr(self.config, "ram_notice"), "ram_crit": tr(self.config, "ram_critical"),
            "gpu_warn": tr(self.config, "gpu_notice"), "gpu_crit": tr(self.config, "gpu_critical"),
            "hotspot_warn": tr(self.config, "hotspot_notice"), "hotspot_crit": tr(self.config, "hotspot_critical"),
            "vram_warn": tr(self.config, "vram_notice"), "vram_crit": tr(self.config, "vram_critical")
        }
        for key, label in labels.items():
            spin = QtWidgets.QDoubleSpinBox()
            spin.setDecimals(1)
            spin.setSingleStep(1.0)
            self._set_threshold_spin_unit(spin, initial_unit)
            celsius_value = float(self.config.get("thresholds", {}).get(key, 75))
            spin.setValue(_temperature_from_celsius(celsius_value, initial_unit))
            threshold_form.addRow(label, spin)
            self.threshold_fields[key] = spin
        self.temperature_unit.currentIndexChanged.connect(self._convert_threshold_fields)
        tabs.addTab(self._scroll(thresholds), tr(self.config, "temperatures_tab"))

        usage_thresholds = QtWidgets.QWidget()
        usage_form = QtWidgets.QFormLayout(usage_thresholds)
        self.usage_threshold_fields = {}
        usage_labels = {
            "ram_usage_warn": "RAM · aviso (%)", "ram_usage_crit": "RAM · crítico (%)",
            "gpu_usage_warn": "GPU · aviso (%)", "gpu_usage_crit": "GPU · crítico (%)",
            "vram_usage_warn": "VRAM · aviso (%)", "vram_usage_crit": "VRAM · crítico (%)",
        }
        for key, label in usage_labels.items():
            spin = QtWidgets.QSpinBox()
            spin.setRange(1, 100)
            spin.setSuffix(" %")
            spin.setValue(int(self.config.get("thresholds", {}).get(key, 80 if key.endswith("warn") else 95)))
            usage_form.addRow(tr(self.config, key), spin)
            self.usage_threshold_fields[key] = spin
        tabs.addTab(self._scroll(usage_thresholds), tr(self.config, "usage_thresholds"))

        debug = QtWidgets.QWidget()
        debug_form = QtWidgets.QFormLayout(debug)
        dbg = self.config.setdefault("debug", {})
        self.debug_enabled = QtWidgets.QCheckBox(tr(self.config, "simulated_data"))
        self.debug_enabled.setChecked(bool(dbg.get("enabled", False)))
        self.debug_cooling = QtWidgets.QComboBox()
        self.debug_cooling.addItem("Kraken", "kraken")
        self.debug_cooling.addItem(tr(self.config, "air_cooler"), "air")
        self.debug_cooling.setCurrentIndex(max(0, self.debug_cooling.findData(dbg.get("cooling", "kraken"))))
        self.cpu_preset = QtWidgets.QComboBox()
        for code, label in (("ryzen_7_5800x", "Ryzen 7 5800X · 8 cores"), ("xeon_8c16t", "Xeon · 8 cores"),
                            ("intel_i9_13900k", "Intel i9 · P/E cores"), ("custom", tr(self.config, "custom"))):
            self.cpu_preset.addItem(label, code)
        self.cpu_preset.setCurrentIndex(max(0, self.cpu_preset.findData(dbg.get("cpu_preset", "ryzen_7_5800x"))))
        self.ram_modules = QtWidgets.QSpinBox(); self.ram_modules.setRange(1, 8); self.ram_modules.setValue(int(dbg.get("ram_modules", 2)))
        self.ram_usage = QtWidgets.QSpinBox(); self.ram_usage.setRange(1, 99); self.ram_usage.setValue(int(dbg.get("ram_usage_pct", 45)))
        self.core_view = QtWidgets.QComboBox()
        core_view_labels = {
            "auto": tr(self.config, "auto"),
            "all": tr(self.config, "all_cores"),
            "p_only": tr(self.config, "p_only"),
            "e_only": tr(self.config, "e_only"),
            "p_plus_e_avg": tr(self.config, "p_plus_e_avg"),
            "p_avg_e_avg": tr(self.config, "p_avg_e_avg"),
        }
        for code, label in core_view_labels.items():
            self.core_view.addItem(label, code)
        current_core_view = self.config.get("cpu_view", dbg.get("core_view", "auto"))
        self.core_view.setCurrentIndex(max(0, self.core_view.findData(current_core_view)))
        self.custom_p_cores = QtWidgets.QSpinBox(); self.custom_p_cores.setRange(0, 64); self.custom_p_cores.setValue(int(dbg.get("custom_p_cores", 8)))
        self.custom_e_cores = QtWidgets.QSpinBox(); self.custom_e_cores.setRange(0, 64); self.custom_e_cores.setValue(int(dbg.get("custom_e_cores", 16)))
        self.custom_standard_cores = QtWidgets.QSpinBox(); self.custom_standard_cores.setRange(0, 64); self.custom_standard_cores.setValue(int(dbg.get("custom_standard_cores", 8)))
        debug_form.addRow(self.debug_enabled)
        debug_form.addRow(tr(self.config, "simulated_cooling"), self.debug_cooling)
        debug_form.addRow(tr(self.config, "simulated_cpu"), self.cpu_preset)
        debug_form.addRow(tr(self.config, "core_view"), self.core_view)
        debug_form.addRow(tr(self.config, "custom_p_cores"), self.custom_p_cores)
        debug_form.addRow(tr(self.config, "custom_e_cores"), self.custom_e_cores)
        debug_form.addRow(tr(self.config, "custom_standard_cores"), self.custom_standard_cores)
        debug_form.addRow(tr(self.config, "ram_modules"), self.ram_modules)
        debug_form.addRow(tr(self.config, "simulated_ram_usage"), self.ram_usage)
        tabs.addTab(debug, tr(self.config, "debug"))

        history = QtWidgets.QWidget()
        history_layout = QtWidgets.QVBoxLayout(history)
        history_text = QtWidgets.QTextBrowser()
        history_text.setOpenExternalLinks(False)
        history_text.setStyleSheet(
            f"QTextBrowser {{ background: {SURFACE_2}; color: {self.main_window.theme.get('text', TEXT)};"
            f" border: 1px solid {BORDER}; border-radius: 10px; padding: 12px; }}")
        language = detect_ui_language(self.config)
        series_word = tr(self.config, "series")
        history_html = [f"<html><body style='font-family:{UI_TEXT_FONT};'>"]
        previous_family = None
        for version, description in CHANGELOG_ENTRIES.get(language, CHANGELOG_ENTRIES.get("en", [])):
            parts = version.split()[0].split(".")
            family = ".".join(parts[:2]) + ".x" if len(parts) >= 2 else parts[0] + ".x"
            if family != previous_family:
                history_html.append(
                    f"<h3 style='color:{self.main_window.theme.get('accent', ACCENT)}; margin:12px 2px 6px;'>"
                    f"{html.escape(series_word)} {html.escape(family)}</h3>")
                previous_family = family
            history_html.append(
                f"<div style='background:{self.main_window.theme.get('card_bg', CARD)}; "
                f"border:1px solid #2a2a3d; border-radius:10px; padding:10px 12px; margin:5px 0;'>"
                f"<b style='color:{QtGui.QColor(self.main_window.theme.get('accent', ACCENT)).lighter(135).name()};'>"
                f"v{html.escape(version)}</b>"
                f"<div style='margin-top:5px; line-height:1.35;'>{html.escape(description)}</div></div>")
        history_html.append("</body></html>")
        history_text.setHtml("".join(history_html))
        history_layout.addWidget(history_text)
        tabs.addTab(history, tr(self.config, "tab_changelog"))

        footer_host = QtWidgets.QWidget()
        footer = QtWidgets.QHBoxLayout(footer_host)
        footer.setContentsMargins(22, 8, 22, 16)
        footer.setSpacing(8)
        cancel = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "cancel"))
        apply = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "apply"))
        save = QtWidgets.QPushButton(tr(main_window.current_config if hasattr(main_window, "current_config") else self.config, "save"))
        _style_dialog_buttons(save, (cancel, apply))
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(lambda: self._save(close=False))
        save.clicked.connect(lambda: self._save(close=True))
        footer.addStretch(1)
        footer.addWidget(cancel)
        footer.addWidget(apply)
        footer.addWidget(save)
        root.addWidget(footer_host)

    @staticmethod
    def _scroll(widget):
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll

    @staticmethod
    def _set_threshold_spin_unit(spin, unit):
        spin.setRange(32 if unit == "fahrenheit" else 0,
                      302 if unit == "fahrenheit" else 150)
        spin.setSuffix(" °F" if unit == "fahrenheit" else " °C")

    def _convert_threshold_fields(self, _index):
        new_unit = self.temperature_unit.currentData()
        old_unit = self._threshold_unit
        if new_unit == old_unit:
            return
        for spin in self.threshold_fields.values():
            celsius_value = _temperature_to_celsius(spin.value(), old_unit)
            converted = _temperature_from_celsius(celsius_value, new_unit)
            spin.blockSignals(True)
            self._set_threshold_spin_unit(spin, new_unit)
            spin.setValue(converted)
            spin.blockSignals(False)
        self._threshold_unit = new_unit

    def _choose_theme_color(self, key):
        current = self.config.get("theme", {}).get(key, DEFAULT_CONFIG["theme"][key])
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(current), self)
        if color.isValid():
            value = color.name()
            self.config.setdefault("theme", {})[key] = value
            button = self.theme_buttons[key]
            button.setText(value)
            button.setStyleSheet(_color_button_style(value))

    def _export_layout_profile(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr(self.config, "export_profile_title"), "nexus_layout_profile.json",
            tr(self.config, "profile_filter"))
        if not path:
            return
        ui = self.config.get("ui", {})
        payload = {
            "profile_format": 1,
            "layout": ui.get("layout", "2x2"),
            "scale": ui.get("scale", 100),
            "card_fonts": ui.get("card_fonts", {}),
            "collapsed": ui.get("collapsed", {}),
            "customized_cards": ui.get("customized_cards", {}),
            "metric_visibility": ui.get("metric_visibility", copy.deepcopy(METRIC_VISIBILITY_DEFAULTS)),
            "general_preset": ui.get("general_preset", "normal"),
        }
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, tr(self.config, "export_profile_title"), tr(self.config, "profile_save_error").format(error=exc))

    def _import_layout_profile(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr(self.config, "import_profile_title"), "", tr(self.config, "profile_filter"))
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict) or int(payload.get("profile_format", 1)) != 1:
                raise ValueError(tr(self.config, "unsupported_profile"))
            ui = self.config.setdefault("ui", {})
            if payload.get("layout") in ("single", "2x2"):
                ui["layout"] = payload["layout"]
            ui["scale"] = max(25, min(125, int(payload.get("scale", ui.get("scale", 100)))))
            if isinstance(payload.get("card_fonts"), dict):
                ui["card_fonts"] = _merge_card_fonts(payload["card_fonts"])
            if isinstance(payload.get("collapsed"), dict):
                ui["collapsed"] = {str(key): bool(value) for key, value in payload["collapsed"].items()}
            if isinstance(payload.get("customized_cards"), dict):
                ui["customized_cards"] = {
                    str(key): bool(value) for key, value in payload["customized_cards"].items()
                    if str(key) in CARD_FONT_FIELDS or re.fullmatch(r"gpu[2-9]", str(key))
                }
            if isinstance(payload.get("metric_visibility"), dict):
                ui["metric_visibility"] = _merge_metric_visibility(payload["metric_visibility"])
            preset = payload.get("general_preset")
            ui["general_preset"] = "custom" if any(ui.get("customized_cards", {}).values()) else (
                preset if preset in ("normal", "compact", "large") else "normal")
            self.main_window.save_settings_config(self.config)
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, tr(self.config, "import_profile_title"), tr(self.config, "profile_import_error").format(error=exc))

    def _save(self, close=True):
        self.config["language"] = self.language.currentData()
        self.config["ui"]["layout"] = self.layout_choice.currentData()
        selected_font_preset = self.general_font_preset.currentData()
        self.config["ui"]["general_preset"] = selected_font_preset
        if selected_font_preset in CARD_FONT_PRESETS and selected_font_preset != "custom":
            self.config["ui"]["card_fonts"] = _copy_card_fonts(CARD_FONT_PRESETS[selected_font_preset])
            self.config["ui"]["customized_cards"] = {}
        self.config["ui"]["scale"] = self.scale.value()
        self.config["refresh_seconds"] = self.refresh.value()
        self.config["backup_retention"] = self.backup_retention.value()
        temperature_unit = self.temperature_unit.currentData() or "celsius"
        self.config["temperature_unit"] = temperature_unit
        self.config["thresholds"].update({
            key: _temperature_to_celsius(spin.value(), temperature_unit)
            for key, spin in self.threshold_fields.items()
        })
        self.config["thresholds"].update({key: spin.value() for key, spin in self.usage_threshold_fields.items()})
        dbg = self.config.setdefault("debug", {})
        dbg.update({"enabled": self.debug_enabled.isChecked(), "cooling": self.debug_cooling.currentData(),
                    "cpu_preset": self.cpu_preset.currentData(), "ram_modules": self.ram_modules.value(),
                    "ram_usage_pct": self.ram_usage.value(),
                    "custom_p_cores": self.custom_p_cores.value(),
                    "custom_e_cores": self.custom_e_cores.value(),
                    "custom_standard_cores": self.custom_standard_cores.value(),
                    "core_view": self.core_view.currentData()})
        self.config["cpu_view"] = self.core_view.currentData()
        self.main_window.save_settings_config(self.config)
        self.config = copy.deepcopy(self.main_window.current_config)
        if close:
            self.accept()

def _qt_runtime_message_handler(message_type, context, message):
    try:
        _write_runtime_log(f"Qt message ({message_type}): {message}")
    except Exception:
        pass

def _diagnostic_target_path(argv):
    for index, argument in enumerate(argv):
        if argument in {"--saida", "--output"} and index + 1 < len(argv):
            return argv[index + 1]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return os.path.join(LOCAL_DATA_DIR, f"diagnostico-nexus-{stamp}.json")


def run_diagnostic_cli(argv):
    """Gera o relatório de diagnóstico sem abrir a janela (modo suporte)."""
    engine = SensorEngine()
    snapshot = None
    try:
        engine.register_provider(create_lhm_provider(APP_DIR, log=_write_runtime_log))
        snapshot = engine.initialize()
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if any(reading.available for reading in snapshot.readings.values()):
                break
            time.sleep(0.5)
            snapshot = engine.poll()
        path = write_diagnostic_report(
            snapshot,
            _diagnostic_target_path(argv),
            app_version=APP_DISPLAY_VERSION,
            include_hardware_names="--nomes" in argv,
        )
    finally:
        try:
            engine.close()
        except Exception:
            pass

    suspects = sum(
        1 for reading in snapshot.readings.values()
        if str(getattr(reading.status, "value", reading.status)) == "SUSPECT"
    ) if snapshot is not None else 0
    print(f"Relatorio escrito em: {path}")
    if snapshot is not None:
        print(f"Dispositivos: {len(snapshot.hardware)}  Sensores: {len(snapshot.readings)}  Suspeitos: {suspects}")
    return 0


def main():
    if "--diagnostico" in sys.argv or "--diagnostic" in sys.argv:
        return run_diagnostic_cli(sys.argv)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(f"Nexus Pulse v{APP_DISPLAY_VERSION}")
    QtCore.qInstallMessageHandler(_qt_runtime_message_handler)

    splash = SplashWindow()
    splash.show()
    QtWidgets.QApplication.processEvents()

    try:
        window = NexusPreview(progress=splash.set_status)
    except Exception as exc:
        splash.finish()
        _write_runtime_log("Arranque da aplicacao", exc)
        QtWidgets.QMessageBox.critical(None, "Nexus", f"Não foi possível arrancar:\n{exc}")
        return 1

    state = {"shown": False}

    def reveal_window(message=""):
        """Fecha o splash e mostra a janela principal uma única vez."""
        if state["shown"]:
            return
        state["shown"] = True
        if message:
            splash.set_status(message)
        # Entrada suave: a janela surge com um fade curto em vez de "saltar".
        window.setWindowOpacity(0.0)
        window.show()
        window.raise_()
        window.activateWindow()
        fade = QtCore.QPropertyAnimation(window, b"windowOpacity", window)
        fade.setDuration(280)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        fade.start()
        window._reveal_fade = fade
        splash.finish()

    # O splash só desaparece quando a engine entrega a primeira leitura.
    window.first_reading_ready.connect(reveal_window)
    # Falha da engine e tempo máximo são salvaguardas: nunca deixar o splash preso.
    window.backend.bridge_error.connect(lambda _message: reveal_window())
    startup_timeout = QtCore.QTimer()
    startup_timeout.setSingleShot(True)
    startup_timeout.setInterval(60000)
    startup_timeout.timeout.connect(
        lambda: reveal_window(tr(window.current_config, "engine_timeout")))
    startup_timeout.start()
    # Se a primeira leitura chegou durante a construção da janela, o sinal já
    # passou: mostrar agora em vez de esperar pelo tempo limite.
    if window._first_reading_ready:
        reveal_window()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
