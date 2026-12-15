#!/usr/bin/env python3
"""What would change between two rendered manifests (helm get manifest / an upgrade's dry run): the
resources added or removed and, for each changed one, the fields that differ. Values are never printed,
since manifests carry passwords and tokens: env vars and Secret keys are named, not shown.
Usage: manifest-changes.py <old.yaml> <new.yaml>"""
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
