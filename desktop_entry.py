"""Entry point for the packaged desktop app."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from repohealth.desktop import main
from repohealth.github import GitHubError, stage_repository


def check_github_bundle(repository):
    """Exercise the bundled HTTP client without opening a window."""
    try:
        with TemporaryDirectory(prefix="repohealth-network-check-") as directory:
            result = stage_repository(repository, Path(directory))
    except GitHubError as error:
        print(json.dumps({"diagnostics": [error.diagnostic] if error.diagnostic else []}))
        return 1
    print(json.dumps({key: result[key] for key in ("file_status", "diagnostics")}))
    return 0 if result["file_status"].get("README.md") == "read" and not result["diagnostics"] else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check-github":
        sys.exit(check_github_bundle(sys.argv[2]))
    main()
