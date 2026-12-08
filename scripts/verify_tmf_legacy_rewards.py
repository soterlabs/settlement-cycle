#!/usr/bin/env python3
"""Reproduce historical SKY purchase attribution from retained on-chain logs.

Optional --fetch refreshes the closed evidence window from Ethereum HyperSync.
No database writes or monthly settlement changes.
"""
import argparse
import csv
import json
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal as D, getcontext
from pathlib import Path

from settle.normalize.sources.hypersync_sbe import _TRANSFER, _FILE_U, _addr_topic, _LOG_FIELDS
from settle.extract.hypersync import query_logs

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'src/settle/data/tmf_legacy_reward_logs.json'
DIST = '0x675671a8756ddb69f7254afb030865388ef699ee'
FARM = '0xb44c2fb4181d7cb06bdff34a46fdfe4a259b40fc'
SKY = '0x56072c95faa701256059aa122697b133aded9279'


def reward_months(logs):
    totals = defaultdict(D)
    vest_id = None
    seen = set()
    for r in sorted(logs, key=lambda x: (x['block_number'], x['log_index'])):
        key = (r['block_number'], r['log_index'])
        if key in seen:
            raise ValueError(f'Duplicate log {key}')
        seen.add(key)
        if r['address'].lower() == DIST and r['topic0'] == _FILE_U:
            if bytes.fromhex(r['topic1'][2:]).rstrip(b'\0') == b'vestId':
                vest_id = int(r['data'], 16)
        elif r['address'].lower() == SKY and r['topic0'] == _TRANSFER:
            assert r['topic1'] == _addr_topic(DIST) and r['topic2'] == _addr_topic(FARM)
            if vest_id is None:
                raise ValueError('Transfer before observed vestId')
            if 8 <= vest_id <= 15:
                month = datetime.fromtimestamp(r['block_time'], UTC).strftime('%Y-%m')
                totals[month] += D(int(r['data'], 16)) / D(10**18)
    return totals


def main():
    getcontext().prec = 60
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fetch', action='store_true')
    args = ap.parse_args()
    if args.fetch:
        rows = query_logs('ethereum', [
            {'address': [SKY], 'topics': [[_TRANSFER], [_addr_topic(DIST)], [_addr_topic(FARM)]]},
            {'address': [DIST], 'topics': [[_FILE_U]]},
        ], 20770191, 25878704, log_fields=_LOG_FIELDS).rows
        EVIDENCE.write_text(json.dumps([asdict(r) for r in rows], indent=2) + '\n')
    rewards = reward_months(json.loads(EVIDENCE.read_text()))
    buys = defaultdict(D)
    for r in csv.DictReader((ROOT / 'settlements/tmf/data/sbe_kicks.csv').open()):
        if r['ts'] < '2026-08-17T14:02:23Z':
            buys[r['ts'][:7]] += D(r['sky_bought'])
    for month, bought in sorted(buys.items()):
        year, m = map(int, month.split('-'))
        next_month = f'{year + (m == 12):04d}-{m % 12 + 1:02d}'
        paid = rewards[next_month]
        matched = min(bought, paid)
        print(month, 'SKY bought', bought, 'following-month legacy rewards', paid, 'matched', matched)
        # Every historical month is fully matched or has no eligible reward.
        expected = bought if '2025-10' <= month <= '2026-07' else D(0)
        assert matched == expected, f'Review historical attribution for {month}'


if __name__ == '__main__':
    main()
