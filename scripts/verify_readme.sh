#!/usr/bin/env bash
# Follow the README's setup and quick start from a fresh clone (P55).
#
#   scripts/verify_readme.sh [REPO_PATH_OR_URL]     # default: this repository
#   KEEP=1 scripts/verify_readme.sh                 # keep the temporary directory
#   PYTHON="py -3.13" scripts/verify_readme.sh      # choose the interpreter
#
# It clones the repository into a temporary directory, creates a virtualenv, installs with
# `pip install -e ".[dev]"`, copies `.env.example` to `.env`, points the Hugging Face cache at an empty
# directory (so nothing is borrowed from this machine), runs the quick offline tests from the README,
# runs the README's offline-replay command, and checks the report. No key and no network are used after
# the install. Exit code 0 means every README step worked as written.
set -euo pipefail

SOURCE="${1:-$(git rev-parse --show-toplevel)}"
WORK="$(mktemp -d)"
cleanup() {
    if [ "${KEEP:-0}" = "1" ]; then
        echo "kept: $WORK"
    else
        rm -rf "$WORK"
    fi
}
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

pick_python() {
    if [ -n "${PYTHON:-}" ]; then echo "$PYTHON"; return; fi
    for candidate in python3.13 python3.12 python3.11 "py -3.13" python3 python; do
        # shellcheck disable=SC2086
        if $candidate -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
            echo "$candidate"
            return
        fi
    done
    fail "no Python 3.11 or newer found; set PYTHON"
}

step "clone"
git clone --quiet "$SOURCE" "$WORK/ara"
cd "$WORK/ara"

step "virtualenv"
PY="$(pick_python)"
echo "using: $PY"
# shellcheck disable=SC2086
$PY -m venv .venv
if [ -f .venv/Scripts/activate ]; then . .venv/Scripts/activate; else . .venv/bin/activate; fi
python -m pip install --quiet --upgrade pip

step "install: pip install -e \".[dev]\""
python -m pip install --quiet -e ".[dev]"

step "configuration: cp .env.example .env"
cp .env.example .env
if git ls-files --error-unmatch .env >/dev/null 2>&1; then fail ".env is tracked by git"; fi
if [ -n "$(git status --porcelain --ignored .env | grep -v '^!!' || true)" ]; then
    fail ".env shows up as a change; it must be ignored"
fi

export HF_HOME="$WORK/empty-hf-cache"     # nothing is borrowed from this machine's model cache
mkdir -p "$HF_HOME"
export ARA_LIVE=0

step "quick offline tests"
python -m pytest -q -p no:cacheprovider \
    tests/unit/test_smoke.py tests/unit/test_cli.py tests/unit/test_error_audit_guards.py

step "offline replay (the README quick start)"
OUT="$WORK/quickstart"
ara research "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments." \
    --offline-replay --non-interactive --no-memory --quiet --output-dir "$OUT"

step "check the report"
for file in report.md trace.jsonl state.json run_summary.md run.log; do
    [ -s "$OUT/$file" ] || fail "$file is missing or empty"
done
grep -q "Data Limitations" "$OUT/report.md" || fail "report has no Data Limitations section"
grep -Eq "FACT|CALCULATION" "$OUT/report.md" || fail "report carries no FACT or CALCULATION tags"
if grep -Eq "(sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,})" "$OUT"/*.md "$OUT"/run.log; then
    fail "something that looks like an API key appears in the outputs"
fi
echo "report: $(wc -w < "$OUT/report.md") words"

step "OK: the README steps work as written"
