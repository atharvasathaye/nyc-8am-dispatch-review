"""Schema-contract checks for raw parquet files (schema drift detection)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.types as pat

from ..config import schema_contract


def _family(arrow_type) -> str:
    if pat.is_string(arrow_type) or pat.is_large_string(arrow_type):
        return "string"
    if pat.is_timestamp(arrow_type) or pat.is_date(arrow_type):
        return "timestamp"
    if pat.is_integer(arrow_type):
        return "integer"
    if pat.is_floating(arrow_type) or pat.is_decimal(arrow_type):
        return "float"
    if pat.is_null(arrow_type):
        return "null"
    return str(arrow_type)


# A column may legitimately widen between families (e.g. int -> float). Anything
# else is a breaking change.
_COMPATIBLE = {("integer", "float"), ("float", "integer"), ("null", "string"),
               ("null", "timestamp"), ("null", "float"), ("null", "integer")}


@dataclass
class ContractResult:
    path: str
    ok: bool
    rows: int
    schema_hash: str
    columns: dict[str, str]
    missing_required: list[str] = field(default_factory=list)
    type_changes: dict[str, str] = field(default_factory=dict)
    missing_optional: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    unreadable: str | None = None

    def summary(self) -> str:
        bits = [f"not a readable parquet file ({self.unreadable})"] if self.unreadable else []
        if self.missing_required:
            bits.append(f"missing required {self.missing_required}")
        if self.type_changes:
            bits.append(f"type changes {self.type_changes}")
        if self.unexpected:
            bits.append(f"unexpected columns {self.unexpected}")
        if self.missing_optional:
            bits.append(f"optional absent {self.missing_optional}")
        return "; ".join(bits) or "matches contract"


def check_parquet(path: Path, contract: dict | None = None) -> ContractResult:
    contract = contract or schema_contract()
    try:
        meta = pq.read_metadata(path)
    except (pa.ArrowException, OSError) as exc:
        # e.g. an HTML error page served with status 200: a contract failure, not a crash
        return ContractResult(path=str(path), ok=False, rows=0, schema_hash="", columns={},
                              unreadable=str(exc).splitlines()[0][:200])
    schema = meta.schema.to_arrow_schema()
    cols = {f.name: _family(f.type) for f in schema}
    required, optional = contract["required"], contract.get("optional", {}) or {}
    missing = [c for c in required if c not in cols]
    changes = {}
    for name, fam in {**required, **optional}.items():
        if name in cols and cols[name] != fam and (fam, cols[name]) not in _COMPATIBLE \
                and (cols[name], fam) not in _COMPATIBLE:
            changes[name] = f"{fam}->{cols[name]}"
    unexpected = [c for c in cols if c not in required and c not in optional]
    missing_opt = [c for c in optional if c not in cols]
    schema_hash = hashlib.sha256(json.dumps(sorted(cols.items())).encode()).hexdigest()[:16]
    return ContractResult(
        path=str(path), ok=not missing and not changes, rows=meta.num_rows,
        schema_hash=schema_hash, columns=cols, missing_required=missing,
        type_changes=changes, missing_optional=missing_opt, unexpected=unexpected,
    )
