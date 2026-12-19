from datetime import datetime, timedelta

import pytest

from stars_core import PaymentError, Store

NOW = datetime(2026, 12, 20, 12, 0)


def test_payment_grants_30_days():
    s = Store()
    a = s.process_payment(1, "buy:m1", 150, "ch1", NOW)
    assert a.until == NOW + timedelta(days=30)
    assert s.is_active(1, NOW + timedelta(days=29))
    assert not s.is_active(1, NOW + timedelta(days=31))


def test_wrong_amount_is_rejected():
    s = Store()
    with pytest.raises(PaymentError):
        s.check_checkout("buy:m1", 100)


def test_unknown_product_is_rejected():
    s = Store()
    with pytest.raises(PaymentError):
        s.product_from_payload("buy:hack")
    with pytest.raises(PaymentError):
        s.product_from_payload("m1")


def test_same_charge_does_not_grant_twice():
    s = Store()
    first = s.process_payment(1, "buy:m1", 150, "ch1", NOW)
    again = s.process_payment(1, "buy:m1", 150, "ch1", NOW + timedelta(days=5))
    assert again.until == first.until


def test_renewal_extends_from_current_end():
    s = Store()
    s.process_payment(1, "buy:m1", 150, "ch1", NOW)
    a = s.process_payment(1, "buy:m3", 380, "ch2", NOW + timedelta(days=10))
    assert a.until == NOW + timedelta(days=30 + 90)


def test_expired_returned_once():
    s = Store()
    s.process_payment(1, "buy:m1", 150, "ch1", NOW)
    later = NOW + timedelta(days=31)
    assert s.expired(later) == [1]
    assert s.expired(later) == []


def test_refund_revokes_access():
    s = Store()
    s.process_payment(1, "buy:m1", 150, "ch1", NOW)
    s.refund(1)
    assert not s.is_active(1, NOW)
