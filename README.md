# grubstack-helm

## Deploys apply the chart

Every app's main build (grubstack-core-api, grubstack-core, grubstack-web, grubstack-terminal, grubstack-prod-api,
grubstack-prod) checks out this repo's `main` and runs `scripts/upgrade-releases.sh <chart>` before restarting
onto the new image. It upgrades every release of that chart in the `grubstack` namespace with
`--reset-then-reuse-values`: the chart's current `values.yaml`, then each store's own values on top. So a chart
or `values.yaml` change reaches running stores with the app's next release. Release grubstack-helm first.

To see what an upgrade would change without applying it (fields only, never values; needs KUBECONFIG):

```sh
scripts/upgrade-releases.sh grubstack-core-api --dry-run
```
