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
