from types import SimpleNamespace

from app.services.oria_collab_entitlements import entitlement_for_wallet


def test_pro_pack_includes_owner_and_three_invited_members():
    rights = entitlement_for_wallet(SimpleNamespace(pack_id="pro_pack", is_pack_active=True))
    assert rights.eligible is True
    assert rights.seat_limit == 4


def test_business_pack_keeps_higher_six_profile_capacity():
    rights = entitlement_for_wallet(SimpleNamespace(pack_id="business_pack", is_pack_active=True))
    assert rights.eligible is True
    assert rights.seat_limit == 6


def test_expired_pro_pack_has_no_collaborative_seats():
    rights = entitlement_for_wallet(SimpleNamespace(pack_id="pro_pack", is_pack_active=False))
    assert rights.eligible is False
    assert rights.seat_limit == 0
