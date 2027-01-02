"""One walk for the catalog and for post-erasure verification."""

import ast
import re
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.services import full_delete
from app.storage import ObjectStorage, S3Storage

DOC = Path("../../docs/DATA_INVENTORY.md")


def walk(db: Session, stores: Sequence[ObjectStorage]) -> tuple[set[str], set[str]]:
    tables = set(inspect(db.connection()).get_table_names(schema="public"))
    keys = {key for store in stores for key in full_delete._list(store, "")}
    for store in stores:
        if isinstance(store, S3Storage):
            pages = store._client.get_paginator("list_multipart_uploads").paginate(
                Bucket=store.bucket
            )
            keys.update(item["Key"] for page in pages for item in page.get("Uploads", []))
    return tables, keys


def assert_erased(db: Session, stores: Sequence[ObjectStorage], ids: list[UUID]) -> None:
    tables, keys = walk(db, stores)
    pattern = "|".join(v for key in ids for v in (str(key), key.hex))
    proof_ids = {
        "audit_events": ["account_id", "actor_id", "target_id"],
        "deletion_receipts": ["owner_id", "subject_id"],
    }
    for name in tables:
        quoted = db.connection().dialect.identifier_preparer.quote(name)
        assert not db.scalar(
            text(
                f"SELECT EXISTS(SELECT FROM public.{quoted} t "
                "WHERE (to_jsonb(t) - CAST(:proof AS text[]))::text ~ :pattern)"
            ),
            {"pattern": pattern, "proof": proof_ids.get(name, [])},
        ), name
    assert not [key for key in keys if re.search(pattern, key)]


def check_inventory(db: Session, stores: Sequence[ObjectStorage]) -> None:
    doc = DOC.read_text()
    tables, keys = walk(db, stores)
    assert not {t for t in tables if f"`{t}`" not in doc}
    for key in keys:
        root, sep, _ = key.partition("/")
        assert f"`{root}{sep}`" in doc


def test_inventory(db: Session, storage: S3Storage) -> None:
    check_inventory(db, [storage])
    storage.put_object("unregistered/file", b"sample", "text/plain")
    with pytest.raises(AssertionError):
        check_inventory(db, [storage])
    storage.delete_object("unregistered/file")
    upload = storage.create_multipart("unregistered/parts", "video/mp4")
    with pytest.raises(AssertionError):
        check_inventory(db, [storage])
    storage.abort_multipart("unregistered/parts", upload)
    db.execute(text("CREATE TABLE public.unregistered(id int)"))
    with pytest.raises(AssertionError):
        check_inventory(db, [storage])
    db.rollback()


# Classify path literals outside storage too, so a new root needs review even
# when a test did not happen to generate any objects in that namespace.
NON_BUCKET = set(
    [
        "1",
        "Canal",
        "Chrome",
        "Edg",
        "Firefox",
        "I",
        "Input",
        "LinearRing",
        "LivingWorld-DatedImagery",
        "LivingWorld-LandAnalysis",
        "LivingWorld-LandHydrography",
        "LivingWorld-LandResearch",
        "LivingWorld-LandSelection",
        "LivingWorld-PublicParcels",
        "Lon",
        "STATE",
        "Safari",
        "Stream",
        "T2",  # Camera placement method
        "W",
        "Wh",
        "action",
        # Billing API and provider request paths.
        "billing",
        "billing_portal",
        "checkout",
        "customers",
        "events",
        "invoices",
        "stripe",
        "subscriptions",
        "teloverse",  # Signed invitation message
        "agent",
        "analysis",
        "application",
        "ca-parcel",
        "ca-parcels",
        "catalog",
        "data",
        "demo-land",
        "document",
        "document-link",
        "documents",
        "draw",
        "feature",
        "feature-batch",
        "feedback",
        "field-survey",
        "fills",
        "fixtures",
        "focus",
        "frames",
        "google",
        "image",
        "image-registration",
        "inferred",
        "inspection",
        "inventory",
        "judge",
        "library",
        "live",
        "m",
        "mapped-assets",
        "mesh",
        "mesh-lods",
        "model",
        "motion",
        "notifications",
        "objects",
        "ocr",
        "osm",
        "overview",
        "photo",  # Local paths within a downloaded build
        "photo-fullres",
        "photo-poses",  # Document schema identifier
        "poses",
        "previews",
        "published",  # ZIP entry prefix for public copies
        "radius",
        "raster",
        "restoration-cover-and-cost",
        "restoration-species-targets-and-conditional-response",
        "saved-evidence",
        "saved-scenario",
        "saved-solar",
        "search",
        "sog",
        "solar",
        "solar-cash-flow",
        "solar-hourly-cash-flow",
        "stages",
        "survey",
        "taxonomy",
        "text",
        "tiles",
        "tools",
        "var",
        "video",
        "worlds-reconstruction",
    ]
)


def source_roots() -> set[str]:
    roots = set()
    for path in Path("app").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = re.match(r"([a-zA-Z0-9_-]+)/", node.value)
                if match:
                    roots.add(match[1])
    return roots


def test_source_roots() -> None:
    from app.seed.publish import CATALOG_KEY

    doc = DOC.read_text()
    assert set(source_roots() - NON_BUCKET) == set(re.findall(r"`([a-zA-Z0-9_-]+)/`", doc))
    assert f"`{CATALOG_KEY}`" in doc


def test_rights_rules() -> None:
    """Keep the prose, script targets and exact pytest cases in sync."""
    from tests.check_account_rules import mutate, rules
    from tests.test_account_rules import functions

    inventory = rules(rights=True)
    ids = {rule["id"] for rule in inventory}
    assert len(ids) == len(inventory) and inventory
    document = DOC.with_name("DATA_RIGHTS_RULES.md").read_text()
    described = {
        f"R{i}"
        for first, last in re.findall(r"\bR(\d+)(?:\u2013R(\d+))?\b", document)
        for i in range(int(first), int(last or first) + 1)
    }
    assert ids == described
    for rule in inventory:
        module, name = rule["test"].split("::")
        assert name in functions(Path(f"tests/test_{module}.py")), rule["id"]
        src = Path(rule["path"]).read_text()
        changed = mutate(rule, src)
        assert src != changed, rule["id"]
        compile(changed, rule["path"], "exec")
