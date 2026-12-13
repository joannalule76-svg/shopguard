from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import InventoryItem, SaleLine, StockMovement
from .services import SaleError, apply_stock_movement, confirm_sale
from .tests import ShopTestCase


class StockMovementServiceTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def move(self, kind=StockMovement.RECEIVED, quantity=10, note="", new_cost_price=None, item=None):
        movement = StockMovement(
            item=item or self.item, kind=kind, quantity=quantity,
            note=note, new_cost_price=new_cost_price,
        )
        return apply_stock_movement(self.owner, movement)

    def test_received_stock_is_added_and_recorded(self):
        movement = self.move(quantity=20, note="Delivery from Kato")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 70)
        self.assertEqual(movement.stock_after, 70)
        self.assertEqual(movement.created_by, self.owner)
        self.assertEqual(movement.note, "Delivery from Kato")
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_new_cost_price_updates_the_item(self):
        self.move(quantity=5, new_cost_price=Decimal("650"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.cost_price, Decimal("650"))

    def test_no_new_cost_price_leaves_the_cost_alone(self):
        self.move(quantity=5)
        self.item.refresh_from_db()
        self.assertEqual(self.item.cost_price, Decimal("500"))

    def test_past_sales_keep_the_cost_they_were_sold_at(self):
        sale = confirm_sale(self.user, self.basket(1), customer_name="Sam")
        self.move(quantity=5, new_cost_price=Decimal("900"))
        line = SaleLine.objects.get(sale=sale)
        self.assertEqual(line.unit_cost_price, Decimal("500"))

    def test_correction_takes_stock_off_with_a_reason(self):
        movement = self.move(kind=StockMovement.CORRECTION, quantity=4, note="Counted 46, system said 50")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 46)
        self.assertEqual(movement.stock_after, 46)

    def test_correction_needs_a_reason(self):
        for note in ("", "   "):
            with self.assertRaises(SaleError):
                self.move(kind=StockMovement.CORRECTION, quantity=1, note=note)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_correction_cannot_go_below_zero(self):
        with self.assertRaises(SaleError):
            self.move(kind=StockMovement.CORRECTION, quantity=51, note="Typo")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_correction_can_take_stock_to_exactly_zero(self):
        self.move(kind=StockMovement.CORRECTION, quantity=50, note="Everything damaged")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 0)

    def test_correction_cannot_set_a_cost_price(self):
        with self.assertRaises(SaleError):
            self.move(kind=StockMovement.CORRECTION, quantity=1, note="x", new_cost_price=Decimal("100"))

    def test_zero_or_negative_quantity_is_refused(self):
        for quantity in (0, -3):
            with self.assertRaises(SaleError):
                self.move(quantity=quantity)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)

    def test_zero_or_negative_cost_price_is_refused(self):
        for price in (Decimal("0"), Decimal("-5")):
            with self.assertRaises(SaleError):
                self.move(quantity=1, new_cost_price=price)

    def test_restocked_item_can_be_sold_again(self):
        InventoryItem.objects.filter(pk=self.item.pk).update(stock_quantity=0)
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(1), customer_name="Sam")
        self.move(quantity=3)
        sale = confirm_sale(self.user, self.basket(3), customer_name="Sam")
        self.assertEqual(sale.total_amount, Decimal("3000"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 0)


class StockMovementAdminTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def login(self, username="owner"):
        self.client.login(username=username, password="pw12345!")

    def test_owner_receives_stock_through_the_admin(self):
        self.login()
        response = self.client.post(reverse("admin:inventory_stockmovement_add"), {
            "item": self.item.pk, "kind": "received", "quantity": "12",
            "new_cost_price": "", "note": "Delivery",
        })
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 62)
        movement = StockMovement.objects.get()
        self.assertEqual(movement.created_by, self.owner)
        self.assertEqual(movement.stock_after, 62)

    def test_a_bad_correction_shows_an_error_and_changes_nothing(self):
        self.login()
        response = self.client.post(reverse("admin:inventory_stockmovement_add"), {
            "item": self.item.pk, "kind": "correction", "quantity": "5", "note": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A correction needs a reason")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_correction_above_stock_shows_an_error(self):
        self.login()
        response = self.client.post(reverse("admin:inventory_stockmovement_add"), {
            "item": self.item.pk, "kind": "correction", "quantity": "99", "note": "Typo",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Cannot take off more than is in stock")
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)

    def test_a_stock_record_cannot_be_changed_or_deleted(self):
        movement = StockMovement.objects.create(
            item=self.item, kind="received", quantity=1, stock_after=51, created_by=self.owner,
        )
        self.login()
        change = reverse("admin:inventory_stockmovement_change", args=[movement.pk])
        delete = reverse("admin:inventory_stockmovement_delete", args=[movement.pk])
        self.assertEqual(self.client.post(change, {"item": self.item.pk, "quantity": "999"}).status_code, 403)
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        movement.refresh_from_db()
        self.assertEqual(movement.quantity, 1)

    def test_shopkeeper_cannot_open_the_stock_screen(self):
        self.login("cashier")
        response = self.client.get(reverse("admin:inventory_stockmovement_add"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_stock_number_cannot_be_edited_on_an_existing_item(self):
        self.login()
        url = reverse("admin:inventory_inventoryitem_change", args=[self.item.pk])
        page = self.client.get(url)
        self.assertNotContains(page, 'name="stock_quantity"')
        response = self.client.post(url, {
            "sku": "SKU1", "name": "Soap", "cost_price": "500", "selling_price": "1000",
            "min_price": "800", "is_active": "on", "stock_quantity": "999",
        })
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 50)

    def test_a_new_item_can_be_given_its_starting_stock(self):
        self.login()
        add = reverse("admin:inventory_inventoryitem_add")
        self.assertContains(self.client.get(add), 'name="stock_quantity"')
        response = self.client.post(add, {
            "sku": "NEW1", "name": "Salt", "cost_price": "100", "selling_price": "200",
            "min_price": "150", "stock_quantity": "40", "is_active": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(InventoryItem.objects.get(sku="NEW1").stock_quantity, 40)s