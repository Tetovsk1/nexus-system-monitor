#!/bin/sh
# Nexus Pulse — user-level installer/uninstaller for Linux (run from source).
# Usage: ./install.sh [--uninstall]
set -eu

APP_NAME="Nexus Pulse"
SRC_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
INSTALL_DIR="$DATA_HOME/nexus-pulse"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/nexus-pulse"
APPS_DIR="$DATA_HOME/applications"
ICONS_DIR="$DATA_HOME/icons/hicolor/256x256/apps"
DESKTOP="$APPS_DIR/nexus-pulse.desktop"
ICON="$ICONS_DIR/nexus-pulse.png"

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
AUTOSTART="$CONFIG_HOME/autostart/nexus-pulse.desktop"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$LAUNCHER" "$DESKTOP" "$ICON" "$AUTOSTART"
    rm -rf "$INSTALL_DIR"
    echo "Nexus Pulse removed from $INSTALL_DIR, $LAUNCHER, the desktop menu and autostart."
    echo "Configuration and logs in $CONFIG_HOME/NexusPulse and $DATA_HOME/NexusSystemMonitor were kept."
    exit 0
fi

PYTHON="${NEXUS_PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "Error: $PYTHON not found. Install Python 3.11 or newer." >&2
    exit 1
fi
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    echo "Error: Python 3.11 or newer is required ($PYTHON is too old)." >&2
    exit 1
fi

mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$APPS_DIR" "$ICONS_DIR"
for f in NexusPulse.pyw nexus_sensor_engine.py nexus_linux_sensors.py \
         nexus_update_crypto.py Nexus.ico Nexus-icon-256.png \
         nexus_config.json requirements.txt Nexus-CHANGELOG.md; do
    if [ -f "$SRC_DIR/$f" ]; then
        cp -f "$SRC_DIR/$f" "$INSTALL_DIR/$f"
    fi
done

if "$PYTHON" -c "import PySide6" >/dev/null 2>&1; then
    PY_EXEC=$(command -v "$PYTHON")
    echo "Using system Python with PySide6: $PY_EXEC"
else
    echo "PySide6 not found; creating virtual environment in $INSTALL_DIR/.venv ..."
    "$PYTHON" -m venv "$INSTALL_DIR/.venv"
    "$INSTALL_DIR/.venv/bin/python" -m pip install --upgrade pip >/dev/null
    if ! "$INSTALL_DIR/.venv/bin/python" -m pip install -r "$INSTALL_DIR/requirements.txt"; then
        echo "Error: could not install PySide6. Install python3-venv and check your internet connection." >&2
        exit 1
    fi
    PY_EXEC="$INSTALL_DIR/.venv/bin/python"
fi

cat > "$LAUNCHER" <<EOF
#!/bin/sh
exec "$PY_EXEC" "$INSTALL_DIR/NexusPulse.pyw" "\$@"
EOF
chmod +x "$LAUNCHER"

cp -f "$INSTALL_DIR/Nexus-icon-256.png" "$ICON" 2>/dev/null || true
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Nexus Pulse
Comment=Hardware monitoring for Linux
Exec="$LAUNCHER"
Icon=$ICON
Terminal=false
Categories=System;Monitor;
StartupNotify=true
EOF
chmod +x "$DESKTOP"

echo "Nexus Pulse installed."
echo "  App directory : $INSTALL_DIR"
echo "  Launcher      : $LAUNCHER"
echo "  Desktop entry : $DESKTOP"
echo "Run 'nexus-pulse' (make sure $BIN_DIR is in your PATH) or start it from the applications menu."
echo "Uninstall with: $SRC_DIR/install.sh --uninstall"
