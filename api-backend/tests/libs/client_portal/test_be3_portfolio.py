# Portfolio GET: money fields come from the latest daily allocation snapshot
# (the client's own accounts only); positions still come from real subscriptions.
#
# Run: .venv/Scripts/python.exe -m pytest -q tests/libs/client_portal/test_be3_portfolio.py

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from app.libs.client_portal.schemas import PortfolioDTO
from app.libs.client_portal.service import ClientPortalService, _month_before

from tests.libs.client_portal.conftest import (
    acct,
    make_client,
    make_ib_account,
    make_model,
    make_snapshot,
    make_subscription,
)

# --- Real money from the allocation snapshot ----------------------------------------


def _seed_two_clients(session):
    """Cathy holds IB-C1 (model ALP) and IB-C2 (model ZET); Dave holds IB-D1. Snapshots
    on 2027-02-27 (the month-earlier one) and 2027-03-31 (the latest)."""
    cathy = make_client(session, name="Cathy Client")
    dave = make_client(session, name="Dave Client")
    alpha = make_model(session, name="Alpha Model", model_size=Decimal("500000"), code="ALP")
    zeta = make_model(session, name="Zeta Model", model_size=Decimal("1000000"), code="ZET")
    make_subscription(session, cathy, zeta, multiplier=Decimal("2"))
    make_subscription(session, cathy, alpha, multiplier=Decimal("1"))
    make_ib_account(session, cathy, alpha, "IB-C1")
    make_ib_account(session, cathy, zeta, "IB-C2")
    make_ib_account(session, dave, alpha, "IB-D1")
    make_snapshot(
        session,
        date(2027, 2, 27),
        [acct("IB-C1", "ALP", 100, 80), acct("IB-C2", "ZET", 200, 120), acct("IB-D1", "ALP", 999, 999)],
    )
    make_snapshot(
        session,
        date(2027, 3, 31),
        [acct("IB-C1", "ALP", 100, 150), acct("IB-C2", "ZET", 200, 250), acct("IB-D1", "ALP", 999, 5000)],
    )
    return cathy, dave


def test_portfolio_money_is_the_clients_own_snapshot_sums_with_change(session):
    cathy, _ = _seed_two_clients(session)

    dto = ClientPortalService(session).portfolio(cathy.id)

    assert isinstance(dto, PortfolioDTO)
    assert dto.initial_capital == 300.0  # Dave's account is excluded
    assert dto.net_amount_value == 400.0
    assert dto.previous_net_amount_value == 200.0  # 2027-02-27 snapshot
    assert dto.change_amount == 200.0
    assert dto.change_pct == 1.0
    assert dto.updated_at == datetime.fromisoformat("2027-03-31T10:00:00+08:00")
    # positions are real, name-sorted
    assert [p.model_name for p in dto.positions] == ["Alpha Model", "Zeta Model"]
    zeta = next(p for p in dto.positions if p.model_name == "Zeta Model")
    assert zeta.amount == 2000000.0  # 2 * 1_000_000


def test_portfolio_sums_are_filtered_per_client(session):
    _, dave = _seed_two_clients(session)

    dto = ClientPortalService(session).portfolio(dave.id)

    assert dto.initial_capital == 999.0
    assert dto.net_amount_value == 5000.0
    assert dto.previous_net_amount_value == 999.0


def test_portfolio_change_is_none_without_a_month_earlier_snapshot(session):
    cathy = make_client(session, name="Cathy Client")
    model = make_model(session, name="Alpha Model", code="ALP")
    make_ib_account(session, cathy, model, "IB-C1")
    make_snapshot(session, date(2027, 3, 31), [acct("IB-C1", "ALP", 100, 150)])

    dto = ClientPortalService(session).portfolio(cathy.id)

    assert dto.net_amount_value == 150.0
    assert dto.previous_net_amount_value is None
    assert dto.change_amount is None
    assert dto.change_pct is None


