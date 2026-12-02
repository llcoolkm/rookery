# Project tracking

Track planned work in this repository’s issues. Link each implementation PR to its issue
and use a closing reference when merging completes the work. Record actual
prerequisites with GitHub's blocked-by relationship.

For a planned release, assign its scoped issues and release PR to the version
milestone. Keep unrelated work outside it. Cross-link the verified release and
milestone, account for unfinished work, then close the milestone.

Track active issues and implementation PRs in the [Rookery project](https://github.com/users/llcoolkm/projects/4).
Use Todo for planned work and In Progress when work starts. Keep work in review
or awaiting handoff In Progress and record the next owner and action. Set Done
when the work is complete. Prefer native automation and use the API to add
missing items. Reconcile membership at release review. Use the Roadmap for
planned dates.

Describe infrastructure behaviour generically in public issues, PRs and
comments. Omit private host names, domains, addresses, credentials and owner
quotes about private infrastructure.

Publish one machine-readable verification receipt per release. Link it from the
release PR or tracking issue and have release observers use that receipt. Record
the tag, full commit SHA and the results of applicable signature and asset
checks. Record only checks actually performed.
