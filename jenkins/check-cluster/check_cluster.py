#!/usr/bin/env python3
"""Kubernetes cluster health check, run every 10 minutes by the check-cluster Jenkins job (TODO item 9).

Posts to Slack #ops when a problem starts, changes level or clears, and repeats critical problems every
6 hours. Each server's own health (disk, memory, services) is checked on the server itself by
gs-health-check (grubstack-dev-tools/infrastructure/ansible); this covers what only the cluster knows.

  critical  node NotReady, or under disk / memory / PID pressure
  critical  a Deployment in the grubstack namespace unavailable for more than 5 minutes
  critical  the Kubernetes API can't be reached
  warning   a pod Evicted, in CrashLoopBackOff / ImagePullBackOff / ErrImagePull /
            CreateContainerConfigError, or stuck Terminating for more than 10 minutes
  critical  a nightly backup (postgres, uploads, kubernetes) older than 26 hours, going by its S3 LATEST
            pointer, so a backup that silently stopped is caught however its job broke
  warning   a LATEST pointer that couldn't be read

  python3 check_cluster.py --dry-run   print problems; posts nothing, changes no state

Env: KUBECONFIG, GS_SLACK_WEBHOOK_URL (never printed), CHECK_STATE_FILE (where state is kept between
runs), GS_CLUSTER_CHECK_HEARTBEAT_URL (optional Uptime Kuma push URL, pinged when the check ran),
BACKUP_LATEST_DIR (folder holding <name>.txt copies of each LATEST pointer, written by the Jenkinsfile;
the backup checks are skipped when it's unset).
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

WARN, CRIT = 'warning', 'critical'
ICON = {WARN: ':warning:', CRIT: ':red_circle:'}
REMIND_SECONDS = 6 * 3600
DEPLOY_GRACE = 5 * 60
TERMINATING_GRACE = 10 * 60
BAD_WAITING = {'CrashLoopBackOff', 'ImagePullBackOff', 'ErrImagePull', 'CreateContainerConfigError'}
BACKUP_MAX_AGE = 26 * 3600  # nightly, plus two hours of slack
# file name in BACKUP_LATEST_DIR -> what Slack calls it (S3 prefixes: postgres/nightly, files/nightly, kubernetes/nightly)
BACKUPS = {'postgres': 'database', 'files': 'uploads', 'kubernetes': 'Kubernetes'}


def kubectl_json(*args):
  out = subprocess.run(['kubectl', *args, '-o', 'json', '--request-timeout=30s'],
                       capture_output=True, text=True, timeout=60)
  if out.returncode:
    raise RuntimeError((out.stderr.strip().splitlines() or ['kubectl failed'])[0][:150])
  return json.loads(out.stdout)['items']


def age(ts, now):
  return now - datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp()


def collect(now):
  problems = {}
  try:
    nodes = kubectl_json('get', 'nodes')
    pods = kubectl_json('get', 'pods', '-A')
    deploys = kubectl_json('get', 'deployments', '-n', 'grubstack')
  except Exception as e:
    return {'api': (CRIT, f'cannot read the cluster: {e}')}

  for n in nodes:
    name = n['metadata']['name'].removesuffix('.grubstack.app')
    for c in n['status'].get('conditions', []):
      if c['type'] == 'Ready' and c['status'] != 'True':
        problems[f'node:{name}:ready'] = (CRIT, f'node {name} NotReady ({c.get("reason", "")})')
      elif c['type'] in ('DiskPressure', 'MemoryPressure', 'PIDPressure') and c['status'] == 'True':
        problems[f'node:{name}:{c["type"]}'] = (CRIT, f'node {name} has {c["type"]}')

  for d in deploys:
    name = d['metadata']['name']
    if not d['spec'].get('replicas', 1):
      continue  # scaled to zero on purpose
    for c in d['status'].get('conditions', []):
      if c['type'] == 'Available' and c['status'] != 'True' and age(c['lastTransitionTime'], now) > DEPLOY_GRACE:
        problems[f'deploy:{name}'] = (CRIT, f'deployment {name} unavailable for '
                                            f'{int(age(c["lastTransitionTime"], now) // 60)} min '
                                            f'({d["status"].get("readyReplicas", 0)}/{d["spec"].get("replicas", 1)} ready)')

  for p in pods:
    ns, name = p['metadata']['namespace'], p['metadata']['name']
    st = p.get('status', {})
    if st.get('reason') == 'Evicted':
      problems[f'pod:{ns}/{name}:evicted'] = (WARN, f'pod {ns}/{name} was evicted ({st.get("message", "")[:80]})')
      continue
    for cs in st.get('containerStatuses', []) + st.get('initContainerStatuses', []):
      reason = cs.get('state', {}).get('waiting', {}).get('reason')
      if reason in BAD_WAITING:
        problems[f'pod:{ns}/{name}:{reason}'] = (WARN, f'pod {ns}/{name} {reason}')
    deleted = p['metadata'].get('deletionTimestamp')
    if deleted and age(deleted, now) > TERMINATING_GRACE:
      problems[f'pod:{ns}/{name}:terminating'] = (WARN, f'pod {ns}/{name} stuck Terminating for '
                                                        f'{int(age(deleted, now) // 60)} min')
  return problems


def collect_backups(now):
  folder = os.environ.get('BACKUP_LATEST_DIR')
  if not folder:
    return {}
  problems = {}
  for name, label in BACKUPS.items():
    try:
      stamp = open(os.path.join(folder, f'{name}.txt')).read().strip()  # e.g. 2026/12/14/014502Z
      taken = datetime.strptime(stamp, '%Y/%m/%d/%H%M%SZ').replace(tzinfo=timezone.utc).timestamp()
    except (OSError, ValueError):
      problems[f'backup:{name}:unreadable'] = (WARN, f'could not read the {label} backup pointer '
                                                     f'(s3 {name}/nightly/LATEST)')
      continue
    if now - taken > BACKUP_MAX_AGE:
      problems[f'backup:{name}:stale'] = (CRIT, f'newest {label} backup is {duration(now - taken)} old '
                                                f'({stamp}); check the backup job')
  return problems


def post_slack(text):
  url = os.environ.get('GS_SLACK_WEBHOOK_URL')
  if not url:
    print('GS_SLACK_WEBHOOK_URL not set', file=sys.stderr)
    return False
  req = urllib.request.Request(url, data=json.dumps({'text': text}).encode(),
                               headers={'Content-Type': 'application/json'})
  try:
    with urllib.request.urlopen(req, timeout=15) as r:
      return r.status == 200
  except Exception as e:
    print(f'Slack post failed: {type(e).__name__}', file=sys.stderr)  # never print the URL
    return False


def duration(seconds):
  m = int(seconds // 60)
  return f'{m // 60}h {m % 60}m' if m >= 60 else f'{m}m'


def main():
  now = time.time()
  problems = collect(now)
  problems.update(collect_backups(now))
  for key, (lv, msg) in sorted(problems.items()):
    print(f'{lv:8} {msg}')
  print(f'{len(problems)} problem(s)')
  if '--dry-run' in sys.argv:
    return 0

  hb = os.environ.get('GS_CLUSTER_CHECK_HEARTBEAT_URL')
  if hb:
    msg = 'OK' if not problems else f'{len(problems)} problem(s)'
    try:
      urllib.request.urlopen(f'{hb.split("?")[0]}?status=up&msg={urllib.parse.quote(msg)}&ping=', timeout=10)
    except Exception as e:
      print(f'heartbeat failed: {type(e).__name__}', file=sys.stderr)

  path = os.environ.get('CHECK_STATE_FILE', 'check-cluster-state.json')
  try:
    with open(path) as f:
      state = json.load(f)
  except (OSError, ValueError):
    state = {}

  lines, announce, clear = [], {}, []
  for key, (lv, msg) in problems.items():
    s = state.setdefault(key, {'level': None, 'since': now, 'notified': 0})
    s['msg'] = msg
    if s['level'] is None:
      lines.append(f'{ICON[lv]} {lv.upper()}: {msg}')
    elif s['level'] != lv:
      lines.append(f'{ICON[lv]} now {lv.upper()} (was {s["level"]}): {msg}')
    elif lv == CRIT and now - s['notified'] >= REMIND_SECONDS:
      lines.append(f'{ICON[lv]} still CRITICAL after {duration(now - s["since"])}: {msg}')
    else:
      continue
    announce[key] = lv
  for key in list(state):
    if key not in problems:
      if state[key]['level'] is None:
        del state[key]
      else:
        lines.append(f':white_check_mark: cleared after {duration(now - state[key]["since"])}: {state[key]["msg"]}')
        clear.append(key)

  # Nothing is recorded unless Slack took the message, so a failed post is retried next run
  if lines and post_slack('*Kubernetes cluster*\n' + '\n'.join(lines)):
    for key, lv in announce.items():
      state[key]['level'], state[key]['notified'] = lv, now
    for key in clear:
      del state[key]

  os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
  with open(path + '.tmp', 'w') as f:
    json.dump(state, f, indent=1)
  os.replace(path + '.tmp', path)
  return 0


if __name__ == '__main__':
  sys.exit(main())
