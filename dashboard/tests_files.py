import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import roles
from catalog.models import Product, ProductBuild, Upload

MEDIA = tempfile.mkdtemp(prefix="tv-files-")


@override_settings(MEDIA_ROOT=MEDIA)
class FilesPageTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(MEDIA, ignore_errors=True)
        self.admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.client.force_login(self.admin)
        self.product = Product.objects.create(slug="g", title="Game", short_description="s", description="d")
        self.product.file.save("current.zip", ContentFile(b"CUR"))
        build = ProductBuild(product=self.product, os="windows")
        build.file.save("win.exe", ContentFile(b"WIN"))
        self.downloads = Path(MEDIA, "downloads")
        (self.downloads / "old-v1.zip").write_bytes(b"OLD1")
        (self.downloads / "old-v2.zip").write_bytes(b"OLD22")

    def test_page_lists_used_and_unused(self):
        r = self.client.get(reverse("dashboard:files"))
        self.assertContains(r, "old-v1.zip")
        self.assertContains(r, 'name="names" value="old-v1.zip"')
        self.assertNotContains(r, 'name="names" value="current.zip"')  # используемый файл не выбрать
        self.assertNotContains(r, 'name="names" value="win.exe"')
        self.assertContains(r, reverse("dashboard:product_edit", args=[self.product.pk]))

    def test_delete_selected_skips_used_and_paths(self):
        r = self.client.post(reverse("dashboard:files"), {
            "action": "delete", "names": ["old-v1.zip", "current.zip", "../current.zip", "win.exe"]})
        self.assertRedirects(r, reverse("dashboard:files"))
        self.assertFalse((self.downloads / "old-v1.zip").exists())
        self.assertTrue((self.downloads / "old-v2.zip").exists())
        self.assertTrue((self.downloads / "current.zip").exists())
        self.assertTrue((self.downloads / "win.exe").exists())

    def test_delete_all_unused(self):
        self.client.post(reverse("dashboard:files"), {"action": "delete_unused"})
        self.assertEqual(sorted(p.name for p in self.downloads.iterdir()), ["current.zip", "win.exe"])

    def test_unfinished_uploads(self):
        upload = Upload.objects.create(user=self.admin, filename="big.exe", size=10, chunk_size=4)
        upload.temp_path.parent.mkdir(parents=True, exist_ok=True)
        upload.temp_path.write_bytes(b"x")
        orphan = upload.temp_path.parent / "lost.part"
        orphan.write_bytes(b"y")
        r = self.client.get(reverse("dashboard:files"))
        self.assertContains(r, "big.exe")
        self.client.post(reverse("dashboard:files"), {"action": "discard_upload", "upload": str(upload.pk)})
        self.assertFalse(Upload.objects.exists())
        self.assertFalse(upload.temp_path.exists())
        self.client.post(reverse("dashboard:files"), {"action": "discard_orphans"})
        self.assertFalse(orphan.exists())
        self.assertEqual(self.client.post(reverse("dashboard:files"), {"action": "discard_upload", "upload": "x"})
                         .status_code, 302)

    def test_clearing_main_file_removes_it(self):
        data = {"kind": "game", "title": "Game", "slug": "g", "genre": "", "short_description": "s",
                "description": "d", "developer": "", "version": "1.0", "release_stage": "release",
                "platform": "windows", "price": "0", "changelog": "", "system_requirements": "",
                "is_published": "on", "file-clear": "on"}
        r = self.client.post(reverse("dashboard:product_edit", args=[self.product.pk]), data)
        self.assertRedirects(r, reverse("dashboard:products"))
        self.product.refresh_from_db()
        self.assertFalse(self.product.file)
        self.assertFalse((self.downloads / "current.zip").exists())
        self.assertTrue((self.downloads / "win.exe").exists())

    def test_admins_only(self):
        player = User.objects.create_user("p", password="S3cure-pass!")
        self.client.force_login(player)
        self.assertEqual(self.client.get(reverse("dashboard:files")).status_code, 403)
        self.client.post(reverse("dashboard:files"), {"action": "delete_unused"})
        self.assertTrue((self.downloads / "old-v1.zip").exists())
