"""Automated monthly yields: close precondition, verification gate, atomic store."""
import hashlib
import importlib.util
import json
import shutil
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


job = script('allocation_yields_job')
REC = ROOT / 'reconciliation'


def test_months_cover_completed_months_only():
    assert job.months('2026-10', date(2026, 11, 24)) == ['2026-10']
    assert job.months('2026-11', date(2026, 11, 30)) == []
    assert job.months('2026-11', date(2027, 2, 1)) == ['2026-11', '2026-12', '2027-01']
    assert job.month_end('2026-12') == date(2026, 12, 31)
    assert job.month_end('2026-02') == date(2026, 2, 28)


def test_close_control_requires_the_committed_finalization(tmp_path):
    assert job.close_control(ROOT, 'obex', '2026-10')[0] == ROOT / job.CONTROLS / 'obex/2026-10/provenance.json'
    assert job.close_control(ROOT, 'obex', '2031-01') == (None, 'waiting_for_close')
    # A control that differs from the committed close is an error, not a wait.
    control = tmp_path / job.CONTROLS / 'obex/2026-10/provenance.json'
    control.parent.mkdir(parents=True)
    control.write_text('{}')
    (tmp_path / 'reconciliation/2026-10').mkdir(parents=True)
    shutil.copy(REC / '2026-10/finalization.json', tmp_path / 'reconciliation/2026-10/finalization.json')
    with pytest.raises(ValueError, match='does not match the committed close'):
        job.close_control(tmp_path, 'obex', '2026-10')
    # Finalized without this prime's provenance -> still waiting.
    assert job.close_control(tmp_path, 'nobody', '2026-10') == (None, 'waiting_for_close')


def october_obex_pipeline(tamper=None):
    """Stand-in for the capture/report steps: the committed October artifacts."""
    def pipeline(root, prime, month, control, work):
        (work / 'inputs').mkdir(parents=True, exist_ok=True)
        for name in ('history.jsonl.gz', 'idle_deductions.json', 'pins.json'):
            shutil.copy(REC / 'monthly-allocation-inputs/obex/2026-10' / name, work / 'inputs' / name)
        shutil.copy(REC / 'allocation_capital_readiness_obex_2026_10.json.gz', work / 'readiness.json.gz')
        yields = json.loads((REC / 'allocation_yields_obex_2026_10.json').read_text())
        if tamper:
            tamper(yields)
        (work / 'yields.json').write_text(json.dumps(yields))
        for name in ('readiness.md', 'yields.md'):
            (work / name).write_text('report\n')
        documents = job._publisher(root).prepare(work / 'readiness.json.gz', work / 'yields.json')
        (work / 'preview.json').write_text(json.dumps(documents, indent=2) + '\n')
    return pipeline


class FakeConn:
    def __init__(self, log):
        self.log = log

    @contextmanager
    def transaction(self):
        self.log.append('begin')
        yield
        self.log.append('commit')

    def execute(self, sql, params=None):
        self.log.append((' '.join(sql.split())[:40], params))


def run(tmp_path, *, published=None, pipeline=None, check=False):
    log = []

    @contextmanager
    def connect():
        yield FakeConn(log)

    report = job.process(ROOT, 'obex', '2026-10', tmp_path, connect=connect, code_version='abc',
                         check_published=check, pipeline=pipeline or october_obex_pipeline(),
                         read=lambda conn, prime, month: published)
    return report, log


def test_publishes_verified_document_and_artifacts_in_one_transaction(tmp_path):
    report, log = run(tmp_path)
    assert report['status'] == 'published' and report['rows'] == 1
    inserts = [entry for entry in log if isinstance(entry, tuple) and entry[0].startswith('INSERT INTO allocation')]
    assert inserts[0][0].startswith('INSERT INTO allocation_monthly_results')
    artifacts = {params[1]: params for _, params in inserts[1:]}
    assert set(artifacts) == set(job.ARTIFACTS)
    history = (REC / 'monthly-allocation-inputs/obex/2026-10/history.jsonl.gz').read_bytes()
    assert artifacts['inputs/history.jsonl.gz'][2] == hashlib.sha256(history).hexdigest()
    assert all(p[0] == report['revision_id'] and p[5] == 'abc' for p in artifacts.values())
    assert log[0] == 'begin' and log[-1] == 'commit'
    assert not (tmp_path / 'obex/2026-10').exists()  # work dir removed only after the store


