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
    control = {'prime_id': 'spark', 'results': {'sky_revenue': str(len(days))}, 'period': {'start': days[0], 'end': days[-1]},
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
    # Original capital 100 = Sky 0 + Savings 100 on day 1; on day 2 Sky 50 + Savings 50 leaves 0.
    assert D(row['average_capital_gap']) == 0 and row['capital_gap_days'] == []
    assert other == capital['allocations'][1]
    assert 'proportional' in result['policy'] and len(result['limitations']) == 3


def test_missing_deduction_still_blocks_pricing():
    capital, control, idle = inputs()
    idle['daily']['S1'].pop(DAYS[1])
    row = split_step.split(capital, history(), replay(), control, idle)['allocations'][0]
    assert row['status'] == 'deduction_or_revenue_metadata_pending' and row['cost_of_funds'] is None
    assert row['borrowing_cost_method'] is None and row['average_sky_funded_principal'] == '25'


def test_rows_readiness_priced_on_original_capital_are_repriced_on_sky_principal():
    # September priced every costed venue on its Sky-funded principal (D1).
    capital, control, idle = inputs()
    capital['allocations'][0].update(status='calculable_under_assumption', cost_of_funds='1.6',
                                     excess_deduction_credit='0', net_pnl='-0.6')
    capital['allocations'][0]['daily_principal'][DAYS[0]] = '130'  # 30 the replay cannot fund
    row = split_step.split(capital, history(), replay(), control, idle)['allocations'][0]
    assert D(row['cost_of_funds']) == D('.3') and row['borrowing_cost_method'] == 'proportional_sky_savings'
    assert D(row['average_capital_gap']) == 15 and row['capital_gap_days'] == [DAYS[0]]


def test_a_shared_funding_account_flags_its_venues_instead_of_failing_the_month():
    capital, control, idle = inputs()
    h = history()
    h = type(h)(h.batches, h.venue_accounts, h.unsupported, custody_accounts={'S3': ['venue']})
    capital['allocations'].append(dict(capital['allocations'][0], venue='S3', label='Shared'))
    rows = {r['venue']: r for r in split_step.split(capital, h, replay(), control, idle)['allocations']}
    for vid, other in (('S1', 'S3'), ('S3', 'S1')):
        assert rows[vid]['status'] == 'capital_measurement_gap' and rows[vid]['cost_of_funds'] is None
        assert rows[vid]['measurement_issues'] == [f'funding account shared with {other}']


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
    first, first_outside = split_step.replay_funding(history(), START, END, snapshot, 'a' * 64)
    again, again_outside = split_step.replay_funding(history(), START, END, snapshot, 'a' * 64)
    assert len(calls) == 1 and again.daily_funding == first.daily_funding and again_outside == first_outside
    split_step.replay_funding(history(), START, END, snapshot, 'b' * 64)  # different history
    assert len(calls) == 2
    # Any replay or pricing code change invalidates it, including the Savings rule itself.
    assert 'src/settle/compute/allocation_external_funding.py' in split_step.replay_sources()
    monkeypatch.setattr(split_step, 'replay_sources', lambda: ['scripts/price_spark_savings_split.py'])
    split_step.replay_funding(history(), START, END, snapshot, 'b' * 64)
    assert len(calls) == 3
    snapshot.write_bytes(b'not gzip')  # unreadable: replayed, never fatal
    split_step.replay_funding(history(), START, END, snapshot, 'b' * 64)
    assert len(calls) == 4
    assert json.loads(__import__('gzip').decompress(snapshot.read_bytes()))['identity']['history_sha256'] == 'b' * 64


def test_main_binds_to_readiness_inputs_and_writes_the_priced_readiness(tmp_path, monkeypatch):
    import gzip
    import hashlib
    import sys

    from settle.normalize.allocation_history_cache import save_history
    # Readiness's own adapters need the real Spark facility history; they are tested there.
    monkeypatch.setattr(split_step, 'prepare_capital_history', lambda prime, h, **kw: h)
    capital, control, idle = inputs()
    for r in control['sky_revenue_daily']:
        r.update(cum_debt='100', utilized='100')
    paths = {n: tmp_path / n for n in ('history.jsonl.gz', 'control.json', 'idle.json', 'ready.json.gz')}
    save_history(paths['history.jsonl.gz'], history(), 'fp')
    paths['control.json'].write_text(json.dumps(control))
    paths['idle.json'].write_text(json.dumps(idle))

    def write_ready(idle_hash=None):
        hashes = {str(paths[n]): hashlib.sha256(paths[n].read_bytes()).hexdigest()
                  for n in ('history.jsonl.gz', 'control.json', 'idle.json')}
        if idle_hash:
            hashes[str(paths['idle.json'])] = idle_hash
        paths['ready.json.gz'].write_bytes(gzip.compress(json.dumps(
            {'results': [capital], 'input_sha256': hashes, 'source_sha256': {}}).encode()))

    def run():
        monkeypatch.setattr(sys, 'argv', ['x', '--readiness', str(paths['ready.json.gz']),
            '--history', str(paths['history.jsonl.gz']), '--control', str(paths['control.json']),
            '--idle', str(paths['idle.json']), '--snapshot', str(tmp_path / 'snap.json.gz'),
            '--output', str(tmp_path / 'out.json.gz'), '--markdown', str(tmp_path / 'out.md')])
        split_step.main()

    write_ready()
    run()
    out = json.loads(gzip.decompress((tmp_path / 'out.json.gz').read_bytes()))
    row = out['results'][0]['allocations'][0]
    assert row['status'] == 'calculable_under_assumption' and D(row['cost_of_funds']) == D('.3')
    assert out['savings_split']['method'] == 'proportional_sky_savings'
    assert D(out['results'][0]['reconciliation']['global_borrowing_cost_usd']) == 2
    assert out['input_sha256'] == json.loads(gzip.decompress(paths['ready.json.gz'].read_bytes()))['input_sha256']
    assert 'S1' in (tmp_path / 'out.md').read_text()
    write_ready(idle_hash='0' * 64)
    with pytest.raises(SystemExit):
        run()


def reconciled(tmp_path):
    capital, control, idle = inputs()
    for row in control['sky_revenue_daily']:
        row.update(cum_debt='100', utilized='100')
    replay, outside = split_step.replay_funding(history(), START, END, tmp_path / 'f.json.gz', 'a' * 64)
    result = split_step.split(capital, history(), replay, control, idle)
    return result, control, split_step.reconcile(result, history(), replay, outside, control, idle)


def test_global_cost_reconciles_to_venue_costs_and_prime_level_lines(tmp_path):
    _, _, rec = reconciled(tmp_path)
    lines = {k: D(v) for k, v in rec['prime_level_usd'].items()}
    # 1% daily on 100 of debt: global cost 2. S1 is charged .3 on its Sky-funded principal.
    assert D(rec['global_borrowing_cost_usd']) == 2 and D(rec['venue_cost_subtotal_usd']) == D('.3')
    assert lines['saver_interest_financing'] == D('.05')  # 5 of Savings interest refinanced by Sky on day 2
    assert lines['debt_outside_capital_history'] == D('1.45')  # debt the capital history does not hold
    assert lines['deduction_difference'] == D('.2')  # day 2's idle deduction on S1 not deducted globally
    assert D(rec['venue_cost_subtotal_usd']) + sum(lines.values()) == 2
    assert D(rec['excess_deduction_credits_usd']) == D('.2')
    assert rec['largest_untraced_outflows'] == []


def test_reconciliation_survives_resume_and_rejects_a_broken_bridge(tmp_path):
    first = reconciled(tmp_path)[2]
    assert reconciled(tmp_path)[2] == first  # from the saved snapshots
    capital, control, idle = inputs()
    for row in control['sky_revenue_daily']:
        row.update(cum_debt='100', utilized='100')
    replay, outside = split_step.replay_funding(history(), START, END, tmp_path / 'f.json.gz', 'a' * 64)
    outside[DAYS[1]] = {}
    with pytest.raises(ValueError, match='outside allocations'):
        split_step.reconcile(split_step.split(capital, history(), replay, control, idle),
                             history(), replay, outside, control, idle)


def test_independent_check_enforces_the_reconciliation_and_the_untraced_threshold(tmp_path):
    import verify_allocation_preview as check
    _, control, rec = reconciled(tmp_path)
    assert check._reconciliation_problems(rec, D('.3'), control) == []
    broken = dict(rec, prime_level_usd=dict(rec['prime_level_usd'], rounding='1'))
    assert any('prime-level lines' in p for p in check._reconciliation_problems(broken, D('.3'), control))
    assert any('venue subtotal' in p for p in check._reconciliation_problems(rec, D('.4'), control))
    big = dict(rec, largest_untraced_outflows=[{'account': 'unallocated:x', 'cost_usd': '1000000'}])
    assert any('review before publication' in p for p in check._reconciliation_problems(big, D('.3'), control))
    small = dict(rec, largest_untraced_outflows=[{'account': 'unallocated:x', 'cost_usd': '999999.99'}])
    assert check._reconciliation_problems(small, D('.3'), control) == []


def test_reconciliation_names_an_unclosed_stock_bridge_and_negative_utilization(tmp_path):
    capital, control, idle = inputs()
    for row in control['sky_revenue_daily']:
        row.update(cum_debt='100', utilized='100')
    replay, outside = split_step.replay_funding(history(), START, END, tmp_path / 'f.json.gz', 'a' * 64)
    result = split_step.split(capital, history(), replay, control, idle)
    (sky,) = [s for s in replay.daily_funding_bridge[END]['sources'] if s['kind'] == 'sky']
    sky['principal_not_in_accounts'] = D(10)
    with pytest.raises(ValueError, match='not held by any account'):
        split_step.reconcile(result, history(), replay, outside, control, idle)
    sky['principal_not_in_accounts'] = D(0)
    control['sky_revenue_daily'][1].update(utilized='-1', base_apr='0.0365')
    with pytest.raises(ValueError, match='negative utilized'):
        split_step.reconcile(result, history(), replay, outside, control, idle)


def test_document_carries_the_reconciliation_and_spark_requires_it(tmp_path):
    import verify_allocation_preview as check
    august = [f'2026-08-{d:02d}' for d in range(1, 32)]
    capital, control, idle = inputs(august)
    result = split_step.split(capital, history(), replay(date(2026, 8, 31)), control, idle)
    result['reconciliation'] = {'status': 'known_limitations_not_distributed'}
    ready = {'results': [result]}
    document = build_documents(ready, build_yields(ready, {'spark': control}), source_hashes={'x': '0' * 64})[0]
    assert document['reconciliation'] == result['reconciliation']
    control['results'] = {'sky_revenue': '0'}
    late = dict(document, month='2026-10')
    late.pop('reconciliation')
    assert any('must reconcile' in p for p in check.verify(late, control)['problems'])

    august_doc = {k: v for k, v in document.items() if k != 'reconciliation'}
    control['reporting_only_breakdown'] = [{'venue_id': 'S63'}]
    assert check.verify(august_doc, control)['control_venues_without_row'] == ['S63']
    with_s63 = dict(august_doc, allocations=[*august_doc['allocations'], {**august_doc['allocations'][0], 'venue_id': 'S63'}])
    assert check.verify(with_s63, control)['control_venues_without_row'] == []


def test_replay_sources_are_repository_relative():
    assert all(not p.startswith('/') for p in split_step.replay_sources())


@pytest.mark.parametrize('bad_cost', ['0', '10'])
def test_deductions_cannot_absorb_wrong_venue_cost(tmp_path, bad_cost):
    capital, control, idle = inputs()
    for day in control['sky_revenue_daily']:
        day.update(cum_debt='100', utilized='100')
    replay, outside = split_step.replay_funding(history(), START, END, tmp_path / 'f.json.gz', 'a' * 64)
    result = split_step.split(capital, history(), replay, control, idle)
    result['allocations'][0]['cost_of_funds'] = bad_cost
    with pytest.raises(ValueError, match='S1: venue cost differs'):
        split_step.reconcile(result, history(), replay, outside, control, idle)


def test_daily_deductions_and_spread_bridge(tmp_path):
    import verify_allocation_preview as check

    capital, control, idle = inputs()
    for day in control['sky_revenue_daily']:
        day.update(cum_debt='100', utilized='100')
    control['sde_daily_breakdown'] = [{'venue_id': 'S1', 'daily': [
        {'block_date': d, 'cum_value': '10'} for d in DAYS]}]
    control['results'] = {'sky_revenue': '1.95', 'sde_revenue': '.05', 'susds_spread_reimbursement': '.1'}
    replay, outside = split_step.replay_funding(history(), START, END, tmp_path / 'f.json.gz', 'a' * 64)
    result = split_step.split(capital, history(), replay, control, idle)
    rec = split_step.reconcile(result, history(), replay, outside, control, idle)
    # Day 1 is funded entirely by Savings. Only day 2's $20 idle and $10 SDE apply.
    assert D(rec['venue_deductions_usd']) == D('.3')
    assert D(rec['global_borrowing_cost_usd']) == 2
    assert D(rec['net_borrowing_cost_usd']) == D('1.9')
    assert not check._reconciliation_problems(rec, D('.2'), control)
    changed = dict(rec, susds_spread_reimbursement_usd='0')
    assert any('reimbursement' in p for p in check._reconciliation_problems(changed, D('.2'), control))
    altered = dict(rec, venue_cost_subtotal_usd='0', prime_level_usd=dict(
        rec['prime_level_usd'], deduction_difference='.5'))
    assert any('capped deductions' in p for p in check._reconciliation_problems(altered, D(0), control))
    control['results']['susds_spread_reimbursement'] = '.2'
    with pytest.raises(ValueError, match='reimbursement'):
        split_step.reconcile(result, history(), replay, outside, control, idle)
