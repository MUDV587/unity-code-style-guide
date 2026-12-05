# Unity Skill Packages (uloop)

This branch builds distributable **uloop Custom Skill** packages from the canonical style lines in this repository:

- `Unity2022` -> Unity 2022.3 profile/content
- `Unity6000` -> Unity 6 / 6000.x profile/content

The `skill-package` branch contains **build tooling and packaging templates only**. Do not copy normative style/audit/setup rules here; update them in `Unity2022` / `Unity6000`, then rebuild/release packages.

## Packages

| Package | Type | Responsibility | Typical use |
|---|---|---|---|
| `unity-code-style-guide-skill-<tag>.zip` | Skill | Unity C# coding style and version-aware API guidance (`unity-2022` / `unity-6000`) | Write/refactor/review C# code, naming, lifecycle/API compatibility |
| `unity-project-review-skill-<tag>.zip` | Skill | Structured project review/audit with on-demand lenses | Project health check, risk/bug audit, pre-release review |
| `unity-project-setup-skill-<tag>.zip` | Skill | Project setup/configuration/install guides (audit/recommend/confirm) | Initialize/configure project, settings, VCS, packages, CI/tests/build setup |
| `unity-code-style-guide-resources-<tag>.zip` | Resources | Companion assets/config templates | `.editorconfig`, Presets, VCS templates, SceneTemplates, ScriptTemplates |

### Boundaries (low overlap)

- **code-style-guide**: how to write/refactor Unity C# correctly for the detected Unity version.
- **project-review**: how to audit/find risks and produce confirmed recommendations/findings.
- **project-setup**: how to configure/install project foundations and resources safely.
- **companion-resources**: files to copy into a project intentionally; not an agent-triggered skill.

## Repository layout

```text
tools/skill-package/
├── build_skill_package.py          # builds one or all skills
├── build_companion_resources.py    # builds companion resources zip
├── common/
│   └── scripts/
│       └── detect-unity-version.py # shared version detection script
├── skills/
│   ├── unity-code-style-guide/
│   │   ├── sources.json
│   │   └── SKILL.md.tmpl
│   ├── unity-project-review/
│   │   ├── sources.json
│   │   └── SKILL.md.tmpl
│   └── unity-project-setup/
│       ├── sources.json
│       └── SKILL.md.tmpl
├── sources.resources.json
└── dist/                           # build outputs (gitignored)
```

## Local build

Fetch canonical branches, then build packages:

```bash
git fetch origin Unity2022 Unity6000

# Build all skill zips
uv run python3 tools/skill-package/build_skill_package.py --all --tag local-test

# Build companion resources zip
uv run python3 tools/skill-package/build_companion_resources.py --tag local-test
```

Outputs:

```text
dist/unity-code-style-guide-skill-local-test.zip
dist/unity-project-review-skill-local-test.zip
dist/unity-project-setup-skill-local-test.zip
dist/unity-code-style-guide-resources-local-test.zip
```

Build a single skill:

```bash
uv run python3 tools/skill-package/build_skill_package.py --skill unity-project-review --tag local-test
```

Useful overrides:

```bash
uv run python3 tools/skill-package/build_skill_package.py \
  --skill unity-code-style-guide \
  --ref-common origin/Unity6000 \
  --ref-2022 origin/Unity2022 \
  --ref-6000 origin/Unity6000 \
  --tag skill-v0.1.0 \
  --out dist/unity-code-style-guide-skill-skill-v0.1.0.zip
```

## How to install

1. Download the desired skill zip(s) from a GitHub Release.
2. Extract each zip into the Unity project root. Each skill installs under:
   - `Assets/Editor/UnityCodeStyleGuide/Skill/SKILL.md`
   - `Assets/Editor/UnityProjectReview/Skill/SKILL.md`
   - `Assets/Editor/UnityProjectSetup/Skill/SKILL.md`
3. From the Unity project root, install skills for your agent:

```bash
uloop skills install --claude
# or
uloop skills install --agents
```

4. Verify with `uloop skills list`.

Two different CLIs are involved: **`uloop`** installs and manages these skill packages (`uloop skills ...`); **`unity`** (the Unity CLI, referenced by the canonical guides as `unity:unity-cli`) is what installed skill content suggests for live Unity checks (`unity projects verify`, `unity recompile`, `unity command`, ...) when a Unity project/Editor is available. This `skill-package` branch only packages content; it does not wrap or replace either CLI.

## Companion resources (optional)

`unity-code-style-guide-resources-<tag>.zip` contains:

- `EditorConfig/.editorconfig`
- `Presets/` (shared `.preset` + `.meta`)
- `VersionControl/Unity.gitignore`, `VersionControl/Unity.gitattributes`
- `SceneTemplates/` (scene templates + dependencies + `.meta`)
- `ScriptTemplates/unity-2022/`
- `ScriptTemplates/unity-6000/`

Install intentionally and review diffs before committing. Keep `.meta` files with their assets.

## Release (tag-driven)

1. Ensure `Unity2022` and `Unity6000` contain the desired content.
2. On `skill-package`, create and push a tag:

```bash
git tag skill-v0.2.0
git push origin skill-v0.2.0
```

3. GitHub Actions builds all skill zips and the companion resources zip, then attaches them to the GitHub Release.

You can also run the workflow manually via `workflow_dispatch`; it uploads a workflow artifact.

## Maintenance

- **Style/audit/setup rule changes**: edit `Unity2022` / `Unity6000`.
- **Packaging/routing changes**: edit this `skill-package` branch.
- **Add or change skill content**: update the skill's `sources.json` and `SKILL.md.tmpl` under `tools/skill-package/skills/<skill>/`.
- **Add companion resources**: update `tools/skill-package/sources.resources.json`.
- **Build validation**: the skill builder rewrites resolvable in-package Markdown links, degrades unpackaged relative links, and fails on broken in-package links or missing `SKILL.md` reference paths.

## Notes

- Skills detect Unity version from `ProjectSettings/ProjectVersion.txt` (`m_EditorVersion`) in the target project.
- `unity-code-style-guide` always ships both `unity-2022` and `unity-6000` profiles. `unity-project-review` and `unity-project-setup` use diff-driven shared+override packaging: identical source docs stay shared, only files that differ between `origin/Unity2022` and `origin/Unity6000` are packaged as profile overrides.
- Skill packages do **not** include `.meta` files; Unity generates them on import.
- `unity-project-review` and `unity-project-setup` are read-only/audit-first by default and should confirm before applying changes.
