# grubstack-helm

## Deploys apply the chart

Every app's main build (grubstack-core-api, grubstack-core, grubstack-web, grubstack-terminal, grubstack-prod-api,
grubstack-prod) checks out this repo's `main` and runs `scripts/upgrade-releases.sh <chart>` before restarting
onto the new image. It upgrades every release of that chart in the `grubstack` namespace with
`--reset-then-reuse-values`: the chart's current `values.yaml`, then each store's own values on top. So a chart
or `values.yaml` change reaches running stores with the app's next release. Release grubstack-helm first.

A release that was changed in the cluster by hand (`kubectl set env`, `edit`, `patch`) since helm last applied
it is not upgraded: the upgrade would put helm's old values back, as it did to the rotated database and mail
passwords on 2026-12-15. The deploy fails and lists the changed fields (never their values). Record the change
in the release instead, e.g. `helm upgrade <release> <chart> -n grubstack --reset-then-reuse-values -f
values.yaml` with the new value in that file (not `--set`, which lands in the shell history and process list).

To see what an upgrade would change without applying it (fields only, never values; needs KUBECONFIG):

```sh
scripts/upgrade-releases.sh grubstack-core-api --dry-run
```
