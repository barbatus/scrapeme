#!/bin/sh
# Installs an upstream (daijro/camoufox) Linux build into the launcher's store and makes it active.
# `camoufox fetch` can't: the fork launcher only lists barbatus/camoufox releases.
# Usage: install-camoufox.sh 159.0-beta.43
set -eu
release=$1
store=$(python -c "from camoufox.pkgman import INSTALL_DIR; print(INSTALL_DIR)")
dir="$store/browsers/official/$release"
mkdir -p "$dir"
curl -fsSL -o /tmp/camoufox.zip \
    "https://github.com/daijro/camoufox/releases/download/v$release/camoufox-$release-lin.x86_64.zip"
unzip -q -o /tmp/camoufox.zip -d "$dir"
rm /tmp/camoufox.zip
printf '{"version": "%s", "build": "%s"}' "${release%-*}" "${release#*-}" > "$dir/version.json"
# Without this flag the launcher wipes the store as pre-0.5 data.
touch "$store/.0.5_FLAG"
python -c "from camoufox.pkgman import installed_verstr; print('camoufox installed:', installed_verstr())"
