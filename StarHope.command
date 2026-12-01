#!/bin/sh
# Unified source/portable launcher, shared with StarHope.command.
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1
cd "$SCRIPT_DIR" || exit 1
case "$(uname -s):$(uname -m)" in
  Darwin:arm64) target=macos-arm64 ;;
  Darwin:x86_64) echo "[E_RUNTIME] Intel macOS is not supported. Use Apple Silicon with native arm64 Python." >&2; exit 1 ;;
  Linux:x86_64) target=linux-x64 ;;
  *) echo "[E_RUNTIME] Unsupported platform: $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
if [ -f "StarHope-Portable.zip" ]; then
  exec sh ./scripts/upgrade_portable.sh
fi
if [ -e "runtime" ]; then
  python="./runtime/$target/python/bin/python3.14"
  if [ ! -x "$python" ]; then
    echo "[E_RUNTIME] Missing $python. Extract the complete StarHope portable package." >&2
    exit 1
  fi
  exec "$python" -B -m scripts.portable_launcher "$@"
fi

python_is_supported() {
  "$1" -c 'import sys, platform; raise SystemExit(0 if sys.version_info[:2] == (3, 14) and (sys.platform != "darwin" or platform.machine().lower() in {"arm64", "aarch64"}) else 1)' >/dev/null 2>&1
}
find_supported_python() {
  for candidate in "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/venv/bin/python" python3.14 python3; do
    candidate_path=$(command -v "$candidate" 2>/dev/null || true)
    if [ -n "$candidate_path" ] && python_is_supported "$candidate_path"; then
      printf '%s\n' "$candidate_path"
      return 0
    fi
  done
  return 1
}
PYTHON_BIN=$(find_supported_python)
if [ -z "$PYTHON_BIN" ]; then
  echo "[E_SOURCE_PYTHON] Python 3.14 was not found. Install Python 3.14 and run StarHope again." >&2
  LAUNCHER_EXIT=1
else
  unset STARHOPE_PORTABLE_RUNTIME
  "$PYTHON_BIN" -B -m scripts.local_launcher "$@"
  LAUNCHER_EXIT=$?
fi
if [ "$LAUNCHER_EXIT" -ne 0 ] && [ -t 0 ] && [ "${STARHOPE_NO_PAUSE:-}" != "1" ]; then
  printf 'Press Enter to exit...'
  read -r _unused
fi
exit "$LAUNCHER_EXIT"
