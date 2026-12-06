#!/bin/sh
set -eu
case "${1:-}" in onbatt|online|lowbatt|commbad|commok|nocomm|fsd) logger -t nut-primary-event "event=$1"; systemctl start --no-block nut-cluster-manager.service;; *) logger -t nut-primary-event "rejected event=${1:-missing}"; exit 2;; esac
# This need nut-cluster-manager.service distributed by nut_runtime_package role


# This will be digested to upssched in main nut 