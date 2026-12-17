#!/usr/bin/env bash
# Run from a full checkout of the published tag.
set -euo pipefail

release=$(git describe --tags --exact-match --match '[0-9]*' HEAD)
main=$(git rev-parse refs/remotes/origin/main)
tree=$(git rev-parse 'HEAD^{tree}')
current=$(git rev-parse "$main^{tree}")
if [[ $current == "$tree" ]]; then
    exit 0
fi

# A squash merge can leave main on a separate line of history. Only replace
# a known release snapshot, never an intervening change or a newer release.
previous=$(git describe --tags --abbrev=0 --match '[0-9]*' HEAD^)
if [[ $current != "$(git rev-parse "$previous^{tree}")" ]]; then
    echo "Expected main to match $previous. Reconcile main via a pull request." >&2
    exit 1
fi

target=HEAD
if ! git merge-base --is-ancestor "$main" HEAD; then
    target=$(git -c user.name='github-actions[bot]' \
        -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
        commit-tree "$tree" -p "$main" -m "Sync main with sbml2cellml $release")
fi
git push origin "$target:refs/heads/main"
