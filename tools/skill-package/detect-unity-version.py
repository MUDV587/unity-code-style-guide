#!/usr/bin/env python3

from pathlib import Path
import argparse
import re
import sys


def detect_unity_version(project_root: Path):
    version_file = project_root / "ProjectSettings" / "ProjectVersion.txt"

    if not version_file.is_file():
        raise FileNotFoundError(f"Unity version file not found: {version_file}")

    content = version_file.read_text(encoding="utf-8-sig")

    match = re.search(
        r"^m_EditorVersion:\s*(\d+)\.(\d+)\.(\d+)",
        content,
        re.MULTILINE,
    )

    if not match:
        raise ValueError("Cannot parse m_EditorVersion")

    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3))

    version = f"{major}.{minor}.{patch}"

    if major == 2022:
        profile = "unity-2022"
    elif major == 6000:
        profile = "unity-6000"
    else:
        profile = None

    return version, profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project root")
    args = parser.parse_args()

    project_root = Path(args.project).resolve()

    try:
        version, profile = detect_unity_version(project_root)
        print(f"UNITY_VERSION={version}")
        print(f"UNITY_PROFILE={profile or 'unsupported'}")
        if profile is None:
            sys.exit(2)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
