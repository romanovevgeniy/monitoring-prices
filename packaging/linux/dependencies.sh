# Загружается скриптами сборки и проверки пакета.
case "$target" in
    ubuntu)
        image=ubuntu:24.04
        format=deb
        arch=amd64
        runtime=(ca-certificates fonts-dejavu-core libdbus-1-3 libegl1 libfontconfig1
            libgl1 libglib2.0-0t64 libwayland-client0 libwayland-cursor0 libx11-xcb1
            libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0
            libxcb-shape0 libxcb-xfixes0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0 xdg-utils)
        ;;
    fedora)
        image=fedora:43
        format=rpm
        arch=x86_64
        runtime=(ca-certificates dejavu-sans-fonts dbus-libs egl-wayland fontconfig libglvnd-egl
            libglvnd-glx libX11 libxcb libxkbcommon-x11 mesa-dri-drivers libwayland-client
            xcb-util-cursor xcb-util-image xcb-util-keysyms xcb-util-renderutil xcb-util-wm xdg-utils)
        ;;
    arch)
        image=archlinux:base
        format=pkg.tar.zst
        arch=x86_64
        runtime=(ca-certificates dbus fontconfig libglvnd libx11 libxcb libxkbcommon-x11
            mesa ttf-dejavu wayland xcb-util-cursor xcb-util-image xcb-util-keysyms
            xcb-util-renderutil xcb-util-wm xdg-utils)
        ;;
    *)
        echo "Неизвестный дистрибутив: $target" >&2
        exit 2
        ;;
esac
asset="MonitoringPrices-Linux-${target}-x86_64.${format}"
