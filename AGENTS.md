# Project tracking

Track planned work in GitHub issues. Link each implementation PR to its issue
and use a closing reference when merging completes the work. Record actual
prerequisites with GitHub's blocked-by relationship.

For a planned release, assign its scoped issues and release PR to the version
milestone. Keep unrelated work outside it. Cross-link the verified release and
milestone, account for unfinished work, then close the milestone.

When a GitHub Project is linked, add active issues and PRs at intake and update
their status at handoff and completion. Prefer native automation. Reconcile
membership during release review. Use the Roadmap for planned dates.

Publish one machine-readable verification receipt per release. Link it from the
release PR or tracking issue and have release observers use that receipt. Record
the tag, full commit SHA and the results of applicable signature and asset
checks. Record only checks actually performed.
