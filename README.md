# Support_general_statistics

Єдина статистика звернень техпідтримки: збирає звернення з усіх каналів в одну базу,
рахує їх за день, місяць і довільний період та показує у веб-дашборді.

**Етап 1 (готово):** база, Docker, імпорт Excel із дзвінками, Jira Service Management, Binotel, дашборд з експортом в Excel.
**Далі:** Outlook → Telegram → Viber і форма ручної фіксації → аналіз побажань і дайджест → адмінка.

## Склад

| Сервіс | Що робить |
|---|---|
| `db` | PostgreSQL 17 |
| `web` | Django + gunicorn: дашборд (`/`), вхід (`/login/`), стандартна адмінка Django (`/admin/`) для користувачів |
| `worker` | Синхронізація з Jira та Binotel кожні `SYNC_INTERVAL_MINUTES` хвилин |

## Запуск на сервері

Потрібні Docker і Docker Compose.

```bash
git clone https://github.com/VovaMaryniak/Support_general_statistics.git
cd Support_general_statistics
cp .env.example .env
nano .env                        # задати DJANGO_SECRET_KEY, паролі БД, домен, ключі джерел
docker compose up -d --build
docker compose exec web python manage.py createsuperuser   # перший адміністратор
```

Дашборд буде на порту `8000` (змінюється через `WEB_PORT`). Для доступу ззовні поставте перед ним
nginx або Caddy з HTTPS і додайте домен у `DJANGO_ALLOWED_HOSTS` та `DJANGO_CSRF_TRUSTED_ORIGINS`.

Згенерувати `DJANGO_SECRET_KEY`:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

### Користувачі

Додати користувача: увійти в `/admin/` під адміністратором → «Користувачі» → «Додати».
Звичайним користувачам дашборду адмін-права не потрібні.

## Джерела

Кожне джерело вмикається в `.env` (`JIRA_ENABLED=1`, `BINOTEL_ENABLED=1`). Ключі зберігаються лише в `.env`.

**Jira Service Management**
- Cloud: `JIRA_DEPLOYMENT=cloud`, `JIRA_BASE_URL=https://<компанія>.atlassian.net`, `JIRA_EMAIL`, `JIRA_API_TOKEN`
  (створюється на id.atlassian.com → Security → API tokens). Акаунту достатньо права перегляду проєкту.
- Data Center: `JIRA_DEPLOYMENT=datacenter`, `JIRA_API_TOKEN` — Personal Access Token.
- `JIRA_PROJECTS` — ключі проєктів через кому.

**Binotel** — `BINOTEL_KEY`, `BINOTEL_SECRET` (видає Binotel, якщо API доступний на тарифі).
Беруться вхідні дзвінки; прийняті рахуються як звернення, пропущені показуються окремо.
Заклад, посада та ПІБ підтягуються автоматично за номером телефону з попередніх записів.

Синхронізація інкрементальна (з перекриттям `SYNC_OVERLAP_MINUTES`), з повторами при збоях;
кожен запуск записується в журнал синхронізації. Ручний запуск:

```bash
docker compose exec web python manage.py sync            # усі увімкнені
docker compose exec web python manage.py sync jira       # лише Jira
```

## Імпорт Excel із дзвінками

```bash
docker compose cp calls.xlsx web:/tmp/calls.xlsx
docker compose exec web python manage.py import_calls_excel /tmp/calls.xlsx
```

Колонки шукаються за назвою в рядку заголовків: дата, (час), заклад, посада, ПІБ, номер телефону,
менеджер, питання, категорія, коментар. Повторний імпорт того самого файлу не створює дублів.
Якщо в файлі немає колонки з датою — `--date 2026-12-01`.

## Правила підрахунку

- Одне звернення = один тікет Jira / один дзвінок / один рядок Excel.
- Дзвінки: рахуються вхідні прийняті; пропущені — окремою метрикою; вихідні не рахуються.
- Унікальність за `(source, external_id)`: повторна синхронізація не створює дублів.
- Поля, які заповнює людина (питання, категорія, коментар), синхронізація не перезаписує.

## Розробка

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export DJANGO_DEBUG=1              # без DATABASE_URL використовується SQLite
python manage.py migrate
python manage.py seed_demo         # тестові дані (видалити: seed_demo --clear)
python manage.py createsuperuser
python manage.py runserver
python manage.py test tests        # автотести
```

## Бекап бази

```bash
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > backup_$(date +%F).sql.gz
```
