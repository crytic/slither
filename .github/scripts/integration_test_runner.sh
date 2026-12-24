#!/usr/bin/env bash
set -euo pipefail

exec pytest "$@" tests/e2e/ -n auto
