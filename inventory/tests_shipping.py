import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from config.settings import _load_or_create_secret_key

from .tests import ShopTestCase


class FirstRunSetupTests(TestCase):
    def test_login_page_sends_a_brand_new_install_to_setup(self):
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("first_run_setup"))

    def test_setup_creates_the_owner_and_signs_in(self):
        response = self.client.post(
            reverse("first_run_setup"),
            {"username": "boss", "password": "Strong-pass-81", "password_again": "Strong-pass-81"},
        )
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        owner = get_user_model().objects.get(username="boss")
        self.assertTrue(owner.is_superuser)
        self.assertTrue(owner.is_staff)
        self.assertTrue(owner.check_password("Strong-pass-81"))
        # Signed in straight away: a protected page opens without another login.
        self.assertEqual(self.client.get(reverse("todays_sales")).status_code, 200)

    def test_mismatched_passwords_create_nothing(self):
        response = self.client.post(
            reverse("first_run_setup"),
            {"username": "boss", "password": "Strong-pass-81", "password_again": "Different-81"},
        )
        self.assertContains(response, "not the same")
        self.assertFalse(get_user_model().objects.exists())

    def test_weak_password_is_refused(self):
        response = self.client.post(
            reverse("first_run_setup"),
            {"username": "boss", "password": "12345678", "password_again": "12345678"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.exists())

    def test_setup_is_closed_once_any_user_exists(self):
        get_user_model().objects.create_user("someone", password="pw12345!")
        for method in (self.client.get, self.client.post):
            response = method(reverse("first_run_setup"), {"username": "x"})
            self.assertRedirects(response, reverse("login"))
        self.assertEqual(get_user_model().objects.count(), 1)

    def test_normal_login_page_still_works_when_users_exist(self):
        get_user_model().objects.create_user("someone", password="pw12345!")
        self.assertContains(self.client.get(reverse("login")), "Please log in")


class MediaAndSecretKeyTests(SimpleTestCase):
    def test_uploaded_files_are_served_even_with_debug_off(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "shop_logos").mkdir()
            (Path(folder) / "shop_logos" / "logo.png").write_bytes(b"PNGDATA")
            with override_settings(MEDIA_ROOT=folder, DEBUG=False):
                response = self.client.get("/media/shop_logos/logo.png")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), b"PNGDATA")
                # Nothing outside the media folder can be reached.
                self.assertIn(self.client.get("/media/../secret_key.txt").status_code, (400, 404))
                self.assertEqual(self.client.get("/media/missing.png").status_code, 404)

    def test_each_install_makes_its_own_secret_key_and_keeps_it(self):
        with tempfile.TemporaryDirectory() as folder:
            key_file = Path(folder) / "data" / "secret_key.txt"
            first = _load_or_create_secret_key(key_file)
            self.assertGreaterEqual(len(first), 50)
            self.assertNotIn("django-insecure", first)
            self.assertEqual(_load_or_create_secret_key(key_file), first)


class SameWindowLinksTests(ShopTestCase):
    def test_sales_desk_buttons_stay_in_the_same_window(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("sales_entry"))
        self.assertNotContains(page, "_blank")
