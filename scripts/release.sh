#!/usr/bin/env bash

# SPDX-FileCopyrightText: RALFORION d.o.o.
#
# SPDX-License-Identifier: Apache-2.0

# Full release pipeline for OrionBelt Semantic Layer MCP.
#
# Usage: ./scripts/release.sh [--yes|-y] [VERSION]
#
# If VERSION is not provided, reads it from pyproject.toml.
# If --yes (or env RELEASE_YES=1) is set, every confirmation auto-accepts —
# the pipeline runs straight through.
#
# Steps (each with confirmation prompt):
#   1. Create & merge PR (fix/ or feature/ branch → main, squash)
#   2. Create GitHub release with changelog
#   3. Verify the PyPI publish (smoke test)
#
# PyPI publishing is intentionally NOT done by this script: the
# .github/workflows/pypi-publish.yml workflow builds the sdist/wheel and
# publishes via Trusted Publishing (OIDC) when step 2 pushes the v* tag.
# Step 3 only waits for and smoke-tests that release.
#
# Docker Hub publishing is intentionally NOT part of this script: the
# .github/workflows/docker-publish.yml workflow builds and pushes the
# multi-arch image (and :latest) automatically when step 2 pushes the
# v* tag.
#
# Cloud Run deployment is also not part of this script:
# the MCP service is rebuilt and rolled by the OBSL repo's
# scripts/deploy-gcloud.sh as part of the bundled API+UI+MCP rollout.
#
# Prerequisites:
#   - gh CLI authenticated
#   - uv available
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"
REPO="ralforion/orionbelt-semantic-layer-mcp"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

step() { echo -e "\n${CYAN}═══ $1 ═══${NC}"; }
ok()   { echo -e "${GREEN}✓ $1${NC}"; }
warn() { echo -e "${YELLOW}⚠ $1${NC}"; }
fail() { echo -e "${RED}✗ $1${NC}"; exit 1; }

AUTO_YES="${RELEASE_YES:-0}"

confirm() {
    local prompt="${1:-Continue?}"
    if [[ "$AUTO_YES" == "1" ]]; then
        echo -e "${YELLOW}${prompt} [y/N]${NC} ${GREEN}y${NC} (auto)"
        return 0
    fi
    echo -en "${YELLOW}${prompt} [y/N] ${NC}"
    read -r answer
    [[ "$answer" =~ ^[Yy]$ ]] || { echo "Skipped."; return 1; }
}

# ---------------------------------------------------------------------------
# Args
# ---------------------------------------------------------------------------
VERSION=""
for arg in "$@"; do
    case "$arg" in
        -y|--yes) AUTO_YES=1 ;;
        -h|--help)
            sed -n '2,25p' "$0"
            exit 0
            ;;
        *) VERSION="$arg" ;;
    esac
done

if [[ -z "$VERSION" ]]; then
    VERSION=$(grep '^version' "$REPO_ROOT/pyproject.toml" | head -1 | sed 's/.*"\(.*\)".*/\1/')
fi
if [[ "$AUTO_YES" == "1" ]]; then
    echo -e "${YELLOW}--yes mode: every confirmation auto-accepts.${NC}"
fi
echo -e "Release version: ${GREEN}v${VERSION}${NC}"

BRANCH=$(git branch --show-current)
echo -e "Current branch:  ${GREEN}${BRANCH}${NC}"

if [[ "$BRANCH" == "main" ]]; then
    fail "You are on main. Switch to a fix/ or feature/ branch first."
fi

# ---------------------------------------------------------------------------
# Pre-flight checks
# ---------------------------------------------------------------------------
step "Pre-flight checks"

command -v gh     >/dev/null || fail "gh CLI not found"
command -v uv     >/dev/null || fail "uv not found"

# Sync tags from origin before any tag-dependent logic. `git describe` only
# sees LOCAL tags, so a stale clone (a tag pushed by gh release create in a
# prior run but never fetched here) makes the changelog range silently span
# extra versions. Fetch first so PREV_TAG below is the true previous release.
echo "Syncing tags from origin..."
git fetch --tags --force --quiet origin || warn "Could not fetch tags from origin"

if ! git diff --quiet; then
    fail "Uncommitted changes. Commit or stash first."
fi

echo "Checking code formatting..."
uv run ruff format --check server.py >/dev/null 2>&1 || fail "Code formatting issues detected. Run 'ruff format server.py' to fix."
ok "Code formatting correct"

echo "Checking linting..."
uv run ruff check server.py || fail "Linting issues detected. Fix them before releasing."
ok "Linting checks pass"

echo "Running tests..."
uv run pytest --tb=short -q || fail "Tests failed"
ok "All tests pass"

