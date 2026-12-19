from modules.customer_enquiry import router as ce


def test_clean_mobile_strips_country_code_and_symbols():
    assert ce.clean_mobile("+91 98765-43210") == "9876543210"
    assert ce.clean_mobile("9876543210") == "9876543210"
    assert ce.clean_mobile("") == ""


def test_terms_use_first_four_words_of_product_name():
    assert ce._terms("dolo 650mg tab 15s extra") == ["DOLO", "650MG", "TAB", "15S"]


def test_message_lists_only_received_items_and_advance():
    enq = {
        "customer_name": "Ravi", "store_name": "NMC", "advance_amount": 200,
        "items": [
            {"product_name": "A", "loose_qty": 5, "status": "RECEIVED"},
            {"product_name": "B", "loose_qty": 2, "status": "ORDERED"},
        ],
    }
    text = ce._message(enq)
    assert "A" in text and "B" not in text and "200.00" in text


def test_only_purchase_manager_or_admin_can_assign():
    assert ce.is_purchase_manager({"role_names": ["PURCHASE_MANAGER"], "tenant_id": "t"})
    assert not ce.is_purchase_manager({"role_names": ["SALESMAN"], "tenant_id": "t"})


# ---- order link (Order Management) ---------------------------------------------

from types import SimpleNamespace

from modules.customer_enquiry import customers, order_link


def test_packs_round_loose_qty_up_to_sale_packs():
    assert order_link.packs_for(5, 10) == 1      # 5 tablets -> 1 strip of 10
    assert order_link.packs_for(20, 10) == 2
    assert order_link.packs_for(21, 10) == 3
    assert order_link.packs_for(3, 1) == 3
    assert order_link.packs_for(2.5, None) == 3  # unknown pack size: loose units
    assert order_link.packs_for(0, 10) == 1      # never 0


def _om(**kw):
    base = dict(Status="0", OrSupplier=None, OrQty=None, Qtycheck=0, OrderQty=2, SkipReason=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_placed_means_supplier_assigned_or_carried_by_compare():
    assert order_link._placed(_om(Status="1"))
    assert order_link._placed(_om(Status="2", OrSupplier="ABC", OrQty=3))
    assert not order_link._placed(_om(Status="2"))          # e.g. an 'Additional' row
    assert not order_link._placed(_om(Status="0"))


def test_rejected_only_when_pm_set_zero_not_when_skipped():
    assert order_link._rejected(_om(Qtycheck=1, OrderQty=0))
    assert not order_link._rejected(_om(Qtycheck=1, OrderQty=0, SkipReason="until_next_sales"))
    assert not order_link._rejected(_om(Qtycheck=0, OrderQty=0))
    assert not order_link._rejected(_om(Qtycheck=1, OrderQty=2))


def test_remark_marks_customer_enquiry_once_and_fits_column():
    assert order_link._remark(None) == "Customer Enquiry"
    assert order_link._remark("Customer Enquiry - x") == "Customer Enquiry"
    assert order_link._remark("OrderQty Changed 2 Add") == "Customer Enquiry - OrderQty Changed 2 Add"
    assert len(order_link._remark("x" * 200)) == 100


def test_customer_mobile_normalised_for_lookup():
    assert customers.clean_mobile("+91 98765-43210") == "9876543210"
    assert customers.clean_mobile("098765 43210") == "9876543210"
