#!/usr/bin/env bash
set -euo pipefail

exec pytest "$@" tests/unit/ -n auto
