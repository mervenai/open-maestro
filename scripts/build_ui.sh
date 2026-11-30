#!/usr/bin/env bash
# Build the Operator Console SPA into src/open_maestro/ui/static/ (git-ignored, DN-3).
# Needs Node (version in ui/.nvmrc) and npm. Python-only contributors never need this:
# without a build, `maestro --ui` serves a fallback page explaining how to run it.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
static_dir="${repo_root}/src/open_maestro/ui/static"

cd "${repo_root}/ui"
npm ci
npm run build

if [[ ! -f "${static_dir}/index.html" ]]; then
  echo "build_ui.sh: ${static_dir}/index.html is missing after the build" >&2
  exit 1
fi

bytes="$(find "${static_dir}" -type f -exec cat {} + | wc -c | tr -d ' ')"
echo "build_ui.sh: SPA built into ${static_dir#"${repo_root}"/} ($(du -sh "${static_dir}" | cut -f1), ${bytes} bytes)"
