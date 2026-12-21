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

# Working practice

Commit after each working step, once the tests for that step pass. Do not amend, squash or rebase commits that are already made: their timestamps record how the work progressed. Open the PR as a draft after the first commit, push at natural checkpoints, and mark it ready when the work is complete.

Before each push, run locally the checks CI runs on the PR, and fix failures first. CI confirms a green local run; it is not the place to find out. If a check cannot run locally, say which one in the PR. CI runs only the jobs a change can affect (see `.github/workflows/ci.yml`); run the same ones:

```sh
# Python (any change outside go/, or under go/contract/)
python3 scripts/check_release.py
uv run --frozen --extra hub python -m unittest discover -s tests
node --test tests/*.test.cjs
# Go (changes under go/, src/, scripts/, pyproject.toml or uv.lock)
(cd go && go vet ./... && go test ./... && go test -race ./... && GOOS=windows go build ./...)
```

# Releasing

Bump the version inside the feature PR, in one commit titled `Release X.Y.Z`:
`pyproject.toml`, `uv.lock`, `README.md`, `deploy/kubernetes/deployment.yaml`,
`docs/operations.md`, `go/core/types.go`, and rename the CHANGELOG
`## Unreleased` heading to `## X.Y.Z`. `scripts/check_release.py` refuses a tag
that differs from the `pyproject.toml` version.

Merge with a merge commit, then push an annotated tag `vX.Y.Z` on the merge
commit. The tag push starts `.github/workflows/release.yml`, which publishes the
wheel, sdist, checksums and container image. Verify the published release, upload
its verification receipt, link it from the release notes and close the milestone.

Repository rulesets have no bypass list. One branch ruleset blocks branch
creation, deletion and non-fast-forward pushes; one tag ruleset blocks tag
creation; another blocks tag updates and deletion. To push a new PR branch, set
the branch ruleset to disabled; to push a release tag, set the tag-creation
ruleset to disabled. Push only that ref, then set the ruleset back to active at
once, also when the push fails. Never disable the ruleset that blocks tag
updates and deletion.
