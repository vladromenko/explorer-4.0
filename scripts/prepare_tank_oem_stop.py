#!/usr/bin/env python3
"""Offline OEM-preserving candidate; no UART, deployment or flashing capability."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agents.tank.firmware.oem_patch.generate import prepare


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-zip',required=True,type=Path)
    parser.add_argument('--backup',required=True,type=Path)
    parser.add_argument('--expected-backup-sha256',required=True)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--tool-prefix',required=True,help='Audited GNU Arm tool prefix ending in arm-none-eabi-')
    args=parser.parse_args()
    result=prepare(args.source_zip,args.backup,args.expected_backup_sha256,args.output,args.tool_prefix)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
