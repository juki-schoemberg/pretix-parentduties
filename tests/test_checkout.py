"""End-to-end through the real pretix checkout, also in the widget (cart namespace)."""
import re

import pytest
from django.test import Client

from pretix.base.models import Order, Quota

from pretix_parentduties.models import DutySignup

from .conftest import final_path, make_order


@pytest.fixture
def shop(event, item, donation):
    q = Quota.objects.create(event=event, name="Alle", size=None)
    q.items.add(item, donation)
    event.settings.attendee_names_asked = False
    event.settings.parentduties_ask_phone = "off"
    return event


def base(event, widget=False):
    prefix = f"/{event.organizer.slug}/{event.slug}"
    return prefix + ("/w/abcdefghijklmnop" if widget else "")


def fill_cart(client, event, item, widget=False, email="familie@example.org"):
    r = client.post(base(event, widget) + "/cart/add", {f"item_{item.pk}": "1"}, follow=True)
    assert r.status_code == 200
    r = client.post(base(event, widget) + "/checkout/questions/", {
        "email": email, "email_repeat": email,
    }, follow=True)
    assert r.status_code == 200
    return r


def step_url(event, widget=False):
    return base(event, widget) + "/checkout/parentduties/"


def confirm(client, event, widget=False, commit=True):
    data = {"parentduties_commit": "yes"} if commit else {}
    return client.post(base(event, widget) + "/checkout/confirm/", data, follow=True)


