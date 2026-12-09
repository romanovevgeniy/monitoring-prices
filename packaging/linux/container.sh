#!/usr/bin/env bash
set -euo pipefail

mode=$1
target=$2
version=$3
source /project/packaging/linux/dependencies.sh

if [[ $mode == build ]]; then
    case "$target" in
        ubuntu)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update
            apt-get install -y --no-install-recommends "${runtime[@]}" binutils curl gzip ruby tar
            ;;
        fedora)
            dnf install -y --setopt=install_weak_deps=False "${runtime[@]}" binutils curl gzip \
                ruby ruby-default-gems rubygem-json rubygems rpm-build tar
            ;;
        arch)
            pacman -Syu --noconfirm --needed "${runtime[@]}" binutils curl ruby ruby-stdlib rubygems zstd
            ;;
    esac

    curl --fail --silent --show-error --location https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL=/usr/local/bin sh
    gem install --no-document --no-user-install --bindir /usr/local/bin --version 1.17.0 fpm
    /usr/local/bin/fpm --version
    work=$(mktemp -d)
    cd "$work"
    # Копируем исходники, чтобы тесты могли создавать рабочие файлы,
    # а PyInstaller — писать spec и сборочные файлы.
    mkdir src
    cp /project/*.py /project/requirements.txt src/
    cp -r /project/assets /project/docs /project/tests src/
    cd src
    uv venv --python 3.12 "$work/venv"
    python="$work/venv/bin/python"
    uv pip install --python "$python" -r requirements.txt 'pyinstaller>=6.19,<7'
    "$python" -m unittest discover -s tests -v
    "$python" -m PyInstaller --noconfirm --clean --onedir --name MonitoringPrices \
        --add-data assets/icon.png:assets --add-data docs/guide.html:docs \
        --collect-all playwright \
        --hidden-import run --hidden-import fill_links --hidden-import nosimo \
        --hidden-import make_links_template --hidden-import workbook_preview --hidden-import screenshot \
        desktop_app.py

    stage="$work/package"
    install -d "$stage/usr/bin" "$stage/usr/lib/monitoring-prices"
    cp -a dist/MonitoringPrices/. "$stage/usr/lib/monitoring-prices/"
    bash /project/packaging/monitoring-workbooks.sh copy "$stage/usr/lib/monitoring-prices/_internal/workbooks" linux
    ln -s ../lib/monitoring-prices/MonitoringPrices "$stage/usr/bin/monitoring-prices"
    install -Dm755 /project/packaging/linux/monitoring-tools "$stage/usr/bin/monitoring-tools"
    install -Dm644 /project/packaging/linux/monitoring-prices.desktop \
        "$stage/usr/share/applications/monitoring-prices.desktop"
    install -Dm644 assets/icon.png "$stage/usr/share/icons/hicolor/512x512/apps/monitoring-prices.png"

    package_type=$format
    options=()
    case "$target" in
        fedora) options+=(--no-rpm-autoreqprov --rpm-use-file-permissions) ;;
        arch) package_type=pacman
              options+=(--pacman-compression zstd --pacman-use-file-permissions) ;;
    esac
    for dependency in "${runtime[@]}"; do
        options+=(--depends "$dependency")
    done
    /usr/local/bin/fpm -s dir -t "$package_type" \
        --name monitoring-prices --version "$version" --iteration 1 --architecture "$arch" \
        --description "Мониторинг цен на технику Samsung" \
        --url https://github.com/romanovevgeniy/monitoring-prices \
        --package "$work/$asset" "${options[@]}" -C "$stage" usr/bin usr/lib/monitoring-prices usr/share
    cp "$work/$asset" "/output/$asset"
elif [[ $mode == test ]]; then
    package="/project/dist/$asset"
    case "$target" in
        ubuntu)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update
            apt-get install -y --no-install-recommends "$package" curl xvfb xauth desktop-file-utils diffutils
            curl --fail --silent --show-error --location \
                https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /tmp/chrome.deb
            apt-get install -y --no-install-recommends /tmp/chrome.deb
            ;;
        fedora)
            dnf install -y --setopt=install_weak_deps=False "$package" \
                chromium xorg-x11-server-Xvfb xorg-x11-xauth desktop-file-utils shadow-utils diffutils
            ;;
        arch)
            pacman -Syu --noconfirm --needed "${runtime[@]}" chromium xorg-server-xvfb xorg-xauth desktop-file-utils diffutils
            pacman -U --noconfirm "$package"
            ;;
    esac
    desktop-file-validate /usr/share/applications/monitoring-prices.desktop
    useradd --create-home tester
    runuser -u tester -- xvfb-run -a bash /project/packaging/linux/smoke.sh
else
    echo "Неизвестный режим: $mode" >&2
    exit 2
fi
