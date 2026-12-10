<!-- PR title: Conventional Commits, e.g. "feat: add markdown report". It becomes the squashed commit on main. -->

Closes #

<!-- Part of epic: # (optional) -->

## Summary

- What does this pull request change and why?

## Changelog entry

<!-- One line for CHANGELOG.md, written for users, or "None" for internal changes. Do not edit CHANGELOG.md in this PR: entries are gathered at release time. -->

- Section (Added / Changed / Fixed / Removed): 
- Entry: 

## Tests Run

- [ ] `python -m pytest -q`
- [ ] `ruff check`

## Game Facts

- If this PR changes or adds an assumption about Crusader Kings III behavior, state the tested game version and whether it was verified in a game file `[V]` or measured in-game `[T]`:
  - CK3 version: N/A

## Checklist

- [ ] Branch is up to date with `main` (rebased, no merge commits)
- [ ] Only the files listed in the linked issue are touched, or the extra ones are explained above
- [ ] Documentation updated (`README.md`, `docs/`) if needed
- [ ] Graphical change: matches the approved UX/UI mockups linked in the issue (or not applicable)
- [ ] No private paths, saves, screenshots, or game files added
