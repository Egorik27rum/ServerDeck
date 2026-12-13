# ServerDeck · Project Zomboid

Режим ServerDeck для управления сервером Project Zomboid Build 42 по OpenSSH и работы с локальными файлами. SFTP открывает каталог `~/Zomboid/Server` пользователя сервера. Для локальных файлов укажите каталог с `<имя>.ini` и `<имя>_SandboxVars.lua`.

## Запуск клиента

Скачайте единый пакет ServerDeck из [последнего стабильного выпуска](https://github.com/Egorik27rum/ServerDeck/releases/latest) и выберите Project Zomboid. Профиль Windows хранится в `%LOCALAPPDATA%\ProjectZomboidServerClient\server.json`.

Запуск из корня репозитория

```powershell
python -m pip install -r modes/zomboid/requirements-qt.txt
python game_server_client.py --game zomboid --demo
python game_server_client.py --game zomboid --demo-conflict
python game_server_client.py --game zomboid --setup
```

Можно передать SSH-алиас напрямую командой `python game_server_client.py --game zomboid pz-termux`. При таком запуске скрипт ищется в `~/pz-server/serverctl.sh`. Мастер позволяет указать другой абсолютный путь.

## Ассистент

Ассистент может сам искать публичную документацию, переходить по найденным ссылкам и читать README, каталоги и текстовые файлы публичных репозиториев GitHub и GitLab. Для исследовательского запроса попросите его сверить документацию с исходниками и привести ссылки.

Файловые команды ассистента: `/tree`, `/find каталог|шаблон`, `/info путь`, `/sha256 путь`, `/tail журнал`, `/diagnose`, `/backups конфиг`, `/restore копия.bak` и `/archive каталог`. Восстановление открывает diff. Архив сохраняется на машине с клиентом. Для согласованной копии мира сначала остановите сервер. Команда `/archive Saves/Multiplayer` экспортирует сохранения из каталога данных Zomboid.

Раскройте сводку запроса перед ответом, чтобы просмотреть рассуждение, шаги инструментов и вывод команд.

Сверните консоль и закройте вкладки файлов, чтобы открыть ассистента. В истории задач сохраняется контекст выбранного профиля. Прикрепляйте выделение из консоли или редактора кнопкой «+ В чат». Введите `/logs` для журнала, `/status` для состояния или `/diff` для просмотра предложенной правки. Применение правок INI и SandboxVars требует подтверждения и создаёт копию `.bak`.

`/mods` показывает ID из INI и сверяет установленные в `Zomboid/mods` моды с полями `require`, `incompatible`, `modversion` и границами поддерживаемых версий игры. Отчёт проверяет диапазон, когда сборка указана в `version.txt`. [Формат Project Zomboid mod.info](https://pz-wiki-modding.github.io/PZ-API-Docs/scripts/root_files/modinfo.html)

![Ассистент Project Zomboid с задачами и правкой конфигурации](docs/screenshots/assistant.png)

![Настройки подключения провайдера и модели](docs/screenshots/assistant-model.png)

![Встроенные навыки для Project Zomboid](docs/screenshots/assistant-skills.png)

## Подготовка Termux ARM64

Для уже установленного сервера положите контроллер в фактический каталог сборки. Например, если файлы находятся в `~/pzserver`, а лаунчер — в `~/start-pz.sh`, создайте в `~/pzserver` файл `start.sh` с содержимым `exec "$HOME/start-pz.sh" "$@"`. В мастере укажите абсолютный путь к `~/pzserver`. Если сервер запущен через отдельную сессию tmux, сначала завершите его командой `quit` в прежней консоли, затем запустите из клиента. На Termux контроллер запрашивает wake lock перед запуском.

Подготовьте установленный сервер Build 42 с нативной ARM64 JVM и подходящими библиотеками для **той же сборки**, что и JAR. Сборка клиента игры также должна совпадать. Для NoSteam передайте `-nosteam` серверу и каждому игровому клиенту. Источник по ARM64 и ограничениям нативных библиотек — [zomboid-server-native-arm64](https://github.com/nikiiiii-ii/zomboid-server-native-arm64).

1. Установите в Termux `openssh bash tmux util-linux coreutils`, настройте авторизацию ключом и запустите `sshd`.
2. В каталог сервера положите `serverctl.sh` и собственный `start.sh`. Скрипт запуска должен оставаться в foreground и передавать stdin серверу. Используйте `exec` при запуске JVM. Сохраните стандартный путь данных `~/Zomboid`, не передавая альтернативный `-cachedir`. Один раз запустите сервер для создания файлов конфигурации и завершите его командой `quit`.
3. Настройте алиас в локальном `~/.ssh/config`. Порт SSH в мастере можно оставить в режиме «Из OpenSSH».

```sshconfig
Host pz-termux
    HostName 192.168.1.50
    User u0_a123
    Port 8022
    IdentityFile ~/.ssh/id_ed25519
```

4. Подключитесь командой `ssh pz-termux` и сверьте отпечаток ключа Termux. В мастере укажите алиас, абсолютный каталог, содержащий `serverctl.sh`, и игровой адрес, например `192.168.1.50:16261`.

«Сохранить мир» отправляет `save`. «Остановить» отправляет `quit` и ждёт завершения процесса. При тайм-ауте клиент оставляет процесс работать. Журнал читается из `~/Zomboid/server-console.txt`. Статус запущенной сессии показывает наличие процесса в tmux, а готовность к входу видна в журнале.

Для NoSteam отправьте ассистенту `/install-mods servertest.ini` или попросите установить моды из этого INI. Клиент сопоставит `WorkshopItems=` с `Mods=`, проверит установленные моды и перенесёт недостающие в `Zomboid/mods` локально или по SFTP. Источник — кэш Steam на компьютере с ServerDeck или SteamCMD из PATH. Существующие папки модов и INI сохраняются. Сервер загрузит моды при следующем запуске. Игрокам нужны те же версии модов.

## Проверки

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONPATH = "$PWD;$PWD/modes/zomboid"
python -m unittest discover -s modes/zomboid/tests
```

Тесты жизненного цикла `serverctl.sh` выполняются на POSIX с Bash и `flock`. Обновления приходят из стабильных выпусков ServerDeck.
