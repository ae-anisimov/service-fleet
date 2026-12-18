#!/usr/bin/env bash
# Install the UI test tools into the project's .venv: the Playwright package
# and Chromium. The browser goes into .venv too (PLAYWRIGHT_BROWSERS_PATH=0),
# so deleting .venv removes everything.
#
# Usage, from anywhere in the repository: tests/ui/install.sh
set -euo pipefail

repo_dir="$(cd "$(dirname "$0")/../.." && pwd)"
venv="$repo_dir/.venv"

if [ ! -x "$venv/bin/python" ]; then
    echo "No virtual environment at $venv. Create it first:" >&2
    echo "    python3.13 -m venv .venv" >&2
    exit 1
fi

"$venv/bin/pip" install -r "$repo_dir/requirements-ui.txt"
PLAYWRIGHT_BROWSERS_PATH=0 "$venv/bin/playwright" install chromium

if [ "$(uname -s)" = "Linux" ]; then
    echo
    echo "On Linux Chromium may need system libraries. If the UI tests fail"
    echo "to start the browser, install them (uses sudo and apt):"
    echo "    sudo PLAYWRIGHT_BROWSERS_PATH=0 $venv/bin/playwright install-deps chromium"
fi

echo
echo "Done. Run the UI tests with:"
echo "    .venv/bin/python -m pytest tests/ui"