@pytest.mark.parametrize("widget", [False, True])
def test_full_checkout_with_slot(shop, item, slot, widget):
    c = Client()
    r = fill_cart(c, shop, item, widget)
    # After the questions, the parent duty step comes next
    assert final_path(r).endswith("/checkout/parentduties/")
    assert "Kuchen Montag" in r.content.decode()

    r = c.post(step_url(shop, widget), {"parentduties-duty": str(slot.pk),
                                        "parentduties-helper_name": "Anna Muster"}, follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    html = r.content.decode()
    assert "Kuchen Montag" in html
    assert 'name="parentduties_commit"' in html

    r = confirm(c, shop, widget)
    order = Order.objects.get(event=shop)
    s = order.parentduty_signups.get()
    assert s.slot == slot and s.status == DutySignup.STATUS_ACTIVE
    assert s.helper_name == "Anna Muster"
    assert "Kuchen Montag" in r.content.decode()  # order page box


def test_commit_checkbox_required(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    c.post(step_url(shop), {"parentduties-duty": str(slot.pk), "parentduties-helper_name": "Anna"})
    confirm(c, shop, commit=False)
    assert not Order.objects.filter(event=shop).exists()


def test_step_hidden_for_donation_only(shop, donation, slot):
    donation.default_price = 0  # avoid the payment step in this test
    donation.save()
    c = Client()
    r = fill_cart(c, shop, donation)
    assert not final_path(r).endswith("/checkout/parentduties/")
    confirm(c, shop, commit=False)
    order = Order.objects.get(event=shop)
    assert not order.parentduty_signups.exists()


def test_step_hidden_when_not_live(shop, item, slot):
    shop.settings.parentduties_live = False
    c = Client()
    r = fill_cart(c, shop, item)
    assert not final_path(r).endswith("/checkout/parentduties/")


def test_family_known(shop, item, slot):
    first = make_order(shop, item, email="familie@example.org")
    from pretix_parentduties.services import create_signups_for_order
    create_signups_for_order(first, {"choice": "slot", "slots": [slot.pk]})

    c = Client()
    r = fill_cart(c, shop, item, email="FAMILIE@example.org")
    html = r.content.decode()
    assert "already registered for your family" in html
    assert "Kuchen Montag" not in html  # no details for strangers
    r = c.post(step_url(shop), {}, follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    confirm(c, shop, commit=False)
    order = Order.objects.exclude(pk=first.pk).get(event=shop)
    s = order.parentduty_signups.get()
    assert s.kind == DutySignup.KIND_SIBLING and s.covered_by.order == first


def test_full_slot_disabled_and_rejected(shop, item, slot, slot2):
    slot.capacity = 1
    slot.save()
    from pretix_parentduties.services import create_signups_for_order
    create_signups_for_order(make_order(shop, item, email="x@y.de"), {"choice": "slot", "slots": [slot.pk]})

    c = Client()
    r = fill_cart(c, shop, item)
    html = r.content.decode()
    # full slot: shown as fully booked, without an input to choose it
    assert not re.search(rf'name="parentduties-duty" value="{slot.pk}"', html)
    assert re.search(rf'name="parentduties-duty" value="{slot2.pk}"', html)
    assert "FULLY BOOKED" in html
    r = c.post(step_url(shop), {"parentduties-duty": str(slot.pk), "parentduties-helper_name": "A"})
    assert r.status_code == 200  # form re-rendered with error
    assert "already full" in r.content.decode()


def test_slot_fills_up_before_confirm(shop, item, slot, slot2):
    slot.capacity = 1
    slot.save()
    c = Client()
    fill_cart(c, shop, item)
    c.post(step_url(shop), {"parentduties-duty": str(slot.pk), "parentduties-helper_name": "A"})
    # someone else is faster
    from pretix_parentduties.services import create_signups_for_order
    create_signups_for_order(make_order(shop, item, email="x@y.de"), {"choice": "slot", "slots": [slot.pk]})
    r = confirm(c, shop)
    assert Order.objects.filter(event=shop).count() == 1  # only the other one
    assert final_path(r).endswith("/checkout/parentduties/")


def _fill_up(event, item, *slots):
    from pretix_parentduties.services import create_signups_for_order
    for sl in slots:
        sl.capacity = 1
        sl.save()
        create_signups_for_order(make_order(event, item, email=f"full{sl.pk}@y.de"),
                                 {"choice": "slot", "slots": [sl.pk]})


def test_all_full_offers_way_through(shop, item, slot, slot2):
    c = Client()
    html = fill_cart(c, shop, item).content.decode()
    assert 'value="all_full"' not in html  # there are free duties

    _fill_up(shop, item, slot, slot2)
    html = c.get(step_url(shop)).content.decode()
    assert "parentduties-all-full" in html
    # the option is offered and preselected
    assert re.search(r'value="all_full"\s+checked', html)

    r = c.post(step_url(shop), {"parentduties-duty": "all_full"}, follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    assert "All parent duties are already taken" in r.content.decode()
    # no commitment checkbox: there is nothing to commit to
    assert 'name="parentduties_commit"' not in r.content.decode()
    confirm(c, shop, commit=False)
    order = Order.objects.get(event=shop, email="familie@example.org")
    s = order.parentduty_signups.get()
    assert s.kind == DutySignup.KIND_SLOT and s.slot is None
    assert s.status == DutySignup.STATUS_NEEDS_REVIEW
    assert "already taken" in s.note


def test_all_full_not_accepted_while_duties_are_free(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": "all_full"})
    assert r.status_code == 200
    assert not Order.objects.filter(event=shop).exists()


def test_all_full_with_waitlist(shop, item, slot, slot2):
    shop.settings.parentduties_waitlist_mode = "auto"
    _fill_up(shop, item, slot, slot2)
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": "all_full", "parentduties-waitlist": [str(slot.pk)]},
               follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    confirm(c, shop, commit=False)
    s = Order.objects.get(event=shop, email="familie@example.org").parentduty_signups.get()
    assert [e.slot for e in s.waitlist_entries.all()] == [slot]

    # a spot becomes free: the family is moved into it automatically
    from pretix_parentduties.services import cancel_order_signups
    other = DutySignup.objects.get(slot=slot, status=DutySignup.STATUS_ACTIVE)
    cancel_order_signups(other.order)
    s.refresh_from_db()
    assert s.slot == slot and s.status == DutySignup.STATUS_ACTIVE


def test_sibling_code_and_validation(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": "sibling"})
    assert "Please enter the order code" in r.content.decode()
    r = c.post(step_url(shop), {"parentduties-duty": "sibling", "parentduties-sibling_code": "ab123"}, follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    confirm(c, shop, commit=False)
    s = DutySignup.objects.get()
    assert s.kind == DutySignup.KIND_SIBLING and s.status == DutySignup.STATUS_NEEDS_REVIEW
    assert s.sibling_code == "AB123"


def test_name_required(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": str(slot.pk)})
    assert r.status_code == 200
    assert "This field is required" in r.content.decode()


def test_cannot_help_option(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": "cannot_help"})
    assert r.status_code == 200  # not offered
    shop.settings.parentduties_allow_cannot_help = True
    r = c.post(step_url(shop), {"parentduties-duty": "cannot_help"})
    assert "Please tell us briefly why" in r.content.decode()
    r = c.post(step_url(shop), {"parentduties-duty": "cannot_help", "parentduties-reason": "Krank"}, follow=True)
    assert final_path(r).endswith("/checkout/confirm/")


def test_multiple(shop, item, slot, slot2):
    shop.settings.parentduties_allow_multiple = True
    shop.settings.parentduties_max_per_family = 1
    c = Client()
    fill_cart(c, shop, item)
    r = c.post(step_url(shop), {"parentduties-duty": [str(slot.pk), str(slot2.pk)], "parentduties-helper_name": "A"})
    assert "at most 1" in r.content.decode()
    shop.settings.parentduties_max_per_family = 2
    r = c.post(step_url(shop), {"parentduties-duty": [str(slot.pk), str(slot2.pk)], "parentduties-helper_name": "A"},
               follow=True)
    assert final_path(r).endswith("/checkout/confirm/")
    confirm(c, shop)
    assert DutySignup.objects.filter(kind="slot", status="active").count() == 2


def test_sibling_code_field_sits_in_sibling_option(shop, item, slot):
    c = Client()
    html = fill_cart(c, shop, item).content.decode()
    article = re.search(r'<article[^>]*id="ppd-alt-sibling".*?</article>', html, re.S).group(0)
    assert 'name="parentduties-sibling_code"' in article
    assert html.count('name="parentduties-sibling_code"') == 1
    # hint: matching by e-mail is the normal case, the code only for different addresses
    assert "recognise siblings automatically by the email address" in article
    # sub-field right below the option's hint, in the same column - nothing in between
    column = re.search(r'<div class="col-md-10[^"]*">(.*?)</div>\s*<div class="col-md-2', article, re.S).group(1)
    assert re.search(r'parentduties-alt-help.*?</p>\s*<div class="parentduties-alt-detail parentduties-subfield',
                     column, re.S)
    assert 'name="parentduties-sibling_code"' in column
    # without the sibling option there is no code field at all
    shop.settings.parentduties_sibling_code = False
    html = c.get(step_url(shop)).content.decode()
    assert 'name="parentduties-sibling_code"' not in html


def _label_of(html, field):
    """Label HTML of a field as rendered by pretix' checkout renderer."""
    return re.search(rf'<label[^>]*for="id_parentduties-{field}"[^>]*>.*?</label>', html, re.S).group(0)


def test_required_markers_and_helper_section(shop, item, slot):
    shop.settings.parentduties_ask_name = "required"
    shop.settings.parentduties_ask_phone = "optional"
    shop.settings.parentduties_allow_cannot_help = True
    shop.settings.parentduties_cannot_help_reason_required = True
    c = Client()
    html = fill_cart(c, shop, item).content.decode()
    assert "label-required" in _label_of(html, "helper_name")
    assert "label-required" not in _label_of(html, "helper_phone")
    assert "label-required" in _label_of(html, "sibling_code")
    assert "label-required" in _label_of(html, "reason")
    # the choice itself is required: marker next to the step title
    assert re.search(r'<h3>Parent duty <i class="label-required">required</i></h3>', html)
    # helper fields are a section with a heading, not a panel; reason sits in its option
    section = re.search(r'<section class="item-category parentduties-helper".*?</section>', html, re.S).group(0)
    assert 'name="parentduties-helper_name"' in section and "panel" not in section
    article = re.search(r'<article[^>]*id="ppd-alt-cannot_help".*?</article>', html, re.S).group(0)
    assert 'name="parentduties-reason"' in article
    # none of these fields is HTML-required: they only apply to some choices
    for field in ("helper_name", "sibling_code", "reason"):
        tag = re.search(rf'<(input|textarea)[^>]*name="parentduties-{field}"[^>]*>', html).group(0)
        assert " required" not in tag

    shop.settings.parentduties_cannot_help_reason_required = False
    shop.settings.parentduties_required = False
    html = c.get(step_url(shop)).content.decode()
    assert "label-required" not in _label_of(html, "reason")
    assert "<h3>Parent duty</h3>" in html


def test_required_marker_in_german(shop, item, slot):
    shop.settings.locale = "de"
    shop.settings.locales = ["de"]
    c = Client()
    html = fill_cart(c, shop, item).content.decode()
    assert 'erforderlich</i>' in _label_of(html, "sibling_code")
    assert "Normalerweise" in html or "normalerweise" in html


def test_sibling_code_errors_shown_at_field(shop, item, slot):
    c = Client()
    fill_cart(c, shop, item)
    html = c.post(step_url(shop), {"parentduties-duty": "sibling"}).content.decode()
    sub = re.search(r'<div class="parentduties-alt-detail parentduties-subfield[^"]*has-error".*?</div>', html, re.S)
    assert sub and "Please enter the order code" in sub.group(0)


def test_helper_phone_prefilled_from_contact_data(shop, item, slot):
    shop.settings.order_phone_asked = True
    shop.settings.parentduties_ask_phone = "optional"
    c = Client()
    c.post(base(shop) + "/cart/add", {f"item_{item.pk}": "1"})
    r = c.post(base(shop) + "/checkout/questions/", {
        "email": "familie@example.org", "email_repeat": "familie@example.org",
        "phone_0": "+49", "phone_1": "170 1234567",
    }, follow=True)
    assert final_path(r).endswith("/checkout/parentduties/")
    tag = re.search(r'<input[^>]*name="parentduties-helper_phone"[^>]*>', r.content.decode()).group(0)
    assert 'value="+49 170 1234567"' in tag

    # a number entered in the step wins over the contact data
    c.post(step_url(shop), {"parentduties-duty": str(slot.pk), "parentduties-helper_name": "Anna",
                            "parentduties-helper_phone": "0711 99"})
    tag = re.search(r'<input[^>]*name="parentduties-helper_phone"[^>]*>', c.get(step_url(shop)).content.decode())
    assert 'value="0711 99"' in tag.group(0)


def test_helper_phone_empty_without_contact_phone(shop, item, slot):
    shop.settings.parentduties_ask_phone = "optional"
    c = Client()
    html = fill_cart(c, shop, item).content.decode()
    tag = re.search(r'<input[^>]*name="parentduties-helper_phone"[^>]*>', html).group(0)
    assert "value=" not in tag
