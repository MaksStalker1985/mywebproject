# API программы администратора

Адрес: `https://techvault.tech/api/admin/v1/`. Клиент — TechVault Admin (отдельный репозиторий). Код — `adminapi/`,
сами действия — в `dashboard/operations.py` (общие с Панелью) и `diskforge_licensing/services.py`.

- Запросы и ответы — JSON. `POST` только с `Content-Type: application/json`.
- Вход: `POST login/` возвращает токен устройства, дальше — заголовок `Authorization: Bearer tva_…`.
  Cookie сайта не учитываются. Язык сообщений — `Accept-Language` (ru, en, uk).
- При `DJANGO_DEBUG=0` — только HTTPS. Права проверяются при каждом запросе и совпадают с правами Панели.
- Ошибка: `{"error": код, "message": текст}`. Коды: `invalid_request` 400/413/415, `invalid_credentials` и
  `not_authenticated` 401, `forbidden` и `https_required` 403, `not_found` 404, `method_not_allowed` 405,
  `rejected` и `stale` 409, `too_many_attempts` 429, `server_error` и `issue_failed` 500.
- Списки: `{"items": […], "page", "pages", "total"}`, по 50 записей, параметр `page`.
- Действия возвращают `messages` (`level`, `text`) и обновлённую запись.

| Адрес | Метод | Параметры |
|---|---|---|
| `login/` | POST | `username`, `password`, `device_name` |
| `logout/` | POST | отключает это устройство |
| `me/` | GET | пользователь и права |
| `overview/` | GET | продажи, что требует внимания, последние заказы |
| `orders/` | GET | `status`, `provider=invoice`, `q` |
| `orders/<id>/status/` | POST | `status` (`paid`, `review`, `pending`), `expected_status` |
| `orders/<id>/refund/` | POST | `reason`, `expected_status` |
| `orders/<id>/invoice/` | POST | `action` (`link`, `paid`, `cancel`), `payoneer_link`, `payment_id`, `expected_status` |
| `licenses/` | GET | `q`, `state` (`active`, `subscriptions`, `expired`, `revoked`) |
| `licenses/<id>/` | POST | `action` (`revoke`, `restore`, `reset`) |
| `diskforge/` | GET | `q`, `state` (`pending`, `issued`); право `view_licenseorder` |
| `diskforge/<id>/` | POST | `machine_id`, `corporate_machines` (коды по строкам), `payment_reference`; право `change_licenseorder` |
| `sections/diskforge/form/` | GET, POST | форма заказа: новый (`add_licenseorder`), `?id=` — условия до выдачи, `?reissue=` — новая лицензия вместо выданной |
| `diskforge/<id>/issue/` | POST | `payment_verified: true`; права из `require_operator` |
| `messages/` | GET | `show=all` |
| `messages/<id>/` | POST | `is_processed` |
| `sections/` | GET | разделы Панели для меню программы |
| `sections/<раздел>/` | GET | записи раздела с действиями и ссылками; `page`, `q`, фильтр из `chip_key`, `parent` |
| `sections/<раздел>/form/` | GET | поля формы; `id` — изменить запись, без него — новая |
| `sections/<раздел>/form/` | POST | `values`, `original`, `clear`; с картинками — multipart, JSON в поле `data` |
| `sections/<раздел>/action/` | POST | `id`, `action`, `text`, `confirmed`; удаление записи — `remove_record` |
| `uploads/…` | POST, GET, DELETE | большие файлы по частям, как в форме продукта |

## Управление сайтом

Разделы описаны в `adminapi/sections.py`. Формы и действия выполняют классы страниц Панели (`adminapi/panel.py`),
поэтому проверки, сообщения и права совпадают, а новое поле в форме Панели сразу появляется в программе.

- Отправляются только изменённые поля (`values`), остальные сайт берёт из базы. `original` — прежние значения:
  если поле успели изменить на сайте, ответ `stale`, и чужая правка не затирается.
- Ошибки формы: `invalid` 400, `errors` (поле → тексты) и `form_errors`.
- Действие выполняется, только если сайт сейчас предлагает его для этой записи.
- Ключи Paddle можно записать, но не прочитать; раздел виден только суперпользователю. В журнал попадают имена
  изменённых полей, без значений.
- Тексты и картинки, встроенные в шаблоны, перечислены в `core/site_content.py`.

`expected_status` — статус, который видел администратор. Если заказ уже изменился, действие не выполняется
(`stale`), поэтому повтор после обрыва связи не сделает второй возврат.

## Безопасность

- В базе только SHA-256 токена. Токен перестаёт действовать после отключения устройства, смены пароля,
  блокировки пользователя и 60 дней без использования; без доступа к Панели API отвечает 403.
- Вход: не больше 10 неудач за 15 минут с одного IP и 30 на одно имя. Счёт идёт по журналу в базе и общий
  для всех процессов.
- Журнал: входы, отказы и все изменения (`AdminLog`), виден в Панели → «Программа администратора». Имя
  неудачного входа не записывается — вместо логина по ошибке вводят пароль.
- Ключи Paddle, ключ подписи DiskForge и тексты выданных лицензий API не отдаёт.
