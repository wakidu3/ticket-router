#!/usr/bin/env bash
# .claude/hooks/pre-commit.sh
#
# Git pre-commit hook.
#
# INSTALL (once, from repo root):
#   ln -sf ../../.claude/hooks/pre-commit.sh .git/hooks/pre-commit
#
# What it does:
#   1. Runs pytest -x — blocks the commit if any test fails.
#   2. Scans staged diff for common secret patterns — blocks if found.

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# ---------------------------------------------------------------------------
# 1. Run tests
# ---------------------------------------------------------------------------
echo -e "${YELLOW}[pre-commit] Running pytest -x ...${NC}"

if ! python -m pytest -x --tb=short -q; then
    echo -e "${RED}[pre-commit] Tests failed. Commit blocked.${NC}"
    exit 1
fi

echo -e "${GREEN}[pre-commit] All tests passed.${NC}"

# ---------------------------------------------------------------------------
# 2. Secret scan — check the staged diff (not the working tree)
# ---------------------------------------------------------------------------
echo -e "${YELLOW}[pre-commit] Scanning staged changes for secrets...${NC}"

STAGED_DIFF=$(git diff --cached --unified=0)

if [ -z "$STAGED_DIFF" ]; then
    echo -e "${GREEN}[pre-commit] No staged changes to scan.${NC}"
    exit 0
fi

# Patterns that indicate a real secret was hardcoded.
# Each entry is an extended-regex pattern; only added lines (+) are checked.
SECRET_PATTERNS=(
    # Generic key/token assignments with a value that looks like a secret
    'API_KEY\s*=\s*["\047]?[A-Za-z0-9_\-]{16,}'
    'API_TOKEN\s*=\s*["\047]?[A-Za-z0-9_\-]{16,}'
    'SECRET\s*=\s*["\047]?[A-Za-z0-9_\-]{8,}'
    # password= with a non-placeholder value
    'password\s*=\s*["\047]?(?!your-|change-|<)[A-Za-z0-9_\-!@#$%]{6,}'
    # Anthropic keys
    'sk-ant-[A-Za-z0-9_\-]{20,}'
    # Jira API tokens (ATATT3x prefix)
    'ATATT3x[A-Za-z0-9_+=\-/]{20,}'
    # Generic base64-ish long tokens on assignment lines
    '=\s*["\047]?[A-Za-z0-9+/]{40,}={0,2}["\047]?'
)

FOUND=0
for pattern in "${SECRET_PATTERNS[@]}"; do
    # Only look at added lines (lines starting with +, but not the +++ header)
    if echo "$STAGED_DIFF" | grep -E '^\+[^+]' | grep -E "$pattern" > /dev/null 2>&1; then
        echo -e "${RED}[pre-commit] Possible secret detected (pattern: $pattern)${NC}"
        echo "$STAGED_DIFF" | grep -E '^\+[^+]' | grep -E "$pattern" | head -5
        FOUND=1
    fi
done

if [ "$FOUND" -eq 1 ]; then
    echo -e "${RED}[pre-commit] Commit blocked — remove secrets before committing.${NC}"
    echo -e "${YELLOW}             Use .env for secrets and make sure .env is in .gitignore.${NC}"
    exit 1
fi

echo -e "${GREEN}[pre-commit] No secrets detected. Commit allowed.${NC}"
exit 0
