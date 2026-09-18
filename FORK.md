# About this fork

This repository is a **maintenance fork** of
[`tkoba1974/ha-eufy-robovac-s1-pro`](https://github.com/tkoba1974/ha-eufy-robovac-s1-pro)
created to keep the integration working on **Home Assistant 2026.8 and later**,
where `VacuumEntityFeature.BATTERY` and the deprecated `battery_level` vacuum
property were removed.

The upstream repository last released **v1.0.5** (commit `e085361`) and had
been quiet for several months at the time of forking, with a known
un-merged upstream PR (`#23`) addressing the HA 2026.8+ import crash.

## What this fork changes vs. upstream `e085361`

| Commit  | Description |
| ------- | ----------- |
| `61c7eef` | Fix import crash on HA 2026.8+: drop `VacuumEntityFeature.BATTERY` (cherry-picked from upstream PR #23 / `ajachierno@2039a0a1e`) |
| `630106d` | Drop deprecated `battery_level` vacuum property (HA 2026.9 removes it; battery data is still reported via `BatteryPercentageSensor` in `sensor.py`, DPS 8/163) |

No other source files are modified — the fix is intentionally narrow so that
rebasing against future upstream changes stays mechanical.

## How to keep this fork in sync with upstream

```bash
# Fetch upstream + the latest open PRs
git remote add upstream https://github.com/tkoba1974/ha-eufy-robovac-s1-pro.git
git fetch upstream
git fetch upstream 'refs/pull/*/head:pr-*'

# Rebase the fork's main onto upstream/main
git checkout main
git rebase upstream/main

# Re-apply this fork's commits on top, fixing conflicts as needed.
# The expected pattern is: pick 61c7eef, then 630106d, in that order.
git cherry-pick 61c7eef 630106d
```

If upstream eventually merges its own HA-2026.8+ fix (PR #23 or equivalent),
the two cherry-picks above will apply as no-ops and can be dropped.

## Release cadence

This fork follows HACS "latest" release tags, which must point to a GitHub
release. Versioning is independent from upstream — see the GitHub releases
page for this repository.