def test_portfolio_change_pct_is_none_when_previous_is_zero(session):
    cathy = make_client(session, name="Cathy Client")
    model = make_model(session, name="Alpha Model", code="ALP")
    make_ib_account(session, cathy, model, "IB-C1")
    make_snapshot(session, date(2027, 2, 27), [acct("IB-C1", "ALP", 100, 0)])
    make_snapshot(session, date(2027, 3, 31), [acct("IB-C1", "ALP", 100, 150)])

    dto = ClientPortalService(session).portfolio(cathy.id)

    assert dto.change_amount == 150.0
    assert dto.change_pct is None


def test_portfolio_money_is_none_with_no_snapshot(session):
    client_user = make_client(session, name="Pre014 Client")
    make_model(session, name="Solo Model")  # unsubscribed -- irrelevant to this client

    dto = ClientPortalService(session).portfolio(client_user.id)

    assert dto.initial_capital is None
    assert dto.net_amount_value is None
    assert dto.previous_net_amount_value is None
    assert dto.change_amount is None
    assert dto.change_pct is None
    assert dto.updated_at is None
    assert dto.positions == []


def test_portfolio_money_is_none_for_a_client_with_no_accounts_in_the_snapshot(session):
    cathy, _ = _seed_two_clients(session)
    stranger = make_client(session, name="Eve Client")

    dto = ClientPortalService(session).portfolio(stranger.id)

    assert dto.net_amount_value is None
    assert dto.updated_at is None


@pytest.mark.parametrize(
    ("d", "expected"),
    [
        (date(2027, 3, 31), date(2027, 2, 28)),  # clamped
        (date(2027, 1, 15), date(2026, 12, 15)),  # year rollover
        (date(2027, 5, 31), date(2027, 4, 30)),
    ],
)
def test_month_before_clamps_the_day(d, expected):
    assert _month_before(d) == expected


def test_position_model_limit_is_raw_column_value_never_derived(session):
    client_user = make_client(session, name="Cathy Client")
    capped_model = make_model(session, name="Capped Model", model_limit=Decimal("5000000"))
    uncapped_model = make_model(session, name="Uncapped Model", model_limit=None)
    make_subscription(session, client_user, capped_model, multiplier=Decimal("1"))
    make_subscription(session, client_user, uncapped_model, multiplier=Decimal("1"))

    svc = ClientPortalService(session)
    dto = svc.portfolio(client_user.id)

    capped = next(p for p in dto.positions if p.model_name == "Capped Model")
    uncapped = next(p for p in dto.positions if p.model_name == "Uncapped Model")
    assert capped.model_limit == 5000000.0
    assert uncapped.model_limit is None


def test_position_reports_the_per_client_per_model_ib_account(session):
    """The account lives in client_ib_accounts keyed by (user_id, model_id) --
    client_profiles.ib_account is gone, so it is no longer shared across a
    client's models."""
    client_user = make_client(session, name="Cathy Client")
    model = make_model(session, name="Alpha Model")
    make_subscription(session, client_user, model)
    from app.models.pm import ClientIbAccount

    session.add(
        ClientIbAccount(user_id=client_user.id, model_id=model.id, ib_account="IB-777")
    )
    session.commit()

    svc = ClientPortalService(session)
    dto = svc.portfolio(client_user.id)

    assert dto.positions[0].client_ib == "IB-777"


def test_positions_exclude_a_fully_redeemed_zero_unit_subscription(session):
    """A full redemption floors the subscription's multiplier at 0 rather than
    deleting the row (its client_ib_accounts binding is permanent); the 0-unit
    row must not surface as a phantom position with 0 units/amount."""
    client_user = make_client(session, name="Cathy Client")
    held_model = make_model(session, name="Held Model")
    redeemed_model = make_model(session, name="Redeemed Model")
    make_subscription(session, client_user, held_model, multiplier=Decimal("1"))
    make_subscription(session, client_user, redeemed_model, multiplier=Decimal("0"))

    svc = ClientPortalService(session)
    dto = svc.portfolio(client_user.id)

    names = {p.model_name for p in dto.positions}
    assert "Held Model" in names
    assert "Redeemed Model" not in names


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-q"]))
