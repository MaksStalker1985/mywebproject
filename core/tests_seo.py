import json
import re
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import translation

from catalog.models import Product, ProductTopic

from .models import CatalogTexts
from .templatetags.markup import simple_markup


def ld_types(html):
    types = []
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(block)
        for item in data if isinstance(data, list) else [data]:
            types.append(item["@type"])
    return types


@override_settings(PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class SeoTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(
            kind="software", slug="diskforge", title="DiskForge", price=Decimal("65"), is_published=True,
            short_description="Образы и клонирование дисков", short_description_en="Disk imaging and cloning",
            description="Создавайте образы дисков. Проверяйте копии. Восстанавливайте файлы.",
            faq="Есть демо?\nДа, бесплатная.")
        self.topic = ProductTopic.objects.create(
            product=self.product, slug="bootable-usb-recovery", title="Загрузочная флешка",
            title_en="Bootable USB recovery", summary_en="Boot from USB.", body_en="Text with [a link](/en/pricing/).",
            link_text_en="disk imaging and cloning software", is_published=True)
        self.draft = ProductTopic.objects.create(product=self.product, slug="draft-topic", title="Черновик",
                                                 is_published=False)

    def test_markup_descriptive_links_are_safe(self):
        html = simple_markup("[disk imaging](/en/catalog/diskforge/) [x](javascript:alert(1)) <b>")
        self.assertIn('<a href="/en/catalog/diskforge/">disk imaging</a>', html)
        self.assertNotIn('href="javascript', html)
        self.assertIn("&lt;b&gt;", html)

    def test_llms_txt(self):
        response = self.client.get("/llms.txt")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/plain"))
        text = response.content.decode()
        self.assertTrue(text.startswith("# TechVault"))
        self.assertIn("[DiskForge](http://testserver/en/catalog/diskforge/): Disk imaging and cloning", text)
        self.assertIn("[Bootable USB recovery](http://testserver/en/catalog/diskforge/guides/bootable-usb-recovery/)",
                      text)
        self.assertNotIn("draft-topic", text)
        self.assertIn("/en/pricing/", text)

    def test_product_title_description_and_schema(self):
        page = self.client.get("/en/catalog/diskforge/").content.decode()
        self.assertIn("<title>DiskForge — Disk imaging and cloning · TechVault</title>", page)
        self.assertIn('content="Disk imaging and cloning. Создавайте образы дисков.', page)
        self.assertEqual(ld_types(page), ["SoftwareApplication", "FAQPage", "BreadcrumbList"])
        self.assertIn("/en/catalog/diskforge/guides/bootable-usb-recovery/", page)
        self.assertNotIn("draft-topic", page)
        self.assertEqual(page.count("<h1"), 1)
        Product.objects.filter(pk=self.product.pk).update(seo_title_en="DiskForge: clone & back up disks",
                                                           seo_description_en="Own description.")
        page = self.client.get("/en/catalog/diskforge/").content.decode()
        self.assertIn("<title>DiskForge: clone &amp; back up disks · TechVault</title>", page)
        self.assertIn('<meta name="description" content="Own description.">', page)

    def test_topic_page(self):
        page = self.client.get("/en/catalog/diskforge/guides/bootable-usb-recovery/").content.decode()
        self.assertIn("<h1>Bootable USB recovery</h1>", page)
        self.assertIn('<a href="/en/pricing/">a link</a>', page)
        self.assertIn('href="/en/catalog/diskforge/">Disk imaging and cloning software — DiskForge', page)
        self.assertEqual(ld_types(page), ["TechArticle", "BreadcrumbList"])
        self.assertIn('hreflang="uk"', page)
        self.assertNotIn("noindex", page)

    def test_draft_topic_admin_only_and_noindex(self):
        url = "/en/catalog/diskforge/guides/draft-topic/"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!"))
        page = self.client.get(url).content.decode()
        self.assertIn('<meta name="robots" content="noindex, follow">', page)

    def test_category_text_and_noindex_for_filters(self):
        page = self.client.get("/en/catalog/software/").content.decode()
        self.assertIn("category-intro", page)
        self.assertIn('href="/en/catalog/diskforge/">DiskForge</a>', page)
        self.assertIn('href="/en/pricing/"', page)
        self.assertNotIn("noindex", page)
        texts = CatalogTexts.load()
        texts.software_en = "## Our software\nSee [DiskForge](/en/catalog/diskforge/)."
        texts.save()
        page = self.client.get("/en/catalog/software/").content.decode()
        self.assertIn("<h2>Our software</h2>", page)
        for query in ("?q=disk", "?sort=popular", "?platform=windows"):
            page = self.client.get("/en/catalog/software/" + query).content.decode()
            self.assertIn('<meta name="robots" content="noindex, follow">', page, query)
            self.assertNotIn("category-intro", page)
            self.assertIn('rel="canonical" href="http://testserver/en/catalog/software/"', page)

    def test_sitemap_lists_published_topics(self):
        xml = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("/en/catalog/diskforge/guides/bootable-usb-recovery/", xml)
        self.assertNotIn("draft-topic", xml)

    def test_news_filters_are_noindex(self):
        self.assertNotIn("noindex", self.client.get("/en/news/").content.decode())
        self.assertIn("noindex", self.client.get("/en/news/?tag=update").content.decode())

    def test_release_news_prefill(self):
        Product.objects.filter(pk=self.product.pk).update(version="2.2.2", changelog_en="- Faster imaging",
                                                           system_requirements_en="Windows 11")
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!"))
        page = self.client.get(f"/ru/manage/news/new/?release={self.product.pk}").content.decode()
        self.assertIn('value="diskforge-222"', page)
        self.assertIn("DiskForge 2.2.2: что нового", page)
        self.assertIn("- Faster imaging", page)  # «что нового» на английском — в поле EN
        self.assertIn("Windows 11", page)
        self.assertIn("(/en/catalog/diskforge/)", page)  # ссылка на страницу продукта в тексте


class SeoDraftsCommandTests(TestCase):
    def test_creates_unpublished_drafts_once(self):
        out = StringIO()
        call_command("seo_drafts", stdout=out)
        self.assertIn("не найден", out.getvalue())
        product = Product.objects.create(kind="software", slug="diskforge", title="DiskForge", is_published=True)
        call_command("seo_drafts", "--catalog-texts", stdout=StringIO())
        topics = product.topics.all()
        self.assertEqual(topics.count(), 6)
        self.assertFalse(topics.filter(is_published=True).exists())
        usb = topics.get(slug="bootable-usb-recovery")
        self.assertIn("UEFI", usb.body_en)
        self.assertIn("/uk/catalog/diskforge/", usb.body_uk)
        self.assertEqual(usb.link_text_en, "disk imaging and cloning software")
        self.assertIn("/en/catalog/diskforge/", CatalogTexts.load().software_en)
        call_command("seo_drafts", stdout=StringIO())
        self.assertEqual(product.topics.count(), 6)
