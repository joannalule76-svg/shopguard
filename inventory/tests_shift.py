from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import StockCount
from .services import SaleError, items_to_count, record_stock_count
from .tests import ShopTestCase


class ShiftCountTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        get_user_model().objects.create_superuser("owner", password="pw12345!")

    def counts(self, short=0):
        return {item.pk: item.stock_quantity - short for item in items_to_count()}

    def test_count_records_difference_and_keeps_stock(self):
        before = {i.pk: i.stock_quantity for i in items_to_count()}
        count = record_stock_count(self.user, StockCount.END, self.counts(short=2))
        self.assertEqual([line.difference for line in count.lines.all()], [-2] * len(before))
        self.assertEqual({i.pk: i.stock_quantity for i in items_to_count()}, before)

    def test_every_item_must_be_counted(self):
        with self.assertRaises(SaleError):
            record_stock_count(self.user, StockCount.END, {})
        self.assertEqual(StockCount.objects.count(), 0)

    def test_screen_is_blind_and_saves(self):
        item = items_to_count()[0]
        item.stock_quantity = 7391
        item.save()
        self.client.login(username="cashier", password="pw12345!")
        url = reverse("shift_count")
        self.assertNotContains(self.client.get(url), "7391")
        data = {f"count-{pk}": str(n) for pk, n in self.counts(short=1).items()}
        data[f"count-{item.pk}"] = "5"
        data["kind"] = "start"
        response = self.client.post(url, data, follow=True)
        self.assertNotContains(response, "7391")
        self.assertEqual(StockCount.objects.count(), 1)

    def test_owner_sees_missing_stock(self):
        record_stock_count(self.user, StockCount.END, self.counts(short=3))
        self.client.login(username="owner", password="pw12345!")
        self.assertEqual(self.client.get(reverse("admin:inventory_stockcount_changelist")).status_code, 200)
        page = reverse("admin:inventory_stockcount_change", args=[StockCount.objects.get().pk])
        self.assertContains(self.client.get(page), "3 MISSING")
