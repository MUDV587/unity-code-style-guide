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
    if not isinstance(data.get("profiles"), dict) or not data["profiles"]:
        raise ValueError("sources config must contain a non-empty 'profiles' object")
    return data


def resolve_ref(name: str, group: dict, overrides: dict[str, str]) -> str:
    override = overrides.get(name)
    if override:
        return override
    ref = group.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"group '{name}' has no valid ref")
    return ref.strip()


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def build_resources_package(
    repo_root: Path,
    sources_path: Path,
    out_path: Path,
    ref_overrides: dict[str, str],
    tag: str | None,
) -> dict:
    config = load_sources(sources_path)
    profiles = config["profiles"]
    common = config.get("common")

    groups: list[tuple[str, dict]] = []
    if common is not None:
        if not isinstance(common, dict):
            raise ValueError("'common' must be an object")
        groups.append(("common", common))
    for name, profile in profiles.items():
        if not isinstance(profile, dict):
            raise ValueError(f"profile '{name}' must be an object")
        groups.append((name, profile))

    resolved_refs: dict[str, str] = {}
    for name, group in groups:
        ref = resolve_ref(name, group, ref_overrides)
        run_git(repo_root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
        resolved_refs[name] = ref

    staging_root = Path(tempfile.mkdtemp(prefix="skill-resources-"))
    try:
        copied: list[dict[str, str]] = []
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
                content = run_git(repo_root, ["show", f"{ref}:{source}"])
                target_path = staging_root / Path(target)
                resolved_target = target_path.resolve()
                resolved_root = staging_root.resolve()
                if not str(resolved_target).startswith(str(resolved_root)):
                    raise ValueError(f"target escapes staging dir: {target}")
                ensure_parent(target_path)
                target_path.write_bytes(content)
                copied.append(
                    {
                        "group": group_name,
                        "ref": ref,
                        "source": source,
                        "target": target,
                    }
                )

        readme = staging_root / "README.md"
        readme.write_text(
            "# Unity Code Style Guide - Companion Resources\n\n"
            "This zip contains companion resources for the uloop skill package.\n\n"
            "## Contents\n\n"
            "- `EditorConfig/.editorconfig`: shared EditorConfig for the coding standard.\n"
            "- `Presets/`: shared Unity import presets (`.preset` + `.meta`).\n"
            "- `VersionControl/Unity.gitignore` and `VersionControl/Unity.gitattributes`: version control templates.\n"
            "- `SceneTemplates/`: Unity scene templates and their dependencies (`.unity`, `.scenetemplate`, `.meta`, etc.).\n"
            "- `ScriptTemplates/unity-2022/`: script templates for Unity 2022.3 projects.\n"
            "- `ScriptTemplates/unity-6000/`: script templates for Unity 6 projects.\n\n"
            "## Install\n\n"
            "- Copy `EditorConfig/.editorconfig` to your Unity project root as `.editorconfig` (merge if needed).\n"
            "- Copy selected preset files from `Presets/` into your project's preset location (for example `Assets/Settings/Presets/`) and keep `.meta` files.\n"
            "- Copy `VersionControl/Unity.gitignore` / `Unity.gitattributes` to your project root as `.gitignore` / `.gitattributes` (merge with existing files).\n"
            "- Copy selected `SceneTemplates/` contents into your Unity project (for example under `Assets/SceneTemplates/`) and keep all `.meta` files and dependencies together.\n"
            "- Copy template files from the matching profile folder into your Unity project's `Assets/ScriptTemplates/`.\n"
            "  Keep `.meta` files with their `.txt` templates.\n"
            "- Restart the Unity Editor to refresh imported assets/templates as needed.\n\n"
            "These are project assets/configuration files; install them intentionally and review diffs before committing.\n",
            encoding="utf-8",
            newline="\n",
        )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(staging_root.rglob("*")):
                if file_path.is_file():
                    zf.write(file_path, file_path.relative_to(staging_root).as_posix())

        return {
            "tag": tag,
            "output": str(out_path),
            "refs": resolved_refs,
            "files": len(copied) + 1,
            "copied": copied,
        }
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def parse_args() -> argparse.Namespace:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Build companion resources zip for Unity Code Style Guide")
    parser.add_argument("--ref-common", dest="ref_common", default=None)
    parser.add_argument("--ref-2022", dest="ref_2022", default=None)
    parser.add_argument("--ref-6000", dest="ref_6000", default=None)
    parser.add_argument("--sources", default=str(script_dir / "sources.resources.json"))
    parser.add_argument("--tag", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--repo-root", default=None)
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
    if args.out:
        out_path = Path(args.out).resolve()
    else:
        name = f"unity-code-style-guide-resources-{args.tag}.zip" if args.tag else "unity-code-style-guide-resources.zip"
        out_path = (repo_root / "dist" / name).resolve()

    ref_overrides = {}
    if args.ref_common:
        ref_overrides["common"] = args.ref_common
    if args.ref_2022:
        ref_overrides["unity-2022"] = args.ref_2022
    if args.ref_6000:
        ref_overrides["unity-6000"] = args.ref_6000

    try:
        summary = build_resources_package(
            repo_root=repo_root,
            sources_path=sources_path,
            out_path=out_path,
            ref_overrides=ref_overrides,
            tag=args.tag,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Built resources package: {summary['output']}")
    print(f"Tag: {summary['tag'] or '(none)'}")
    print(f"Files packaged: {summary['files']}")
    for name, ref in summary["refs"].items():
        print(f"Ref {name}: {ref}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
