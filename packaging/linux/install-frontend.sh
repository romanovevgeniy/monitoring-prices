#!/usr/bin/env bash
set -euo pipefail
stage=${1:?package directory}
cd "$(dirname "$0")/../.."
lib="$stage/usr/lib/monitoring-prices"
appid=io.github.romanovevgeniy.MonitoringPrices
install -d "$lib/assets" "$stage/usr/bin"
install -m644 desktop_gnome.py config.py monitoring_templates.py price_history.py history_backup.py \
    gnome_{desktop,files,history,jobs,monitor,pair,product,recovery,schedule}.py "$lib/"
install -m644 assets/gnome-monitoring.svg "$lib/assets/"
install -Dm644 assets/gnome-monitoring.svg "$stage/usr/share/icons/hicolor/scalable/apps/$appid.svg"
install -Dm644 "packaging/linux/$appid.desktop" "$stage/usr/share/applications/$appid.desktop"
install -Dm644 "packaging/linux/$appid.metainfo.xml" "$stage/usr/share/metainfo/$appid.metainfo.xml"
install -m755 packaging/linux/{monitoring-prices,monitoring-tools} "$stage/usr/bin/"
ln -s ../lib/monitoring-prices/MonitoringPrices "$stage/usr/bin/monitoring-prices-qt"
