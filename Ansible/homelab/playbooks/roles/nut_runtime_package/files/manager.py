#!/usr/bin/python3
"""
NUT Polling Stub Manager.

This script monitors UPS status via NUT (Network UPS Tools) using a fail-closed
approach. Live cluster actions (shutdown/recovery) are intentionally NOT wired in 
this baseline version, requiring future state machine/transaction tests before 
execution.
"""
import argparse
import yaml
import time
import logging
import os
import json

# Assuming policy.py provides functions: read_ups, online, charge, runtime
from policy import read_ups, online, charge, runtime

# Configure logging to a dedicated file
LOG_FILE = '/var/log/nut-cluster/manager.log'
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s'
)

def main():
    """
    Main function to parse configuration and start the continuous polling loop.
    """
    # 1. Argument Parsing
    parser = argparse.ArgumentParser(description="NUT Polling Stub Manager")
    parser.add_argument('--config', required=True, help='Path to the YAML configuration file.')
    args = parser.parse_args()

    # 2. Configuration Loading
    try:
        with open(args.config, 'r') as f:
            config = yaml.safe_load(f)
    except FileNotFoundError:
        logging.error(f"Configuration file not found at {args.config}")
        sys.exit(1)
    except yaml.YAMLError as e:
        logging.error(f"Error parsing YAML configuration: {e}")
        sys.exit(1)

    # Log startup parameters
    logging.info('manager started; enabled=%s dry_run=%s', config.get('enabled'), config.get('dry_run'))
    
    # 3. Polling Loop (Fail-Closed)
    while True:
        try:
            # Read UPS data using configured name and host
            ups_name = config['ups_name']
            ups_host = config.get('ups_host', '127.0.0.1')
            ups_data = read_ups(ups_name, ups_host)
            
            # Log detailed status
            status = ups_data.get('ups.status', 'UNKNOWN')
            charge_status = charge(ups_data)
            runtime_status = runtime(ups_data)
            logging.info('UPS status=%s charge=%s runtime=%s', status, charge_status, runtime_status)

            # Check enablement/dry run status to prevent accidental actions
            if not config.get('enabled') or config.get('dry_run', True): 
                logging.info('dry-run/disabled: no action taken')
            
            # IMPORTANT SAFETY NOTE: 
            # Live transition engine is a required next implementation. 
            # This scaffold MUST NOT execute shutdown/recovery actions until state 
            # machine/transaction tests exist.
            
        except Exception as e: 
            # Fail-closed: If any polling/processing fails, log the error and continue polling.
            logging.exception('UPS poll failed; fail closed')
        
        # Wait for the configured retry interval
        retry_interval = int(config.get('retry_interval_seconds', 15))
        time.sleep(retry_interval)

if __name__ == '__main__':
    main()
