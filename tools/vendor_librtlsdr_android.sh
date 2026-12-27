#!/usr/bin/env bash
set -euo pipefail

# Helper to fetch and stage librtlsdr (RTL-SDR Blog V3/V4 fork, GPL-2.0) + libusb
# under android/dsp-native/third_party/ for direct USB-OTG Android builds.
#
# Usage:
#   ./tools/vendor_librtlsdr_android.sh
#   cd android && gradle :app:assembleDebug -PenableLibrtlsdr=true
#
# Note: librtlsdr and libusb are GPL-2.0 / LGPL-2.1+. Review licensing before
# distributing APKs built with ENABLE_LIBRTLSDR=ON.

DEST="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/android/dsp-native/third_party"
mkdir -p "$DEST"

if [[ ! -d "$DEST/rtl-sdr-blog" ]]; then
  echo "Cloning rtlsdrblog/rtl-sdr-blog (V3/V4 bias-tee & notch support)..."
  git clone --depth 1 https://github.com/rtlsdrblog/rtl-sdr-blog.git "$DEST/rtl-sdr-blog"
fi

if [[ ! -d "$DEST/libusb" ]]; then
  echo "Cloning libusb/libusb..."
  git clone --depth 1 https://github.com/libusb/libusb.git "$DEST/libusb"
fi

echo "Staged under $DEST."
echo "Next step: wire Android.mk/CMake targets and build with -DENABLE_LIBRTLSDR=ON."
