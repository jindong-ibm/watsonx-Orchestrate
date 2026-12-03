#!/usr/bin/env bash
# Import the sprawl-to-swarm POC into watsonx Orchestrate.
# orchestrate env activate local   # uncomment to target the local Developer Edition
set -euo pipefail

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

if ! command -v orchestrate &> /dev/null; then
  echo "Error: orchestrate CLI not found. Install with: pip install --upgrade ibm-watsonx-orchestrate" >&2
  exit 1
fi

# 1. Multi-file Python tool package (engine in sprawl/, wrappers in sprawl_tools.py)
orchestrate tools import -k python \
  -p "${SCRIPT_DIR}/tools/sprawl_pkg" \
  -f "${SCRIPT_DIR}/tools/sprawl_pkg/sprawl_tools.py" \
  -r "${SCRIPT_DIR}/tools/sprawl_pkg/requirements.txt"

# 2. Agent
orchestrate agents import -f "${SCRIPT_DIR}/agents/sprawl_to_swarm_agent.yaml"

echo "Imported. Try: orchestrate chat start"