def test_already_published_or_unclosed_months_do_nothing(tmp_path):
    def never(*args):
        raise AssertionError('pipeline must not run')

    report, _ = run(tmp_path, published={'revision_id': 'r1'}, pipeline=never)
    assert report == {'prime': 'obex', 'month': '2026-10', 'status': 'already_published', 'revision_id': 'r1'}

    @contextmanager
    def connect():
        yield None

    report = job.process(ROOT, 'obex', '2031-01', tmp_path, connect=connect, code_version='abc',
                         pipeline=never, read=lambda *a: None)
    assert report['status'] == 'waiting_for_close'


def test_spark_waits_for_savings_audit_instead_of_capturing(tmp_path):
    def never(*args):
        raise AssertionError('pipeline must not run')

    @contextmanager
    def connect():
        yield None

    report = job.process(ROOT, 'spark', '2026-11', tmp_path, connect=connect, code_version='abc',
                         pipeline=never, read=lambda *a: None)
    assert report == {'prime': 'spark', 'month': '2026-11', 'status': 'waiting_for_savings_audit'}
    assert not (tmp_path / 'spark').exists()
    # A published Spark month is still reported as such.
    report = job.process(ROOT, 'spark', '2026-09', tmp_path, connect=connect, code_version='abc',
                         pipeline=never, read=lambda *a: {'revision_id': 'r9'})
    assert report['status'] == 'already_published'


def test_failed_independent_check_blocks_publication(tmp_path):
    work = tmp_path / 'work'
    work.mkdir()
    october_obex_pipeline()(ROOT, 'obex', '2026-10', None, work)
    control = json.loads((ROOT / job.CONTROLS / 'obex/2026-10/provenance.json').read_text())
    job.checked_document(ROOT, 'obex', '2026-10', ROOT / job.CONTROLS / 'obex/2026-10/provenance.json', work)

    bad_revenue = json.loads(json.dumps(control))
    bad_revenue['venue_breakdown'][0]['actual_revenue'] = '1'
    extra_venue = json.loads(json.dumps(control))
    extra_venue['venue_breakdown'].append({**control['venue_breakdown'][0], 'venue_id': 'V99'})
    for case, tampered in (('gross', bad_revenue), ('V99', extra_venue)):
        path = tmp_path / f'{case}.json'
        path.write_text(json.dumps(tampered))
        with pytest.raises(ValueError, match='independent verification failed') as err:
            job.checked_document(ROOT, 'obex', '2026-10', path, work)
        assert case in str(err.value)


def test_unreproducible_preview_is_rejected(tmp_path):
    work = tmp_path / 'work'
    work.mkdir()
    october_obex_pipeline()(ROOT, 'obex', '2026-10', None, work)
    (work / 'preview.json').write_text('[]\n')
    with pytest.raises(ValueError, match='not reproducible'):
        job.checked_document(ROOT, 'obex', '2026-10', ROOT / job.CONTROLS / 'obex/2026-10/provenance.json', work)


def test_check_published_compares_rows_and_never_writes(tmp_path):
    pipeline = october_obex_pipeline()
    probe = tmp_path / 'probe'
    probe.mkdir()
    pipeline(ROOT, 'obex', '2026-10', None, probe)
    published = json.loads((probe / 'preview.json').read_text())[0]
    report, log = run(tmp_path / 'same', published=published, check=True)
    assert report['status'] == 'matches_published' and log == []
    changed = json.loads(json.dumps(published))
    changed['allocations'][0]['net_apy'] = '0'
    report, _ = run(tmp_path / 'diff', published=changed, check=True)
    assert report['status'] == 'differs' and report['venues_differing'] == [changed['allocations'][0]['venue_id']]


