#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"

cat > "$BIN_DIR/linuxrec" <<EOF
#!/usr/bin/env bash
exec env PYTHONPATH="$REPO_DIR/src\${PYTHONPATH:+:\$PYTHONPATH}" python3 -m linuxrec.main "\$@"
EOF
chmod +x "$BIN_DIR/linuxrec"

cp "$REPO_DIR/data/icons/hicolor/scalable/apps/"*.svg "$ICON_DIR/"
sed "s|Exec=linuxrec|Exec=$BIN_DIR/linuxrec|g" \
  "$REPO_DIR/data/io.github.linuxrec.LinuxRec.desktop" > "$APP_DIR/io.github.linuxrec.LinuxRec.desktop"

echo "LinuxRec instalado localmente em $BIN_DIR/linuxrec"
echo "Execute: linuxrec --doctor"
