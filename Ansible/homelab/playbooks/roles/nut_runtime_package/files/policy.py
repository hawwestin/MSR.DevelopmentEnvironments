#!/usr/bin/python3
"""
NUT Policy Helpers.

Provides functions to interface with NUT (Network UPS Tools) via 'upsc' 
and parse the resulting status dictionary.
"""
import subprocess
import time
from typing import Dict, Optional

def read_ups(ups_name: str, ups_host: str = '127.0.0.1') -> Dict[str, str]:
    """
    Executes 'upsc' command to retrieve UPS status from the specified host and name.
    
    Args:
        ups_name: The name of the UPS monitored.
        ups_host: The host address of the UPS monitoring service.
        
    Returns:
        A dictionary containing key:value pairs from the 'upsc' output.
    
    Raises:
        subprocess.CalledProcessError: If the upsc command fails (e.g., service unavailable).
    """
    command = ['upsc', f'{ups_name}@{ups_host}']
    # Execute command with timeout and check=True for immediate error detection
    result = subprocess.run(command, capture_output=True, text=True, timeout=8, check=True)
    
    # Parse output into a dictionary
    status_dict = {}
    for line in result.stdout.splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            status_dict[key.strip()] = value.strip()
            
    return status_dict

def online(data: Dict[str, str]) -> bool:
    """
    Checks if the UPS is considered online (OL) but not in a fault state (OB).
    
    Args:
        data: The status dictionary returned by read_ups.
        
    Returns:
        True if status is 'OL' and not 'OB', False otherwise.
    """
    status_list = data.get('ups.status', '').split()
    return 'OL' in status_list and 'OB' not in status_list

def charge(data: Dict[str, str]) -> Optional[float]:
    """
    Extracts and returns the battery charge percentage.
    """
    try:
        # Expecting 'battery.charge' field
        return float(data['battery.charge'])
    except (KeyError, ValueError):
        # Handle missing key or non-float value
        return None

def runtime(data: Dict[str, str]) -> Optional[int]:
    """
    Extracts and returns the battery runtime in minutes.
    """
    try:
        # Expecting 'battery.runtime' field, converting float to int for clean unit
        return int(float(data['battery.runtime']))
    except (KeyError, ValueError):
        # Handle missing key or non-float value
        return None

if __name__ == '__main__':
    # Example usage placeholder (not run as a standalone script)
    pass
