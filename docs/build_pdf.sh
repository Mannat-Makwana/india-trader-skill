#!/bin/sh
# Render docs/guide.html to docs/India-Trader-Skill-Guide.pdf with headless Chrome (A4, no header/footer).
set -e
cd "$(dirname "$0")"
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer --print-to-pdf-no-header \
  --print-to-pdf="$PWD/India-Trader-Skill-Guide.pdf" "file://$PWD/guide.html" 2>/dev/null
echo "Wrote docs/India-Trader-Skill-Guide.pdf"
