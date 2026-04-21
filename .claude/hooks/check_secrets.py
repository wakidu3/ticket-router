"""
Pre-commit secret scanner — Claude Code PreToolUse hook.
Blocks git commit if staged files contain hardcoded secrets.
"""

import json
import re
import subprocess
import sys

SECRET_PATTERNS = [
    (r'(?i)password\s*=\s*["\'][^"\']{4,}["\']', "hardcoded password"),
    (r'(?i)api[_-]?key\s*=\s*["\'][^"\']{8,}["\']', "API key"),
    (r'(?i)secret\s*=\s*["\'][^"\']{4,}["\']', "secret value"),
    (r'(?i)token\s*=\s*["\'][^"\']{8,}["\']', "token"),
    (r'ghp_[A-Za-z0-9]{36}', "GitHub PAT"),
    (r'ATATT[A-Za-z0-9+/=]{80,}', "Jira API token"),
    (r'sk-ant-[A-Za-z0-9\-_]{20,}', "Anthropic API key"),
]

def get_staged_diff() -> str:
    result = subprocess.run(
        ["git", "diff", "--cached", "-U0"],
        capture_output=True, text=True
    )
    return result.stdout


def check(diff: str) -> list[str]:
    hits = []
    for line in diff.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for pattern, label in SECRET_PATTERNS:
            if re.search(pattern, line):
                hits.append(f"  [{label}] {line[1:].strip()[:80]}")
    return hits


def main() -> None:
    try:
        tool_input = json.loads(sys.stdin.read())
    except Exception:
        sys.exit(0)

    command = tool_input.get("command", "")
    if "git commit" not in command:
        sys.exit(0)

    diff = get_staged_diff()
    hits = check(diff)

    if hits:
        print("BLOCKED: Hardcoded secrets detected in staged changes:\n")
        for h in hits:
            print(h)
        print("\nRemove secrets before committing. Use environment variables instead.")
        sys.exit(2)

    sys.exit(0)


if __name__ == "__main__":
    main()
