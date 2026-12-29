import unittest

from django.conf import settings
from django.test.runner import DiscoverRunner
from django.utils import translation


class _Result(unittest.TextTestResult):
    def startTest(self, test):
        # Язык последнего запроса остаётся в потоке и менял бы адреса reverse() в следующем тесте
        translation.activate(settings.LANGUAGE_CODE)
        super().startTest(test)


class Runner(DiscoverRunner):
    def get_resultclass(self):
        return super().get_resultclass() or _Result
