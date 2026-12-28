"""Read-only October arithmetic replay; never substitutes for asset controls.

Replays the production daily borrowing and prime mint/send formulas from the
hash-bound retained reports. This is not a fresh positions extraction, a full
portfolio attestation, or a canonical report writer. No network is permitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import subprocess
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import openpyxl
import pandas as pd
import yaml

from settle.compute import sky_total_accrual
from settle.compute.sky_revenue import compute_sky_revenue_daily
from settle.domain import Chain, Month, Period
from settle.domain.config import load_prime_by_id
from settle.domain.sky_tokens import USDS_BY_CHAIN
from settle.extract.hypersync import LogRow
from settle.normalize.usds_bridge_transit import collect_transfers, daily_exposure
from settle.revenue.monthly import _reference_history

ROOT = Path(__file__).resolve().parents[1]
OLD_HEAD = '6820525e1ae34ca8460ac3a0dfc5f4cc68c80ae9'
SEAL_SHA256 = 'af8d972a4d772b80b422ba2f31c776d601db0015788d5d083666b7aa70d60f80'
MONTH = Month(2026, 10)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_source_seal():
    path = ROOT / 'reconciliation/2026-10/retained-source-seal.json'
    check(digest(path) == SEAL_SHA256, 'Original source seal changed')
    seal = json.loads(path.read_text())
    check(seal['schema'] == 1 and seal['source_commit'] == OLD_HEAD, 'Wrong source seal identity')
    return seal


def changed_production_paths(seal):
    # HEAD's tree exists even in a depth-one checkout. Historical commits may
    # have been rebased away; their immutable blob IDs are retained explicitly.
    raw = subprocess.check_output(['git', 'ls-tree', '-r', '-z', 'HEAD', '--',
                                   'src/settle', 'config'], cwd=ROOT)
    current = {}
    for entry in raw.split(b'\0'):
        if entry:
            metadata, path = entry.split(b'\t', 1)
            current[path.decode()] = metadata.decode().split()[2]
    original = seal['production_blob_ids']
    return sorted(path for path in original.keys() | current.keys()
                  if original.get(path) != current.get(path))


def optional_git_ref(ref):
    try:
        return subprocess.check_output(['git', 'rev-parse', '--verify', ref], cwd=ROOT,
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except subprocess.CalledProcessError:
        return None


def replay(wallet_inputs=None):
    seal = load_source_seal()
    changed = changed_production_paths(seal)
    allowed = {'src/settle/compute/allocation_cost_rows.py', 'src/settle/load/writer.py',
               'src/settle/normalize/sources/rpc_block_resolver.py',
               # PR283 adds presentation-only accrued yields; monthly compute
               # does not import this module or substitute accrued issuer income.
               'src/settle/revenue/allocation_incentives.py', 'config/sky_total.yaml',
               # PR284 exposes reporting API values; no MSC formula imports it.
               'src/settle/api/allocations.py'}
    # Treasury-only changes do not enter prime revenue/borrowing formulas.
    # Accept only the exact sources used in the independently replayed TMF close.
    # MSC #15 adds November's allocation_modification (Atlas A.2.3.1.5); the
    # October TMF regenerates byte-identical under these sources.
    treasury_sources = {'config/tmf.yaml': '2196e15fc6cbecca8e0ec47b51e6583a082873ab9f1ccfade08bd9b3408170f4', 'src/settle/compute/tmf.py': 'a36e37265a8529bd1d3f8013d5b96aa642a876e82117b2437616bdb05237ab10'}
    for path, sha in treasury_sources.items():
        if path in changed:
            check(digest(ROOT / path) == sha, 'Unreviewed treasury source change: ' + path)
            allowed.add(path)
    # PR285 only projects reporting statements and serves an expense snapshot.
    # None of these inputs enters October settlement computation. Bind the exact
    # reviewed files instead of broadly exempting future revenue-module changes.
    reporting_sources = {
        'src/settle/api/financial.py': '5a510e1df807a79fd2cc5379a1dfb4dca0b4badaac66c6583deb0c614b1208bb',
        'src/settle/api/allocations.py': 'd9b801eb16ab055fb53153c1fe7e53150bef7234614d91157ef0575c61c56188',
        'src/settle/revenue/margins.py': 'bd7b75f103839a5ba5d2e478a9562960112e0b98b744548e606a6d51f6879420',
        'src/settle/revenue/reporting_expenses.py': '8c31e4e67e4ab5a97edf40740a373e93bd1bd5ea24283d151ade13270807b56f',
        'src/settle/revenue/spark_expenses_2026.v1.json': 'cd770dc9a6b3065ea60bbdc10fa13b374c80c7038bba2b899d24f7a3610160a6',
        'src/settle/revenue/margin_balances.py': '2f751a909f1ef820e498516d4d335cf28c4726399f1b1f24e95767a5ada1771c',
        'src/settle/revenue/margin_balance_job.py': '3d860f42419379752786c23e75fac88558bc3f570fd7186b91b7cff9cbfd6c2f',
    }
    # PR288 adds closing-only entity inventory/consolidation; no MSC inputs change.
    reporting_sources.update({
        'src/settle/revenue/spark_anchorage_principal.v1.json': 'e582bba1d7e43848b417c40d0b85737b77b67ae9b08d760c89e64965d21ff6ef',
        'src/settle/revenue/anchorage_principal.py': 'b460138b9bc24f33bf54dea6c9418e0b1f530811d2afd21c22fa36d18a62fb37',
        'src/settle/revenue/balance_sheet.py': '94e07972ae57913d081092ece378d0beb4495fea75fbef964e004f0d9ed6ac99',
        'src/settle/revenue/balance_sheet_sources.py': '80d4c5e8bd772a411f95b96d45be79ed90611ba405a4e9845fc73f64fcf5fb86',
        'src/settle/revenue/balance_sheet_controls.py': 'c65b11e7563d0eb769e345d8a144004d813d2552c7b57340d696074429591c7f',
        'src/settle/revenue/balance_sheet_job.py': 'e25396e9ca2da46811aa04920da1b99fea91d9a6addd2ea44457d5d4f114fda6',
        'src/settle/revenue/balance_sheet_store.py': 'a3ce1d2729ed7e475666010947bf06c0501aad23f3008c10baa608f1f6681ae2',
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': 'faeb167ff5005593d4a30c79f641b7803a9d393827a6ff21b8f3d699863e31e1',
    })
    # Human-readable Anchorage receipt attribution only; retained MSC inputs unchanged.
    reporting_sources['src/settle/load/loan_income_display.py'] = '7f43c1dc88a75541ef71a6ac18ac8a9cdaef266f0401c673c3ec1bce8f06c24c'
    # MSC #15 renders a pending DR as TBD; presentation only, no formula change.
    # MSC #15 also lists operator-recorded capital exceptions; presentation only.
    reporting_sources['src/settle/load/summary.py'] = 'a10183a83e961669e6f3c9b9ced40a2125ee2f099e990e4446fd25f9d5ab83d1'
    # Capital exceptions (Grove E42 Nov 2026) are display records: no MSC formula
    # reads them. The E42 notional step is November-dated and notional is
    # display-only, so the October replay is unchanged.
    reporting_sources['config/capital_exceptions.yaml'] = 'b9aed8aa833277d02dd534f4731b855f7d784f6547e264af86905d2c3d2f666d'
    reporting_sources['src/settle/load/capital_exceptions.py'] = '1eb1c0f214a456a3d6c8c830a587b41e821897ee5917e9ae56c2f8e714c8b2e9'
    reporting_sources['config/grove.yaml'] = '01fd516cd138a5067eb716cb7ec0e42b589ff2cc8b81f125f6d977cea7e17a6f'
    # PR291 stops synthesizing Grove's tracing-only E12_PAU capital account when
    # configured venue E44 already holds that Diamond PAU NFT. The module is only
    # reached through compute_monthly_pnl(include_allocation_financing=True),
    # which no settlement, daily worker or API path enables; MSC revenue and
    # borrowing formulas do not import it. Bind the exact reviewed file.
    reporting_sources['src/settle/normalize/allocation_capital.py'] = '4d027543ab38915bb38b27037cc8e0feda3938fd73435081ef5ee33935f37073'
    # Operational driver that re-runs the unchanged daily worker one cutoff at a
    # time for stale observations; no settlement computation imports it.
    reporting_sources['src/settle/revenue/replay.py'] = '0f113a224f1dbc94fdb022c8101d2cc87f5b2c2e29f6cca58b41dcad3dd0e2fa'
    # PR297 monitoring is called only by HTTP and the operational daily entrypoint.
    # It reads published revenue and writes separate monitoring tables; no monthly
    # revenue/borrowing formula imports it. Bind exact files, not a package exemption.
    reporting_sources.update({
        'src/settle/api/app.py': '45feea3e36984764a0dd27c012630e3d1fdb1ecb274be7b29d082eb0515e7d50',
        'src/settle/api/monitoring.py': 'b3c66e6c3bf2de87b1a9fc1d1985ff6936e4971b59a9aedd33535a9d2fdf257f',
        'src/settle/revenue/worker.py': '97e645fa612d916cc8cee1f9aa14e008fb1972369c304f682a3b44a7eabc9e8c',
        'src/settle/monitoring/__init__.py': 'fc520dc2c539cc68fda4b4868ba74294b99f817480ce0ff40f63c550bfe677a9',
        'src/settle/monitoring/checks.py': 'cd6c9b15dc34d4a87497234418e7258a14dfaa0d3a5ee474d448c4345d83b60d',
        'src/settle/monitoring/collect.py': 'f103f2457270dd064915a26d0afc00fd9ea640beba0bc42cfc19ff754dd3888c',
        'src/settle/monitoring/store.py': '70567bfaa71050873328486f1df2aafe935b15eba7c424d1df29da76a652de66',
        'src/settle/monitoring/worker.py': 'b6774bed115c5d1a628b89800b25bcd3fbfbeca4df36a2f8800a44692d7756af',
    })
    # Closing accounting only; no MSC formula dependency.
    reporting_sources['src/settle/revenue/balance_sheet_accounting.py'] = '79a54e6a04b1f731ae97955d01d10c6d8e19a0ba16bbac8e56a5227b0bd59dc9'
    # Receipt-backed genesis equity only; not imported by MSC calculations.
    reporting_sources['src/settle/revenue/spark_genesis_capital.py'] = '5582058b1ead2c09c5231f1b9f84e2ee319eedd9dc200ce21822c0898bf3d245'
    # Gross closing obligations and read-only cash registries; no MSC formula changes.
    reporting_sources['src/settle/revenue/msc_gross_ledger.py'] = 'bf2f780bce9a7eb9483c0a989e8b33c055fd224cff67a14192880b382499c1ea'
    reporting_sources['src/settle/revenue/spark_msc_gross.v1.json'] = '7d07cd0a00bd2796657f4d0504ad9ff25ba430a2c8ba6a1c8b7f882340255bb3'
    reporting_sources['src/settle/revenue/spark_cash_gap_tokens.v1.json'] = 'fc03fb218d7d0ae16f692ba184f1a21d78939acc15daad3c3584852469d35d60'
    # PR298: reviewed reporting-only changes and metadata-read memoization.
    # S68 remains settlement-disabled; published MSC inputs and outputs are unchanged.
    reporting_sources.update({
        'config/spark.yaml': 'a8532cac8db419336461d577d16e172805eadc4dbbec70670d6916434e9668c1',
        'src/settle/normalize/allocation_bridges.py': 'ce458c98f3931a75e9daef70f148df85852d61a040626df8839af591f207ca8c',
        'src/settle/revenue/balance_sheet.py': '04681aa61c45d18681eea209c4f86a9f5d4e1ce530feacbfa182346e9886840b',
        'src/settle/revenue/balance_sheet_sources.py': 'c0f42d59e0c8283d71a54f85a8e9256d2bc62dc7ad9bbef220f14ac880fee807',
        'src/settle/revenue/balance_sheet_store.py': 'adb3dd0a78f6fe551157ff374b96a4e08497714be88a95774e23f909fe735b74',
        'src/settle/revenue/cash_flow/build.py': 'f6b6c3ef9feeed13aea5c94ccae0f60e4b15a9765748fe2938b91515f87dcb9c',
        'src/settle/revenue/cash_flow/project.py': '75f275d485ebaf477d950c056cd1fe144ba9033250937ed535bbd426501c52e5',
        'src/settle/revenue/cash_flow/receivable.py': 'cace1005e92bbdd2742c0eed1bdbd6065033b69a29d31062b8b7af0417efd237',
        'src/settle/revenue/cash_flow/reviewed.py': 'd4f882e45773824457083cf4d32ac8fd4d84828f81fa16fb0d787bbd555ccd7f',
        'src/settle/revenue/cash_flow/spark.json': '2798600b3430a680d95abdffd08fb9b613ef8a6f2e8afae698000845e6f92467',
        'src/settle/revenue/financial_issuers.py': 'e8a644ed2e2ff325bbc3a11f79f4a6a32bca09ebaa1b2cdac0d9127f4732dd7f',
        'src/settle/revenue/financial_spark.py': '9b4b02fa0df5e37cbd5d71c367381c93a559838b89ce5bcb10f31f5855118489',
        'src/settle/revenue/financial_spark_review.py': '406978bfea0b5f59fa30a1011aa54d6344d23bfea026f0887a879a253225b1fe',
        'src/settle/revenue/msc_gross_ledger.py': '88132f2003fd1cf40128320e3fffeae706b9e1fb117aaf7f290298fa37681349',
        'src/settle/revenue/reporting_expenses.py': 'afe3738ca3a8ad2bf6772d85d1c1b890441c26be09db25e4d4d7e91758bd04c3',
        'src/settle/revenue/spark_bridge_stocks.py': '844fc4da8fbe636c52e52291e159fa81aa4cbe9cbd96fdf41eeb6ecc0e438d3f',
        'src/settle/revenue/spark_launch_liquidity.py': 'e853cb768e983e389e5d313a5253678ff6b89342672d9035b169b29b378a0ef4',
        'src/settle/revenue/spark_launch_liquidity.v1.json': '0ea1c12136aba628d09790fa402be67ed3b984b2cfad11e157acdb63cdc21319',
        'src/settle/revenue/spark_msc_gross.v2.json': '066aac19f8eb92144118d55fbd5aec6e32c9b8ab1f59a38c5db22b8592227c01',
        'src/settle/revenue/spark_opening_equity.py': '1aec4ff9ed4c1956f73b4ffd671722d8e081e0628df2693233f7bec7388275d0',
        'src/settle/revenue/spark_reporting_job.py': '114d34fc423e52eb5c1fc88256e91ca0d6c9863b45c2a0060d6d9321409a8060',
        'src/settle/revenue/spark_reporting_store.py': '61864cb637e20ec9b21a71c8906382821c9f35ee4b925b32c38efc5e37719eb4',
        'src/settle/revenue/statement_rollups.py': '3548192b8019f51c0db4abc238d88190382a539f1b510c8c0423eef111a9e307',
    })
    # TMF display attribution only: monthly calculation code and MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/api/app.py': '45feea3e36984764a0dd27c012630e3d1fdb1ecb274be7b29d082eb0515e7d50',
        # History display attribution: monthly TMF calculation and retained MSC outputs unchanged.
        'src/settle/compute/tmf_history.py': 'af4e9f73ca81a2ae95907e868746533b407851551d2ec6fe4da7aee14329bbba',
    })
    # PR299: Grove-only reporting changes. Retained MSC inputs/outputs stay unchanged.
    reporting_sources.update({
        'src/settle/api/app.py': '45feea3e36984764a0dd27c012630e3d1fdb1ecb274be7b29d082eb0515e7d50',
        'src/settle/api/balance_sheet.py': '031c7270829c84444224ab5127e412b51202c1b0e36bb21ea88ecce2d3279d88',
        'src/settle/api/cash_flow.py': 'c634c65d514a2bb8f60313f3d5d269b6126114a3e902ef830c3c08c5b0eb247a',
        'src/settle/api/entity.py': 'c779129cd4e271b10ed8d53b39ae653b2c0638003c13316dedef339285ab946d',
        'src/settle/api/financial.py': 'a76204bf303eee3cbae0b46416bca2bb1b412328a8dd32bd91ceffdc0b104da9',
        'src/settle/revenue/ACCOUNTING_RULES.md': '2f709ba0f9fbcadc8b26fd9731d0fcd1dddb6cf00fbbbb6f0d637214378464b5',
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': '2caad57bef147a35ef23064cc25fa34607d496b5d026e571313f629056c74e39',
        'src/settle/revenue/CASH_FLOW_STATEMENT_GUIDE.md': '6dfd0e54c80e8e253b86663bc69570b579d7f3d34c2c7a814f775d282fcca0c3',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': 'f70a3c410a8a27ffd804cde98d94623497c33e9615b51e72f891d2d81fda1795',
        'src/settle/revenue/cash_flow/collector.py': '0a898fa9555f96a6a972881f07bbf408106299c6cbba82d878c2c13ea87d1275',
        'src/settle/revenue/entity/README.md': '5896d404d51fef91a1514631c357a34a903e650ea667fc1a7a6b9cfaeacd7975',
        'src/settle/revenue/entity/__init__.py': '1f33f6e7a46afdab97e00491f395ce2506ed3c2156ddf2405d34be9d0a6eaf05',
        'src/settle/revenue/entity/build.py': '31c0052492071fb1153fe9d8912440a261701f784bf44a04e9aa0589c2640103',
        'src/settle/revenue/entity/config.py': '93ccf00358fb88d539252e241787087fc24ea09d2da0d9008da8735dd74f2b17',
        'src/settle/revenue/entity/grove-expenses-2026.v1.json': 'af1f089cde9e3fa1e1bc031e9d50ca3df5b8a7b866a81c183d6ecb11247bd5ae',
        'src/settle/revenue/entity/grove-payments.json': '02e50dd428c0418aa599ea0f5048cb1d991a012a5c443384b40ddf7c88efe4db',
        'src/settle/revenue/entity/grove.json': 'b49d90f2bef6913aacc28f0fdf072262fc1ebcf7f48f16b6423dfe826961c4b6',
        'src/settle/revenue/entity/job.py': 'cb027fddbf91509a6c2a56650a81fe9226bcd25173a966ce617fd2194a7b9a38',
        'src/settle/revenue/entity/project.py': '9fc3856c739e8670d7798c3895cd41bde00029244cc86e62969c8f3071911bcc',
        'src/settle/revenue/entity/stocks.py': '0504d6a867cf7edd21d44a18da72885f95e14166d35972b22994c46d7ae70135',
        'src/settle/revenue/entity/store.py': '6509071658b715f27756b423c5cb7dc44b01a0e4a04c8bd66da02306aef66860',
        'src/settle/revenue/reporting_expenses.py': '6153a0cadcb3b565d866a89c4fb952ff9d072a494fcfa629e12da7339cf968dd',
    })
    # Grove receipt classification, scoped reporting fee proofs and selection validation.
    reporting_sources.update({
        'src/settle/api/financial.py': 'a21d1f9755a4c9bc4c67d84921fc168f350d6edb917ac9f00e53a2c9640cd1f4',
        'src/settle/revenue/cash_flow/accuracy.py': '0bc544bae61a7ccc773d0292707f4f2ed5854138245016936991a9ab839a7e6d',
        'src/settle/revenue/cash_flow/fee_evidence.py': 'aa04a543a2e75776a8ee2311db3793922cf46a93951000cb6d54aa1dc32bf28c',
        'src/settle/revenue/entity/README.md': '5455585c77cc50b5c77055576bfb30b091a9a0a4ff4f2f552debd319326c110a',
        'src/settle/revenue/entity/build.py': 'fb4a48891c3effa083fd050158aff5946db5c52ad0219d41f767b06bca0a72d8',
        'src/settle/revenue/entity/capital.py': '04073755e12576ee12190bc5648d9405324f041c743a935e401af4193d0d4829',
        'src/settle/revenue/entity/grove-genesis-receipt.v1.json': 'dfdc45638b72681c125598c7406b3adecbaa46bb06974c1e8044bef9a237f17f',
        'src/settle/revenue/entity/grove-payments.json': 'e0f220f639d09403346dc7c5df1f67c04304fa9e454f53b4398c7909c2a1a92a',
        'src/settle/revenue/entity/grove.json': '9dbd5d8c2f6a5a05648bf19cb6492afad8234d53e56dfe894b8a2f4fa2b8364b',
        'src/settle/revenue/entity/job.py': 'a5a3b641b262fe44a21a58df8d769066b79547ba48fb97cc39e25fd3b57e73b5',
    })
    # Skybase reporting-only onboarding; existing MSC inputs and outputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/README.md': '56f9d4c662da42bea6ae8fa0e82cafe02fb60899c7507fdd9f88f1264ede7800',
        'src/settle/revenue/entity/build.py': '00364b6b8d9066704602f9ee61ff345dca5c7430af3e95dd1832897dc965d7f6',
        'src/settle/revenue/entity/config.py': 'eceacae6715e5c05b608ef5b5b5c852702b2e22e875b3d1f3a2a9b89167e0445',
        'src/settle/revenue/entity/demand.py': '23e676daf97f5357491eb034761151aaedc0b5ae919bf4b6325e150b2aa0c8d7',
        'src/settle/revenue/entity/job.py': 'eeb6fdaf08ea66b59b36308b4d31011e1e13995dc957045a751fcd31224f40b2',
        'src/settle/revenue/entity/project.py': 'e78ab1a1d9a2bee5f0815e8ee21be0deb00876e08997a71e4aa8363d8be0d3da',
        'src/settle/revenue/entity/skybase-expenses-2026.v1.json': '6776d6cdbeabf5b969e6ab4c1fd924764d9ccd8b9f3212a35c351e34885cf413',
        'src/settle/revenue/entity/skybase-genesis-receipt.v1.json': 'f954070db18328f99dc6eeb5ddf1afbcaaf2f725c1919bcf230292277c477ab2',
        'src/settle/revenue/entity/skybase-monthly-income-2026.v1.json': '45b18e33a41984e7113cffc1712924869533e841ae0a61f280395004e5226144',
        'src/settle/revenue/entity/skybase-payments.json': '560ae9dee4d7a6465af94c4b9eb4196f8493801ab08216ffd071458411e7fb53',
        'src/settle/revenue/entity/skybase.json': '764ba8f417c0ee7c671ff06f655afa9749c36b5d82756c1ee8ab1d1c7f5f7c88',
    })
    # Keel reporting-only onboarding; MSC inputs and outputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/README.md': '1d4915ae3022abafece358eb2a0c37696d8a69908270af471fe7d4c9364f1dfd',
        'src/settle/revenue/entity/build.py': 'b2bb41b8e1eab4c26064b0756fe9778cc367b3af2f9181a404fb698beea5d276',
        'src/settle/revenue/entity/config.py': '4308fdfb1082ce09260518f359efe67dc69987b2007e2a78e8c47ee68f441e9e',
        'src/settle/revenue/entity/demand.py': 'ee14609bdb62e02ed44f21cf77e6570b2120b8ac3d414b62b3a1f1be90ee5581',
        'src/settle/revenue/entity/keel-expenses-2026.v1.json': '0f3bc32ea461749a2895be3879a6e4d15f14b6d541342790eb5ad1c518068e4a',
        'src/settle/revenue/entity/keel-genesis-receipt.v1.json': 'f09c8162fa134286eea80125eac3a5b2382644a15b7bfe1d30117250bdbd8bc9',
        'src/settle/revenue/entity/keel-monthly-income-2026.v1.json': '7106551447c27a3b36f5a764f3a7a73ce14fe23baae2344250c4bb22204bf08c',
        'src/settle/revenue/entity/keel-payments.json': '2348959da16edf324ed532e12823fd6c184b6f8b2a6ada32f4ed2965b37c590d',
        'src/settle/revenue/entity/keel.json': '65dce2916415c962ad5c4881ad661122711055e1c628709b26a3151e61edafe5',
        'src/settle/revenue/entity/project.py': '84a27c8cc2f9bab3571ccf4c050dcbbd07ca00756c64e0cb6c536117ee670772',
    })
    # Osero reporting-only onboarding; MSC inputs and outputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/ACCOUNTING_RULES.md': 'fd0ecabce7942df5d90993b134df3055c53eebd057a61c843a8c1807598f47cd',
        'src/settle/revenue/entity/README.md': '1d01e91336a82ba012ca172e068c7498f518520d52275c1e54e13bacb30ac2d1',
        'src/settle/revenue/entity/build.py': '3b6c276c0920614be6e67ebcb113b179b1d4164adac30deb3a45704dc1137587',
        'src/settle/revenue/entity/capital.py': '5d7bcd2f4e495fdcbb22498064e53c029dbaa7a43fd9fe457d1ccf83148bec01',
        'src/settle/revenue/entity/config.py': '0a45b8682bf2e4b599d1322d71c2a1515fa3cbb3f3aa46febb9df5399c978eb4',
        'src/settle/revenue/entity/job.py': 'ca7b08abdb7568e9faffd8b619d73e539a77147ceb1af4a1d3061b20bf744e85',
        'src/settle/revenue/entity/osero-capital-receipts.v1.json': '6ea28547f9004cb491bea691239ff21665eb48860acda9cb071de1bfd6e84d84',
        'src/settle/revenue/entity/osero-expenses-2026.v1.json': 'fd78b06245fc1b17461894d8b62872fb6f2e048cf4fb8d26b0a53e5c3fc12884',
        'src/settle/revenue/entity/osero-monthly-income-2026.v1.json': 'b10a75b60a9d3a239e3ef6154426ba62af2749eae0a7519b93a75841cdad9388',
        'src/settle/revenue/entity/osero-payments.json': '2b4b61b8042be28284e3eecaa39277343e9d10076ba64b897c452b5a407325fe',
        'src/settle/revenue/entity/osero-services-income-2026.v1.json': 'e48cd01cdb13328698398834a36de58b1eca55ce85b41273cf6074845f51c7da',
        'src/settle/revenue/entity/osero.json': 'acd065dae3d6485624512d836988462314228664cb78a690f4d27c56e7201550',
        'src/settle/revenue/entity/osero.py': 'ea93f7f8ce5f50e12de853883a9e46462e22bcae7817df04c4b1f925139944ee',
        'src/settle/revenue/entity/project.py': '26aee9d9e361972445fcff1a18787d71bb0f25db1386ad9d916b6e5ca8f0c115',
    })
    # Reporting equity metadata only; MSC inputs and outputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '6a94e96897afc5898b20c71c8a87ef67e502538febf597a84b566dd6bb1d8992',
        'src/settle/revenue/spark_opening_equity.py': 'f90b71841f81140f4bf6163744e2fa50b03617194c288141f263e615f5ecb910',
    })
    # PR309: Osero Base ALM and venue O4 both start 2026-11-27, after October;
    # this replay re-derives October and checks its instructions are unchanged.
    reporting_sources['config/osero.yaml'] = '15040d8d14cf0f44b9bd5a9b88c38c9ed91f882328fb4c9a1bad6a4fa9a8a346'
    # Spark S62 adds V4 position 530412, minted 2026-11-28 (after October);
    # this replay re-derives October and checks its instructions are unchanged.
    reporting_sources['config/spark.yaml'] = 'de63932ba08bd26dde4bec52ba0937751b55336bfd789ff43ca98d0f54ebb999'
    # November 2026 DR code mapping (3011/3016/3019 Osero, 1021 Skybase, 2014/2018
    # Grove) and 3023 (unattributed, first row 2026-11): none of these codes
    # carries a non-zero October DR row in the settle-dr-dune workbook, so
    # October attribution and instructions are unchanged.
    reporting_sources['config/dr_ref_codes.yaml'] = '85c916183622096336ce07cf67cc0e88a8b3ed21e45b41601c0ca66aa83aa930'
    # Skybase reporting GAR continues outside MSC; settlement rules stay unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/README.md': '57d7a99b127ab60afe65c7a962fab796016770b1873a13c2d03c87a03ac71979',
        'src/settle/revenue/entity/build.py': '61f1f6ea1057ff51f8269b8d5e345807312311541d55bf0a46d21cb51e444d7b',
        'src/settle/revenue/entity/config.py': 'dd74bf3939269f225c8c0cd1bbc7d9520f1fff16c2164cf97d8be0c6f5443dca',
        'src/settle/revenue/entity/demand.py': 'dc05e596baebb021ac1c6ae9b0aef5a048fdaf7988d11e64cf978b78a79107d4',
        'src/settle/revenue/entity/gar.py': 'd56b3a489273603c29c83d05df8f594793120e39cb1a5b397504183c4cf44b72',
        'src/settle/revenue/entity/skybase-payments.json': 'b1b2c480050b3ec2acfc4139d104cae92cb4da010451aa08e2c5d1f9679f0975',
        'src/settle/revenue/entity/skybase.json': '1f925008e5e03e69ed1ac3aeb5818b7c4902c708333b05f49ee59a7a66ec2b75',
    })
    # Skybase approved reference statements only; MSC calculations are untouched.
    reporting_sources.update({
        'src/settle/api/cash_flow.py': '0a7e9df36704a37d9848aff67ffd3bc4b5e6237a33e0db952f1185024dea2dc2',
        'src/settle/api/entity.py': '9196077de424fd35ad95d2cfcb736d21cb7419a769d744387ee943a6854d2a08',
        'src/settle/revenue/entity/README.md': '2ca3e06094eee68c10ff6f0e931fad43144d5e9fcd9086a44601dcaa577efb1a',
        'src/settle/revenue/entity/build.py': 'd1ae084a00551c9a9a9639ea22b4342268d1dded54efcca6b6e6c397eb0d00f0',
        'src/settle/revenue/entity/config.py': '783f278602706ba3652a08fcba2d3aec768345b4cdd82eed977febe905d9aa9a',
        'src/settle/revenue/entity/job.py': '5fc16a734677ed48cd4ead5b732435538396ac98e9dae9f3c270c32d268d4357',
        'src/settle/revenue/entity/project.py': 'bb2eb9e5d893cba6db4106663d24f39c3205b73d680c06ec9a6f22331ea96015',
        'src/settle/revenue/entity/reference.py': 'ad128f8cb9ca4f36682cede0881bf73c5aa4ab0611a39b18c3f2f9e0972cc857',
        'src/settle/revenue/entity/reference_data/skybase-6f937d8.json': 'eafb6e9f9f121694b99ef701e5ff59afeee75af60d6b0ce84da4955b2dd97753',
        'src/settle/revenue/entity/reference_data/skybase-workbook-check.json': '37bc42a82d8b519048830c631da0c0637f2dc5b7f1bea9bd47dbebb26ba74c18',
        'src/settle/revenue/entity/skybase-genesis-receipt.v1.json': '13737516afad6dd9468ae05db4b9f302d53f2d202d50ffa4f039039904b39a82',
        'src/settle/revenue/entity/skybase-payments.json': 'a8ad469b302d981e5d1123cfbe27d65a516c51045259b4af29d77b05aa2d8ec1',
        'src/settle/revenue/entity/skybase.json': '27d83bcf3fb75c2c1bb30e4a77ba0f68bdcc02b92dbfd665059d57b841d462fb',
        'src/settle/revenue/reporting_expenses.py': 'd8fdb69c4a96bf51b7d7471f399ec27a5152650c8aa5e42c31b6c1560fc674b0',
    })
    # Reference recognition metadata only; approved figures and MSC remain unchanged.
    reporting_sources['src/settle/revenue/entity/reference.py'] = '00fe71ba6c3fdc8e54fd64a518e3891b3754011888b992abb32de194aab8b37a'
    # Osero approved reference and later Base venue: reporting only; MSC unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/reference_data/osero-6f937d8.json': '4d5a39b25ce488fe47f6fec2db4408c32564405ca8d3e3e1317e45071cfb585e',
        'src/settle/revenue/entity/reference_data/osero-workbook-check.json': 'a57559126ee3896cfb240b5423eec43a5be4caf585100a79c6e6b0e0cd32ca5b',
        'src/settle/revenue/entity/README.md': '36bbd3d51719fad47d013d62d28640c865bee63db19fcbca7fd53833dbcf5def',
        'src/settle/revenue/entity/build.py': 'd3bd6e6347c0774f77ffd1728e3e5330d1aa25908e50482b79a5aa55857af77d',
        'src/settle/revenue/entity/osero-capital-receipts.v1.json': '2e11b84a788c1cbe7bc1a3e5204684af065094f8bd9652a98e7964198e20c016',
        'src/settle/revenue/entity/osero-payments.json': '78e4d04cd9fdb7ffb9c6b07833c05e97932f7b8070dceef88a86a1de0b1b9e79',
        'src/settle/revenue/entity/osero.json': '38dcb5631957e4a09cffa1a44d34ce297653ebb799efe7dfa08e2c3b88cdfe0c',
        'src/settle/revenue/entity/osero.py': 'f71b8489dd2f56d4d6fbb7b01831a5ea6b4c7caed8a928a05b098d9c7d2fefbb',
        'src/settle/revenue/entity/project.py': '7870a0d057c2c2c41e8bec72acf53df26632ad236b6f56aaddbe1546b6f8af3a',
        'src/settle/revenue/entity/reference.py': 'f3d6d0a5ebef24cb2b8725e1da8dcf29ebf65bdb393d8fcc3631f85a04333d97',
        'src/settle/revenue/entity/stocks.py': 'b6b1e32dabf1d8c80e4dece10a6e3ebfe7676e147dbe1c5e17042344ae618b06',
    })
    # Skybase earned DR timing override: reporting only; cash and MSC unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/skybase-dr-earned.v1.json': 'fb6634d398afbd57ce8a93ded40d89e230f14980e5239ffd1a86273128485f3b',
        'src/settle/revenue/entity/README.md': 'd72af25791a5cc8aa601a354f8e9ed5eff59f6fb45d0563348829ac2be84bfc3',
        'src/settle/revenue/entity/reference.py': '4b06b1766687005d5994114ba883586504508d65f8716207e44ae9008b57d3eb',
        'src/settle/revenue/entity/skybase.json': '59b72ac2ad14b5c32a22d480a25c9346168a56dd4360babb5dc2f7ef7e88358f',
    })
    # Obex approved allocation-system statements: reporting only; MSC unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/obex-capital-receipts.v1.json': 'e73b3e0c33eca35fd20afc1d8de1f9be29628681528651763d565973b101e58d',
        'src/settle/revenue/entity/obex-expenses-2026.v1.json': 'f31940a2887cdac5151ebaaf922889f03c6151bb1cf04b836cc0c18db039be66',
        'src/settle/revenue/entity/obex-monthly-income-2026.v1.json': 'c78ef8517699dd2b1d88870f61e458cfdc36cdc6967b3a80e0ac480da225189d',
        'src/settle/revenue/entity/obex-payments.json': '0c750073c61d5ce09c53519a42feb872a1f26f1a86df31210cbb226ba7774b8d',
        'src/settle/revenue/entity/obex.json': '95759299cd560f2fcf9f5576a70edca8452c50880b05a994713214cc783ea7bb',
        'src/settle/revenue/entity/obex.py': '3b791925a352727653b7a8ef4e4cca1209cf27478b8b7d971f7b8aa5617b6654',
        'src/settle/revenue/entity/reference_data/obex-6f937d8.json': 'ba013dc5d7f14e3e036602e42a84ed74dbabef5a7627eef90d89a27c58824eb9',
        'src/settle/revenue/entity/reference_data/obex-workbook-check.json': 'f9d8822afb244593462077bb604477e64a3f9afba1ebc6c92e611635d963d6d8',
        'src/settle/revenue/entity/README.md': '221ccfdeedb01ca73bd80ba7cb004d6718f2bc97d60992544c4aa59fda9c1526',
        'src/settle/revenue/entity/build.py': '8a6b10226c5f75df8a4c7750321f61779719c3dbe7b289cd69defd62aeb96513',
        'src/settle/revenue/entity/config.py': 'fe738882eee791022846add228e6bcabdc3cfd6b68ccddbc7e5da999e5594486',
        'src/settle/revenue/entity/reference.py': '9d2dfa71e73b5222f252f2ed5e55052ce4d6150579b4508a4873161b99644b3d',
    })
    # Preserve closing retained earnings across reference and event-backed months.
    reporting_sources['src/settle/revenue/entity/project.py'] = '491bda74a2184709d4d5438975648ad683795454ddcfcb7b24482ce74bc341fa'
    reporting_sources['src/settle/revenue/entity/obex.py'] = '2b9098d09ce13a962ddd248aeab727c62a2abc6093309c2dffbb963f02038d12'
    # Preserve pre-first-publication legacy income on entity migration.
    reporting_sources['src/settle/api/entity.py'] = 'b409e46f34f85c6411cd71a99058c959831ec774ab76c2eb52b78f38b09ca239'
    # Keel approved perimeter/start/rounding: reporting only; MSC unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/reference_data/keel-6f937d8.json': 'b2d19370f303c5c558c64f671641400cfc14a9835fba369910e4b2498a57cd5d',
        'src/settle/revenue/entity/reference_data/keel-workbook-check.json': '3e9ca8aaa995a21b684763888407dd58be33d92de7805ddaf6163da6a016ff70',
        'src/settle/revenue/entity/README.md': '857d3b898565ff900e1daf81f28457b786d8c9d1f8de399c028d0f14f4bde120',
        'src/settle/revenue/entity/build.py': 'e3822fe6b1ac832c8ee1c7d733aec6be68ed446590d91344c8fc1725285b6b56',
        'src/settle/revenue/entity/demand.py': '091e6130a8dd6f9fd1e5d203f5d590daab0ad8a03e978ec5766808c2eaf96404',
        'src/settle/revenue/entity/keel-payments.json': '94cbf81169428596a04c12d5da4265fa69ded38311ac70c40a5f255cd719fe4c',
        'src/settle/revenue/entity/keel.json': '60e1c0a6d8f22cd4a2a2f6fc41a00a76be37fad2806706c9aff2fc1e36c60e29',
        'src/settle/revenue/entity/reference.py': 'fb2d4c110d3f0c26b0da3c45734b9970601c479904b7ccd8daec5434ef52564a',
    })
    # Uniswap v4 LP fees enter v4 actual_revenue from the November 2026 close
    # (pending fees in value, each ModifyLiquidity payout as an outflow), and
    # results declare it (MonthlyPnL.v4_lp_fees_in_revenue, the summary note)
    # so the Spark statement stops adding its separately measured fees.
    # October is sealed and not re-run: its saved results lack the marker
    # (decoded as False), so its instructions and statement are unchanged.
    # USDS-paired v4 pools are marked at the pool price (not par) from the
    # November 2026 opening pin (V4_POOL_PRICE_FROM_BLOCK); October's blocks
    # precede it and stay at par.
    reporting_sources.update({
        'scripts/replay_october_grove_pr280.py': '5e06c94784a70fa9eff07400a34d78fe5ee0a55ff7a6b04a47a74c6a226e71d3',
        'src/settle/compute/monthly_pnl.py': '4898482ac37d736ae995e08822ffb22274bbd02e1087ae441b4657e4502dcb9b',
        'src/settle/domain/monthly_pnl.py': 'd8c316c5ab736fbdc16c90d980beb25dfcb2b918080d67eadc8e8be73b6fcbef',
        'src/settle/extract/uniswap_v4.py': '31f8d0f8f0ff9dcc043adb0a5f6d74cf98cfccec7235c16cd79fe4c9aec94a5f',
        'src/settle/load/provenance.py': 'cba70b2bd5c8acf2a3ba142895243829267b25a9f22034e5e546adc63ef730fa',
        'src/settle/load/summary.py': 'b27b513cb58136df154387879ef23258c77b3ead4f78cead1b49c6d6e3488b36',
        'src/settle/normalize/positions.py': 'fd01cf2877a6617e9c51d2e2925cced8e3eb32da42964e95418a9755507623f6',
        'src/settle/normalize/protocols.py': 'fa650b527260ecfd18861ddc7f244216e167d1879e3d326e2f1222885b136ddd',
        'src/settle/normalize/sources/hypersync_lp.py': 'acfe2176198813e4e16afb1dbac50e425b836d3e2b194958d9ca847412ce0f51',
        'src/settle/normalize/sources/uniswap_v4.py': '6da9d362f85c5f817058cf9c007a8791a45a0f76cd28052588b974d0c28ff913',
        'src/settle/revenue/financial_amms.py': 'bb3e1eeabbef98075d5e82ba9ce9231dd36231645eb7e0da54c4a5469eed53c0',
        'src/settle/revenue/financial_spark_statement.py': 'afff88f58c5f5bf4d08ca4b58061ef1ac67e6f7c864d4fea92edd324d1a813a6',
        'src/settle/revenue/financial_store.py': '4eca9d508da063508e90dce39a8bd670a180c2ba2dee21b1949df57995006794',
        'src/settle/revenue/monthly.py': '2d4611562b616241c1e0c213f3ad35c516a88e7cd6db583a1148be8c560fe541',
    })
    # December Spark/Grove reporting bridge: exact sources, no MSC input changes.
    reporting_sources.update({
        'src/settle/revenue/ACCOUNTING_RULES.md': 'b724430fa341360d8712c726f50c885674fe8c5499e21d18e5ceda8a63b9ad7f',
        'src/settle/revenue/CASH_FLOW_STATEMENT_GUIDE.md': '12395ac30b5e2c0bdd34331396d441efb6a67ddab021b3ad4b9c069eec11715a',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': 'c3471f2798026d2c4d28fffd873ff689cd149eaad235d89b6d3ec857e85a9c34',
        'src/settle/revenue/balance_sheet.py': '3bf42ff4a760cac1658b24766830c86bb5eff9b7692e0bbe0567283ba8702edb',
        'src/settle/revenue/cash_flow/accounting_bridge.py': 'b17fcefb3afc0f727737d8f4f28005e456dc2fc8ea571f4ccd129305910e2337',
        'src/settle/revenue/cash_flow/build.py': '5e05cb6125a7190d3039dd01cfbf708fbd8d726722dfe394ed87371a361e4564',
        'src/settle/revenue/cash_flow/job.py': '29422ab2a445d21fc6156d391ccdaf3c8e6f4ca1515a31433acf9bcd8057a7eb',
        'src/settle/revenue/cash_flow/layout.json': '53eb4e3e7292ce1122bf674b269f6dbed363b97e56bc2e07395611cfc7546735',
        'src/settle/revenue/cash_flow/model.py': '44e0dec1bf37eb6968f4760121aad99691b783beaf86a7e9649b4fa4a80c5144',
        'src/settle/revenue/cash_flow/spark.json': 'c7985d606ce70ab5918a6ecf34949ae04913bd48bba01dce1ede77384c5e715a',
        'src/settle/revenue/entity/README.md': '50dfc30d4fd33defb5beb857ac0ffa4d006afa244885ed41d3f351debf7c6048',
        'src/settle/revenue/entity/grove.json': 'b3c612c27f00b1d0f4066c2f4b6ecbe85b259b74e2d29c19d4590e83d36b08e2',
        'src/settle/revenue/entity/project.py': '3ca8d62db3731bd0e8057b789d8573c10ce2449b147a2e2b8b7497ecb236c154',
        'src/settle/revenue/entity/reference.py': '251f44010b1a775e84bc88311febee8122a9dfa11d3d423d0a1ff5677617c90b',
        'src/settle/revenue/entity/reference_data/grove-0fa4450.json': 'aac6f728fcd13d0d20934d98059b8ceff9327f865211abfa4b6aad0df9620f1e',
        'src/settle/revenue/financial_spark_history.py': '1b6e187110814848a8ef7b041034ab7465732093ba44603a93ee7b8fd0e70441',
        'src/settle/revenue/financial_spark_review.py': 'cbbdba0f05b17230b3fb881f5930a7edaf19475008af0bd0016ac587c02246de',
        'src/settle/revenue/issuer_periods.py': '70f2e8188650fbdc4a98b81ac1b0d5470a831c538609bca02e17b2d197427c4f',
        'src/settle/revenue/spark_monthly_income.py': '22e8c56ccd39db69c8e5bc06802fc0e3d6e5aaaa62c2ed829a0e3dc969f95267',
        'src/settle/revenue/spark_reporting_job.py': 'd81e2b5851744fdc024344e1d4452004fa299068d973b1e943c733c3f08336b3',
        'src/settle/revenue/spark_reporting_store.py': '307e97360edf991258b810379369aebb54481935a848080c2846997d5e1f5878',
    })
    # Reporting-only classification of verified Obex Maple queue cash.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': '2f0b06c6e38110c2411ad1626a65b2c2591dd4d3b3ac5700879814a76b5cde5f',
        'src/settle/revenue/entity/job.py': 'd4380626210978de98367728b61b320fccf1e7e2c0fc4511dde0d8923223e183',
        'src/settle/revenue/entity/maple_cash.py': '2d58c9b0515cc7bba5a18ee1f4fd29ef539f47949bc75a2dd992fa85d41eace9',
        'src/settle/revenue/entity/obex.json': '0b663604740face20ada797bcd1f9654478c8d2f5eed790df78fe5e0d7018b62',
    })
    # Reporting-only classification of verified indexed lending cash.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': '13479be928cda8d8983025035039d661fef0f5daa2d9358ceb64cee9a6c8d1ac',
        'src/settle/revenue/entity/job.py': 'df211b16955703e1ce224d6a0420c61f3f01a8cea66901d260b6d1e5f8677911',
        'src/settle/revenue/entity/indexed_lending_cash.py': '16befd262ef5f2af9bd0abe3c257d6ebe05da723a948fcee09dd40ff3ea666d2',
        'src/settle/revenue/entity/grove.json': 'ac0e13b71c1f5ab93feff1e9c5fcff24e327aa154ad57c01606e564d2f13c2da',
        'src/settle/revenue/entity/osero.json': '637974502e96dc236d91e978ade9df9a8bfa29c55435e25b7eb959a10e822490',
    })
    # Reporting-only historical cash bridges and confirmed Skybase expenses.
    reporting_sources.update({
        'src/settle/revenue/entity/reference.py': 'eb175f837e012fddb8f3ca8d05e1b55efeec860c22c89d737bf34038345120ac',
        'src/settle/revenue/entity/reference_adjustments.py': '8dac46a8d9c73eda73acaf6e165b4a1a648822c81dfd076eb1af0955e4764032',
        'src/settle/revenue/reporting_expenses.py': 'e24a5c07eebca14e6e4984f885035b9cbb6e634bdd02be0575c67406ae287128',
    })
    # Reporting-only annual dashboard snapshots and expense selection.
    reporting_sources.update({
        'src/settle/api/app.py': '45feea3e36984764a0dd27c012630e3d1fdb1ecb274be7b29d082eb0515e7d50',
        'src/settle/api/financial.py': '5c18fd3631dd98aefb26b23742aa8e7ca20b6db73b6482d4ba15871fbe3f313f',
        'src/settle/api/dashboard_publications.py': '4a42ab318e4126a927bc64fe3f60f686f523b4b0e4acff6795af32e14142f5ec',
        'src/settle/revenue/dashboard_publications.py': '5b96d50bbda727b6d230b83a50f5596adf7695fdcd60424611f9f995fa99cb0a',
        'src/settle/revenue/dashboard_publication_job.py': 'f032b49ae3cbda5fdbdf114d3be6e44caf57717d1368dd63bed0b2d84dcfe61c',
        'src/settle/revenue/approved_dashboard.py': 'e5e15c760f0c4957a64d0b0da9655ab8f6971003309e107a4fe6cc35034e59ee',
    })
    # MSC #15: zero-amount USDS bridge events are skipped instead of rejected.
    # October contained none (any would have raised), so its claims are unchanged.
    reporting_sources['src/settle/normalize/usds_bridge_transit.py'] = '8aca47ba4e7f7eda27843709e6b7e672e701f70d938c8bf0288552ce08c98b5d'
    # MSC #15 November SOFR snapshot; read only by run_november_close.py.
    reporting_sources['config/november_2026_official_reference_rates.json'] = 'd1ceb8e54a75ab8bb492343fe114d1e0b606f9ad99341a4a0e7041bb44bbd7f9'
    # MSC #15 rebased onto the v4 fee / pool-price changes: these sources carry
    # both sets of edits (October replay unchanged by either).
    reporting_sources['src/settle/load/summary.py'] = '0df38504f98f835b6c35b94391d9cf0fb852f826cb3a59ed683e87615792e9b6'
    # MSC #15 Demand Side Buffer scan: the accrual Sky total deducts the scanned
    # replenishment only from config/dsb.yaml deduct_from (2026-11); October
    # keeps its published DSB of 0, so its instructions and SNR are unchanged.
    reporting_sources['src/settle/compute/sky_total_accrual.py'] = '806bd6f06e809b0e081ff78143e82e450daece12be1b9470a5da9dee3b02a8d5'
    reporting_sources['src/settle/compute/dsb.py'] = '1a640c8df0189b93677475437e99a08aefcbb41fcd1d58d4d2b04540069cfe16'
    reporting_sources['config/dsb.yaml'] = '2c36c31cb07fe57268262dd5d2f3eceb7a4822deb964e397d52b9cec868d5811'
    reporting_sources['src/settle/normalize/sources/hypersync_dsb.py'] = 'a42b34cf44d0518e38d5909169b6ba9a7d34a69e043a1fd97ef21279ae51c630'
    # Published MSC #15 summaries feed reporting projections only.
    reporting_sources['src/settle/revenue/monthly_reports.py'] = '4ed5b108924fab06db924183772fb9cec194a3b9fdaee7d57ea9468de8a0dbad'
    reporting_sources['src/settle/revenue/published_monthly/2fab8be04c2eb9199cb433b8725c23a250c5bbdd.json'] = '5f7827cb0541edd8b60798580646ba22caae03ee9f399b8e1326594be909fd4a'
    # Sky Core reporting (new statement family, workbook-fed): the whole
    # settle.revenue.sky_core package, its committed inputs and the route
    # wiring in create_app are reporting-only. Nothing imports them from
    # monthly computation, the daily worker or the settlement writer; no
    # MSC formula, input or sealed October output depends on them. Pin every
    # changed path so the completeness check stays exact.
    reporting_sources.update({
        'src/settle/api/app.py': '495e5520f8235f6684103a2be8ef53aa49844372f562c5dad7adcae2b5eebb6e',
        'src/settle/api/sky_core.py': 'eb6f0a79ed2a852f8bc5ecfd5377bd08b24242cf6d08023130ed7d04f1f69ecd',
        'src/settle/revenue/sky_core/__init__.py': 'be209301dc25c1ea7dcdba5ba402d5f44871f56d15a1d5a8552a4306b7647e0f',
        'src/settle/revenue/sky_core/importer.py': '8321ac88e63d5f09c8767f4c8a765dd11fb9b9b00a97f0f180754b8278ef5b24',
        'src/settle/revenue/sky_core/job.py': 'c911b17cd53d25a009f0eceb7d4125c2643142585080fccc0fe481e3a9a9cc2f',
        'src/settle/revenue/sky_core/parse.py': '18e68839d24b11b85a5da45f736c2327208c53b90b2c2909a8c420d71646426b',
        'src/settle/revenue/sky_core/project.py': '919d11453b212f57dcca97069df0e47a1bb3e8296d50303fa2142e422c775a87',
        'src/settle/revenue/sky_core/store.py': 'f334d3cbb6983dbe3b5b28d5131a3601bcd7af1f57dec414788bd56531cd9dbb',
        'src/settle/revenue/sky_core/taxonomy.py': 'b3c65a0b20742a8998a727e2b714197a7a4206be4c84a09afffcce9756e3d317',
        'src/settle/revenue/sky_core/inputs/sky-core-financial-reporting.v1.xlsx': 'a8c5a83a965f500015dd3e0d060b3fca49038959a554d2952dc4ead411ecb825',
        'src/settle/revenue/sky_core/inputs/sky-core-income-statement.v1.json': 'd5f494a254a7d25fcf1a126aaf6ab37dde557d92c324c91a5ba957a6feecc833',
        'src/settle/revenue/sky_core/inputs/sky-core-balance-sheet.v1.json': '4e83150dd8cbab58b45577ef57d87d2cf5121a36052fb17d72bb9270ac7f3131',
        'src/settle/revenue/sky_core/inputs/sky-core-cash-flow.v1.json': 'edbd29ee63904659dda17e12bc6f5765667f7010f20787a71451dfce0349bf0a',
        'src/settle/revenue/sky_core/inputs/sky-core-cluster.v1.json': 'f91cbf6cc1222c460e250ee22d014861872c4de239ea5afe0c2cffa6408eccd0',
        'src/settle/revenue/sky_core/inputs/sky-core-workbook.v1.source.json': '70bd59d3c6815b22e014012ad3c68b76e0b610d579a0dfef77f567b41e83246e',
    })
    # Native accounting port: exact reporting-only sources and explicit artifact removals.
    reporting_sources.update({
        '.railwayignore': '15fe682cf226aeebd32c2f042bffe21060bb7717b33a4a1ed0aec730345688fd',
        'src/settle/revenue/NATIVE_ACCOUNTING_PORT.md': 'cc49735d091731d03c505d2ac836c1c5bfec53515d10f6827d7919d9cf2fe320',
        'src/settle/revenue/balance_sheet.py': '4aac4473aad61b2d2e627eb65ab23fa0666685a542ca3b63ca391a330a728003',
        'src/settle/revenue/balance_sheet_store.py': '49cec39b88e8748f1106b42089cd2a6eab69c8cd3e73f27a19b177cd86a1044f',
        'src/settle/revenue/contributor_compensation.json': 'b09ef8ad529c1a1e8d53b1a130ea1900caaf3c39527f37fe7b54ae359e4f7dc8',
        'src/settle/revenue/entity/README.md': '8f6ffc461103d40c41d80288067483abfe86dc6c133a431247196177fd802d25',
        'src/settle/revenue/entity/TRANSACTION_SCANNERS.md': '6beb54f84784c7249eef00f7c754bfa96e4513869a63ffec39d07bf2cc5edcb9',
        'src/settle/revenue/entity/allocation_receipts.py': 'ffdf7b297b0ee10b8166332627398596d882432287f033233912840809f09d55',
        'src/settle/revenue/entity/build.py': 'a3e719096224b9c35d1a928df4003871ba67f1555a8b31d7145ac7fd479fe922',
        'src/settle/revenue/entity/capital.py': 'f8518b1d17f2216d7031cdc32563452a5fd31cba38ec3661973ad66143fa6bfe',
        'src/settle/revenue/entity/cash_valuations.py': '112f21d40bf7afce73ebaa54b1009c21837aa1a6b0ddacfa6537717d5a0318d1',
        'src/settle/revenue/entity/centrifuge_cash.py': 'd1ce85b1ffbf900abb39969ff554e53bde3a08c441866c1ee17c096cf5063c1a',
        'src/settle/revenue/entity/centrifuge_migrations.py': '7470666f76908cb49b8ae1d046b0616d33c31e41173fbcd3eceaf209c6032989',
        'src/settle/revenue/entity/chronicle.py': '6abc0506d0b9673f33dc0a4d9b2fcf715fc1ec8739d92c9164bd84c24414f0b2',
        'src/settle/revenue/entity/coin_cash.py': '38f21b4bd562356fec32c85ab8ba7f3e733cdddd0d08af0c84d070c22729d27a',
        'src/settle/revenue/entity/config.py': 'a33692fee18c87e38003a6d861471cbcddf4ec1827abd59dd01a4c83c6da9623',
        'src/settle/revenue/entity/curve_cash.py': '186b279eb25fe9208aaf2ee0d5a46eaeb2f9ff1a843177ab7d1756e040d63fa9',
        'src/settle/revenue/entity/demand.py': '4f8dd0f7d99c4f9863d8e4fc6e7643ee25c1677ab6880fcd7e6173ea7c6815ee',
        'src/settle/revenue/entity/deposit_cash.py': 'ba2b23b265e7c919e6ca697b05063f3f46e59009d0736c4674d84e6fbd3219e3',
        'src/settle/revenue/entity/direct_dr.py': '4aa6640afaa787587b708de6ed3fe51e871d832349deba2d926a50552c2c6cbf',
        'src/settle/revenue/entity/distributions.py': '78d455ab081fe81c248c054ccf98e716459d7d14886a4b4cd03848e40b6535ff',
        'src/settle/revenue/entity/dr_correction.py': '2d74327be0ad94edc4f2c5bc5e36fa74a7df96d495e4fa95c8aed56b7794e796',
        'src/settle/revenue/entity/funding_corrections.py': '44d8f4286272ace89dffaa6a4141ed79cfe4d48b2ef7ae662f2d0ac1315288ac',
        'src/settle/revenue/entity/gar.py': 'e9a4152ae395c5b54d299f410dc595f32103b407863078dc2b767568e549bf86',
        'src/settle/revenue/entity/grants.py': '225a373012feac8ebfba6a65d31c59ec838f987c4d0282c8ffb286cd2794d8ba',
        'src/settle/revenue/entity/grove-monthly-income-2026.v1.json': '0ed856d76d36379dcd517a3bde2d6dd1f0bb9177078c5f800db43b3360ccc97a',
        'src/settle/revenue/entity/grove.json': '15794ac739468516de7989975b745504227797efe94c9d3d6c52e5c37134bd56',
        'src/settle/revenue/entity/grove_demand.py': '98c707b1e60339eacd14106a34dd27dae76d16d28cf3971bf0678ed69b81d862',
        'src/settle/revenue/entity/grove_penalty.py': '47e0a0dccdec1fd6c258495caab131df5e2b7aed475e433dc0ee764140b04e49',
        'src/settle/revenue/entity/indexed_supply.py': 'c6f6da9f169bd27b7930b7f54b2be0f2bec137c74aa647da22c6b97f1be6ce0f',
        'src/settle/revenue/entity/inputs/prior-expenses.v1.json': 'b153c797492d6f4b25799d8d3bae205da0aacab2e50b1298133e6679dc29b132',
        'src/settle/revenue/entity/inputs/settlement-posts/27166.json': '5dc4968e5fbfc0fa5328478e29fc64fdbdebb1d2bc57e0011872037d59ac7909',
        'src/settle/revenue/entity/inputs/settlement-posts/27173.json': '242bf0a18c7b03b801c7a4b6800cfa04be1eccf5128b50b5b80e97c6b775b157',
        'src/settle/revenue/entity/inputs/settlement-posts/27286.json': '6089d2a29d2cd3ab02679a40b7df05f762ef4e7bfc613164ef720672b0bb1b73',
        'src/settle/revenue/entity/inputs/settlement-posts/27397.json': 'a227234c903dfb223bdd34cd494534469846c462d13b06948c3d1d9f9d0d2725',
        'src/settle/revenue/entity/inputs/settlement-posts/27617.json': '15ac986280876c247fd501b3216350a11e18967fbca7088aa3cff5e99d8c3acb',
        'src/settle/revenue/entity/inputs/settlement-posts/27633.json': '7665e174b33f06907c46de00372cd070ca2e3aa038817df0ea956e2e915cdac0',
        'src/settle/revenue/entity/inputs/settlement-posts/27709.json': '1f123e1a8fbb28657c17c4b5fcd1f1ceefd539fbac5e4e42a0e604cd16b0ff6e',
        'src/settle/revenue/entity/inputs/settlement-posts/27778.json': '3c2005bf25f002b0f743f9e02cc324121bfaa27f016fd6a909c2921375f6ea74',
        'src/settle/revenue/entity/inputs/settlement-posts/27828.json': '94a5fda8d5fa04d44bd4425079951b80a75a5d9aea85d11dba0cefbe4b060fda',
        'src/settle/revenue/entity/inputs/settlement-posts/27844.json': '6774c52398b9f22b46a5dee129223e2b28a19163bec09e6097304f24bbc32317',
        'src/settle/revenue/entity/inputs/settlement-posts/27888.json': '68d869764b8f901b512c42a8a9e638826f948f984ae711eb699e9bca4735da11',
        'src/settle/revenue/entity/inputs/settlement-posts/27962.json': 'ef1bfc7790f7cbe657eed7206533b3bd6970bd19aa0b9e7a997a24a167301f14',
        'src/settle/revenue/entity/inputs/settlement-posts/28037.json': '3dcbc1520c8ee9b27dd59ea7fe4f8e35d425ce096fc3d0e41660f9fc7f0e5e96',
        'src/settle/revenue/entity/inputs/settlement-posts/28038.json': 'bb8bfa27054fbef1fd681a65e1c0682b84b4c80ab2e18c71fc76b7a54eca62ac',
        'src/settle/revenue/entity/inputs/settlement-posts/28150.json': '4f1e74099d273f30a6920c68104ca02051850aed15de3bf72651f42889a8ecef',
        'src/settle/revenue/entity/inputs/settlement-posts/28151.json': '2ee8c0852dcb0e89c445c8b399a05bdf691c8545d07698d7c2d5827b0bdbce6a',
        'src/settle/revenue/entity/inputs/settlement-posts/28217.json': 'f796d51c849d99d7752ec09aea036b0b28274578b746af27b637e5adc6666d0d',
        'src/settle/revenue/entity/inputs/settlement-posts/28273.json': 'bb50490236060a0783fcf602ac30a345d751d2ca169c1ea4a2d49be029f4dd4f',
        'src/settle/revenue/entity/inputs/settlement-posts/28274.json': '8514ac743d210901afb3eb5da17d04737c15f32048eb8b5068bce5ae9f98d6a6',
        'src/settle/revenue/entity/inputs/settlement-posts/28405.json': '10ff9f0851868120e25a53baf4eefd32c86c08069f9a12f39fa42f05cbae2260',
        'src/settle/revenue/entity/inputs/settlement-posts/28406.json': '1e014f7be4e34cccfe5bc56821b709977e23b738d2b442d268eb07aa5c353223',
        'src/settle/revenue/entity/inputs/skybase-bounty-awards.json': '387f1aea7e2f5c5abe464ee32ef3a048f97c76dcff31503141520a7295873f0d',
        'src/settle/revenue/entity/inputs/skybase-dr-reconciliation.csv': 'de94b6175aa50c110eeaf08ea707ae9a1b6539a577ab5affc337d8357926c81a',
        'src/settle/revenue/entity/inputs/skybase-dr-reconciliation.source.json': '8d2f72205968e6ecc334ca34b9829986585760e376a223b75609ac5d23247501',
        'src/settle/revenue/entity/inputs/skybase-referral-payouts.csv': '2ff1c69d0c9dde8e709ce149492ca734e45285b52e97a28d978c84994c3fde3d',
        'src/settle/revenue/entity/inputs/skybase-referral-payouts.source.json': '52e96ff052c098ba363480c3b9ce84f4422fac4fea3b24a618fd1da8162679f2',
        'src/settle/revenue/entity/job.py': '3550f00cc37a976f7ed1fddc03b1c086bf26cf2ea1e33e55be415009e8999e01',
        'src/settle/revenue/entity/keel.json': '0f8a82dbe2d51c9914aaef16e638386e205cbd97a137ad100329c23ae6d09da4',
        'src/settle/revenue/entity/keel_ledger.py': '66f4dec31b51095cfc3085df8d1ad12e3dc41b67577a452f3cb33cf38e39ab0b',
        'src/settle/revenue/entity/measured_debt.py': '8d2730d136f7ee9031aca6f42bf605ad02b604090c26d6a4a347cc30dbfcf5b8',
        'src/settle/revenue/entity/native_income.py': '79419211638d87a4c683af7d8cfef27dd063d6b05f2f097f24bf49c0062fdbcf',
        'src/settle/revenue/entity/native_ledger.py': '67d2553bb9462ce9586aee69ca0f0d664e24a247a4faaf282be89f92f555ce95',
        'src/settle/revenue/entity/native_positions.py': 'e688b8b30db5eaa3863a24780dd0ea864d26912c498e5cd1ccd7c44d97012629',
        'src/settle/revenue/entity/obex.json': 'e735a3f6545ab29b7fc521280513de74c4d9774249be6d2b54341e63f8b8d1d6',
        'src/settle/revenue/entity/obex.py': '3aec026180901bb0f8c1be6f2d6e3a36e3daa75727fc3654c98e74938d4d546c',
        'src/settle/revenue/entity/official_sources.py': '0c50bf979c4f13a501bc3c8d1f0e3ca829c427a07bdfa56a664c8719878c93c6',
        'src/settle/revenue/entity/osero.json': '0529ecd2dc6dcd0da716f497bdbfd1cf2035ef3fae3b22191626704a152a05b2',
        'src/settle/revenue/entity/ownership.py': '9c0adcf371a48d21505d56610272e563aa939cdebb4ddd7e671c94295461e5e8',
        'src/settle/revenue/entity/posted_demand.py': 'a9c31f6c38f203b925e60f9ea51b5f4b716c3cb411b8e43dad21b85ca67f07a5',
        'src/settle/revenue/entity/prior_expenses.py': 'fa9ef41e31f3f26c1b196dd65111fb1a7e4fc65d60307cb158422f71050bc2d4',
        'src/settle/revenue/entity/required_source.py': '1c1b91ee0f366acd3c7720316f318751adfd309e768fc9ffa0b63e3cf6838068',
        'src/settle/revenue/entity/scan_transactions.py': 'e72273f5e32a4b8df7a68043aa91c17c7886fc84f46ffea99c143a422ee1dc65',
        'src/settle/revenue/entity/sde_income.py': '53267af689cac626ba6c6a0388ea7ed2b4f4ac23474c8a260243bf38e246a44e',
        'src/settle/revenue/entity/share_sale_cash.py': '5195fbb6d26f4d64f5b161b195c359c723dff37afc433dff2694b7feede2b8dd',
        'src/settle/revenue/entity/skybase.json': '86d1fcd96c471ea8ca59cfaf1bbf9785cc2c29645c179d6207501a117e1fc4fa',
        'src/settle/revenue/entity/skybase_treasury.py': 'b8d45e77235145e8c0cd5c8503d67d123d5fa579414a5e9715c7d41f7c283b44',
        'src/settle/revenue/entity/store.py': 'aa904f3ed99b7d0d39643c00c9f347c376d306be8f574054298621a851c083f4',
        'src/settle/revenue/entity/subscription_cash.py': 'b840a5056f009acf17c7079ca64c9492dbfc00f34ec42b9bc94c24ade1fb94ef',
        'src/settle/revenue/entity/transaction_scan.py': 'acff55b40a1040d85fe9510d9ceee85f5b9c9d83e7f4a82777f02c96f9435eed',
        'src/settle/revenue/expense_inputs.py': 'be663516888310e5b14f70e01d9d32bf964707ff73561d8500200cec706f62b0',
        'src/settle/revenue/financial_accounting.py': 'a756d4338f30a1cd334d0ec638778fb8789f398aa23238e197b49153a140388a',
        'src/settle/revenue/native_contributor.py': '2ab417b6a6ae45e49d2529828c24d60e9c81c6479590c1ff9d0e01e4fce030c7',
        'src/settle/revenue/published_expenses/8aa1bca07b4b66febe0a86e11fcb154556a667166c2ada645ce2b09051fc1621.json': 'b09ef8ad529c1a1e8d53b1a130ea1900caaf3c39527f37fe7b54ae359e4f7dc8',
        'src/settle/revenue/reporting_expenses.py': '8dc376b448a4560cc93446030f6b5d3390133ed142d06f30af87589f9f7c6df1',
        'src/settle/revenue/spark_opening_equity.py': '9094aa093d07b70e79d8612214af9857b679a873db14b8a53e1d860c0352084c',
    })
    # PR324 recognizes reviewed Warehouse movements in reporting only.
    reporting_sources.update({
        'src/settle/revenue/NATIVE_ACCOUNTING_PORT.md': 'f0110f475de46599ee3300872e77bb5a277ee04cdc059ea48798c3dadc766326',
        'src/settle/revenue/entity/build.py': '07719b8dafa9d7a49361b999e62f71b61528f081f1bc4994a4607f3f70f53a81',
        'src/settle/revenue/entity/distributions.py': 'f2f061d985bab5fc2b3575e2fbd298b98421b80ddc2398a8ba3d404afd2dca17',
        'src/settle/revenue/entity/grove.json': '8e186c31c8a2ba2ecb8875633406cb4e737248b5ceba72c12e7075640e3eea93',
        'src/settle/revenue/entity/native_positions.py': '9f04107d9844743405bd7ee6f0bb41f4fc182603d830f66b92800f6b3f494987',
    })
    # PR324 approved provisional openings and balance publication guards.
    reporting_sources.update({
        'src/settle/api/entity.py': 'bb2cd77e12c8c8db2810cc0f42ffd65c6727c76fdebf605b057e9b9ff1f2b4ae',
        'src/settle/revenue/NATIVE_ACCOUNTING_PORT.md': 'b2d11377b009d8dd62c4e8029a062aa82755699b0a9dd5d68572f417fc5d652f',
        'src/settle/revenue/balance_sheet_job.py': '7dc749a076c3736e4aefd3cb48d83714d239f502022dda111b45ffa37f6ab197',
        'src/settle/revenue/entity/build.py': '6d6470e314db3e9a0a51cb5bec0dd391f7dc63dc0ef50f60a91f73255f345600',
        'src/settle/revenue/entity/grants.py': 'f50abd0efee42476fc3c4bef4a6d9110930d392f13a92ad73527fc2a6550bd25',
        'src/settle/revenue/entity/grove.json': '4aa162c511307ed0f56638d87ff612b9a1eccc0e1fb4ee2e063fe975fe5f581d',
        'src/settle/revenue/entity/obex.json': '9040c00c708daf7ddd8d115d136bcd28bd9f97421bc06ce6b77dc41827e58de2',
        'src/settle/revenue/entity/store.py': 'a1456c8668120a09ba70634d7e59569ac578c74fdb78ddcdd4fbb9e0e3a0d5a3',
        'src/settle/revenue/spark_opening_equity.py': '326c64505ced36d3b3b913bf5db3c5e493dc400f11f80eb7b43aafde176a378b',
    })
    # Native reporting retains the upstream verified Maple and indexed lending cash flows.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': 'fe63c7f4d6287e9b97baac4af8baeb343cb45e7b042c59f3dce4f100dcc0dd15',
        'src/settle/revenue/entity/job.py': 'ddb340b2b042aaf700be513eca65fd1868e58d3cf4e9d7cd46d14bb9732208ae',
        'src/settle/revenue/entity/grove.json': '0f6a3b4fbaf661aa0ea76568a847a2fa1e94aebefe4a7a24141d1940c644cd68',
        'src/settle/revenue/entity/obex.json': '430e83b1611a77d4c4009b5fb0f083ef58c23423e7de52722f78109f72453996',
        'src/settle/revenue/entity/osero.json': 'fbff11e4630657782cb1a370b842dafd92179779e88465fccee9e6e04ed5c482',
    })
    # Spark user campaign incentives affect reporting expenses only.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/job.py': 'bce9bf8c9ad5cf85f5cedc00c33258a89352c0eb0a54dd65cc2da17835ee5990',
        'src/settle/revenue/cash_flow/build.py': '218a18d808bacdef8a04bcdd998161ad82b3721c4baaa396f6bd5352d0aa48ad',
        'src/settle/revenue/reporting_expenses.py': 'cf640b9a70a44a6b2513a5e28cfec7207d4abc7d0e149073b1a5e2f728d822ce',
        'src/settle/revenue/spark-spk-user-campaigns-2026.v1.json': '58216c80b96ac81d1e66e62e4df0ea01827a4b3364aabdb7905f4c8dddb07c0a',
    })
    # Grove reporting matches allocator events and classifies Sky-direct cash.
    reporting_sources.update({
        'src/settle/revenue/entity/grove_sky_cash.py': 'a2d74b9a47ed8b4bf50e068868129e0fff17b02b5a1ae1de7cde8ed0eb79d89d',
    })
    # Reporting cash classifications and official settlement receipts only.
    reporting_sources.update({
        'src/settle/revenue/entity/grove-payments.json': '2920a2946a4a2d5b2329e42e0ec9c609d2bb053875a7bf350701f0960ccd1be5',
        'src/settle/revenue/entity/grove_sky_cash.py': 'f8765b2eb0c1feb8b05e313283bac2c94bf921ae621799406e054c448c565bb3',
        'src/settle/revenue/entity/grove_venue_cash.py': '0d0c6d4fcf5a3e6f48ce0aafeead55c61fc8a86fc861580a1e9206b490c93f1c',
        'src/settle/revenue/entity/job.py': '6e4c3c2d10848e8d825911170fd06782bdfc06325198d3a8373aa6df91bf4acd',
        'src/settle/revenue/entity/osero.json': 'e486a6680570853fb0cb68484691bf6f61f572c4b8a7263beeb1cd3303ab5f1e',
        'src/settle/revenue/entity/skybase-payments.json': 'ff84add900f6fd3f0cce556ee32b782957f5050f878951ab77dddd4d03da8c85',
    })
    # Reporting-only review corrections and capital receipt proofs.
    reporting_sources.update({
        'src/settle/revenue/NATIVE_ACCOUNTING_PORT.md': 'ce78a7165b03e4b74da78a12eff0099007ed78437940baea59191334f8938f1b',
        'src/settle/revenue/entity/build.py': '8b84e25a5f18166be8ed7e2de145dfadd59d5dfada389c1262f37150bca48af6',
        'src/settle/revenue/entity/capital.py': 'cf508463b99ac409830addde96115039c65c885fe318f8c87b9973e76e6e15e4',
        'src/settle/revenue/entity/grove-genesis-receipt.v1.json': 'f9daa8dbcbcb75658e3ba1b1074a38828becd0eafd5c5875e68c7dc52a72a975',
        'src/settle/revenue/entity/grove-payments.json': '89602bcb27b215f2c3ea9b768f569d2bae95cd937cf0085fd60286e3f043c01d',
        'src/settle/revenue/entity/native_ledger.py': 'c588522f0268f07c083f888a685bd0a83bc21a0d8624debcb30695bb09610070',
    })
    # Spark Arkis cost. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': 'ff0e8c4d385e800b52d427f1d34aa47465aafc8a4ec977312db3a1a933b68a03',
        'src/settle/revenue/balance_sheet_accounting.py': 'aa978613aa4ab5a5cd62e7fe2a3e0098fc43433426fe508fc7251e8383e26a80',
        'src/settle/revenue/balance_sheet_job.py': '8ca03753c144b6d4d6427731fc8dc6b63c97aae5120c0334ea9248e1383618b1',
        'src/settle/revenue/balance_sheet_store.py': 'aa8bddbd07b01de28105f78168710049018441280d21b024baeb61a879fd4e76',
    })
    # Grove February partner receipt. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': '5e6d000afed856f44c00147947759f48c559e5380f5af4ca7dc80f5ec3a9cc6b',
        'src/settle/revenue/entity/grove-payments.json': '3d1e30ff3e598d9024b79a876dc9cd20d55b8a7db40c0fbb5bcdd12a5bfbe773',
    })
    # Spark paired Sky-direct ownership and debt. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': 'a105d3d67c5d75049c66027405b1e3f8fa473a20a238351883f75e4dfbe32528',
        'src/settle/revenue/balance_sheet_accounting.py': '09c0b173b9986bf35772ed326da94b60884134205da0fc7a4043f7a177658541',
        'src/settle/revenue/balance_sheet_job.py': '441dc5144e2ec6b24f33caf59bf297b7b0259772b60e673722ade4e422411372',
        'src/settle/revenue/balance_sheet_store.py': '38ded6028f608a20ec787de9d7e47210fd3f7fef6ad2e7cba96d2f2320421974',
    })
    # Spark fixed-only gross MSC replay. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet_job.py': '1d429271f6c21ac687af5069c3b5a67050236cdd3948091ce06818eede0a667a',
    })
    # Spark fixed-only SubProxy swept fee balance replay. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': 'abacd9a6d077c9232ee440eadb0f4f3b2fa25f8b011453c4a8f42d662f2e6c0f',
        'src/settle/revenue/balance_sheet_job.py': '2a4c2973b5ce8f32bda36e10684a1b2dd11bbb3fcbb0e1ca5781a9314004007d',
        'src/settle/revenue/balance_sheet_sources.py': '969ee926d42e64e0755b448befa54713ab12f89e5c3967f194f01f0c99fd47c9',
        'src/settle/revenue/balance_sheet_store.py': 'f1f05add3bcd8a065671640b7c81e56142c7697523e9f90dcbdb7d94f91361b6',
        'src/settle/revenue/spark_subproxy_fee_stocks.py': '5a8e955222a2aa273d6b02c1307eebfa5152316981678885349f63eb74e50fe7',
    })
    # Grove fixed-only January Sky-direct replay. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': 'd619169f861e7e23341c3987f05876baa8f1300e79ade0bc75338498843c0258',
        'src/settle/revenue/entity/grove-payments.json': '812ad240cf1a0d7205c3eb732afeeb8df5d72b2f6a4357279b2667ef77962603',
    })
    # Grove expenses and reviewed Arrakis investment cash flows. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': '73c3e9dbac64a12647482581b3fe1f52c10a71ad4b88289d9a00531a1da438d0',
        'src/settle/revenue/entity/grove-payments.json': '513f9553952cd0318d332c79ddc7508e709a6e74b15310fb55ad60f49dbeef59',
    })
    # Grove April reimbursable advance, settled through July MSC #10. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': 'e3c9136d206c4362249de4eba1e723b01011c1313e0b89606c343438eeb82693',
        'src/settle/revenue/entity/grove-payments.json': 'd61dbf0f01d98f107be2cae29cf125d38a11f96b9bcb9f6f8c0d5133f9a173ce',
    })
    # Spark verified archived cash balance replay. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/balance_replay.py': '565c354e914f5e1ce84800464dc991114023f2806413e9bc6e09a31e4ee761a5',
        'src/settle/revenue/cash_flow/classify.py': 'daebd64fed8dc7c70000499633fde081b6c817c431d6c07ea7458c14417cfd4a',
        'src/settle/revenue/cash_flow/job.py': '8d5cb4b9854bfba231e10af89544daf4b1d0f44489bf6a67947b8c450b8a1699',
    })
    # Spark verified genesis and June capital contribution under D-175. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '2b5485def1a81217ef2dbc679e2ebd07b204d6f802f8b9ef7d30171da4c35f0e',
        'src/settle/revenue/balance_sheet_job.py': 'bbcffef61ae7ed618064c6ce913a66f3a9677c9de7fb13976f3498c431ce0d2d',
        'src/settle/revenue/balance_sheet_store.py': '6b6db4d9a7b6841fb3c1bf43ed8db3783481cfdeaf76db0f63b00e0dffea0ef2',
        'src/settle/revenue/cash_flow/classify.py': '7262eb1427d70d57ea442a138cb977e00aaf376bf324e9743bceadc74a65f9a6',
        'src/settle/revenue/spark_genesis_capital.py': '38fc8e31f926b2c1d584aedbe2935400ac7c02019a63a3b46899fdc9fc0ffcbe',
    })
    # Spark D-037 earned-period reporting correction. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': '854d9d5ce34e85bb8a1f90c4722c31e8eb5114c46888ff707cfd3e6b25194f53',
        'src/settle/revenue/msc_gross_ledger.py': '1673a8f612c733bf2cd94ec4c4eba3f932d1153fda6734c27198fcf00be4a4da',
        'src/settle/revenue/spark_reporting_job.py': '87c208003f00e4c7bfdaf200a676ac16cfd37bfad773ee92fd00751fe9a4e85a',
        'src/settle/revenue/spark_reporting_store.py': 'd24c8a35d14051244fe9aef27e5749839e4b40ed10cce645bd082f76331fb269',
    })
    # Spark funding correction audit row uses dashboard source contract. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': 'eb3bae66a29b4d455a5a0e04f6455a07f8ad9ff4bc3700fe8db7638309d8e83e',
    })
    # Apply the D-037 funding row only on an opted-in statement. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': 'cd3377822c348226f3601b60ceec299ef4d1f56e12b70b0a5f6c781c37ddb044',
    })
    # Spark finding 16. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/classify.py': 'e10b75d3c37554e886f50e7eddbaf4320740000a129c480717f8e887146db058',
        'src/settle/revenue/spark_launch_liquidity.py': '75b05936fe2c2994449ce267dcbe33f1653e0e78b5d77284793e19cba115d26c',
        'src/settle/revenue/spark_launch_liquidity_returns.v2.json': '9602b3ebd91c871edff3935c3fcb77f9416962fe107083b07f930abe9b8b8d91',
        'src/settle/revenue/spark_reporting_job.py': '2bc6076bfe6b40f3a5915fc95e9d92f68f46ea2673e999596d33c7b1f17e036e',
        'src/settle/revenue/spark_reporting_store.py': '80118d59772ba73fc60a1d9deb7a876245b8d7537482820fdf87aa82df7bd968',
    })
    # Exact Spark event classifications for finding 16. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/classify.py': '903c1ee5d25a516d3ae4373bd4c3de3cdccbf3667d6e5c8f8fe974d138a9ac30',
    })
    # Spark finding 17 rebased onto the current financial release. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/classify.py': 'aa333b995325d55611bf6482c0e557576c5bbe9049df0bf8e2d21ec684416fa9',
        'src/settle/revenue/cash_flow/job.py': 'c580dece43e3798ec0501e2a81aa25548100ec75f06f1a462cb2d7c9be770300',
        'src/settle/revenue/reporting_expenses.py': '840938f75a97ce4635fca05489502bfd9d14f3c77d83cbb610fdf06d0cd95c36',
        'src/settle/revenue/spark_stablecoin_incentives.py': 'f45a6fd66a09dcf46adc018eec0811ee545cc6069ba35f519f68ecfc58c22bb2',
        'src/settle/revenue/spark_stablecoin_incentives.v1.json': '2690ea3806a211be78227e802713cd4c836f6cf572c0f9dd576b08519b25a09b',
    })
    # Spark finding 9 rebased onto the current financial release. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '31f880de8c4f20e15a4a585d232ea26f258c2781043a56bd970697f1abf50c88',
        'src/settle/revenue/cash_flow/classify.py': '488b485bfd2cf59759de3070be8b7301a63850f5081b68860831fb5f25469c5a',
        'src/settle/revenue/cash_flow/layout.json': '484f0fba0f0b6c49dbb07a32aaca10a3307dcbec32105015b5339fb26649a7ac',
        'src/settle/revenue/cash_flow/model.py': '7631d165169a252bc650e33847b99feea6ddde6084bd39ae42da8d98e20c0063',
        'src/settle/revenue/cash_flow/offchain-funds.spark-2026.v1.json': '6c781e39d2f4f055ccdbd7e802a882ca8eb0142c898a6837eb212dcf9bcb6811',
        'src/settle/revenue/cash_flow/reviewed.py': 'a07168df2cf710420e349fe1694ea86dc3226fcb1ae92e8943217c9588b33aa7',
    })
    # Verify Spark X Layer CCTP and ERC-4626 replay through the retained December cutoff. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/extract/hypersync.py': 'f681bb16b52ae392821daca705f67b8dd13ed5625690dfe545dfe5ac2394b130',
        'src/settle/revenue/cash_flow/collector.py': 'a7f14d5c15c5b4cc88769a41a8d0295472e3d1a3c7d436b2bebf056ca4d49b50',
        'src/settle/revenue/cash_flow/job.py': '30b5b361112eee597db5ee3ee704adcba9bd13a7209687c2ece20aa481141efe',
        'src/settle/revenue/cash_flow/spark-xlayer-cctp-2026.v1.json': '961876492d2bbe6883ae4a229af7f8a9bbe0092dd6c345e5551179ef4a7b9591',
        'src/settle/revenue/cash_flow/xlayer_replay.py': 'eb224ea8864f5da2f7559e7e15481fa9d176257a1f4b0fcda2a479735fde75a3',
    })
    # Bind Spark allocation-revenue corrections on top of the verified X Layer release. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/accounting_bridge.py': '565e96343adbacfd6e2ee6b9e4733958fc70c1b924803987030f51d780002e86',
        'src/settle/revenue/cash_flow/classify.py': '33da98e9b43dbc7d1843a771e55976d49877e869a2a7f5fcca57880c6c745359',
        'src/settle/revenue/financial_spark_review.py': '58630e935503ba312aaabd5ca6f9dc63bab4b15d1f1140d0c12024c5119cc5cd',
        'src/settle/revenue/spark_anchorage_receipt_interest.py': 'd845527bb58dc9f80645730ed596985fe557c218bf2b5c5ab4df2f14245ec683',
        'src/settle/revenue/spark_anchorage_receipt_interest.v1.json': '31c369b9f220ab3e346def6d5a76edcfa0e992eaa13eb3ce2877f09a8cb59082',
        'src/settle/revenue/spark_maple_direct.py': '202d341ce3f1728be1f1eb56db98cb814e59d352cbe891a8daa322868a3e977c',
        'src/settle/revenue/spark_reporting_job.py': 'ecb28246a9437203dd6fb8e3317784b1d48e699d2fed416765011db4ff9c2d4a',
        'src/settle/revenue/spark_reporting_store.py': 'c745715878f333b450198f1dd8b61e70f261bd4d5f2f8b2e9f1b6b26fba95f99',
        'src/settle/revenue/spark_rlusd_conversion.py': '8d30c42da80b94b3622c2e8dc73a73c31247d6748bc55664a517a088153e96ff',
        'src/settle/revenue/spark_rlusd_conversion_transfers.v1.json': 'cb62d159e0c1a2282e445c1731326670c041600cc45275efb54cc4fb7f05fdc5',
    })
    # Bind Spark cash-perimeter evidence and projection for reporting. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '5f1bf68a9185d802fa3aa207c6c75a09ce575c0afb06aa23ba236f6452dd1180',
        'src/settle/revenue/cash_flow/balance_replay.py': '197b82090227a40fda01cb911155704e2f87400815a838812429a1c4de5afcdb',
        'src/settle/revenue/cash_flow/cash_perimeter.py': '13e729729cffe65e7f59a76ab54a70cc8e7f6956ce4e10d315bc3459ef0d452a',
        'src/settle/revenue/cash_flow/job.py': '23734f5fee1de4bd69d2fc101c9a2a806cb6df34725a350c6d9baf5a88d8b399',
        'src/settle/revenue/cash_flow/store.py': '6a7387ea9f6ef6ffad2c0820517990f9bb9f9b1d96dc68694c29a791db0626da',
        'src/settle/revenue/cash_flow/xlayer_replay.py': '35001b8100dae54e4512eef2197011f1a878483e2eaf93cc54eee88cb5e1155a',
    })
    # Bind verified Spark sUSDS swap and transit accounting evidence for reporting. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': 'd8a172de7a412e3203521a819521b02c89ab4353d96ed34545c09f26d90b5af0',
        'src/settle/revenue/spark_reporting_job.py': '4f64303f3c6e5932cbb484796ce0ad72c03f1004dbfd91e63a4125a18e6d675a',
        'src/settle/revenue/spark_reporting_store.py': '908d3be04388d5d94b0d7ab71d6e9720eaa21d163f375530322885017527d908',
        'src/settle/revenue/spark_susds_evidence.py': '16c1cf88924952425bae83d9a8066f87a82980f87f3137d9193d00113dd63491',
        'src/settle/revenue/spark_susds_evidence.v1.json': '76a265069566b33c52073f859ec88d8a062993605552e4df2dd6faa6afd134a1',
    })
    # Separate approved Grove Merkl receipts from Aave yield. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/project.py': 'f12021a7c50b756a26c5894678ab2793e1acddeec7b73eecad6f515bf652f8f9',
    })
    # Review indexed Spark supply. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': 'aa9ef127f05795e0fcf7b87190bc4ba106a0ae2edf8f74657465b2906db2bad2',
        'src/settle/revenue/spark_indexed_replay.json': '0b52f2501b967a9eb02f6b48e110e90e5e92f22c077c848aa9c308350d1928ae',
        'src/settle/revenue/spark_indexed_replay.py': '53534017038dc3b4c2554390dc2778028175da6441d1c4e2ece168134c394ca5',
        'src/settle/revenue/spark_reporting_job.py': '487801269d9dc4413d2c63a88ce494392a30ac3e95058b2e38a9227934da66e5',
        'src/settle/revenue/spark_reporting_store.py': '04d8b4d9313e8a0c29e014e248998134cac23311f1fc52d7d128ad453d5234e0',
    })
    # Tie Grove launch expense to genesis withholding. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/grove_penalty.py': '60b22740a96e8477110ffb6ec8f2ce7fe24a061a700710f7e47fab5085c66c20',
        'src/settle/revenue/entity/project.py': '32bce39afd98cee7b034d08faaf219d8279003079494911d08912f93aefcdba7',
    })
    # Recognize D-168 Spark operating payments and same-wallet conversions. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/classify.py': '0558a6735ec27dbb31a4ddd17f69aaf48be89934e7e89f76074fb7e5e542fe6c',
        'src/settle/revenue/cash_flow/spark_operating_mints.json': 'e07d80c7f67e92082b69af70f1914280609353214d5bdf9ac4e740f7bec6d30a',
        'src/settle/revenue/cash_flow/spark_payees.json': '9525b0be9f2589f27e406713a609a087ed6d3fce6afb5e94ebcb07750049c59b',
        'src/settle/revenue/cash_flow/spark_payees.py': 'fe3f06ef05cd3297bc459ac007e89af138aaf114df5b2be6558d9108284ccbaf',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '065deade750f1b5658851b88167005b6b989cbe51a6390470ae56cda243935ee',
        'src/settle/revenue/balance_sheet_sources.py': 'b370571bacbdbb446fbe172a9055c1a2deb0e48b41b35a2d26188b2310be373f',
        'src/settle/revenue/spark_payables.py': 'a6b8acb2293dfeb86fde77287b5b8ff496584723f35c2e1cf789d48628cfe7a6',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '056849edfc44913039a9781b3077e0dfa625c4cea0292b9d46ed30039e5c7057',
        'src/settle/revenue/balance_sheet_sources.py': 'da8e1929b7f4eca3fb36716d42e213ff1716c1feb865e467b3263de557fe7b88',
        'src/settle/revenue/spark_staked_sky.json': '1fce142e9d708b05a783f9510bf302a65066d9df5aec0a051f938506d6747576',
        'src/settle/revenue/spark_staked_sky.py': 'e4ae2adb15741f7f8aea653a66d5a093307cb03d013609a0a31d3353c97d02b1',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/spark_opening_equity.py': '4d88db78222edc9cf4b220b5ffd39404e1555eeeafbce9ada1fdd37f5ba07cf7',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/classify.py': 'f65e0b52dbd4b38d64b7fca9d19dd2e2f79ca33efb12c06c3f7a28b03f726c30',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': '62c3bec67cde75b85f1945cc64a351fa4ac74d797bb1f6e32e7598c6ba7bfde6',
        'src/settle/revenue/financial_accounting.py': '8cb03dc54bb0c9f1951ec7c197a9591eff5b4c4e706a7222e7f8170047551a15',
        'src/settle/revenue/financial_spark_review.py': '3cd9205c4babbae3f1b6bed2b1e80cb206c9cd0be8f42eb0323aad0f40c033b5',
        'src/settle/revenue/financial_spark_statement.py': '63738f37d70b20aaf02437dcaf773e7d4ea4728cd97beec843cda610c2bdc53f',
        'src/settle/revenue/spark_reporting_job.py': 'db0ed4667aa252cd78b3f3411a272b9116780ff3c7b8593605ab43877c3ecf69',
        'src/settle/revenue/spark_reporting_store.py': '6d446fb62880db62372ad57c64df79898f59f20a529d10bdaca56ce3f928c5a6',
        'src/settle/revenue/spark_reserve_replay.json': '531b1157e5da074690d9823da7383c0c1b20e97ea98e4661888f1cd1fa0021c5',
        'src/settle/revenue/spark_reserve_replay.py': 'faa8cece5aeaa0931a3b3037e332eccbd9e78b969c5239ee715bb222cdc39b0a',
        'src/settle/revenue/spark_stable_scope.json': '0bfcecf39c53e4cbb526d2e0c5e5feaf3d099a395a1de2bd100e47e4c9eb3460',
        'src/settle/revenue/spark_stable_scope.py': '03d11eeb608eb5756881af0beea4ad8201f95a540c6b451e77300c1e960c7d3c',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/margin_balances.py': '17211a018cf3223a8ad1c98d39e11c22ae2f0fbacf7cdb02612ad504f79056f8',
        'src/settle/revenue/margin_balance_job.py': 'f39d8323a5418c3b59f1201b6b80b3397770f4c76cf6d7981a53f90e7b8d7258',
        'src/settle/revenue/margin_history.py': '9cf293a90c5600db4345f7bf00a1532ce423e1ef400c75b60ca90e9a87d4457d',
        'src/settle/revenue/margin_history_job.py': 'd54ccfc9f302f7d13d99d9fe790499f8aea8d8ba83be25a48d5842419eab2b79',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/margin_balances.py': '7b3a13ec547dcb77e7953811166f7933c50e46ced193d0e6e3bdfe95c824c413',
    })
    # Reporting only. Retained MSC inputs unchanged.
    reporting_sources.update({
        'src/settle/revenue/margin_balance_job.py': 'bd9469f6b39c4fb1e52292583c9ffa460146fef298b4002f54686a8081b24804',
    })
    # PR 374: November expense estimates, SPK margin inputs and Ops savings classification.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/job.py': '049139feac8302590f7c4ecced709f3a7aae0524e0d4e6fd544f6cdb25b7b9a5',
        'src/settle/revenue/entity/config.py': '20153da5fbe1f52edeab651534007d4066978d53d328728a0cf98d396db347c6',
        'src/settle/revenue/margins.py': '43790082d3756e23841adf6a509c03e5662fff932e295560a9174a695ae6a567',
        'src/settle/revenue/november_expenses.py': 'eb8f958faeaba7d15aabc5fa6c6476d82e50b837402f3c3d526f2045e2b3815f',
        'src/settle/revenue/reporting_expenses.py': 'e20b7ca924aff5ef0ff0e61209bfdec41ddf621701202b024af3a84a40ca175c',
        'src/settle/revenue/spark_treasury.py': '99937c56189f0ed5ea7efb06c2dabbbdf54d8dd65f0f72ed604099234e8edca3',
        'src/settle/revenue/spk_daily_closes_2026.json': 'e3f2bfb60c3c362238f009efe50573b1f93972f6a1d58b83ae27bcd992dd60c3',
        'src/settle/revenue/spk_margin.py': 'ceacb74f93f4cd7bd45386ab9a42486995605414e30a05c9d6edacb381e0e325',
    })
    # Net funding for reporting margins and opt-in legacy balance upgrade.
    reporting_sources.update({
        'src/settle/api/financial.py': 'fdbcf21f7a373e9dc1dff25bcc83a96089d0a8167662c819488f49c24be1b62b',
        'src/settle/revenue/margin_history_job.py': '18e1f0085415b6d68f96d634fdf74baaa1c6711e0ff4b2a1df59645447532e88',
        'src/settle/revenue/margins.py': 'e880adf754525e04cdbe14126e20f594fa7f45dc3ed0d24f89587e3f10a06e42',
    })
    # Entity job: defer the newest unfinalized cutoff and log redacted errors. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/entity/job.py': 'aadd9c17d3dc19b48f59b068eae59d0f4214d3aa98ea1415847d9007310d7369',
    })
    # Cash-flow RPC: back off on provider throttling and name the failure reason. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/collector.py': '0d5e5a87e172c3c0b0bc3fa4953b8a75bc1200bb0289143cc09e9cd4f5f46eb4',
    })
    # MSC tracking gaps (Dec 2026): reporting-only Robinhood/Plasma venues, known counterparties, inflow capital exceptions. Reporting replay only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/margin_history.py': '959abef7a86d75acbc81f48db48437e2c809b4ad90feecc8b7e5d2bf045cbfac',
        'src/settle/domain/primes.py': 'eaf365b135ec5f2d83ff5a5d247a1623a1f76093e23d78bfddd61a048dbb0d77',
        'src/settle/extract/rpc.py': 'f50ff70cf7816f45ad42fee9783bb46abdc5b41b7474ddf39003ccb72baf7ab5',
        'src/settle/normalize/prices.py': '0d2796d18895e49c0ddd84bca3de0102f9365a6c793876f30c67ba24033bc183',
        'src/settle/normalize/allocation_eoa.py': '18b8c6fd9129cea27e2428d39222bbc05c7cb644015b1533bc889fab131a7c67',
        'src/settle/revenue/entity/stocks.py': 'bf765128b439eccff1c833a77c664b0cfe9f7ac8e7e4550bc20c6bcad7c6b910',
        'src/settle/extract/hypersync.py': 'a2328a79e530e81dbc22bf91547b352beb8fc642030cbc9e8419c7a3dd6d3618',
        'src/settle/revenue/entity/config.py': '5d8cdf582ac4fbaf82a9c9c2581529fb039a8737caa65e1602d983b17d6d76e6',
        'src/settle/revenue/cash_flow/collector.py': '9638d612625576ae1e58718cde02630986e05cddb205bb0e589558f3c2b26ab4',
        'config/spark.yaml': 'c7ecaab297cd28587c436c7758373035ecd412d3d5623ce4721e2b54822fe098',
        'config/grove.yaml': 'c50be3c0ece923e01de564b32bf35685e91a1fd2100b7e18af443b5dc732665c',
        'src/settle/load/capital_exceptions.py': 'ccf9e7e231bfe60a769847e2d66d2eabb4b69775e03784f99dd5618a5caeb338',
        'config/capital_exceptions.yaml': 'e37ead863b45b7ab33b3c06877ae338fcff183e6de7367bbcae3d010fecb00e7',
        'src/settle/load/summary.py': 'cb4a14b20235b8c3fb7c70d26f61d832bcae24d2a88a137edf7366cdf75d5504',
    })
    # Native Oct–Nov cash classification: reporting registries and the cash-flow
    # bridge only. Executed MSC records are read for cash, never to compute MSC.
    # balance_sheet.py drops a shadowing import that broke the Spark projection.
    reporting_sources.update({
        'src/settle/revenue/balance_sheet.py': 'e3fa6ee813947c51dfac5192d643a19f054cd248bdeb16c4487fb53d4835f495',
        'src/settle/revenue/cash_flow/accounting_bridge.py': '1609c3ea64fb723d594343f428dc870eb2559b5e442c4bc432d975fd1d8ae0c0',
        'src/settle/revenue/cash_flow/build.py': '0369136373e1d56fb37177b5c4e26e4840f1179c55238eb5a1a3aa75e29291ad',
        'src/settle/revenue/cash_flow/classify.py': '240e1905e0656a9beb29cc59624a5b672ca21ad45170a4f4c2607628523920b7',
        'src/settle/revenue/cash_flow/investment-deposits.spark-2026.v1.json': 'd5600af78e7eb8ea059e3ed75cb6d0023012abee409d38bbd80e9ccc8e0e23f9',
        'src/settle/revenue/cash_flow/offchain-funds.spark-2026.v1.json': '4a0a7ce5a57c921fab6bbf6797708bb87d162ed43c428aa658183480839b8054',
        'src/settle/revenue/cash_flow/receivable.py': '5dc527eb7f5d857c6e4d782ccbd9b061274b2407ab0de052420f59abd43161d3',
        'src/settle/revenue/cash_flow/reviewed.py': '1c4c7fee303772df45e47d6da80f22f6f73f3779d2ade7ab894de3cd73681461',
        'src/settle/revenue/cash_flow/settlements.json': '87898f9150777b19539e474d0be97daa438ac88a4a41b2accee3bbdfc3828b0c',
        'src/settle/revenue/entity/build.py': '3580b6303a1442c4da2caa2d05719179472052c72a44a177031eca6fdc448444',
        'src/settle/revenue/entity/grove-payments.json': '1552d0482fdeb300acbe93949f61ed2dd1bd07809ee9f773756dae5ca68b1df3',
        'src/settle/revenue/entity/grove_venue_cash.py': '31d615b8bd7cdae3624967a61ac5ff8b21d2bc81324fe8e9b936d25b972c220d',
        'src/settle/revenue/msc_gross_ledger.py': 'c1c316d38d0bc04efc0c890a0fd7bbdc0d2d71781fed31e1baf0b3d9f7641bca',
        'src/settle/revenue/spark_bridge_stocks.py': '524d0333618bd49be46e72e109e8d3e73b42cd5651ca343ba2f79643789b619c',
        'src/settle/revenue/spark_msc_pending.v1.json': 'd95e90d491a184c7bc68bb67fa032dd8dc724b423483ceb910673b3a386c2f86',
    })
    # Native Grove balance rows from October 2026: reporting-only builder rows,
    # a reviewed schedule and a deposit classification. No MSC formula reads them.
    reporting_sources.update({
        'src/settle/revenue/entity/build.py': '7f55e92e9a7c336c1022f4c8cc537cffda654c1694cc061e2a46eadd963f710e',
        'src/settle/revenue/entity/distributions.py': 'dc295c64320a6af113a3bacd0bb66278be44af3637f4623f56e09c686277d9f9',
        'src/settle/revenue/entity/grove-balance-2026.v1.json': '188676fbf6e450547a61d66ff7bbdd8325906dc9fb45ad9ed107c4973fdcad4c',
        'src/settle/revenue/entity/grove.json': '8d0eb88302731a0251b8462f78465098302744111598f8179a6fdf0f18205ccd',
        'src/settle/revenue/entity/grove_balance.py': '52cf3a12dd4741d2e614fb29f5581bb7f76610ff6066dbab7d8d26f89b1b53a3',
        'src/settle/revenue/entity/job.py': 'c8a23d0b1eb6eada9b9e753c0deb7e51b2b5eb5bc807fd43106f0a3b92eb2516',
        'src/settle/revenue/entity/project.py': '8a71e52c81874198691b0e8007b1e11e0ca894d9e782569d01f7cfbea38b6c67',
    })
    # Entity balance rows follow their parent's subtree (presentation order only).
    reporting_sources.update({
        'src/settle/revenue/entity/project.py': '30b9978c5cf7d664bc6ea438fdf52394700fa5b6f9a4055fb13e13fa1e866373',
    })
    # MSC #15 (D-018): approved November figures pending execution, booked as
    # Grove's reporting accrual. No MSC formula reads them.
    reporting_sources.update({
        'src/settle/revenue/entity/grove-balance-2026.v1.json': '7350b7b62adf94954f11b6d7895642f21800c34ca37cee41a53f6b4205e24abd',
        'src/settle/revenue/entity/grove_balance.py': 'e8738c01f7422e92ce6c93489ca8ca933756b50c0d2c2c772fc607e13951f2b7',
    })
    # Spark proportional Sky/Savings cost (Dec 2026): monthly allocation documents carry the split fields and the prime-level reconciliation. Allocation analytics only. Retained MSC inputs are unchanged.
    reporting_sources.update({
        'src/settle/revenue/allocations.py': '98a899ec87af1aa79d137ab1bbd95d86cf414101e5878dfbfc84e18f1219eb62',
    })
    # Sky Core slice 2 (Dec 2026): the 22 Dec workbook (accounting-reference 505f039) with its cash flow statement, estimate fill marking, leading-minus formulas and the cash flow Check 1. Sky Core reporting only; no MSC formula, input or sealed October output reads it.
    reporting_sources.update({
        'src/settle/api/sky_core.py': '28956735f7832b1dfc4b0ddde9b9105403786d40e101fac8f568928879b64569',
        'src/settle/revenue/sky_core/importer.py': 'ba5c1eea22c1c0ea1144c9cfc2a802a61bd2909cce348ffd1258c8264e9f8ee6',
        'src/settle/revenue/sky_core/inputs/sky-core-balance-sheet.v1.json': 'a417167ea9dd90d42e7f414e2b43f278040120a06f2fc173f09d0f385924919f',
        'src/settle/revenue/sky_core/inputs/sky-core-cash-flow.v1.json': '9c6fcfab2ffd9b5c8aca553eb274e7ab80a044c4a6f0379870d1181af14ff138',
        'src/settle/revenue/sky_core/inputs/sky-core-cluster.v1.json': '9837aa28f9a4efdb873496129268d0a981c43765dbf6f3d7c2ce33ca55b2b168',
        'src/settle/revenue/sky_core/inputs/sky-core-financial-reporting.v1.xlsx': 'c705818b619f184ee895385b6e1e23d4a71f5246715d40ee9eb4ce834c63ab13',
        'src/settle/revenue/sky_core/inputs/sky-core-income-statement.v1.json': '9bd7bbc4fd7a1ab73eaced68b2b88b1bdd7ee2a52cbf287d521f998141fc9068',
        'src/settle/revenue/sky_core/inputs/sky-core-workbook.v1.source.json': 'bad97f38238eb3af6d7712fb3e053cd4be2e2b6c0a947eb9132d7d919c32abfd',
        'src/settle/revenue/sky_core/job.py': '26fd552d9981d5c1c75194f8c03c9024aa4a2004a5ad07eec5c4ebaa86ad3046',
        'src/settle/revenue/sky_core/parse.py': 'db2a87e674fc90f25f676a627b378283ad93b3ffae9d49e3238e7f576dd73af7',
        'src/settle/revenue/sky_core/project.py': '05d2355af70a04944373d0c7136414ec49f2577847d9ea5da6e444ea68172207',
        'src/settle/revenue/sky_core/taxonomy.py': '9dba722e29f199d239b1087a09dc8de40ca1a50d880b2b456981753cb91aeb66',
    })
    # Prime statements in the Sheet layout (accounting-reference 505f039): a display pass over the dashboard
    # publications that orders, labels and groups rows. No MSC formula reads it. The three statement guides
    # document the new rows; they are prose and no code reads them.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': '67a5682798afa2250f1f75a413ab9388dcf05e65bdb107bdbedb61baa18f3b58',
        'src/settle/revenue/CASH_FLOW_STATEMENT_GUIDE.md': 'a632e0eb4e4a1ad40299a7be33f2e7ae7d1e3219757bc959d7e022f2aca596b0',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': '6fb0a6ae791d3b1ad574adc5ded2895429c9ec25fd760305d552342d67992146',
        'src/settle/revenue/statement_layout.py': '97a826c555f9051349708615de5249caea3ce80ce4b60779b686fe2cdf84421b',
        'src/settle/revenue/dashboard_publication_job.py': '2c354fb9e37abea068a70420a99b165dc6eb6b4f4b3fa735cdc27790dfd0fbbf',
    })
    # The rest of the Sheet's rows (accounting-reference 505f039): the same display pass adds the shared rows,
    # Spark's balance sheet tree, Keel's and Skybase's face lines and Grove's Prime token and Galaxy splits.
    # No MSC formula reads it; the guides are prose.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': 'bf15ae577261e4118d448bf5e068a14cd87b4cf646f36694ae82e883bd95b7ee',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': '3e7e866b17a53b722b58290e7dd355c26477133501ac6e1c734af2d99acd8637',
        'src/settle/revenue/statement_layout.py': '37fa8b93c198b270e8b9f2395341a0d1c6138987cd9057b28a023b9ce7f996a7',
    })
    # Months an entity statement does not cover (before a prime's statement lifecycle) are not applicable in
    # every row; no amount moves. Display pass only.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': 'be2b6c0784df9226cc35c8595119620aec6830985b3ca54a089d32dc3559064c',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': 'a1e5ae2a0f095e966de8ea1f82104431bd57e3f96fb975f48666425fb6887922',
        'src/settle/revenue/statement_layout.py': 'ebd0345e2800c77052918679a4641ab3c8366e45855835c8740782a2a941e962',
    })
    # The layout takes the live builder's current lines: Grove's launch penalty under its own id (#362), and a
    # Spark balance sheet without the staged Galaxy deposit (#377). Display pass only.
    reporting_sources.update({
        'src/settle/revenue/statement_layout.py': '46eded4288958588e4c882bf1dc92558ee460e0015462b8135b2aea2c31dcc55',
    })
    # Spark's opening equity restated to the Sheet of 22 Dec 2026 (accounting-reference 505f039): opening
    # policy v5 with the Opening balance in two parts (D-103), payables v2, and their replay. October's own
    # closing stocks do not move.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': '5b93d62d1237010cdc74eed5a652e877f0063b18d92b78e1b333d4717291f98e',
        'src/settle/revenue/balance_sheet.py': '97854cad5c253b507d38e8850199714b1d2ce652aeeafb321da6a7acc6eade33',
        'src/settle/revenue/balance_sheet_job.py': '2eb6f5ffce03a84cd5b37975d18b225af8df89868dc9b19e4ce85a558fae378b',
        'src/settle/revenue/spark_opening_equity.py': '2d30123886b8a5a7673e6e7efb45da3a0807a6c0ba23492ec1d1a7a275df6330',
        'src/settle/revenue/spark_payables.py': 'f2e5293fbc8e7c59a92dcaeb742a7a7820652fb72fec53a9961dec0238335a52',
        'src/settle/revenue/statement_layout.py': '05e5e2cc7e24a546602f66966b11fc95fee35f4ccfddb64286b00e77ddf52171',
    })
    # The Sheet's costs and Base rate of 15-22 Dec 2026: D-052's SPK for liquidity, D-237's Arkis payment
    # as an expense paid, D-283's Sky-paid Grove cost, D-291's settlement re-runs left out. October's own
    # figures do not move.
    reporting_sources.update({
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': '9bfd70e5b39e44ae08e52d7dd3925e203f537c7d861a204be27c116d43e63a82',
        'src/settle/revenue/cash_flow/build.py': 'e1a4dbc083b73629807371d58c58354864f9d7d0bc0e14b4bf9cb8c0bf3f1087',
        'src/settle/revenue/cash_flow/classify.py': '02a6b73d2da0a5a7f06b007511bcef51b4fd75b02bef872371a54228e3c4ca97',
        'src/settle/revenue/entity/config.py': 'edc4d379274c83538b8eb1e7a103aefa6e11aa423c5749d5e1b4b75d33451b08',
        'src/settle/revenue/entity/funding_corrections.py': '00560e2fae74005e6571afe2aa3a80a25c6d6eb6f0ae50b1679e9cb5673ed9d7',
        'src/settle/revenue/entity/sky_paid_costs.py': '3b9fc2688bf04f013f044e967d87c3ff0e10b4b2fe5953f335324e3d745458d7',
        'src/settle/revenue/financial_spark_review.py': '7b3dca25e3024cdc1646e29b5b8d5a934f9087b649c06600a44150801f433bc3',
        'src/settle/revenue/reporting_expenses.py': 'df0d76696dc089c91abe187ebff2323177b82eddf989f30c73ce162a8e55d58c',
        'src/settle/revenue/sky_rerun_exclusions.py': 'efc2f3aceef5aeeba4f8aeba3d7e385b38144be82572b787284a3d036d52423c',
        'src/settle/revenue/spark_liquidity_tokens.py': '1f7428df506d8009b0a9cd507d39c2fd50ed3d15c293f1b176c76c92d964f083',
        'src/settle/revenue/spark_liquidity_tokens.v1.json': 'ce5944f7ff1a2ae2e6c0e62b2c4e5cd1df9e10497877059a7e32955ce69e0cb3',
    })
    # The Sheet's Other income of 22 Dec 2026: D-259's unidentified receipts (November's Coinbase Prime
    # receipt leaves funds from off-chain), D-284's stablecoin swaps, D-028/D-308's other interest, and the
    # layout that shows them under Other income. October's own figures do not move.
    reporting_sources.update({
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': 'ea7216e18236849a04d5caf2281859e2ecc4bc928a7d825921efb844dc51bdb2',
        'src/settle/revenue/cash_flow/build.py': '62a547c990dd43f0a0b04dba316b01dea40c09a0bf7fda784d43bfba2a7b16df',
        'src/settle/revenue/cash_flow/offchain-funds.spark-2026.v1.json': '6c781e39d2f4f055ccdbd7e802a882ca8eb0142c898a6837eb212dcf9bcb6811',
        'src/settle/revenue/entity/native_income.py': 'd5b6d41e00785e40dc073c7aa51e7e91de4c88bc5579ad01744a3b085a1ff0b9',
        'src/settle/revenue/financial_spark_review.py': '89ed8c94ec4300d94aa94561e756081bde54a20c8186c7afa9bf0c9c1f88e7e0',
        'src/settle/revenue/sheet_other_income.py': '94f9857afb0ddf1fecd94f00db93aebad81f79da89511f0d0c5bcf6f9be5fec3',
        'src/settle/revenue/sheet_other_income_2026.v1.json': '38f946264b39ad0dda0d921170dda38ddecfb62c025b3093be9bca21b5597c88',
        'src/settle/revenue/statement_layout.py': 'c7b342f688e25a310e58d25aa84425aa255d711dd02054418f07081cca67ad35',
    })
    # The Sheet's Spark allocations of 22 Dec 2026: sUSDC and XLayer Morpho revenue (D-056, D-047), the
    # Uniswap USDT / USDS fees the settlement did not charge (D-063), USDG and sDAI (D-302, D-069), and their
    # rows; months after the Sheet's November are unknown. October's own figures do not move.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': '8d2d630764d5b4bd5325082c395c9a8702c3e4ef83dc94388eff3bbe0ee2d2ce',
        'src/settle/revenue/INCOME_STATEMENT_GUIDE.md': 'e7e29be474b051d4b9504a4b3e9c29f1ac5598168687579ae07bd3e3c7d594c5',
        'src/settle/revenue/balance_sheet.py': 'd8382522885ffcbd9ecfd79bf913ccde1ea800a2d76f2625d28d60146816cdd1',
        'src/settle/revenue/entity/native_income.py': '421d318d0f013b3c61ae502793ef498d6b4f1806b438f81ee8355a9d9a2ba42e',
        'src/settle/revenue/financial_spark_review.py': '390da27ba73614d2f9a70d2b8202cae950d4ef04f76bd70c821814bf5f99098e',
        'src/settle/revenue/sheet_allocations.py': '9c12637ca0cdad5b31f4a767ac5663aecef85046f2d15a0e6c428401fe256e50',
        'src/settle/revenue/sheet_allocations_2026.v1.json': '6f51f150adaad7defaed8ada69c10bd2c1c5f0fa78a94c5491aded39025a931c',
        'src/settle/revenue/sheet_other_income.py': 'b8b09706c0c50c13e6058455337f8b4f8bf18d43785b191e4496784d7edeefd2',
        'src/settle/revenue/sheet_other_income_2026.v1.json': '72234cd4b6f1869fb74da00039c11d137a3090eb3da5f394eabaa58000ba2690',
        'src/settle/revenue/statement_layout.py': '4d2402083dbf69d8f31a469bf2e3d697ee5f4c7673e4103b9b6ac5843b48964d',
    })
    # Grove's trading desk and own pool, from the Sheet of 22 Dec 2026: FalconX's working wallet off the
    # cluster (D-306), what the desk holds in Other receivables (D-307), and GROVE traded through Grove's own
    # pool as a Token buybacks child (D-305). October's settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/BALANCE_SHEET_GUIDE.md': 'c9fab24cd68658f5c754e246f0e8025dac94831b0e62de13f17ae19ff04222f6',
        'src/settle/revenue/entity/build.py': '491959b21fa79da22ecf03791ff25055c5a1f3b70e9c067d2f2fe1b90397d367',
        'src/settle/revenue/entity/grove-balance-2026.v1.json': 'e8870128d2b3b06fee17dc0e6825d7cc1533da480f2a4bbf9256be40d47b6b1a',
        'src/settle/revenue/entity/grove-payments.json': '37d555b1237bbc4870554d96c06bbe16309d4ff8f3b2e182b38fd8afa12d3397',
        'src/settle/revenue/entity/grove.json': '3e238c6bd938e8b4b4e7f0ad1ef71b339bc9ac2db04ff27d657cfb03a4e9259f',
        'src/settle/revenue/entity/grove_balance.py': '5c4cebb7a7b5325bc17ad46938d26757b3b129aed9dacd102d3a661d598dcc30',
    })
    # Grove's provisional December 2025 opening retained earnings from the December reconciliation (PR 405):
    # -1,878,617.29, rolled forward from accounting-reference 3f86bfc5 under D-183 and D-221. October's
    # settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/entity/grove.json': '2d385977575aee8a513b0897cee5dd79bb7a763fb1a8912fb7f08d907bbef004',
    })
    # Spark's stable scope from the December reconciliation (PR 406): accounting-reference 3f86bfc5 and the
    # reviewed evidence in scripts/dec_spark*. October's settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/spark_stable_scope.json': 'e396a2cc5febab556379fb0079c6c99c3fca2c1c9d8f46a9a3501327453988e1',
    })
    # The Sheet's label for Spark's sUSDS in transit row (accounting-reference 3f86bfc5); label only,
    # no figure moves. October's settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': 'ac677f40a78bcfe5b42dca03fccde23aa430f24898cb2a1e2aacee44f61ba41e',
    })
    # The Sheet's label for Spark's Anchorage row (accounting-reference 3f86bfc5); label only, no figure
    # moves. October's settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/spark_statement_layout.json': '364b32b19d11907174151a35f992be62cd6ff20da0c0c75cb1e6ff69bfe16e1b',
    })
    # Spark's issuer-reward rows as on the Sheet (accounting-reference 3f86bfc5, L7.RLUSD.S64, L7.PYUSD.S28):
    # conversion results inside RLUSD and PYUSD, no repeated rewards group. Display only; October's
    # settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/financial_spark_review.py': '5a74865e2b005f989e7ea7080a2aed50f143e39445c60b7aa93b638eaa1ae7c8',
    })
    # Spark's stablecoin incentives (D-145) and launch liquidity (D-148) outside Expenses booked and Expenses
    # paid, as on the Sheet (cash flow rows 16 and 17). Equal and opposite moves; operating cash does not
    # move. October's settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/build.py': '0e6a3255ad2edb0158b52dbfa9be495bf7d48610cb407fc6aeff84557382c0d2',
    })
    # Spark's Sky-direct legs, PSM3 USDC outside Ethereum included (config/sky_direct_exposures.yaml),
    # netted in Net change in USDS drawn as on the Sheet (cash flow rows 21 and 26; D-043, D-172).
    # Investing falls and financing rises by the same amount; net cash does not move. October's
    # settlement figures do not move.
    reporting_sources.update({
        'src/settle/revenue/cash_flow/build.py': '16a6944c5993c77ba33486565013db8380d1415f2080a3c88883139f467b2e0b',
        'src/settle/revenue/cash_flow/classify.py': '0b2088e0d79c0f7d82e9febc95a63ed7a0adc03cc2bdb612dca69917f211e100',
    })
    removed_accounting_artifacts = ('src/settle/revenue/entity/reference.py', 'src/settle/revenue/entity/reference_data/grove-0fa4450.json', 'src/settle/revenue/entity/reference_data/keel-6f937d8.json', 'src/settle/revenue/entity/reference_data/keel-workbook-check.json', 'src/settle/revenue/entity/reference_data/obex-6f937d8.json', 'src/settle/revenue/entity/reference_data/obex-workbook-check.json', 'src/settle/revenue/entity/reference_data/osero-6f937d8.json', 'src/settle/revenue/entity/reference_data/osero-workbook-check.json', 'src/settle/revenue/entity/reference_data/skybase-6f937d8.json', 'src/settle/revenue/entity/reference_data/skybase-workbook-check.json', 'src/settle/revenue/entity/skybase-dr-earned.v1.json')
    for path in removed_accounting_artifacts:
        check(not (ROOT / path).exists(), "Imported accounting artifact reintroduced: " + path)
        reporting_sources.pop(path, None)
        if path in changed:
            allowed.add(path)
    for path, sha in reporting_sources.items():
        if path in changed:
            check(digest(ROOT / path) == sha, 'Unreviewed reporting source change: ' + path)
            allowed.add(path)
    if any(p not in allowed and not p.startswith('src/settle/controls/') for p in changed):
        raise ValueError('Financial/configuration changes require a scoped source replay')
    folder = ROOT / 'reconciliation/2026-10'
    preview_path = folder / 'retained-close/prime_msc_preview.json'
    check(seal['preview_sha256'] == digest(preview_path), 'Original preview changed; use a scoped financial replay')
    preview = json.loads(preview_path.read_text())
    retained = folder / 'retained-close'
    cfg_path = retained / 'sky_total.yaml' if retained.exists() else ROOT / 'config/sky_total.yaml'
    check(digest(cfg_path) == preview['sky_total_config_sha256'], 'MSC configuration changed')
    cfg = yaml.safe_load(cfg_path.read_text())
    live_cfg = yaml.safe_load((ROOT / 'config/sky_total.yaml').read_text())
    if live_cfg != cfg:
        import copy
        expected = copy.deepcopy(cfg)
        from calculate_october_partner_rebate import replacements
        historical = json.loads((ROOT / 'reconciliation/2026-01_to_2026-09/data.json').read_text())
        expected['msc_preview']['2026-10'].update(replacements(historical))
        check(live_cfg == expected, 'Unexpected configuration change outside historical replacements')
    reference_path = ROOT / 'config/october_2026_official_reference_rates.json'
    reference = json.loads(reference_path.read_text())
    grove = json.loads((folder / 'grove-pr280/after-provenance.json').read_text())
    basin = {r['date']: r['basin_ilk_debt'] for r in grove['sky_revenue_daily']}
    wallets = None
    if wallet_inputs is not None:
        check(digest(wallet_inputs) == 'd321abe8c8da9f4eb255ed27ffc0116e8c91168fc693b9c0d59e4acb0ab74469',
              'Wallet evidence differs from reviewed PR281 snapshot f71f8d6 (June 20-21 added; October unchanged)')
        wallets = json.loads(wallet_inputs.read_text())
    results, sources = {}, {str(p.relative_to(ROOT)): digest(p) for p in (
        preview_path, cfg_path, reference_path, folder / 'grove-pr280/after-provenance.json',
        folder / 'retained-source-seal.json')}
    for entry in preview['rows']:
        name = entry['prime']
        prime = load_prime_by_id(name, config_dir=ROOT / 'config')
        report = retained / name if retained.exists() else ROOT / 'settlements' / name / str(MONTH)
        workbook = report / f'{name}_settlement_october_2026.xlsx'
        check(digest(workbook) == entry['workbook_sha256'], f'{name}: workbook changed')
        check(digest(report / 'summary.md') == entry['summary_sha256'], f'{name}: summary changed')
        sources[str(workbook.relative_to(ROOT))] = digest(workbook)
        book = openpyxl.load_workbook(workbook, read_only=True, data_only=True)
        try:
            rows = list(book['Debt'].values)
        finally:
            book.close()
        header = next(r for r in rows if r[0] == 'Date')
        rows = [r for r in rows if isinstance(r[0], str) and r[0].startswith('2026-10-')]
        dates = [MONTH.first_day + timedelta(days=i) for i in range(31)]
        check([r[0] for r in rows] == [str(d) for d in dates], f'{name}: incomplete dates')
        def values(column, header=header, rows=rows):
            # The renderer omits bridge/Basin columns only when entirely zero.
            if column not in header:
                check(column in {'- In-transit USDS', '- Basin idle'}, f'Missing workbook field: {column}')
                return [D(0)] * 31
            return [D(str(r[header.index(column)])) for r in rows]
        def series(column, target='cum_balance', dates=dates, values=values):
            return pd.DataFrame({'block_date': dates, target: values(column)})
        check((prime.basin_idle_usds is not None) == (name == 'grove'), 'Basin scope changed')
        basin_rows = pd.DataFrame({'block_date': dates, 'cum_balance': values('- Basin idle'),
                                  'ilk_debt': [D(basin[str(d)]) if name == 'grove' else D(0) for d in dates]})
        period = Period.from_month(MONTH)
        _, daily, _ = compute_sky_revenue_daily(
            period, series('cum_debt', 'cum_debt'), series('\u2212 ALM idle'),
            pd.DataFrame({'effective_date': dates, 'ssr_apy': values('SSR APY')}),
            psm_usds=series('\u2212 PSM USDS', 'cum_usds_leg'),
            sde_asset_value=series('\u2212 SDE NAV', 'cum_value'),
            curve_idle_usds=series('\u2212 Curve idle'), lending_idle_usds=series('\u2212 Lending idle'),
            basin_idle_usds=basin_rows, bridge_usds=series('- In-transit USDS'),
            subsidy_config=prime.subsidy,
            ref_rate_history=_reference_history(prime, period, {'reference_rates': reference}),
        )
        checks = {'daily_sky_rev': values('daily Sky charge'),
                  'daily_sky_rev_gross': values('daily Sky charge (gross on cum_debt)'),
                  'utilized': [D(str(r[header.index('SSR APY')-1])) for r in rows]}
        deviations = {key: max(abs(D(str(actual))-expected) for actual, expected in
                               zip(daily[key], wanted, strict=True)) for key, wanted in checks.items()}
        check(all(delta <= D('.01') for delta in deviations.values()), f'{name}: borrowing deviations {deviations}')
        native_check = {}
        if name == 'spark' and wallets is not None:
            expected = {c.value: (holder.hex, USDS_BY_CHAIN[c]) for c, holder in prime.alm.items() if c in USDS_BY_CHAIN}
            check(set(wallets['chains']) == set(expected), 'Incomplete wallet chain evidence')
            for chain, (holder, token) in expected.items():
                descriptor = wallets['chains'][chain]
                check((descriptor['holder'], descriptor['token'], descriptor['decimals']) ==
                      (holder, token.address.hex, token.decimals), 'Wallet ownership/token mismatch')
            raw_values = [sum((D(wallets['days'][str(day)][c]['raw_balance']) / D(10**18)
                               for c in expected), D(0)) for day in dates]
            error = max(abs(a-b) for a,b in zip(raw_values, values('\u2212 ALM idle'), strict=True))
            check(error <= D('.01'), 'October ALM idle differs from actual archive holdings')
            gateway_path = ROOT / 'tests/fixtures/usds_bridge/spark_2026_gateway_logs.json'
            logs = json.loads(gateway_path.read_text())
            def fetch(chain, selections, start, end, logs=logs, **kwargs):
                return [LogRow(**row) for row in logs[chain] if start <= row['block_number'] <= end
                        and row['address'] in selections[0]['address'] and row['topic0'] in selections[0]['topics'][0]]
            pinned = Period.from_month(MONTH, {Chain(c): wallets['days']['2026-10-31'][c]['block'] for c in expected})
            claims = daily_exposure(pinned, collect_transfers(prime, pinned, fetch=fetch))
            check(all(abs(a-b) <= D('.01') for a,b in zip(claims['cum_balance'], values('- In-transit USDS'), strict=True)),
                  'October bridge deduction differs from authenticated gateway events')
            sources[str(gateway_path.relative_to(ROOT))] = digest(gateway_path)
            native_check = {'wallet_days_compared': 31, 'wallet_observations': 31 * len(expected),
                            'max_wallet_difference': str(error), 'native_bridge_days_matched': 31,
                            'wallet_source_sha256': digest(wallet_inputs), 'wallet_source_commit': 'f526b0bdc1d60d37a5f30a807c51a19f2f183ac0',
                            'wallet_source_path': 'reconciliation/usds-bridge-2026/baseline-correction/wallet-inputs.json',
                            'scope': 'Partial independent native-USDS check only; not a whole-portfolio attestation'}
        results[name] = {'days_replayed': 31, 'max_workbook_precision_difference':
                         {key: str(value) for key, value in deviations.items()},
                         'independent_native_usds_check': native_check,
                         'asset_control_packet_present': (ROOT / '.msc-transfer-reviews' / name /
                                                          str(MONTH) / 'asset-controls.json').exists()}
    indexed = {row['prime']: row for row in preview['rows']}
    def components(root, prime, month):
        row = indexed[prime]
        return tuple(D(row[k]) for k in ('sky_ordinary_total', 'demand_side_revenue', 'ordinary_supply_net'))
    # Inject actual retained aggregate components into the existing reader.
    # Non-MSC is outside this research scope: no consolidated result is exported.
    with TemporaryDirectory(prefix='pr275-retained-projection-') as directory, \
         patch.object(sky_total_accrual, '_load_prime_components', components), \
         patch.object(sky_total_accrual, '_load_non_msc',
                      lambda *a: (D(0), D(0), ['Non-MSC not assessed; consolidated total not exported'])):
        projection = Path(directory)
        for name in indexed:
            metadata = projection / 'settlements' / name / str(MONTH) / 'provenance.json'
            metadata.parent.mkdir(parents=True)
            metadata.write_text(json.dumps({'scope': 'Research metadata projection only; no financial report or payment history asserted'}))
        totals = sky_total_accrual.compute_sky_total_accrual(MONTH, repo_root=projection, config=cfg)
    for row in totals.rows:
        old = indexed[row.prime]
        check(row.derived_mint == D(old['msc_mint_unrounded']), f'{row.prime}: unrounded mint changed')
        check(row.derived_send == D(old['msc_send_unrounded']), f'{row.prime}: unrounded send changed')
        check(row.mint == D(old['msc_mint']) and row.send == D(old['msc_send']), f'{row.prime}: instructions changed')
        results[row.prime].update(mint=str(row.mint), send=str(row.send), instruction_change='0')
    return {'schema': 1, 'replay_script_sha256': digest(Path(__file__)),
            'production_function_sha256': {p: digest(ROOT / p) for p in
                ['src/settle/compute/sky_revenue.py', 'src/settle/compute/sky_total_accrual.py',
                 'src/settle/revenue/monthly.py']},
            'scope': 'retained October arithmetic only; not full asset controls',
            'main_commit': optional_git_ref('origin/main'), 'replay_code_commit': optional_git_ref('HEAD'),
            'prior_pr_head': OLD_HEAD, 'changed_production_paths': changed,
            'input_sha256': sources, 'primes': results, 'canonical_reports_written': False,
            'fresh_canonical_finalization': 'blocked until complete reviewed asset controls exist',
            'network_access': 'blocked'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--spark-wallet-inputs', type=Path, help='Optional closed PR281 archive evidence snapshot')
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(ROOT / 'settlements'):
        parser.error('Use a separate research output path')
    def denied(*args, **kwargs):
        raise AssertionError('Retained arithmetic replay attempted network access')
    with patch.object(socket.socket, 'connect', denied):
        result = replay(args.spark_wallet_inputs)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps(result['primes'], indent=2))


if __name__ == '__main__':
    main()
