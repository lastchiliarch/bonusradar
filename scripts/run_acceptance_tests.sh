#!/usr/bin/env bash
set -euo pipefail

.venv/bin/python -m unittest discover -s tests -v
