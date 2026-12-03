# Unity Code Style Guide - uloop Skill Package

This branch builds a distributable **uloop Custom Skill** package from the two canonical style lines in this repository:

- `Unity2022` -> `references/unity-2022/`
- `Unity6000` -> `references/unity-6000/`

The `skill-package` branch contains **build tooling only**. Do not copy normative style rules here; update them in `Unity2022` / `Unity6000`, then rebuild/release the skill package.

## What it produces

A GitHub Release zip with this layout:

```text
Assets/
└── Editor/
    └── UnityCodeStyleGuide/
        └── Skill/
            ├── SKILL.md
            ├── references/
            │   ├── common/
            │   ├── unity-2022/
            │   └── unity-6000/
            └── scripts/
                └── detect-unity-version.py
```

The zip does **not** include `.meta` files. Unity generates them on first import in the target project.

## Local build

From this branch:

```bash
git fetch origin Unity2022 Unity6000
python tools/skill-package/build_skill_package.py --tag local-test
```

Output:

```text
dist/unity-code-style-guide-skill-local-test.zip
```

Useful options:

```bash
python tools/skill-package/build_skill_package.py \
  --ref-2022 origin/Unity2022 \
  --ref-6000 origin/Unity6000 \
  --tag skill-v0.1.0 \
  --out dist/unity-code-style-guide-skill-skill-v0.1.0.zip
```

## Release (tag-driven)

1. Ensure `Unity2022` and `Unity6000` contain the desired style content.
2. On the `skill-package` branch, create and push a tag:

```bash
git tag skill-v0.1.0
git push origin skill-v0.1.0
```

3. GitHub Actions builds the zip and attaches it to the GitHub Release.

You can also run the workflow manually via `workflow_dispatch`; it uploads a workflow artifact.

## Install in a Unity project

1. Download the release zip.
2. Extract it into the Unity project root so that `Assets/Editor/UnityCodeStyleGuide/Skill/SKILL.md` exists.
3. From the Unity project root, install skills for your agent:

```bash
uloop skills install --claude
# or
uloop skills install --agents
```

4. Verify with `uloop skills list` and test in both Unity 2022.x and Unity 6000.x projects.

## Phase 1 scope

- One skill, two version profiles: `unity-2022` and `unity-6000`.
- Routing based on `ProjectSettings/ProjectVersion.txt` (`m_EditorVersion`).
- No normative style duplication in `SKILL.md`; rules live in generated references.
- `common/` extraction is deferred to a later phase after actual diff review.

## Maintenance

- Style rule changes: edit `Unity2022` / `Unity6000`.
- Packaging/routing changes: edit this `skill-package` branch.
- To add packaged files, update `tools/skill-package/sources.phase1.json`.

## Companion resources

Build a companion resources zip (EditorConfig + Presets + VersionControl templates + ScriptTemplates for both profiles):

```bash
uv run python tools/skill-package/build_companion_resources.py --tag local-test
```

Output: `dist/unity-code-style-guide-resources-local-test.zip`

Contents:
- `EditorConfig/.editorconfig`
- `Presets/` (shared `.preset` + `.meta`)
- `VersionControl/Unity.gitignore`, `VersionControl/Unity.gitattributes`
- `SceneTemplates/` (scene templates + dependencies + `.meta`)
- `ScriptTemplates/unity-2022/` (Unity 2022.3 templates)
- `ScriptTemplates/unity-6000/` (Unity 6 templates)

The tag-driven GitHub workflow publishes both the skill zip and the companion resources zip.
