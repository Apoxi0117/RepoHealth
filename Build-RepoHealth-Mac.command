#!/bin/bash
set -e

cd -- "$(dirname -- "$0")"

if [ "$(uname -s)" != Darwin ]; then
    echo "请在 Mac 上运行此文件。"
    exit 1
fi

builder=""
for candidate in "${REPOHEALTH_PYTHON:-}" \
    "/Library/Frameworks/Python.framework/Versions/Current/bin/python3" \
    "$(command -v python3 || true)" /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if [ -x "$candidate" ] && [ "$candidate" != /usr/bin/python3 ] &&
        "$candidate" -c 'import sys, tkinter; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
        builder="$candidate"
        break
    fi
done

if [ -z "$builder" ]; then
    echo "请先安装 Python 官网的 macOS 安装包，然后再运行此文件。"
    echo "https://www.python.org/downloads/macos/"
    exit 1
fi

echo "正在准备 RepoHealth 的打包环境。首次运行需要联网。"
"$builder" -m venv --clear .venv-mac-build
build_python=".venv-mac-build/bin/python3"
"$build_python" -m pip install -r requirements-build.txt
mkdir -p build-mac
signing_options=()
if [ -n "${REPOHEALTH_CODESIGN_IDENTITY:-}" ]; then
    signing_options=(--codesign-identity "$REPOHEALTH_CODESIGN_IDENTITY")
fi
"$build_python" -m PyInstaller --noconfirm --onedir --windowed \
    --name RepoHealth --osx-bundle-identifier io.repohealth.desktop \
    --hidden-import _scproxy "${signing_options[@]}" \
    --specpath build-mac --workpath build-mac/work --distpath dist-mac desktop_entry.py

echo "打包完成。下次可直接打开 dist-mac/RepoHealth.app。"
if [ "${1:-}" != "--no-open" ]; then
    open dist-mac/RepoHealth.app
fi
