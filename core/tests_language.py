"""Язык сайта: адрес, переключатель, настройки браузера; иначе — английский."""
from django.test import TestCase


class DefaultLanguageTests(TestCase):
    def _root(self, accept=None, cookie=None):
        self.client.cookies.clear()
        if cookie:
            self.client.cookies["django_language"] = cookie
        headers = {"accept-language": accept} if accept else {}
        return self.client.get("/", headers=headers)["Location"]

    def test_english_unless_chosen(self):
        self.assertEqual(self._root(), "/en/")
        self.assertEqual(self._root("de-DE,de;q=0.9"), "/en/")
        self.assertEqual(self._root("*"), "/en/")
        self.assertEqual(self._root(cookie="xx"), "/en/")

    def test_chosen_language_is_kept(self):
        self.assertEqual(self._root("ru-RU,ru;q=0.9,en;q=0.8"), "/ru/")
        self.assertEqual(self._root("uk,en;q=0.8"), "/uk/")
        self.assertEqual(self._root("de,ru;q=0.5"), "/ru/")
        self.assertEqual(self._root("en-US,en", cookie="uk"), "/uk/")
        self.assertEqual(self.client.get("/ru/").wsgi_request.LANGUAGE_CODE, "ru")

    def test_switcher_works_with_any_browser_language(self):
        for accept in ("", "en-US,en", "ru"):
            with self.subTest(accept):
                self.client.cookies.clear()
                resp = self.client.post("/i18n/setlang/", {"language": "uk", "next": "/ru/catalog/?q=1"},
                                        headers={"accept-language": accept})
                self.assertEqual(resp["Location"], "/uk/catalog/?q=1")
                self.assertEqual(self.client.cookies["django_language"].value, "uk")

    def test_legal_shortcut(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/terms-of-service/")["Location"], "/en/p/terms/")

    def test_search_engines_get_english_by_default(self):
        self.assertContains(self.client.get("/ru/pricing/"), 'hreflang="x-default" href="http://testserver/en/pricing/"')
