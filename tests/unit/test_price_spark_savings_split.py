"""Savings-dependent Spark rows are priced on Sky-funded principal only."""
import json
from datetime import date
from decimal import Decimal as D

import price_spark_savings_split as split_step
import pytest
from report_allocation_yields import build as build_yields

from settle.compute.allocation_capital import replay_history
from settle.normalize.allocation_capital import (
    AssetMovement,
    CapitalBatch,
    CapitalHistory,
    ExternalFundingOperation,
)
from settle.revenue.allocations import build_documents

DAYS = ['2026-08-01', '2026-08-02']
START, END = date(2026, 8, 1), date(2026, 8, 2)


def history():
    # Day 1: 100 drawn from Savings. Day 2: Sky refinances 55, repaying 50 principal + 5 interest.
    return CapitalHistory((
        CapitalBatch('save', START, 1, 'ethereum', 1,
            (AssetMovement('venue', D(0), D(100)),),
            external_funding=(ExternalFundingOperation('draw', 'saver', D(100)),)),
        CapitalBatch('refinance', END, 2, 'ethereum', 2,
            (AssetMovement('venue', D(110), D(0)),), D(55), minted_by_ilk={'spark': D(55)},
            external_funding=(ExternalFundingOperation('repay', 'saver', D(50)),
                              ExternalFundingOperation('interest', 'saver', D(5))),
            funding_assumption='Provisional proportional refinancing'),
    ), {'S1': 'venue'}, {})


def inputs(days=DAYS):
    capital = {'prime': 'spark', 'start': days[0], 'end': days[-1], 'policy': 'p', 'method': 'm',
               'limitations': ['l'], 'allocations': [
        {'venue': 'S1', 'label': 'SparkLend', 'status': 'savings_split_pending', 'cost_of_funds': None,
         'revenue': '1', 'net_pnl': None, 'daily_principal': {d: '100' for d in days},
         'average_principal': '100', 'closing_principal': '100', 'savings_dependency_days': days},
        {'venue': 'S2', 'label': 'Other', 'status': 'no_principal_in_period', 'cost_of_funds': '0',
         'revenue': None, 'net_pnl': None}]}
    control = {'prime_id': 'spark', 'period': {'start': days[0], 'end': days[-1]},
        'sky_revenue_daily': [{'date': d, 'utilized': '100', 'daily_sky_rev': '1'} for d in days],
        'venue_breakdown': [{'venue_id': 'S1', 'revenue': '1', 'actual_revenue': '1', 'external_revenue': '0',
                             'tw_avg_value_usd': '110', 'lending_idle_tw_avg_usd': '20'}]}
    idle = {'daily': {'S1': {d: '20' for d in days}}}
    return capital, control, idle


def replay(end=END):
    return replay_history(history(), START, end, funding_accounts={'venue'})


def test_pending_rows_are_priced_on_sky_funded_principal_only():
    capital, control, idle = inputs()
    result = split_step.split(capital, history(), replay(), control, idle)
    row, other = result['allocations']
    # Sky principal: 0 on day 1, 50 on day 2; 1% daily rate; 20 of idle deducted daily.
    assert row['status'] == 'calculable_under_assumption'
    assert D(row['cost_of_funds']) == D('.3')
    assert D(row['excess_deduction_credit']) == D('.2')  # day 1's unused deduction, kept separate
    assert D(row['net_pnl']) == D('.7')
    assert row['borrowing_cost_method'] == 'proportional_sky_savings'
    assert D(row['average_sky_funded_principal']) == 25 and D(row['average_savings_funded_principal']) == 75
    assert row['funding_uncertain_days'] == ['2026-08-02']  # D2: priced, and the days are listed
    assert row['daily_principal'] == capital['allocations'][0]['daily_principal']  # exposure unchanged
    assert other == capital['allocations'][1]
    assert 'proportional' in result['policy'] and len(result['limitations']) == 3


def test_missing_deduction_still_blocks_pricing():
    capital, control, idle = inputs()
    idle['daily']['S1'].pop(DAYS[1])
    row = split_step.split(capital, history(), replay(), control, idle)['allocations'][0]
    assert row['status'] == 'deduction_or_revenue_metadata_pending' and row['cost_of_funds'] is None
    assert row['borrowing_cost_method'] == 'proportional_sky_savings'


def test_periods_must_match():
    capital, control, idle = inputs()
    control['period']['end'] = '2026-08-31'
    with pytest.raises(ValueError, match='periods must match'):
        split_step.split(capital, history(), replay(), control, idle)


def test_split_rows_publish_with_their_method_and_funding_principal():
    august = [f'2026-08-{d:02d}' for d in range(1, 32)]
    capital, control, idle = inputs(august)
    result = split_step.split(capital, history(), replay(date(2026, 8, 31)), control, idle)
    ready = {'results': [result]}
    document = build_documents(ready, build_yields(ready, {'spark': control}), source_hashes={'x': '0' * 64})[0]
    row = {r['venue_id']: r for r in document['allocations']}
    assert row['S1']['borrowing_cost_method'] == 'proportional_sky_savings'
    assert D(row['S1']['average_sky_funded_principal_usd']) == D(50 * 30) / 31
    assert row['S1']['funding_uncertain_days'] == august[1:]  # uncertain from the refinancing on
    assert row['S1']['net_apy'] is not None
    assert 'borrowing_cost_method' not in row['S2']  # unsplit rows keep the existing shape


def test_funding_replay_resumes_and_replaces_a_stale_snapshot(tmp_path, monkeypatch):
    calls = []
    real = split_step.replay_history
    monkeypatch.setattr(split_step, 'replay_history', lambda *a, **k: calls.append(1) or real(*a, **k))
    snapshot = tmp_path / 'funding-snapshot.json.gz'
    first = split_step.replay_funding(history(), START, END, snapshot, 'a' * 64)
    again = split_step.replay_funding(history(), START, END, snapshot, 'a' * 64)
    assert len(calls) == 1 and again.daily_funding == first.daily_funding
    split_step.replay_funding(history(), START, END, snapshot, 'b' * 64)  # different history
    assert len(calls) == 2
    assert json.loads(__import__('gzip').decompress(snapshot.read_bytes()))['identity']['history_sha256'] == 'b' * 64
