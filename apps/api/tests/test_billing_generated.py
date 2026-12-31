"""Staff measurement runs during retention. It never consumes an upload allowance."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Capture, Job
from app.models.account import Account
from app.models.base import utcnow
from app.models.enums import CaptureKind
from app.models.scene import ScenePreview
from app.services import usage
from app.storage.base import ObjectPage, ObjectSummary
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_organization_rules import place
from tests.test_organizations import api as api


def test_outputs(paid: TestClient, stripe: Stripe, db: Session) -> None:
    h, a = customer(paid, db, stripe)
    b = Account()
    db.add(b)
    db.flush()
    p = place(db, a.id)
    q = place(db, b.id)
    cap = Capture(owner_id=a.id, name="file", slug=uuid4().hex, kind=CaptureKind.VIDEO)
    db.add(cap)
    db.flush()
    job = Job(capture_id=cap.id, recipe="sample", recipe_version="1")
    db.add_all([job, ScenePreview(scene_id=p.id, version=1, content=b"abc")])
    db.commit()
    store = Mock()
    store.bucket = "measure"

    def item(path: str, n: int) -> ObjectSummary:
        return ObjectSummary(key=path, size=n, etag="tag", last_modified=utcnow())

    def page(prefix: str, continuation_token: str | None = None) -> ObjectPage:
        if prefix == "scenes/":
            return ObjectPage((item(f"scenes/{p.id}/image", 100), item(f"scenes/{q.id}/image", 12)))
        if prefix == "places/":
            return ObjectPage((item(f"places/{p.id}/model", 300),))
        assert prefix == "runs/"
        if continuation_token:
            return ObjectPage((item(f"runs/{job.id}/tiles/1", 70),))
        return ObjectPage((item(f"runs/{job.id}/tiles/0", 80),), "second")

    store.list_objects.side_effect = page
    s = paid.app.state.settings  # type: ignore[attr-defined]
    usage.measure_generated(db, s.model_copy(update={"billing": "off"}), [store])
    store.list_objects.assert_not_called()
    before = paid.get(PATH, headers=h).json()
    usage.measure_generated(db, s, [store, store])
    db.commit()
    db.refresh(a)
    db.refresh(b)
    assert a.billing_state["generated_bytes"] == 553 and b.billing_state["generated_bytes"] == 12
    assert paid.get(PATH, headers=h).json() == before
    assert "generated" not in str(before).lower()
    assert usage.stored_bytes(db, a.id) == 0
    store.list_objects.side_effect = None
    store.list_objects.return_value = ObjectPage(())
    usage.measure_generated(db, s, [store])
    db.commit()
    db.refresh(b)
    assert b.billing_state["generated_bytes"] == 0


def test_retention_measures(db: Session, monkeypatch: "pytest.MonkeyPatch") -> None:
    from app.services import retention_schedule
    from tests.test_billing_access import storage
    from tests.test_billing_limits import options

    s = options()
    monkeypatch.setattr(retention_schedule, "get_settings", lambda: s)
    store = storage()
    store.bucket = "outputs"
    store.list_objects.return_value = ObjectPage(())
    monkeypatch.setattr(retention_schedule, "get_storage", lambda: store)
    retention_schedule.sweep(db, [store], write=False)
    store.list_objects.assert_not_called()
    retention_schedule.sweep(db, [store], write=True)
    assert store.list_objects.call_count == 3
    store.list_objects.side_effect = OSError
    assert retention_schedule.sweep(db, [store], write=True) is not None


def test_measurement_keeps_provider_state(db: Session) -> None:
    from tests.test_billing_limits import options

    owner = Account(billing_state={"test": {"plan": "default"}})
    db.add(owner)
    db.flush()
    p = place(db, owner.id)
    db.commit()
    store = Mock()
    store.bucket = "pictures"

    def list_objects(prefix: str, continuation_token: str | None = None) -> ObjectPage:
        if prefix == "scenes/":
            with Session(db.get_bind()) as tx:
                copy = tx.get_one(Account, owner.id, with_for_update={"nowait": True})
                copy.billing_state = {"test": {"plan": "team"}}
                tx.commit()
            return ObjectPage((ObjectSummary(f"scenes/{p.id}/output", 12, "tag", utcnow()),))
        return ObjectPage(())

    store.list_objects.side_effect = list_objects
    usage.measure_generated(db, options(), [store])
    db.commit()
    db.refresh(owner)
    assert owner.billing_state == {"test": {"plan": "team"}, "generated_bytes": 12}
