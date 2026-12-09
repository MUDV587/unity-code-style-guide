# Syncs this fork with the upstream repository:
#   1. fast-forwards local 'main' from 'upstream/main'
#   2. merges 'main' into 'Unity6000'
#   3. merges 'Unity6000' into 'Unity2022'
#   4. pushes all three branches (-Push)
#
# Rebase is deliberately not used — merge commits keep the layered history
# (main -> Unity6000 -> Unity2022) replayable and conflict-localized to the
# style-rename files. Run from anywhere inside any worktree of the repo:
#
#   ./scripts/sync-upstream.ps1          # local merges only
#   ./scripts/sync-upstream.ps1 -Push    # also push main, Unity6000, Unity2022
#
# Worktree-safe: branches are never checked out in the current worktree. Each
# branch is merged in its owning worktree when checked out there (that
# worktree must be clean), or in a fresh temporary worktree that is removed
# afterwards. The current worktree and its uncommitted changes are untouched.
#
# Nontransactional-safe: nothing is rolled back implicitly. Every step is
# re-runnable — already-merged steps are no-ops — and on failure the script
# stops, aborts any in-progress merge, removes temporary worktrees, reports
# which steps completed, and leaves no half-merged state behind. If a merge
# conflicts, resolve it in the reported worktree (or re-run after making the
# trees clean); conflicts are expected in the style-rename files (see
# UnityStyleGuide.md, the .editorconfig, and the docs). Completed earlier
# steps stay completed; re-run with -Push once everything is resolved.

[CmdletBinding()]
param(
    [switch]$Push
)

$ErrorActionPreference = "Stop"

# Git emits UTF-8; Windows PowerShell 5.1 would otherwise decode native output
# with the system ANSI codepage, mangling non-ASCII paths (e.g. uloop技能化).
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

function Invoke-Git {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GitArgs)
    # Windows PowerShell 5.1 promotes native stderr before $LASTEXITCODE checks
    # when EAP=Stop. Git writes progress + conflicts to stderr; trust exit code.
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        git @GitArgs
        if ($LASTEXITCODE -ne 0) {
            throw "git $($GitArgs -join ' ') failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
}