def test_work_directory_lifecycle(tmp_path):
    # Left behind by a run that died after publishing: removed once published.
    leftover = tmp_path / 'obex/2026-10/inputs'
    leftover.mkdir(parents=True)
    run(tmp_path, published={'revision_id': 'r1'}, pipeline=lambda *a: pytest.fail('must not run'))
    assert not (tmp_path / 'obex/2026-10').exists()

    # A capture made for a different (revised) close is discarded, not resumed.
    stale = tmp_path / 'obex/2026-10'
    (stale / 'inputs').mkdir(parents=True)
    (stale / 'control.sha256').write_text('0' * 64)
    (stale / 'inputs/pins.json').write_text('{"old": true}')
    seen = []

    def failing(root, prime, month, control, work):
        seen.append((work / 'inputs/pins.json').exists())
        raise RuntimeError('step capture failed')

    with pytest.raises(RuntimeError):
        run(tmp_path, pipeline=failing)
    assert seen == [False]
    # ...while a failed run for the same close keeps its checkpoints for the next run.
    (stale / 'inputs').mkdir()
    (stale / 'inputs/pins.json').write_text('{}')
    with pytest.raises(RuntimeError):
        run(tmp_path, pipeline=failing)
    assert seen == [False, True]

    # --check-published leaves nothing behind.
    report, _ = run(tmp_path / 'check', published=None, check=True)
    assert report['status'] == 'not_published' and not (tmp_path / 'check/obex/2026-10').exists()


def test_spark_dry_run_reports_without_publishing(tmp_path, monkeypatch):
    # Obex's committed October artifacts stand in for a Spark run.
    monkeypatch.setattr(job, 'SAVINGS_AUDIT_PENDING', frozenset({'obex'}))
    log = []

    @contextmanager
    def connect():
        yield FakeConn(log)

    def process(mode, pipeline):
        return job.process(ROOT, 'obex', '2026-10', tmp_path, connect=connect, code_version='abc',
                           pipeline=pipeline, read=lambda *a: None, spark_mode=mode)

    assert process('hold', None)['status'] == 'waiting_for_savings_audit'
    with pytest.raises(ValueError, match='YIELDS_SPARK_MODE'):
        process('publsh', None)
    report = process('dry_run', october_obex_pipeline())
    assert report['status'] == 'dry_run_passed' and report['rows'] == 1 and report['problems'] == []
    assert sum(report['cost_status'].values()) == 1
    assert (tmp_path / 'obex/2026-10/preview.json').exists()  # kept for inspection and resume
    assert not [e for e in log if isinstance(e, tuple) and 'INSERT' in e[0]] and 'begin' not in log

    # A failed independent check is reported, never raised or published.
    control = json.loads((ROOT / job.CONTROLS / 'obex/2026-10/provenance.json').read_text())
    control['venue_breakdown'][0]['actual_revenue'] = '1'
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps(control))
    report = job.dry_run_report(ROOT, 'obex', '2026-10', bad, tmp_path / 'obex/2026-10')
    assert report['status'] == 'dry_run_failed' and report['problems']
    assert 'begin' not in log


