#!/usr/bin/env bash
# Upgrades every release of one chart in the grubstack namespace to the chart in this checkout, so chart
# and values.yaml changes reach running stores when their app deploys. Before this, an app's deploy only
# restarted its pods, and a chart change waited until each store was deployed again (on 2026-12-15 the
# core-api release kept every store on the old AI model).
#
# --reset-then-reuse-values: the chart's current values.yaml first, then the values each release was
# installed with (the store's slug, database, tokens...), so a store's own settings win and new chart
# defaults still apply. Nothing secret is printed.
#
# A release whose objects were changed by hand since helm last applied them (kubectl set env, edit, patch) is
# NOT upgraded: the upgrade would put helm's old values back. On 2026-12-15 that reverted the rotated
# database and mail passwords on every store's core-api. The changed fields are listed (never their values)
# and the deploy fails; put the change into the release (helm upgrade --reuse-values -f <values>) or the
# chart, then deploy again.
#
# Usage, from a grubstack-helm checkout with KUBECONFIG set:
#   scripts/upgrade-releases.sh <chart> [--dry-run]
# --dry-run renders against the cluster and lists what would change in each release (fields, never values).
set -euo pipefail

chart=${1:?usage: upgrade-releases.sh <chart> [--dry-run]}
dry_run=${2:-}
namespace=grubstack
chart_dir="$(cd "$(dirname "$0")/.." && pwd)/$chart"
[ -f "$chart_dir/Chart.yaml" ] || { echo "No chart named $chart at $chart_dir" >&2; exit 2; }

# The chart column is "<chart>-<chart version>", so grubstack-core doesn't also match grubstack-core-api
releases=$(helm list -n "$namespace" -a -o json \
  | jq -r --arg chart "$chart" '.[] | select(.chart | test("^" + $chart + "-[0-9]")) | .name')
if [ -z "$releases" ]; then
  echo "No $chart releases in $namespace"
  exit 0
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=""
for release in $releases; do
  helm get manifest "$release" -n "$namespace" > "$tmp/old.yaml"
  kubectl get -n "$namespace" -f "$tmp/old.yaml" -o yaml > "$tmp/live.yaml"
  if ! python3 "$(dirname "$0")/manifest-changes.py" --drift "$tmp/old.yaml" "$tmp/live.yaml" > "$tmp/drift.txt"; then
    echo "$release: changed in the cluster by hand since helm last applied it; NOT upgrading (it would undo this):"
    cat "$tmp/drift.txt"
    failed="$failed $release"
    continue
  fi
  if [ "$dry_run" = "--dry-run" ]; then
    echo "== $release"
    helm upgrade "$release" "$chart_dir" -n "$namespace" --reset-then-reuse-values --dry-run=server \
      | sed -n '/^MANIFEST:/,/^NOTES:/p' | sed '1d;/^NOTES:/d' > "$tmp/new.yaml"
    python3 "$(dirname "$0")/manifest-changes.py" "$tmp/old.yaml" "$tmp/new.yaml"
    continue
  fi
  echo "Upgrading $release"
  if ! helm upgrade "$release" "$chart_dir" -n "$namespace" --reset-then-reuse-values --wait --timeout 5m; then
    failed="$failed $release"
  fi
done

if [ -n "$failed" ]; then
  echo "These releases were not upgraded:$failed" >&2
  exit 1
fi
