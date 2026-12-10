#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


SKILL_MAX_BYTES = 8 * 1024
DEFAULT_SKILL = "unity-code-style-guide"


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
    common = data.get("common")
    if not isinstance(profiles, dict):
        raise ValueError("sources config must contain a 'profiles' object")
    if not profiles and common is None:
        raise ValueError("sources config must contain profiles or common sources")
    return data


def resolve_ref(group_name: str, group: dict, overrides: dict[str, str]) -> str:
    override = overrides.get(group_name)
    if override:
        return override
    ref = group.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"group '{group_name}' has no valid ref")
    return ref.strip()


def git_show_file(repo_root: Path, ref: str, source_path: str) -> bytes:
    return run_git(repo_root, ["show", f"{ref}:{source_path}"])


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def skill_config(data: dict, fallback_name: str) -> tuple[str, Path]:
    meta = data.get("skill") or {}
    name = meta.get("name") or fallback_name
    package_root = meta.get("packageRoot") or f"Assets/Editor/{name}/Skill"
    if not isinstance(name, str) or not name.strip():
        raise ValueError("skill.name must be a non-empty string")
    if not isinstance(package_root, str) or not package_root.strip():
        raise ValueError("skill.packageRoot must be a non-empty string")
    return name.strip(), Path(package_root.strip())


def render_version_overrides(config: dict) -> str:
    profiles = config.get("profiles") or {}
    override_names: list[str] = []
    seen: set[str] = set()
    for profile in profiles.values():
        if not isinstance(profile, dict):
            continue
        for entry in profile.get("sources") or []:
            if not isinstance(entry, dict):
                continue
            target = str(entry.get("target", "")).replace("\\", "/")
            name = Path(target).name
            if name and name not in seen:
                seen.add(name)
                override_names.append(name)
    if not override_names:
        return ""
    override_names.sort()
    lines = ["", "Version-specific overrides currently packaged:", ""]
    for name in override_names:
        lines.append(f"- `{name}`")
    lines.append("")
    return "\n".join(lines)


_MD_LINK_RE = re.compile(r'(?<!!)\[([^\]]+)\]\((<[^>]+>|[^)\s]+)(?:\s+"[^"]*")?\)')


