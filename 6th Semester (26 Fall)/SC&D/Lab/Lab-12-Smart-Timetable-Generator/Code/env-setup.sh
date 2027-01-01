#!/usr/bin/env bash
# =============================================================================
# UIT University Smart University Timetable Generator (CSE-301 Lab 12)
# Full One-Command Cloud / Ubuntu 24.04 Environment Bootstrap Script
# =============================================================================
# Usage (from repository root):
#   bash env-setup.sh
#
# Installs:
#   - System packages: poppler-utils, graphviz, xvfb, and the 7 Qt6 XCB runtime
#     libraries required for headless PySide6 xcb testing alongside offscreen.
#   - Python runtime deps (requirements.txt): PySide6-Essentials, pdfplumber,
#     pypdf, reportlab, python-docx, pillow, graphviz, pandas, openpyxl.
#   - Python dev/test/packaging deps: pytest, pytest-qt, pyinstaller, flake8,
#     mypy, bandit.
#   - Optional Antigravity project skill (~/.agents/skills/uit-timetable-generator/SKILL.md).
# =============================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/5] Configuring shell defaults..."
sed -i '/case \$- in/,/esac/d' "${HOME}/.bashrc" 2>/dev/null || true

echo "[2/5] Installing system packages (Poppler, Graphviz, Xvfb, Qt6 XCB)..."
APT_PKGS=(
  poppler-utils
  graphviz
  xvfb
  libxcb-cursor0
  libxcb-icccm4
  libxcb-image0
  libxcb-keysyms1
  libxcb-render-util0
  libxcb-shape0
  libxcb-xinerama0
)
MISSING_APT=()
for pkg in "${APT_PKGS[@]}"; do
  if ! dpkg -s "${pkg}" >/dev/null 2>&1; then
    MISSING_APT+=("${pkg}")
  fi
done
if [ "${#MISSING_APT[@]}" -gt 0 ]; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${MISSING_APT[@]}"
else
  echo "  All required apt packages already installed."
fi

echo "[3/5] Installing Python runtime + dev/test/packaging dependencies..."
if python3 -c "import PySide6, pdfplumber, pypdf, reportlab, docx, PIL, graphviz, pandas, openpyxl, pytest, pytestqt, PyInstaller, flake8, mypy, bandit" >/dev/null 2>&1; then
  echo "  All required Python packages already installed."
else
  PIP_FLAGS=(--no-input --quiet --no-cache-dir)
  if [ -z "${VIRTUAL_ENV:-}" ]; then
    PEP668_ACTIVE="$(python3 -c "import pathlib, sysconfig; print(1 if any(pathlib.Path(sysconfig.get_path(p)).parent.joinpath('EXTERNALLY-MANAGED').exists() or pathlib.Path(sysconfig.get_path(p)).joinpath('EXTERNALLY-MANAGED').exists() for p in ('stdlib', 'platstdlib')) else 0)")"
    if [ "${PEP668_ACTIVE}" = "1" ]; then
      PIP_FLAGS+=(--break-system-packages)
    fi
  fi
  pip install "${PIP_FLAGS[@]}" -r "${REPO_DIR}/requirements.txt"
  pip install "${PIP_FLAGS[@]}" \
    pandas \
    openpyxl \
    pytest \
    pytest-qt \
    pyinstaller \
    flake8 \
    mypy \
    bandit
fi

echo "[4/5] Ensuring Xvfb :99 is available for Qt xcb testing..."
if [ ! -e /tmp/.X99-lock ]; then
  nohup Xvfb :99 -screen 0 1280x800x24 >/tmp/xvfb_99.log 2>&1 &
  sleep 1
fi

echo "[5/5] Installing local Antigravity project skill..."
if [ -f "${REPO_DIR}/handoff/SKILL_uit_timetable_generator.md" ]; then
  SKILL_DIR="${HOME}/.agents/skills/uit-timetable-generator"
  mkdir -p "${SKILL_DIR}"
  cp "${REPO_DIR}/handoff/SKILL_uit_timetable_generator.md" "${SKILL_DIR}/SKILL.md"
fi

echo ""
echo "=== Verifying toolchain ==="
python3 -c "import PySide6, pdfplumber, pypdf, docx, reportlab, PIL, graphviz, pytest, pytestqt; print('PYTHON_STACK_OK PySide6=' + PySide6.__version__)"
dot -V
pdftotext -v 2>&1 | head -n 1
flake8 --version | head -n 1
mypy --version
bandit --version | head -n 1
pyinstaller --version
echo ""
echo "Environment ready! Run baseline verification with:"
echo "  cd \"${REPO_DIR}\""
echo "  python3 -m unittest discover -s tests -p 'test_*.py' -v"
echo "  python3 -m tests_e2e.runner --tier all --collect-only"
