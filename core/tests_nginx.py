import importlib.util
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_spec = importlib.util.spec_from_file_location("fix_nginx_media", Path(settings.BASE_DIR) / "deploy/fix_nginx_media.py")
fix_nginx_media = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fix_nginx_media)

SERVER_CONF = """server {
    server_name techvault.tech;
    location /static/ {
        alias /var/www/django-site/staticfiles/;
    }

    location /media/ {
        alias /var/www/django-site/media/;
    }

    location / {
        proxy_pass http://unix:/run/django-site.sock;
    }
    listen 443 ssl; # managed by Certbot
}
"""


class FixNginxMediaTests(SimpleTestCase):
    def test_open_media_replaced_with_protected_locations(self):
        new, fixed = fix_nginx_media.fix(SERVER_CONF)
        self.assertEqual(fixed, 1)
        self.assertIn("location /media/covers/ {\n        alias /var/www/django-site/media/covers/;", new)
        self.assertIn("location /media/ {\n        return 404;", new)
        self.assertIn("location /protected-media/ {\n        internal;\n        alias /var/www/django-site/media/;", new)
        self.assertNotIn("location /media/ {\n        alias", new)
        # Остальное не тронуто, скобки сбалансированы
        self.assertIn("location /static/ {", new)
        self.assertIn("listen 443 ssl; # managed by Certbot", new)
        self.assertEqual(new.count("{"), new.count("}"))

    def test_already_closed_config_untouched(self):
        new, _ = fix_nginx_media.fix(SERVER_CONF)
        again, fixed = fix_nginx_media.fix(new)
        self.assertEqual((again, fixed), (new, 0))