echo "Checking CI status..."
# Get the latest CI run status for current branch
CI_STATUS=$(gh run list --branch "$BRANCH" --limit 1 --json conclusion --jq '.[0].conclusion // "pending"' 2>/dev/null || echo "unknown")
if [[ "$CI_STATUS" != "success" ]]; then
    echo -e "${YELLOW}Warning: Latest CI run status is '$CI_STATUS' (not 'success')${NC}"
    echo "Check: https://github.com/$REPO/actions"
    confirm "Continue despite CI not being green?" || fail "Aborted due to CI status"
fi
ok "CI status checked"

echo "Checking version consistency..."
PYPROJECT_VER=$(grep '^version' "$REPO_ROOT/pyproject.toml" | head -1 | sed 's/.*"\(.*\)".*/\1/')
[[ "$PYPROJECT_VER" == "$VERSION" ]] || fail "pyproject.toml version ($PYPROJECT_VER) != $VERSION"
ok "Version consistent (pyproject.toml)"

echo "Checking CHANGELOG..."
grep -q "## \[$VERSION\]" "$REPO_ROOT/CHANGELOG.md" \
    || fail "CHANGELOG.md missing [$VERSION] entry"
ok "CHANGELOG entry present"

# ---------------------------------------------------------------------------
# 1. Create & merge PR
# ---------------------------------------------------------------------------
step "1/3  Create & merge PR"

if ! git ls-remote --exit-code origin "$BRANCH" >/dev/null 2>&1; then
    echo "Pushing branch to origin..."
    git push -u origin "$BRANCH"
fi

EXISTING_PR=$(gh pr list --head "$BRANCH" --json number --jq '.[0].number // empty' 2>/dev/null || true)

if [[ -n "$EXISTING_PR" ]]; then
    echo "PR #${EXISTING_PR} already exists for branch ${BRANCH}"
    PR_URL=$(gh pr view "$EXISTING_PR" --json url --jq '.url')
