"""Regression test: each access request keeps its own unbroken audit hash chain.

Bug fixed in b71eafe: append_audit linked every new record to the latest record
of the whole tenant, so when two requests were processed at the same time their
chains interleaved and per-request verification failed. The fix scopes the
"previous record" lookup to the request's aggregate_id.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from access_control.audit import append_audit, verify_audit_chain
from database import Base
from models.db_models import AuditRecord


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _chain(db, aggregate_id):
    return (
        db.query(AuditRecord)
        .filter(AuditRecord.aggregate_id == aggregate_id)
        .order_by(AuditRecord.timestamp, AuditRecord.id)
        .all()
    )


def test_interleaved_requests_keep_separate_valid_chains():
    db = _session()
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    # Two requests in the same tenant, their events interleaved in time:
    # A1, B1, A2, B2, A3
    order = [("req-A", 0), ("req-B", 1), ("req-A", 2), ("req-B", 3), ("req-A", 4)]
    for aggregate_id, minute in order:
        append_audit(
            db, tenant_id="tenant-test", actor="reviewer-1", action="transition",
            aggregate_type="access_request", aggregate_id=aggregate_id,
            correlation_id=f"corr-{aggregate_id}", now=t0 + timedelta(minutes=minute),
        )
        db.commit()

    chain_a, chain_b = _chain(db, "req-A"), _chain(db, "req-B")
    assert len(chain_a) == 3 and len(chain_b) == 2
    # The first record of each request starts its own chain...
    assert chain_a[0].previous_record_hash is None
    assert chain_b[0].previous_record_hash is None
    # ...and each chain verifies on its own.
    assert verify_audit_chain(chain_a)
    assert verify_audit_chain(chain_b)
    db.close()