def _is_external_link(link: str) -> bool:
    l = link.strip()
    return bool(re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', l)) or l.startswith('#') or l.startswith('/')


def _resolve_repo_path(source_path: str, link: str) -> str | None:
    link = link.strip()
    if link.startswith('<') and link.endswith('>'):
        link = link[1:-1].strip()
    if not link or _is_external_link(link):
        return None
    path_part, anchor = (link.split('#', 1) + [''])[:2]
    path_part = path_part.strip()
    if not path_part:
        return None
    src_dir = PurePosixPath(source_path).parent.as_posix()
    joined = posixpath.normpath(posixpath.join(src_dir, path_part))
    if joined.startswith('../') or joined == '..':
        return joined
    return joined


def _pick_target(source_to_targets: dict[str, list[tuple[str, str]]], repo_path: str, profile: str) -> str | None:
    candidates = source_to_targets.get(repo_path) or []
    if not candidates:
        return None
    for p, t in candidates:
        if p == profile:
            return t
    for p, t in candidates:
        if p == 'common':
            return t
    return candidates[0][1]


def rewrite_markdown_links(skill_dir: Path, skill_root: Path, copied_files: list[dict[str, str]]) -> list[dict[str, str]]:
    source_to_targets: dict[str, list[tuple[str, str]]] = {}
    target_to_info: dict[str, dict[str, str]] = {}
    for item in copied_files:
        src = item['source'].replace('\\', '/')
        tgt = item['target'].replace('\\', '/')
        profile = item.get('profile', 'common')
        source_to_targets.setdefault(src, []).append((profile, tgt))
        target_to_info[tgt] = item

    warnings: list[dict[str, str]] = []
    for tgt, info in target_to_info.items():
        if not tgt.lower().endswith('.md'):
            continue
        target_path = skill_dir / PurePosixPath(tgt).relative_to(skill_root.as_posix())
        if not target_path.is_file():
            continue
        original = target_path.read_text(encoding='utf-8', errors='replace')
        lines = original.splitlines(keepends=True)
        in_fence = False
        fence = ''
        changed = False
        out_lines: list[str] = []
        for line in lines:
            stripped = line.lstrip()
            if stripped.startswith('```') or stripped.startswith('~~~'):
                marker = stripped[:3]
                if not in_fence:
                    in_fence = True
                    fence = marker
                elif marker == fence:
                    in_fence = False
                    fence = ''
                out_lines.append(line)
                continue
            if in_fence:
                out_lines.append(line)
                continue

            def repl(m: re.Match[str]) -> str:
                nonlocal changed
                text = m.group(1)
                raw_link = m.group(2).strip()
                link = raw_link[1:-1].strip() if raw_link.startswith('<') and raw_link.endswith('>') else raw_link
                if _is_external_link(link):
                    return m.group(0)
                path_part, anchor = (link.split('#', 1) + [''])[:2]
                path_part = path_part.strip()
                if not path_part:
                    return m.group(0)
                repo_path = _resolve_repo_path(info['source'], link)
                if repo_path is None:
                    return m.group(0)
                chosen = _pick_target(source_to_targets, repo_path, info.get('profile', 'common'))
                if chosen:
                    rel = posixpath.relpath(chosen, posixpath.dirname(tgt))
                    new_link = rel + (f'#{anchor}' if anchor else '')
                    if new_link != link:
                        changed = True
                    return f'[{text}]({new_link})'
                changed = True
                warnings.append({'target': tgt, 'link': link, 'source': info['source']})
                return f'{text} *(unpackaged reference: `{link}`)*'

            out_lines.append(_MD_LINK_RE.sub(repl, line))
        if changed:
            target_path.write_text(''.join(out_lines), encoding='utf-8', newline='\n')
    return warnings


def validate_skill_package(skill_dir: Path, skill_root: Path, profile_names: list[str]) -> list[str]:
    errors: list[str] = []
    skill_md = skill_dir / 'SKILL.md'
    if not skill_md.is_file():
        errors.append('missing SKILL.md')
        return errors
    md_text = skill_md.read_text(encoding='utf-8', errors='replace')
    for m in re.finditer(r'`(references/[^`]+)`', md_text):
        ref = m.group(1)
        if '*' in ref or '<' in ref.replace('<profile>', ''):
            # skip placeholders like <Lens>, <Guide>, *
            if '<profile>' in ref and '<' not in ref.replace('<profile>', '') and '*' not in ref:
                pass
            else:
                # try profile substitution only if remaining is not placeholder
                if '<profile>' in ref:
                    for pn in profile_names:
                        concrete = ref.replace('<profile>', pn)
                        if '<' in concrete or '*' in concrete:
                            continue
                        target = skill_dir / concrete
                        if not target.exists():
                            errors.append(f'SKILL.md references missing path: {concrete}')
                continue
        if '<profile>' in ref:
            for pn in profile_names:
                concrete = ref.replace('<profile>', pn)
                if '<' in concrete or '*' in concrete:
                    continue
                target = skill_dir / concrete
                if not target.exists():
                    errors.append(f'SKILL.md references missing path: {concrete}')
            continue
        target = skill_dir / ref
        if not target.exists():
            errors.append(f'SKILL.md references missing path: {ref}')
    for md in skill_dir.rglob('*.md'):
        text = md.read_text(encoding='utf-8', errors='replace')
        in_fence = False
        fence = ''
        for line in text.splitlines():
            stripped = line.lstrip()
            if stripped.startswith('```') or stripped.startswith('~~~'):
                marker = stripped[:3]
                if not in_fence:
                    in_fence = True; fence = marker
                elif marker == fence:
                    in_fence = False; fence = ''
                continue
            if in_fence:
                continue
            for lm in _MD_LINK_RE.finditer(line):
                raw_link = lm.group(2).strip()
                link = raw_link[1:-1].strip() if raw_link.startswith('<') and raw_link.endswith('>') else raw_link
                if _is_external_link(link):
                    continue
                path_part = link.split('#', 1)[0].strip()
                if not path_part:
                    continue
                resolved = (md.parent / path_part).resolve()
                try:
                    resolved.relative_to(skill_dir.resolve())
                except Exception:
                    errors.append(f'{md.relative_to(skill_dir).as_posix()}: link escapes skill dir: {link}')
                    continue
                if not resolved.exists():
                    errors.append(f'{md.relative_to(skill_dir).as_posix()}: broken link: {link}')
    return errors


def build_skill_package(
    repo_root: Path,
    sources_path: Path,
    template_path: Path,
    detect_script_path: Path,
    out_path: Path,
    ref_overrides: dict[str, str],
    tag: str | None,
    skill_name_fallback: str,
) -> dict:
    config = load_sources(sources_path)
    profiles = config["profiles"]
    common = config.get("common")
    skill_name, skill_root = skill_config(config, skill_name_fallback)

    if not template_path.is_file():
        raise FileNotFoundError(f"SKILL template not found: {template_path}")
    if not detect_script_path.is_file():
        raise FileNotFoundError(f"detect script not found: {detect_script_path}")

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

    staging_root = Path(tempfile.mkdtemp(prefix="skill-package-"))
    try:
        skill_dir = staging_root / skill_root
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
                if target == "scripts/check_naming.py":
                    # Packaged checks ship inside Unity Assets; keep intentionally
                    # invalid/broken fixtures in a Unity-ignored `~` folder.
                    old = b'FIXTURES = Path(__file__).resolve().parent / "NamingFixture"'
                    new = b'FIXTURES = Path(__file__).resolve().parent / "NamingFixture~"'
                    if old not in content:
                        raise ValueError("check_naming.py fixture declaration changed; update packaging rewrite")
                    content = content.replace(old, new, 1)
                target_path = skill_dir / Path(target)
                resolved_target = target_path.resolve()
                resolved_skill_dir = skill_dir.resolve()
                if not resolved_target.is_relative_to(resolved_skill_dir):
                    raise ValueError(f"target escapes skill dir: {target}")
                ensure_parent(target_path)
                target_path.write_bytes(content)
                copied_files.append(
                    {
                        "profile": group_name,
                        "ref": ref,
                        "source": source,
                        "target": str(skill_root / target).replace("\\", "/"),
                    }
                )

        skill_md = template_path.read_text(encoding="utf-8")
        skill_md = skill_md.replace("{{VERSION_OVERRIDES}}", render_version_overrides(config))
        skill_md_path = skill_dir / "SKILL.md"
        skill_md_path.write_text(skill_md, encoding="utf-8", newline="\n")
        skill_size = skill_md_path.stat().st_size
        if skill_size > SKILL_MAX_BYTES:
            raise ValueError(
                f"SKILL.md is {skill_size} bytes, exceeds limit of {SKILL_MAX_BYTES} bytes"
            )

        scripts_dir = skill_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        detect_target = scripts_dir / "detect-unity-version.py"
        if not detect_target.exists():
            shutil.copy2(detect_script_path, detect_target)

        link_warnings = rewrite_markdown_links(skill_dir, skill_root, copied_files)
        validation_errors = validate_skill_package(skill_dir, skill_root, list(profiles.keys()))
        if validation_errors:
            details = "\n".join(f"- {e}" for e in validation_errors[:50])
            raise ValueError(f"skill package validation failed:\n{details}")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()

        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(staging_root.rglob("*")):
                if file_path.is_file():
                    arcname = file_path.relative_to(staging_root).as_posix()
                    zf.write(file_path, arcname)

        detect_in_sources = any(
            str(skill_root / "scripts/detect-unity-version.py").replace("\\", "/") == c["target"]
            for c in copied_files
        )
        total_files = len(copied_files) + 1 + (0 if detect_in_sources else 1)
        return {
            "skill": skill_name,
            "tag": tag,
            "output": str(out_path),
            "refs": resolved_refs,
            "files": total_files,
            "skill_md_bytes": skill_size,
            "copied": copied_files,
            "link_warnings": link_warnings,
        }
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def discover_skills(script_dir: Path) -> list[str]:
    skills_dir = script_dir / "skills"
    if not skills_dir.is_dir():
        return [DEFAULT_SKILL]
    names = sorted(p.name for p in skills_dir.iterdir() if p.is_dir() and (p / "sources.json").is_file())
    return names or [DEFAULT_SKILL]


def parse_args() -> argparse.Namespace:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Build Unity Code Style Guide uloop skill package zip(s)")
    parser.add_argument("--skill", default=None, help="Skill name under tools/skill-package/skills/. Default: unity-code-style-guide")
    parser.add_argument("--all", action="store_true", help="Build all skills under tools/skill-package/skills/")
    parser.add_argument("--ref-common", dest="ref_common", default=None, help="Git ref for common sources")
    parser.add_argument("--ref-2022", dest="ref_2022", default=None, help="Git ref for unity-2022 profile sources")
    parser.add_argument("--ref-6000", dest="ref_6000", default=None, help="Git ref for unity-6000 profile sources")
    parser.add_argument("--sources", default=None, help="Path to sources mapping JSON (single-skill mode)")
    parser.add_argument("--template", default=None, help="Path to SKILL.md template (single-skill mode)")
    parser.add_argument("--detect-script", default=None, help="Path to detect-unity-version.py to include")
    parser.add_argument("--tag", default=None, help="Release tag name (used for default output names)")
    parser.add_argument("--out", default=None, help="Output zip path (single-skill mode only)")
    parser.add_argument("--out-dir", default=None, help="Output directory for zip files (default: <repo>/dist)")
    parser.add_argument("--repo-root", default=None, help="Git repository root (default: auto-detect from cwd)")
    return parser.parse_args()


def resolve_repo_root(args: argparse.Namespace) -> Path:
    if args.repo_root:
        return Path(args.repo_root).resolve()
    top = run_git(Path.cwd(), ["rev-parse", "--show-toplevel"])
    return Path(top.decode("utf-8", errors="replace").strip())


def main() -> int:
    args = parse_args()
    script_dir = Path(__file__).resolve().parent

    try:
        repo_root = resolve_repo_root(args)
    except Exception as exc:
        print(f"ERROR: cannot determine repo root: {exc}", file=sys.stderr)
        return 1

    if args.all:
        skill_names = discover_skills(script_dir)
    else:
        skill_names = [args.skill or DEFAULT_SKILL]

    if args.all and (args.out or args.sources or args.template):
        print("ERROR: --out/--sources/--template can only be used with a single skill build", file=sys.stderr)
        return 1
    if args.out and len(skill_names) != 1:
        print("ERROR: --out can only be used with a single skill build", file=sys.stderr)
        return 1

    out_dir = Path(args.out_dir).resolve() if args.out_dir else (repo_root / "dist")
    detect_script_path = Path(args.detect_script).resolve() if args.detect_script else (script_dir / "common" / "scripts" / "detect-unity-version.py")
    if not detect_script_path.is_file():
        # backward compat with old location
        legacy = script_dir / "detect-unity-version.py"
        if legacy.is_file():
            detect_script_path = legacy

    summaries = []
    for skill_name in skill_names:
        skill_dir = script_dir / "skills" / skill_name
        sources_path = Path(args.sources).resolve() if args.sources else (skill_dir / "sources.json")
        template_path = Path(args.template).resolve() if args.template else (skill_dir / "SKILL.md.tmpl")
        if not sources_path.is_file():
            print(f"ERROR: sources not found for skill '{skill_name}': {sources_path}", file=sys.stderr)
            return 1

        if args.out:
            out_path = Path(args.out).resolve()
        else:
            name = f"{skill_name}-skill-{args.tag}.zip" if args.tag else f"{skill_name}-skill.zip"
            out_path = (out_dir / name).resolve()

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
                skill_name_fallback=skill_name,
            )
        except Exception as exc:
            print(f"ERROR: [{skill_name}] {exc}", file=sys.stderr)
            return 1
        summaries.append(summary)

    for summary in summaries:
        print(f"Built skill package: {summary['output']}")
        print(f"Skill: {summary['skill']}")
        print(f"Tag: {summary['tag'] or '(none)'}")
        print(f"SKILL.md size: {summary['skill_md_bytes']} bytes")
        print(f"Files packaged: {summary['files']}")
        for name, ref in summary['refs'].items():
            print(f"Ref {name}: {ref}")
        for item in summary['copied']:
            print(f"  - [{item['profile']}] {item['source']} -> {item['target']}")
        warnings = summary.get('link_warnings') or []
        if warnings:
            print(f"Link warnings ({len(warnings)}):")
            for w in warnings[:20]:
                print(f"  - {w['target']}: {w['link']}")
            if len(warnings) > 20:
                print(f"  ... and {len(warnings)-20} more")
        if len(summaries) > 1:
            print("---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