else
    echo "Creating PR..."
    CHANGELOG=$(git log main..HEAD --oneline --no-merges)
    PR_URL=$(gh pr create \
        --title "Release v${VERSION}" \
        --body "$(cat <<EOF
## Summary
Release v${VERSION}

## Changes
\`\`\`
${CHANGELOG}
\`\`\`

## Release checklist
- [ ] Tests pass
- [ ] Version bumped in pyproject.toml + CHANGELOG.md
EOF
)" 2>&1 | tail -1)
    ok "PR created: $PR_URL"
fi

if confirm "Merge PR into main?"; then
    # Repo policy: merge commits disallowed — squash is the convention
    # (matches the OBSL repo).
    gh pr merge "$BRANCH" --squash --delete-branch
    git checkout main
    git pull origin main
    ok "PR merged (squash) and branch deleted"
    BRANCH="main"
else
    warn "PR not merged — remaining steps require main. Aborting."
    exit 0
fi

# ---------------------------------------------------------------------------
# 2. GitHub release
# ---------------------------------------------------------------------------
step "2/3  Create GitHub release"

TAG="v${VERSION}"
if git tag -l "$TAG" | grep -q "$TAG"; then
    warn "Tag $TAG already exists"
else
    if confirm "Create GitHub release $TAG?"; then
        # Newest tag reachable from HEAD that is NOT the tag we're about to
        # create — i.e. the genuine previous release. Excluding $TAG guards the
        # case where the release tag already exists locally (re-run/backfill).
        PREV_TAG=$(git tag --list --sort=-version:refname --merged HEAD \
            | grep -vFx "$TAG" | head -1)
        [[ -z "$PREV_TAG" ]] && PREV_TAG=$(git rev-list --max-parents=0 HEAD)
        # Sanity: the previous tag should be the immediately preceding version.
        # If it isn't (e.g. v2.9.0 when releasing v2.11.0), the notes range
        # would swallow an intermediate release — warn loudly rather than ship
        # a misleading changelog.
        echo "Previous release tag: ${PREV_TAG} (changelog range ${PREV_TAG}..HEAD)"
        confirm "Generate notes from ${PREV_TAG}..HEAD?" \
            || fail "Aborted: confirm the previous tag, then re-run."
        NOTES=$(git log "${PREV_TAG}"..HEAD --oneline --no-merges | head -20)
        # The CHANGELOG entry leads the notes: commit subjects alone ("bump to
        # X.Y.Z") say nothing about what changed. Everything between this
        # version's heading and the next `## [` heading, heading excluded.
        # index() rather than a regex, so the dots in VERSION match literally.
        CHANGELOG_ENTRY=$(awk -v head="## [$VERSION]" '
            index($0, head) == 1 { found = 1; next }
            found && /^## \[/ { exit }
            found && !started && /^[[:space:]]*$/ { next }
            found { started = 1; print }
        ' "$REPO_ROOT/CHANGELOG.md")
        [[ -n "${CHANGELOG_ENTRY//[[:space:]]/}" ]] \
            || fail "CHANGELOG.md entry for [$VERSION] is empty"
        # Build notes via printf into a temp file — avoids the bash heredoc-in-$()
        # apostrophe quirk that triggers "unexpected EOF while looking for `''".
        NOTES_FILE=$(mktemp)
        {
            printf '%s\n\n' "$CHANGELOG_ENTRY"
            printf '## Commits\n\n%s\n\n' "$NOTES"
            printf '**Full Changelog**: https://github.com/ralforion/orionbelt-semantic-layer-mcp/compare/%s...%s\n' \
                "$PREV_TAG" "$TAG"
        } >"$NOTES_FILE"
        gh release create "$TAG" \
            --title "v${VERSION}" \
            --notes-file "$NOTES_FILE"
        rm -f "$NOTES_FILE"
        ok "GitHub release $TAG created"
        echo "  → docker-publish.yml will build & push the image for $TAG"
    fi
fi

# ---------------------------------------------------------------------------
# 3. Verify the PyPI publish (CI-driven)
# ---------------------------------------------------------------------------
step "3/3  Verify PyPI publish"

# The v* tag pushed in step 2 triggers .github/workflows/pypi-publish.yml,
# which builds and publishes via Trusted Publishing (OIDC). Here we just wait
# for that release to land and smoke-test it — no local build/upload.
echo "  → pypi-publish.yml builds & publishes ${TAG} to PyPI"

if confirm "Wait for and smoke-test the PyPI release?"; then
    # Poll PyPI until the CI workflow has built, uploaded, and the CDN serves
    # the new version. This spans the CI run (build + publish) plus PyPI CDN
    # propagation, so retry for up to 5 minutes before giving up.
    #
    # Run from an empty directory with ``--isolated``: ``--no-project`` alone
    # still uses the repo's .venv as the base environment, whose editable
    # install of this very version satisfies the requirement without PyPI,
    # and ``import server`` would load ./server.py. ``--refresh-package``
    # re-reads the index each attempt instead of a cached "not there yet".
    # The import must come from site-packages, never from the repo. Importing
    # needs API_BASE_URL (the repo's .env supplied it before); a dummy will do,
    # since nothing connects at import time.
    # The temp directory has no .python-version, so uv would pick its default
    # interpreter, which may predate requires-python and fail every attempt as
    # "not yet available". Request the repo's pin by version, not the .venv's
    # interpreter path, which would bring the repo environment back.
    SMOKE_PY=$(tr -d '[:space:]' < "$REPO_ROOT/.python-version" 2>/dev/null || true)
    [[ -n "$SMOKE_PY" ]] || SMOKE_PY=$(grep '^requires-python' "$REPO_ROOT/pyproject.toml" \
        | sed 's/.*"\(.*\)".*/\1/')
    echo "Waiting for CI to publish, then smoke-testing pip install from PyPI (Python ${SMOKE_PY})..."
    SMOKE_DIR=$(mktemp -d)
    SMOKE_OK=0
    for i in $(seq 1 30); do
        if SMOKE_FILE=$(cd "$SMOKE_DIR" && API_BASE_URL=http://127.0.0.1:1 \
                uv run --isolated --no-project --python "$SMOKE_PY" \
                --refresh-package orionbelt-semantic-layer-mcp \
                --with "orionbelt-semantic-layer-mcp==${VERSION}" -- \
                python -c "import server; print(server.__file__)" 2>/dev/null) \
                && [[ "$SMOKE_FILE" == */site-packages/server.py ]]; then
            SMOKE_OK=1
            break
        fi
        echo "  attempt $i/30: not yet available, retrying in 10s..."
        sleep 10
    done
    rm -rf "$SMOKE_DIR"
    if [[ "$SMOKE_OK" == "1" ]]; then
        ok "Smoke test passed: pip install orionbelt-semantic-layer-mcp==${VERSION} resolves and imports cleanly"
    else
        warn "Smoke test failed after 5 minutes — check the workflow run at"
        warn "  https://github.com/$REPO/actions/workflows/pypi-publish.yml"
        warn "and verify manually at https://pypi.org/project/orionbelt-semantic-layer-mcp/${VERSION}/"
    fi
fi

# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------
echo ""
echo -e "${GREEN}═══════════════════════════════════════${NC}"
echo -e "${GREEN}  Release v${VERSION} complete!${NC}"
echo -e "${GREEN}═══════════════════════════════════════${NC}"
echo ""
echo "Verify:"
echo "  GitHub:    https://github.com/ralforion/orionbelt-semantic-layer-mcp/releases/tag/v${VERSION}"
echo "  PyPI:      https://pypi.org/project/orionbelt-semantic-layer-mcp/${VERSION}/"
echo "  Docker:    https://hub.docker.com/r/ralforion/orionbelt-semantic-layer-mcp"
