#!/usr/bin/python3
"""Fail-closed polling stub. Live cluster actions intentionally not wired in this baseline."""
import argparse,yaml,time,logging,os,json
from policy import read_ups,online,charge,runtime
logging.basicConfig(filename='/var/log/nut-cluster/manager.log',level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);a=p.parse_args()
 with open(a.config) as f:c=yaml.safe_load(f)
 logging.info('manager started; enabled=%s dry_run=%s',c.get('enabled'),c.get('dry_run'))
 while True:
  try:
   d=read_ups(c['ups_name'],c.get('ups_host','127.0.0.1'))
   logging.info('UPS status=%s charge=%s runtime=%s',d.get('ups.status'),charge(d),runtime(d))
   if not c.get('enabled') or c.get('dry_run',True): logging.info('dry-run/disabled: no action')
   # Live transition engine is a required next implementation; this scaffold must not
   # execute shutdown/recovery actions until state machine/transaction tests exist.
  except Exception: logging.exception('UPS poll failed; fail closed')
  time.sleep(int(c.get('retry_interval_seconds',15)))
if __name__=='__main__':main()
