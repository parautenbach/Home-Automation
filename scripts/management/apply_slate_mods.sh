#!/usr/bin/env bash
set -euo pipefail

# Appends the light theme's shared settings (everything below its name in
# themes/custom/custom.yaml) to the HACS-installed Slate theme, so dark mode gets
# the same uix styling without keeping a second copy. HACS replaces slate.yaml on
# every update, so run this after one and reload themes. Safe to run again: it
# replaces whatever an earlier run appended.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/docker_conf_ha.sh"

SLATE="${HA_CONFIG_DIR}/themes/slate/slate.yaml"
CUSTOM="${HA_CONFIG_DIR}/themes/custom/custom.yaml"
MARKER="  # --- appended by scripts/management/apply_slate_mods.sh from themes/custom/custom.yaml ---"

[[ -f "$SLATE" ]] || { echo "❌ $SLATE not found"; exit 1; }
[[ -f "$CUSTOM" ]] || { echo "❌ $CUSTOM not found"; exit 1; }

# a hand-appended copy from before this script has uix keys but no marker
if ! grep -qxF "$MARKER" "$SLATE" && grep -q "uix-theme:" "$SLATE"; then
  echo "❌ $SLATE already has uix settings without the marker; remove them by hand first"
  exit 1
fi

cp -p "$SLATE" "${SLATE}.$(date +%Y%m%d%H%M%S)"

# upstream part only: everything before an earlier run's marker
upstream="$(sed "/^$(printf '%s' "$MARKER" | sed 's/[.[\*^$/]/\\&/g')\$/,\$d" "$SLATE")"

mods="$(tail -n +2 "$CUSTOM" | sed 's/^  uix-theme: custom-light-mode$/  uix-theme: slate/')"
if ! grep -qx "  uix-theme: slate" <<< "$mods"; then
  echo "❌ uix-theme line not found in $CUSTOM; nothing changed"
  exit 1
fi

printf '%s\n\n%s\n%s\n' "$upstream" "$MARKER" "$mods" > "$SLATE"

echo "✅ Applied to $SLATE"
echo "   Reload themes: Developer tools → Actions → frontend.reload_themes"