function Invoke-GitAt {
    param([string]$Path, [Parameter(ValueFromRemainingArguments = $true)][string[]]$GitArgs)
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        git -C $Path @GitArgs
        if ($LASTEXITCODE -ne 0) {
            throw "git -C `"$Path`" $($GitArgs -join ' ') failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
}

function Get-RepoRoot {
    # Resolve the repo containing THIS script, not whatever cwd the caller is in,
    # so invoking the script never accidentally targets a different repository.
    $root = git -C $PSScriptRoot rev-parse --show-toplevel
    if ($LASTEXITCODE -ne 0 -or -not $root) {
        throw "Not inside a git repository."
    }
    return $root.Trim()
}

# Returns the path of the worktree that has $Branch checked out, or $null.
function Get-WorktreeForBranch {
    param([string]$Branch, [string]$RepoRoot)
    $wanted = "refs/heads/$Branch"
    $lines = git -C $RepoRoot worktree list --porcelain
    if ($LASTEXITCODE -ne 0) { return $null }
    $path = $null
    foreach ($line in @($lines)) {
        if ($line -like "worktree *") {
            $path = $line.Substring("worktree ".Length).Trim()
        }
        elseif ($line -like "branch *") {
            $branchRef = $line.Substring("branch ".Length).Trim()
            if ($branchRef -eq $wanted -and $path) { return $path }
        }
        elseif ($line.Trim() -eq "") {
            $path = $null
        }
    }
    return $null
}

function Test-WorktreeClean {
    param([string]$Path)
    # Only tracked changes block; untracked scratch (e.g. Designs/) does not block a merge.
    $dirty = git -C $Path status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0) { throw "Cannot read status of worktree '$Path'." }
    if ($dirty) { throw "Worktree '$Path' is not clean. Commit or stash changes there first." }
    foreach ($state in @("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")) {
        $p = (git -C $Path rev-parse --git-path $state 2>$null)
        if (-not $p) { continue }
        $p = $p.Trim()
        if (-not [System.IO.Path]::IsPathRooted($p)) { $p = Join-Path $Path $p }
        if (Test-Path $p) {
            throw "Worktree '$Path' has an in-progress operation ($state). Finish or abort it first."
        }
    }
}

# Merges -MergeSource into -Branch. Uses the owning worktree when the branch
# is checked out, otherwise a temporary worktree that is always removed.
# On merge failure the merge is aborted and an exception is thrown.
function Merge-IntoBranch {
    param(
        [string]$Branch,
        [string]$MergeSource,
        [switch]$FastForwardOnly,
        [string]$RepoRoot
    )
    $owningWorktree = Get-WorktreeForBranch -Branch $Branch -RepoRoot $RepoRoot
    $mergeArgs = @("merge")
    if ($FastForwardOnly) { $mergeArgs += "--ff-only" } else { $mergeArgs += "--no-edit" }
    $mergeArgs += $MergeSource

    if ($owningWorktree) {
        Test-WorktreeClean -Path $owningWorktree
        try {
            Invoke-GitAt $owningWorktree @mergeArgs
        }
        catch {
            git -C $owningWorktree merge --abort 2>$null
            throw "Merge into '$Branch' in worktree '$owningWorktree' failed; merge aborted. $_"
        }
        return
    }

    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("sync-upstream-" + [guid]::NewGuid().ToString("N"))
    try {
        Invoke-GitAt $RepoRoot worktree add --detach $tmp $Branch
        try {
            Invoke-GitAt $tmp @mergeArgs
        }
        catch {
            git -C $tmp merge --abort 2>$null
            throw "Merge into '$Branch' failed; merge aborted in temporary worktree. $_"
        }
        $newTip = (git -C $tmp rev-parse HEAD).Trim()
        if ($LASTEXITCODE -ne 0) { throw "Cannot read merged tip for '$Branch'." }
        # Branch is not checked out in any worktree (checked above), so updating the ref is safe.
        Invoke-GitAt $RepoRoot update-ref "refs/heads/$Branch" $newTip
    }
    finally {
        git -C $RepoRoot worktree remove --force $tmp 2>$null
        git -C $RepoRoot worktree prune 2>$null
    }
}

# Preconditions
$repoRoot = Get-RepoRoot
$remoteNames = git -C $repoRoot remote
if ($remoteNames -notcontains "upstream") {
    throw "No 'upstream' remote configured. Run: git remote add upstream https://github.com/krogh-jacobsen/unity-code-style-guide.git"
}
Test-WorktreeClean -Path $repoRoot

foreach ($branch in @("main", "Unity6000", "Unity2022")) {
    git -C $repoRoot rev-parse --verify "refs/heads/$branch" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Local branch '$branch' does not exist." }
}

$completed = @()
try {
    Write-Host "==> Fetching upstream"
    Invoke-GitAt $repoRoot fetch upstream

    Write-Host "==> Fast-forwarding main from upstream/main"
    Merge-IntoBranch -RepoRoot $repoRoot -Branch "main" -MergeSource "upstream/main" -FastForwardOnly
    $completed += "main fast-forwarded to upstream/main"

    Write-Host "==> Merging main into Unity6000"
    Merge-IntoBranch -RepoRoot $repoRoot -Branch "Unity6000" -MergeSource "main"
    $completed += "main merged into Unity6000"

    Write-Host "==> Merging Unity6000 into Unity2022"
    Merge-IntoBranch -RepoRoot $repoRoot -Branch "Unity2022" -MergeSource "Unity6000"
    $completed += "Unity6000 merged into Unity2022"

    if ($Push) {
        Write-Host "==> Pushing main, Unity6000, Unity2022"
        Invoke-GitAt $repoRoot push origin main Unity6000 Unity2022
        $completed += "pushed main, Unity6000, Unity2022 to origin"
    }
    else {
        Write-Host "==> Local merges complete. Re-run with -Push to push to origin."
    }

    Write-Host "==> Sync complete."
}
catch {
    Write-Host ""
    Write-Host "Sync stopped. Completed steps (not rolled back; re-running is safe):"
    if ($completed.Count -eq 0) { Write-Host "  (none)" } else { $completed | ForEach-Object { Write-Host "  - $_" } }
    Write-Host "No in-progress merge or temporary worktree is left behind by this script."
    throw
}