def test_spark_pipeline_attaches_the_savings_audit_before_readiness(tmp_path):
    steps = []
    work = tmp_path / 'spark/2026-10'
    inputs = work / 'inputs'
    control = ROOT / job.CONTROLS / 'spark/2026-10/provenance.json'
    pins = json.loads(control.read_text())['pin_blocks_eom']

    def run_step(name, args, *, root, attempts=1):
        steps.append((name, [str(a) for a in args]))
        if name == 'capture':
            inputs.mkdir(parents=True, exist_ok=True)
            (inputs / 'history.jsonl.gz').write_bytes(b'captured')
            (inputs / 'pins.json').write_text(json.dumps({
                'prime': 'spark', 'end': '2026-10-31', 'pins': pins,
                'history_sha256': hashlib.sha256(b'captured').hexdigest()}))
        if name == 'savings_audit':
            Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(args[-1]).write_text('{"audit": 1}')
        if name == 'savings_patch':
            Path(args[-1]).write_bytes(b'patched')

    job.pipeline(ROOT, 'spark', '2026-10', control, work, run_step=run_step)
    names = [n for n, _ in steps]
    assert names == ['capture', 'idle', 'savings_evidence', 'savings_audit', 'savings_patch',
                     'readiness', 'savings_split', 'yields', 'preview']
    args = dict(steps)
    assert str(job.CONTROLS / 'spark/2026-10/provenance.json') in args['savings_evidence']
    patched = work / 'savings_history/history.jsonl.gz'
    assert args['savings_patch'][-1] == str(patched)
    assert args['readiness'][args['readiness'].index('--history') + 1] == str(patched)
    # The split prices readiness's output on the same history; yields reads the split.
    split = args['savings_split']
    assert split[split.index('--readiness') + 1] == args['readiness'][args['readiness'].index('--output') + 1]
    assert split[split.index('--history') + 1] == str(patched)
    assert split[split.index('--output') + 1] == str(work / 'readiness.json.gz')
    assert split[split.index('--markdown') + 1] == str(work / 'readiness.md')
    assert args['yields'][args['yields'].index('--readiness') + 1] == str(work / 'readiness.json.gz')
    # Readiness accepts the patched history at the close pins, and only it.
    readiness = script('report_allocation_capital_readiness')
    manifest = json.loads((patched.parent / 'pins.json').read_text())
    readiness.validate_history_manifest(manifest, prime='spark', end=date(2026, 10, 31),
                                        control=json.loads(control.read_text()),
                                        history_sha256=hashlib.sha256(b'patched').hexdigest())
    assert manifest['derived_from']['history_sha256'] == hashlib.sha256(b'captured').hexdigest()

    # A capture whose manifest does not bind it is not laundered through the patch.
    (inputs / 'history.jsonl.gz').write_bytes(b'stale')
    with pytest.raises(ValueError, match='capture manifest'):
        job.derive_manifest(inputs, patched, work / 'savings/audit.json')

    steps.clear()
    job.pipeline(ROOT, 'obex', '2026-10', ROOT / job.CONTROLS / 'obex/2026-10/provenance.json',
                 tmp_path / 'obex', run_step=lambda name, args, **kw: steps.append((name, args)))
    assert [n for n, _ in steps] == ['capture', 'idle', 'readiness', 'yields', 'preview']


def test_dry_run_never_reports_a_previous_verification(tmp_path, monkeypatch):
    work = tmp_path / 'obex/2026-10'
    work.mkdir(parents=True)
    october_obex_pipeline()(ROOT, 'obex', '2026-10', None, work)
    (work / 'verification.json').write_text(json.dumps({'problems': [], 'control_venues_without_row': []}))
    (work / 'preview.json').write_text('[]\n')  # no longer reproducible
    with pytest.raises(ValueError, match='not reproducible'):
        job.dry_run_report(ROOT, 'obex', '2026-10', ROOT / job.CONTROLS / 'obex/2026-10/provenance.json', work)


def test_spark_publication_stores_its_savings_and_funding_artifacts():
    assert job.artifacts('obex') == job.ARTIFACTS
    spark = set(job.artifacts('spark')) - set(job.ARTIFACTS)
    assert {'savings/audit.json', 'savings_history/history.jsonl.gz', 'savings/funding-snapshot.json.gz',
            'readiness.capital.json.gz'} <= spark


def test_spark_publishes_only_in_publish_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(job, 'SAVINGS_AUDIT_PENDING', frozenset({'obex'}))
    log = []

    @contextmanager
    def connect():
        yield FakeConn(log)

    report = job.process(ROOT, 'obex', '2026-10', tmp_path, connect=connect, code_version='abc',
                         pipeline=october_obex_pipeline(), read=lambda *a: None, spark_mode='publish')
    assert report['status'] == 'published' and 'begin' in log
    monkeypatch.delenv('YIELDS_SPARK_MODE', raising=False)
    report = job.process(ROOT, 'obex', '2026-10', tmp_path, connect=connect, code_version='abc',
                         pipeline=october_obex_pipeline(), read=lambda *a: None)
    assert report['status'] == 'waiting_for_savings_audit'  # the default still holds


