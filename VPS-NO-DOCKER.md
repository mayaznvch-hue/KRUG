# Установка KRUG без Docker

Инструкция для Ubuntu 24.04 / Debian с Python 3.12+ и systemd. Команды предполагают чистую установку; если на сервере уже есть база, пользователь или служба KRUG, не перезаписывайте их. Прототипы интерфейса лежат в `demo/`. Для запуска используются исходники бота и файлы из `deploy/`.

## 1. Зависимости и код

На сервере:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip postgresql openssl curl
python3 --version
sudo systemctl enable --now postgresql
sudo useradd --system --user-group --home-dir /opt/krug --shell /usr/sbin/nologin krug
```

Скачайте репозиторий на VPS через GitHub с авторизованным доступом к приватному репозиторию (например, SSH deploy key с правом чтения). Не используйте токен Telegram как токен GitHub. Подставьте адрес своего репозитория. Клонируйте его в домашний каталог, затем разверните только файлы из Git в `/opt/krug`:

```bash
git clone git@github.com:mayaznvch-hue/KRUG.git ~/krug-src
sudo install -d -o root -g root -m 755 /opt/krug
git -C ~/krug-src archive HEAD | sudo tar --no-same-owner -xf - -C /opt/krug
sudo python3 -m venv /opt/krug/.venv
sudo /opt/krug/.venv/bin/python -m pip install -r /opt/krug/requirements.txt
```

Если системный Python ниже 3.12, создайте виртуальное окружение через Python 3.12 или 3.13. Если установка зависимостей завершилась ошибкой, проверьте совместимость версий с Python и наличие пакетов, прежде чем запускать службу.

## 2. База и секреты

Сгенерируйте пароль `openssl rand -hex 24` и сохраните его. Создайте отдельного пользователя и базу; команда попросит пароль дважды:

```bash
sudo -u postgres createuser --pwprompt krug
sudo -u postgres createdb -O krug krug
sudo install -d -m 700 /etc/krug
sudo install -m 600 /opt/krug/deploy/krug.env.example /etc/krug/krug.env
sudo nano /etc/krug/krug.env
```

В `BOT_TOKEN` вставьте действующий токен BotFather, а в `DATABASE_URL` замените `REPLACE_WITH_PASSWORD` на пароль базы. Не передавайте этот файл через GitHub. Для теста оставьте `DEMO_MODE=1` и пустой `SCANNER_BASE_URL`. Остановите предыдущие экземпляры бота до запуска. Если бот использовал webhook, отключите его в прежней установке.

## 3. Автозапуск

```bash
sudo install -m 644 /opt/krug/deploy/krug.service /etc/systemd/system/krug.service
sudo systemctl daemon-reload
sudo systemctl enable --now krug
sudo systemctl status krug --no-pager
sudo journalctl -u krug -n 80 --no-pager
curl --retry 5 --retry-connrefused -fsS http://127.0.0.1:8080/healthz
```

В Telegram отправьте `/menu`. Каждый администратор отправляет `/id`; внесите три числовых ID в соответствующие поля `/etc/krug/krug.env`, затем `sudo systemctl restart krug`. Проверка билетов вручную доступна через `/door` при наличии соответствующих прав. Для камеры Mini App нужен публичный HTTPS-домен.

## 4. HTTPS и пилот

Если на сервере уже есть HTTPS-прокси, направьте домен KRUG на `127.0.0.1:8080`. Для нового отдельного сервера можно использовать Caddy (при наличии DNS-записи домена на VPS и доступных портов 80/443):

```text
krug.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Замените домен на реальный. После настройки HTTPS задайте `SCANNER_BASE_URL=https://ваш-домен` без пути. Для пилота также задайте утверждённые `PRIVACY_TEXT`, `PRIVACY_VERSION`, все три ID и `DEMO_MODE=0`, затем перезапустите службу. Не открывайте порт PostgreSQL в интернете.

## 5. Обслуживание

```bash
sudo systemctl restart krug
sudo journalctl -u krug -f
sudo systemctl stop krug
```

Резервная копия (под учётной записью оператора с доступом sudo):

```bash
umask 077
sudo -u postgres pg_dump -Fc krug > krug-backup.dump
```

Храните резервную копию конфиденциально. При обновлении кода сохраняйте базу и `/etc/krug/krug.env`.
