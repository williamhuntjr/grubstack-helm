#!/usr/bin/env python3
"""Compares Kubernetes manifests by field, never printing a value (manifests carry passwords and tokens:
env vars and Secret keys are named, not shown).

  manifest-changes.py <old.yaml> <new.yaml>
      What an upgrade would change: resources added or removed, and each changed field.
  manifest-changes.py --drift <helm-manifest.yaml> <live.yaml>
      Fields of the release's last manifest that differ in the cluster (live.yaml: `kubectl get -f
      <manifest> -o yaml`), i.e. changed by hand since helm last applied it. An upgrade would put those
      back, so upgrade-releases.sh stops instead. Exits 3 if there are any."""
import sys

import yaml


def load(path):
  with open(path) as f:
    docs = [d for d in yaml.safe_load_all(f) if d]
  return {f"{d.get('kind')}/{d.get('metadata', {}).get('name')}": d for d in docs}


def walk(old, new, path, out):
  if isinstance(old, dict) and isinstance(new, dict):
    for key in sorted(set(old) | set(new)):
      walk(old.get(key), new.get(key), f'{path}.{key}', out)
  elif isinstance(old, list) and isinstance(new, list) and all(isinstance(x, dict) and 'name' in x for x in old + new):
    # env, containers, volumes, ports: matched by name
    olds, news = {x['name']: x for x in old}, {x['name']: x for x in new}
    for name in sorted(set(olds) | set(news)):
      walk(olds.get(name), news.get(name), f'{path}[{name}]', out)
  elif old != new:
    out.append(path)


def same(manifest, live):
  """A field as written vs as the cluster stores it: false may be left out, and 8080 / "8080" or
  False / "false" are the same setting."""
  norm = lambda v: 'false' if v is None or v is False or v == '' else str(v).lower()
  return norm(manifest) == norm(live)


def drift(manifest, live, path, out):
  """Only the fields the manifest sets: the cluster adds plenty of its own (defaults, status, restartedAt)."""
  if isinstance(manifest, dict):
    if not isinstance(live, dict):
      if any(not same(v, None) for v in manifest.values()):
        out.append(path)
      return
    for key, value in manifest.items():
      drift(value, live.get(key), f'{path}.{key}', out)
  elif isinstance(manifest, list):
    if not isinstance(live, list):
      if manifest:
        out.append(path)
      return
    if all(isinstance(x, dict) and 'name' in x for x in manifest):
      lives = {x.get('name'): x for x in live if isinstance(x, dict)}
      for item in manifest:
        drift(item, lives.get(item['name']), f'{path}[{item["name"]}]', out)
    else:
      # Ingress rules, affinity terms: matched by position
      if len(live) != len(manifest):
        out.append(path)
        return
      for i, (m, l) in enumerate(zip(manifest, live)):
        drift(m, l, f'{path}[{i}]', out)
  elif not same(manifest, live):
    out.append(path)


if sys.argv[1] == '--drift':
  manifest = load(sys.argv[2])
  with open(sys.argv[3]) as f:
    live_doc = yaml.safe_load(f) or {}
  items = live_doc.get('items', [live_doc]) if live_doc.get('kind') == 'List' else [live_doc]
  live = {f"{d.get('kind')}/{d.get('metadata', {}).get('name')}": d for d in items if d}
  found = 0
  for key, doc in sorted(manifest.items()):
    if key not in live:
      print(f'  ! {key}: missing from the cluster')
      found += 1
      continue
    paths = []
    drift({k: v for k, v in doc.items() if k != 'status'}, live[key], '', paths)
    for p in paths:
      print(f'  ! {key}: {p.lstrip(".")}')
    found += len(paths)
  sys.exit(3 if found else 0)

old, new = load(sys.argv[1]), load(sys.argv[2])
changes = 0
for key in sorted(set(old) | set(new)):
  if key not in old:
    print(f'  + {key} (new)')
  elif key not in new:
    print(f'  - {key} (removed)')
  else:
    paths = []
    walk(old[key], new[key], '', paths)
    for p in paths:
      print(f'  ~ {key}: {p.lstrip(".")}')
    changes += len(paths)
    continue
  changes += 1
if not changes:
  print('  (no change)')