def test_acceptance_is_bound_to_the_control_the_publication_used(tmp_path):
    @contextmanager
    def connect():
        yield None

    def never(*args):
        raise AssertionError('pipeline must not run')

    with pytest.raises(ValueError, match='no published'):
        job.acceptance(ROOT, '2026-09', tmp_path, connect=connect, code_version='abc', pipeline=never,
                       read=lambda *a: None)
    with pytest.raises(ValueError, match='not the one its publication used'):
        job.acceptance(ROOT, '2026-09', tmp_path, connect=connect, code_version='abc', pipeline=never,
                       read=lambda *a: {'revision_id': 'r', 'source_hashes': {'control': '0' * 64}})


def test_cost_comparison_with_the_published_month():
    def doc(costs, rec):
        return {'allocations': [{'venue_id': v, 'borrowing_cost_usd': c,
                                 'borrowing_cost_status': 'calculable_under_assumption'} for v, c in costs.items()],
                'reconciliation': rec}
    published = doc({'S1': '1000', 'S2': '100', 'S3': None, 'S4': '5'},
                    {'global_borrowing_cost_usd': '2000', 'venue_cost_subtotal_usd': '1105',
                     'separate_financing_costs': {'msc': '10', 'vat_accrual': '5', 'savings_interest_basis': '3'}})
    new = doc({'S1': '1000.9', 'S2': '150', 'S3': None, 'S5': '1'},
              {'global_borrowing_cost_usd': '2000', 'venue_cost_subtotal_usd': '1151.9',
               'prime_level_usd': {'saver_interest_financing': '3', 'debt_outside_capital_history': '15'}})
    c = job.compare_costs(published, new)
    assert (c['venues_compared'], c['within_tolerance']) == (3, 2)  # S1 within $1, S3 both unpriced
    assert [d['venue'] for d in c['differences']] == ['S2'] and c['differences'][0]['delta'] == '50'
    assert (c['only_published'], c['only_recomputed']) == (['S4'], ['S5'])
    assert c['reconciliation']['debt_outside_capital_history_vs_msc_and_vat'] == ['15', '15']
    assert c['reconciliation']['saver_interest_financing'] == ['3', '3']


def test_an_unpriced_venue_whose_status_changed_is_a_difference():
    def doc(status):
        return {'allocations': [{'venue_id': 'S9', 'borrowing_cost_usd': None, 'borrowing_cost_status': status}]}
    assert job.compare_costs(doc('missing_capital_history'), doc('missing_capital_history'))['within_tolerance'] == 1
    changed = job.compare_costs(doc('missing_capital_history'), doc('capital_measurement_gap'))
    assert changed['within_tolerance'] == 0 and changed['differences'][0]['venue'] == 'S9'


@pytest.mark.parametrize('dry_status,accept_status,failed', [
    ('dry_run_failed', 'acceptance_matches', True),
    ('dry_run_passed', 'acceptance_differs', True),
    ('dry_run_passed', 'acceptance_matches', False),
])
def test_job_exit_after_all_reports(monkeypatch, tmp_path, capsys, dry_status, accept_status, failed):
    from contextlib import nullcontext
    from types import SimpleNamespace

    monkeypatch.setattr('dotenv.load_dotenv', lambda: None)
    monkeypatch.setattr('settle.revenue.store.capture_versions', lambda: SimpleNamespace(code='abc'))
    monkeypatch.setattr('settle.revenue.worker.deadline', lambda seconds: nullcontext())
    monkeypatch.setattr(job, 'single_instance', lambda connect: nullcontext(True))
    monkeypatch.setenv('SETTLE_REQUIRE_POSTGRES', '1')
    monkeypatch.setenv('YIELDS_SPARK_ACCEPTANCE', '2026-09')
    monkeypatch.setattr('sys.argv', ['job', '--prime', 'spark', '--month', '2026-10',
                                     '--month', '2026-11', '--work-dir', str(tmp_path)])
    monkeypatch.setattr(job, 'process', lambda root, prime, month, *args, **kw: {
        'month': month, 'status': dry_status if month == '2026-10' else 'dry_run_passed', 'problems': []})
    monkeypatch.setattr(job, 'acceptance', lambda root, month, *args, **kw: {
        'month': month, 'status': accept_status})
    if failed:
        with pytest.raises(SystemExit) as exc:
            job.main()
        assert exc.value.code == 1
    else:
        job.main()
    reports = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r['month'] for r in reports] == ['2026-10', '2026-11', '2026-09']
