"""Model contract `code` and `permissions`: validation, 409 on duplicate, update round-trip.

Run: .venv/Scripts/python.exe -m pytest -q tests/libs/trade_models/test_code_permissions.py
"""

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.libs.trade_models.schemas import ModelCreate, ModelOut, ModelUpdate
from app.libs.trade_models.service import ModelService
from app.models.pm import ModelStatus


@pytest.fixture
def service():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield ModelService(db, storage=None)
    finally:
        db.close()


def _create(service, name="M", **kwargs):
    return service.create_model(name=name, required_books=["dt"], actor="uid", **kwargs)


@pytest.mark.parametrize("code", ["AB", "A1", "ALPHA", "A234567890"])
def test_code_accepts_contract_shape(code):
    assert ModelCreate(name="M", required_books=["dt"], code=code).code == code
    assert ModelUpdate(code=code).code == code


@pytest.mark.parametrize("code", ["A", "a1", "1AB", "AB-C", "AB C", "A2345678901", ""])
def test_code_rejects_other_shapes(code):
    with pytest.raises(ValidationError):
        ModelCreate(name="M", required_books=["dt"], code=code)
    with pytest.raises(ValidationError):
        ModelUpdate(code=code)


def test_code_and_permissions_may_be_null():
    body = ModelCreate(name="M", required_books=["dt"], code=None, permissions=None)
    assert body.code is None and body.permissions is None


def test_permissions_accepts_unique_known_values():
    body = ModelCreate(name="M", required_books=["dt"], permissions=["stocks", "futures"])
    assert body.permissions == ["stocks", "futures"]
    assert ModelUpdate(permissions=[]).permissions == []


@pytest.mark.parametrize("perms", [["stocks", "stocks"], ["bonds"], ["Stocks"], "stocks"])
def test_permissions_rejects_duplicates_and_unknowns(perms):
    with pytest.raises(ValidationError):
        ModelCreate(name="M", required_books=["dt"], permissions=perms)
    with pytest.raises(ValidationError):
        ModelUpdate(permissions=perms)


def test_create_persists_and_out_schema_returns_them(service):
    model = _create(service, code="ALPHA", permissions=["stocks", "options"])
    out = ModelOut.model_validate(model)
    assert out.code == "ALPHA"
    assert out.permissions == ["stocks", "options"]


def test_create_without_them_reads_back_none(service):
    out = ModelOut.model_validate(_create(service))
    assert out.code is None and out.permissions is None


def test_duplicate_code_on_create_is_409_and_session_stays_usable(service):
    _create(service, name="A", code="ALPHA")
    with pytest.raises(HTTPException) as exc:
        _create(service, name="B", code="ALPHA")
    assert exc.value.status_code == 409
    assert _create(service, name="C", code="BETA").code == "BETA"


def test_null_codes_do_not_collide(service):
    _create(service, name="A")
    _create(service, name="B")


def test_duplicate_code_on_update_is_409(service):
    _create(service, name="A", code="ALPHA")
    other = _create(service, name="B", code="BETA")
    with pytest.raises(HTTPException) as exc:
        service.edit_model(other.id, actor="uid", code="ALPHA")
    assert exc.value.status_code == 409


def test_update_round_trip_and_clear(service):
    model = _create(service, code="ALPHA", permissions=["stocks"])
    updated = service.edit_model(
        model.id, actor="uid", code="GAMMA", permissions=["options", "futures"]
    )
    assert updated.code == "GAMMA"
    assert updated.permissions == ["options", "futures"]
    cleared = service.edit_model(model.id, actor="uid", code=None, permissions=None)
    assert cleared.code is None and cleared.permissions is None


def test_code_and_permissions_do_not_freeze_when_live(service):
    model = _create(service, code="ALPHA", permissions=["stocks"])
    model.status = ModelStatus.LIVE
    service.db.commit()
    updated = service.edit_model(model.id, actor="uid", code="DELTA", permissions=["futures"])
    assert (updated.code, updated.permissions) == ("DELTA", ["futures"])
