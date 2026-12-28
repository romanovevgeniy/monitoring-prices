#!/usr/bin/env bash
set -euo pipefail

cd "$HOME"
export XDG_DATA_HOME="$HOME/Рабочие данные"
export QT_QPA_PLATFORM=xcb
test -r /usr/lib/monitoring-prices/_internal/docs/guide.html
bash "$(dirname "$0")/../monitoring-workbooks.sh" check /usr/lib/monitoring-prices/_internal/workbooks linux
MONITORING_TEST_SCREENSHOT=1 timeout 180 monitoring-prices-qt --selftest
test -d "$XDG_DATA_HOME/monitoring-prices"
for tool in run fill_links nosimo make_links preview; do
    monitoring-tools "$tool" --help > /dev/null
done
export GTK_A11Y=none GSK_RENDERER=cairo GSETTINGS_BACKEND=memory
timeout 15 monitoring-prices --help > /dev/null
timeout 90 /usr/bin/python3 -I /project/packaging/linux/gnome-smoke.py
