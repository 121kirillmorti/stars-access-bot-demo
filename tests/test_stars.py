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


def test_only_payer_can_join():
    from datetime import datetime
    from stars_core import Store
    now = datetime(2026, 12, 19, 12, 0)
    st = Store()
    st.process_payment(1, "buy:m1", 150, "ch-a", now)
    assert st.can_join(1, now)
    assert not st.can_join(2, now)          # друг по пересланной ссылке не войдёт


def test_dump_and_load_keep_access():
    from datetime import datetime
    from stars_core import Store
    now = datetime(2026, 12, 19, 12, 0)
    st = Store()
    st.process_payment(7, "buy:m3", 380, "ch-b", now)
    st2 = Store.load(st.dump())
    assert st2.is_active(7, now)
    assert st2.last_charge[7] == "ch-b"
    st2.process_payment(7, "buy:m3", 380, "ch-b", now)   # повтор чека после перезапуска
    assert st2.members[7].until == st.members[7].until


def test_trial_expires_after_minutes():
    from datetime import datetime, timedelta
    from stars_core import Store
    now = datetime(2026, 12, 19, 12, 0)
    st = Store()
    st.grant_trial(5, 3, now)
    assert st.can_join(5, now + timedelta(minutes=2))
    assert st.expired(now + timedelta(minutes=2)) == []
    assert st.expired(now + timedelta(minutes=3)) == [5]


def test_test_price():
    import stars_core
    old = dict(stars_core.PRODUCTS)
    try:
        stars_core.set_test_price(1)
        st = stars_core.Store()
        st.check_checkout("buy:m3", 1)
    finally:
        stars_core.PRODUCTS.clear(); stars_core.PRODUCTS.update(old)
