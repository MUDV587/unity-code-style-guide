#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


SKILL_MAX_BYTES = 8 * 1024
SKILL_ROOT = Path("Assets/Editor/UnityCodeStyleGuide/Skill")


def run_git(repo_root: Path, args: list[str]) -> bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        detail = stderr or stdout or "unknown git error"
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return result.stdout


def load_sources(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("sources config must contain a non-empty 'profiles' object")
    return data


def resolve_ref(profile_name: str, profile: dict, overrides: dict[str, str]) -> str:
    override = overrides.get(profile_name)
    if override:
        return override
    ref = profile.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"profile '{profile_name}' has no valid ref")
    return ref.strip()


def git_show_file(repo_root: Path, ref: str, source_path: str) -> bytes:
    return run_git(repo_root, ["show", f"{ref}:{source_path}"])


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def build_skill_package(
    repo_root: Path,
    sources_path: Path,
    template_path: Path,
    detect_script_path: Path,
    out_path: Path,
    ref_overrides: dict[str, str],
    tag: str | None,
) -> dict:
    config = load_sources(sources_path)
    profiles = config["profiles"]
    common = config.get("common")

    if not template_path.is_file():
        raise FileNotFoundError(f"SKILL template not found: {template_path}")
    if not detect_script_path.is_file():
        raise FileNotFoundError(f"detect script not found: {detect_script_path}")

    resolved_refs: dict[str, str] = {}

    groups: list[tuple[str, dict]] = []
    if common is not None:
        if not isinstance(common, dict):
            raise ValueError("'common' must be an object")
        groups.append(("common", common))
    for name, profile in profiles.items():
        if not isinstance(profile, dict):
            raise ValueError(f"profile '{name}' must be an object")
        groups.append((name, profile))

    for name, group in groups:
        ref = resolve_ref(name, group, ref_overrides)
        run_git(repo_root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
        resolved_refs[name] = ref

    staging_root = Path(tempfile.mkdtemp(prefix="skill-package-"))
    try:
        skill_dir = staging_root / SKILL_ROOT
        skill_dir.mkdir(parents=True, exist_ok=True)

        copied_files: list[dict[str, str]] = []

        for group_name, group in groups:
            ref = resolved_refs[group_name]
            sources = group.get("sources")
            if not isinstance(sources, list) or not sources:
                raise ValueError(f"group '{group_name}' has no sources")
            for entry in sources:
                if not isinstance(entry, dict):
                    raise ValueError(f"group '{group_name}' has invalid source entry")
                source = entry.get("source")
                target = entry.get("target")
                if not isinstance(source, str) or not source.strip():
                    raise ValueError(f"group '{group_name}' has source entry without source")
                if not isinstance(target, str) or not target.strip():
                    raise ValueError(f"group '{group_name}' has source entry without target")
                source = source.strip().replace("\\", "/")
                target = target.strip().replace("\\", "/")
                content = git_show_file(repo_root, ref, source)
                target_path = skill_dir / Path(target)
                resolved_target = target_path.resolve()
                resolved_skill_dir = skill_dir.resolve()
                if not str(resolved_target).startswith(str(resolved_skill_dir)):
                    raise ValueError(f"target escapes skill dir: {target}")
                ensure_parent(target_path)
                target_path.write_bytes(content)
                copied_files.append(
                    {
                        "profile": group_name,
                        "ref": ref,
                        "source": source,
                        "target": str(SKILL_ROOT / target).replace("\\", "/"),
                    }
                )

        # Generate SKILL.md from template
        skill_md = template_path.read_text(encoding="utf-8")
        skill_md_path = skill_dir / "SKILL.md"
        skill_md_path.write_text(skill_md, encoding="utf-8", newline="\n")
        skill_size = skill_md_path.stat().st_size
        if skill_size > SKILL_MAX_BYTES:
            raise ValueError(
                f"SKILL.md is {skill_size} bytes, exceeds limit of {SKILL_MAX_BYTES} bytes"
            )

        # Copy detect script
        scripts_dir = skill_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(detect_script_path, scripts_dir / "detect-unity-version.py")

        # Build zip
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()

        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(staging_root.rglob("*")):
                if file_path.is_file():
                    arcname = file_path.relative_to(staging_root).as_posix()
                    zf.write(file_path, arcname)

        return {
            "tag": tag,
            "output": str(out_path),
            "refs": resolved_refs,
            "files": len(copied_files) + 2,  # + SKILL.md + detect script
            "skill_md_bytes": skill_size,
            "copied": copied_files,
        }
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def parse_args() -> argparse.Namespace:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Build Unity Code Style Guide uloop skill package zip")
    parser.add_argument("--ref-common", dest="ref_common", default=None, help="Git ref for common sources")
    parser.add_argument("--ref-2022", dest="ref_2022", default=None, help="Git ref for Unity 2022 sources")
    parser.add_argument("--ref-6000", dest="ref_6000", default=None, help="Git ref for Unity 6000 sources")
    parser.add_argument(
        "--sources",
        default=str(script_dir / "sources.phase1.json"),
        help="Path to sources mapping JSON",
    )
    parser.add_argument(
        "--template",
        default=str(script_dir / "templates" / "SKILL.md.tmpl"),
        help="Path to SKILL.md template",
    )
    parser.add_argument(
        "--detect-script",
        default=str(script_dir / "detect-unity-version.py"),
        help="Path to detect-unity-version.py to include",
    )
    parser.add_argument("--tag", default=None, help="Release tag name (used for default output name)")
    parser.add_argument("--out", default=None, help="Output zip path")
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Git repository root (default: auto-detect from cwd)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.repo_root:
        repo_root = Path(args.repo_root).resolve()
    else:
        try:
            top = run_git(Path.cwd(), ["rev-parse", "--show-toplevel"])
            repo_root = Path(top.decode("utf-8", errors="replace").strip())
        except Exception as exc:
            print(f"ERROR: cannot determine repo root: {exc}", file=sys.stderr)
            return 1

    sources_path = Path(args.sources).resolve()
    template_path = Path(args.template).resolve()
    detect_script_path = Path(args.detect_script).resolve()

    if args.out:
        out_path = Path(args.out).resolve()
    else:
        name = f"unity-code-style-guide-skill-{args.tag}.zip" if args.tag else "unity-code-style-guide-skill.zip"
        out_path = (repo_root / "dist" / name).resolve()

    ref_overrides = {}
    if args.ref_common:
        ref_overrides["common"] = args.ref_common
    if args.ref_2022:
        ref_overrides["unity-2022"] = args.ref_2022
    if args.ref_6000:
        ref_overrides["unity-6000"] = args.ref_6000

    try:
        summary = build_skill_package(
            repo_root=repo_root,
            sources_path=sources_path,
            template_path=template_path,
            detect_script_path=detect_script_path,
            out_path=out_path,
            ref_overrides=ref_overrides,
            tag=args.tag,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Built skill package: {summary['output']}")
    print(f"Tag: {summary['tag'] or '(none)'}")
    print(f"SKILL.md size: {summary['skill_md_bytes']} bytes")
    print(f"Files packaged: {summary['files']}")
    for name, ref in summary["refs"].items():
        print(f"Ref {name}: {ref}")
    for item in summary["copied"]:
        print(f"  - [{item['profile']}] {item['source']} -> {item['target']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
