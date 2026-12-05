# Branching and releases

## Branches

| Branch | Purpose |
|---|---|
| `dev` | Integration branch. Always green. Everything that is ready to ship, or hidden behind a flag, lands here. |
| `fix/*`, `tweak/*` | Short-lived (1 to 3 days). Cut from `dev`, merged to `dev`. |
| `feat/*` | Long-lived features. Cut from `dev`, merge `dev` in weekly, merged to `dev` when done. |
| `release/<version>` | One per event. Cut from `dev` the week of the event. Session fixes are made here. |
| `next` | The published preview. Updated from a release branch with one squash commit. |
| `main` | The published release. Updated from a release branch with one squash commit. |

## Rules

1. Fixes and core changes are cut from `dev`, never from the feature branch where the problem was found. Merge the fix to `dev`, then merge `dev` into the feature branch.
2. A feature that needs another unmerged feature is branched from it (stacked). When the base merges to `dev`, merge `dev` into the stacked branch.
3. Use `git merge dev` to update long-lived branches, not rebase. `rerere` is enabled so a repeated conflict is resolved once.
4. Never cherry-pick between branches. A fix made on a release branch is merged back to `dev`.
5. To test a feature, build the feature branch with `dev` merged in. Nothing is merged to `dev` until it has passed.
6. `main` and `next` are never merged back. They are outputs only.
7. Delete a branch locally and on the remote once it has merged.

## Release versions

`x.y.z-location[-suffix]`

- `x`: year, two digits (2026 releases are `26.y.z`).
- `y`: ordinal of the upcoming event in the season. The first race of 2027 is `27.1`.
- `z`: ordinal of the point release, starting at 0. By convention `.0` is before FP1, `.1` between FP1 and FP2/SQ, `.2` between FP2/SQ and FP3/Sprint, and so on. A fix straight after the race is normally `.5`, but is usually done for the following event.
- `location`: normally the track name, decided case by case.
- `suffix`: optional, usually an F1 word such as `setup`, `repairs`, `upgrade`, or `hotfix`.

Examples:

```
27.1.0-Melbourne
27.1.1-Melbourne-repairs
27.1.2-Melbourne-upgrade
27.1.3-Melbourne-setup
27.1.4-Melbourne-race-strategy
```

The release branch is named `release/<version>` and the published tag is the version.

Tags before this scheme (v1.0.0 to v2.1.0-b1) keep their names.

## GitHub releases

After pushing a tag, run on your own machine (needs `gh`, logged in):

```
scripts/github_release.sh --dry-run <tag>
scripts/github_release.sh <tag>
```

A tag on `main` becomes a release, a tag only on `next` a pre-release, any other tag is refused. Notes come from the tag message (annotated tag) or the commit message (lightweight tag); `--notes-file FILE` replaces them. The app's update check reads the latest release, so pre-releases are not offered.
