"""Operator-recorded capital exceptions (see config/capital_exceptions.yaml).

An exception is an ALM outflow to a venue's principal counterparty that is not
principal of that venue. It is kept out of the venue's notional schedule and
listed in the report. An entry with ``direction: inflow`` records cash returned
for such an outflow: capital coming back, neither venue principal nor income.
No MSC figure depends on either.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_FIELDS = {'id', 'venue', 'date', 'amount', 'counterparty', 'txs', 'reason', 'approved_by', 'approved_on'}
_DIRECTIONS = {'outflow', 'inflow'}


def load_capital_exceptions(month: str, prime_id: str, *, path: Path | None = None) -> list[dict]:
    path = path or _REPO_ROOT / 'config/capital_exceptions.yaml'
    config = yaml.safe_load(path.read_text()) if path.exists() else {}
    entries = (config or {}).get(month, {}).get(prime_id, []) or []
    out, ids = [], set()
    for entry in entries:
        if set(entry) - {'direction'} != _FIELDS:
            raise ValueError(f'Capital exception fields must be exactly {sorted(_FIELDS)} (+ optional direction)')
        if entry.get('direction', 'outflow') not in _DIRECTIONS:
            raise ValueError(f'Capital exception direction must be one of {sorted(_DIRECTIONS)}: {entry["id"]}')
        amount = Decimal(str(entry['amount']))
        day = date.fromisoformat(str(entry['date']))
        if entry['id'] in ids or not amount.is_finite() or amount <= 0:
            raise ValueError(f'Duplicate or invalid capital exception: {entry["id"]}')
        if str(day)[:7] != month or not entry['txs'] or not str(entry['reason']).strip():
            raise ValueError(f'Capital exception outside its month or unsubstantiated: {entry["id"]}')
        ids.add(entry['id'])
        out.append({**entry, 'date': str(day), 'amount': str(amount),
                    'counterparty': str(entry['counterparty']).lower(),
                    'txs': [str(t).lower() for t in entry['txs']], 'approved_on': str(entry['approved_on'])})
    return out


def apply_capital_exceptions(provenance: dict) -> None:
    """Record the month's exceptions in provenance; numbers are untouched."""
    entries = load_capital_exceptions(provenance['month'], provenance['prime_id'])
    if entries:
        from ..domain.config import load_prime_by_id
        venues = {v.id for v in load_prime_by_id(provenance['prime_id']).venues}
    for entry in entries:
        if entry['venue'] not in venues:
            raise ValueError(f'Capital exception names an unknown venue: {entry["id"]}')
    if entries:
        provenance['capital_exceptions'] = entries
    else:
        provenance.pop('capital_exceptions', None)
