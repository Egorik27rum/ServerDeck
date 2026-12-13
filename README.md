<h1 align="center">ServerDeck</h1>

<p align="center">Консоль, файлы и команды для серверов Minecraft и Project Zomboid в одном приложении.</p>

<p align="center">
  <a href="https://github.com/Egorik27rum/ServerDeck/releases/latest"><strong>Скачать Setup</strong></a> ·
  <a href="#первый-запуск">Первый запуск</a> ·
  <a href="#ассистент">Ассистент</a> ·
  <a href="#обновление">Обновление</a>
</p>

## Скачать

Откройте [последний стабильный выпуск](https://github.com/Egorik27rum/ServerDeck/releases/latest) и выберите файл из раздела **Assets**.

| Система | Файл | Как запустить |
| --- | --- | --- |
| Windows 10/11 x64 | `GameServerClient-Setup-x64.exe` | Запустите Setup. Установщик включает Python, Qt и OpenSSH. |
| Linux x86-64 · AppImage | `GameServerClient-x86_64.AppImage` | Выполните `chmod +x GameServerClient-x86_64.AppImage`, затем `./GameServerClient-x86_64.AppImage`. |
| Linux x86-64 · Flatpak | `GameServerClient-x86_64.flatpak` | Подключите Flathub для среды Freedesktop 25.08 и выполните `flatpak install --user ./GameServerClient-x86_64.flatpak`. |

<details>
<summary>Зависимости и запуск на Linux</summary>

- Если FUSE недоступен, запустите AppImage командой `./GameServerClient-x86_64.AppImage --appimage-extract-and-run`.
- Для Flatpak при необходимости подключите Flathub командой `flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo`. После установки используйте ярлык или команду `flatpak run io.github.Egorik27rum.GameServerClient`.
- Для SSH нужен OpenSSH на основной системе, для локального NeoForge — Java 21. Flatpak запускает эти инструменты через `flatpak-spawn --host` и использует доступ к файлам хоста для профилей, ключей SSH и локального сервера.
- Клиент использует X11 или XWayland. В SteamOS открывайте его в режиме рабочего стола.

</details>

## Первый запуск

1. Откройте **ServerDeck**. По умолчанию запускается Minecraft. Если для выбранной игры ещё нет профиля или сохранённого SSH-подключения, мастер настройки откроется автоматически.
2. Выберите сценарий и заполните поля сервера. Если закрыли мастер, нажмите **«Подключить»** в Minecraft или **«Настроить»** в Project Zomboid. В Windows мастер также доступен через ярлык **ServerDeck Setup**.
3. Для смены режима нажмите **«Выбрать игру»** в верхней панели. Каждый режим сохраняет свой профиль. Обычный ярлык запоминает последнюю игру.

<p><img src="docs/screenshots/game-picker.png" alt="Окно выбора между Minecraft и Project Zomboid" width="300"></p>

Клиент показывает журнал, отправляет команды, сохраняет часто используемые команды и открывает конфигурацию в редакторе. Удалённые файлы доступны по SFTP. При изменении файла на сервере редактор предупреждает о конфликте перед сохранением.

<details open>
<summary><strong>ServerDeck · Minecraft</strong></summary>

<p><img src="docs/screenshots/minecraft.png" alt="Minecraft в общем клиенте: дерево файлов, консоль и редактор server.properties" width="100%"></p>

### Локальный NeoForge

1. Установите Java 21 и проверьте её командой `java -version`.
2. В мастере выберите **«Локальный сервер»** и укажите пустой каталог. Нажмите **«Загрузить версии»** и выберите NeoForge 21.1 для Minecraft 1.21.1.
3. Прочитайте [Minecraft EULA](https://www.minecraft.net/eula), отметьте согласие и нажмите **«Установить NeoForge»**.
4. Нажмите **«Запустить»**. После строки `Done` подключитесь из игры с той же сборкой по адресу `localhost:25565`. Для подключения по сети используйте адрес компьютера и TCP-порт сервера.

<p><img src="docs/screenshots/minecraft-setup-local.png" alt="Мастер локального NeoForge" width="710"></p>

### Удалённый Minecraft по SSH/SFTP

1. Подготовьте Minecraft-сервер с Java 21, Bash, tmux и OpenSSH Server с включённым SFTP.
2. Положите [контроллер Minecraft](modes/minecraft/serverctl.sh) в каталог сервера. Для NeoForge создайте рядом `start.sh` со строкой `exec bash ./run.sh "$@"`.
3. Настройте ключ и проверьте вход через OpenSSH. В мастере укажите алиас или `пользователь@хост`, SSH-порт, абсолютный каталог сервера из `pwd` и игровой адрес. Нажмите **«Проверить SSH/SFTP и сохранить»**.
4. Используйте консоль и редактор для работы с сервером. Кнопка **«Остановить»** завершает сервер штатной командой с сохранением мира.

<p><img src="docs/screenshots/minecraft-setup-ssh.png" alt="Поля удалённого подключения Minecraft" width="710"></p>

Подробности о [подготовке Termux](modes/minecraft/README.md#подготовка-termux) и [подключении по USB](modes/minecraft/README.md#подключение-через-usb) есть в документации режима Minecraft.

</details>

<details open>
<summary><strong>ServerDeck · Project Zomboid</strong></summary>

<p><img src="docs/screenshots/zomboid.png" alt="Project Zomboid в общем клиенте: журнал, консоль и редактор servertest.ini" width="100%"></p>

### Dedicated Server Build 42 по SSH/SFTP

1. Подготовьте выделенный сервер Build 42 на Linux или [нативный сервер Termux ARM64](https://github.com/nikiiiii-ii/zomboid-server-native-arm64). На хосте нужны OpenSSH Server с SFTP, Bash, tmux и `flock`. Игровые файлы и Java устанавливаются на сервере.
2. Положите [контроллер Project Zomboid](modes/zomboid/serverctl.sh) в каталог сборки. Рядом создайте `start.sh`, который запускает сервер в foreground через `exec` и передаёт серверу стандартный ввод. Для установки с лаунчером в домашнем каталоге используйте `exec "$HOME/start-pz.sh" "$@"`. Оставьте стандартный каталог данных `~/Zomboid`.
3. Выберите сценарий **Termux ARM64** или **Удалённый · Linux**. Укажите алиас или `пользователь@хост`, SSH-порт, абсолютный каталог из `pwd` и игровой адрес, например `192.168.1.50:16261`. При использовании алиаса SSH-порт и ключ могут браться из настроек OpenSSH.
4. Нажмите **«Проверить SSH/SFTP и сохранить»**, запустите сервер и дождитесь `SERVER STARTED`. Версии игры и сервера должны совпадать. Если сервер использует NoSteam, передайте `-nosteam` и игровому клиенту.

<p><img src="docs/screenshots/zomboid-setup-ssh.png" alt="Мастер Project Zomboid для подключения Termux ARM64" width="710"></p>

В дереве файлов доступны INI и `SandboxVars.lua` из `~/Zomboid/Server`. Клиент показывает `~/Zomboid/server-console.txt`. Команды **«Сохранить мир»** и **«Остановить»** отправляют `save` и `quit`. Для NoSteam моды устанавливаются вручную на сервере и у игроков. [Подробности настройки режима PZ](modes/zomboid/README.md)

</details>

## Ассистент

Ассистент может сам искать публичную документацию, переходить по найденным ссылкам и читать README, каталоги и текстовые файлы публичных репозиториев GitHub и GitLab. Для исследовательского запроса попросите его сверить документацию с исходниками и привести ссылки.

В Minecraft отправьте `установи мод Waystones` или `/install-mod https://modrinth.com/mod/waystones`. Клиент определит версию игры и загрузчик по журналу либо установленным файлам, подберёт сборку Modrinth и обязательные зависимости. Перед передачей в `mods` каждый JAR проверяется по SHA-512. Если подходящих проектов несколько, клиент попросит уточнить ссылку. Установленные файлы сохраняются. Для загрузки новых модов понадобится следующий запуск сервера.

Для CurseForge введите ключ Core API через кнопку **CurseForge** в ассистенте Minecraft или задайте переменную окружения `CURSEFORGE_API_KEY`. Затем отправьте `/install-mod curseforge:Waystones` или ссылку на мод или файл CurseForge. Без указания площадки клиент сначала ищет в Modrinth. Если совместимый проект не найден и ключ настроен, поиск продолжается в CurseForge. Для CurseForge проверяется контрольная сумма SHA-1, которую возвращает официальный API. Если автор ограничил стороннюю загрузку, клиент покажет ссылку для ручного импорта.

Файловые команды ассистента: `/tree`, `/find каталог|шаблон`, `/info путь`, `/sha256 путь`, `/tail журнал`, `/diagnose`, `/backups конфиг`, `/restore копия.bak` и `/archive каталог`. Восстановление открывает diff. Архив сохраняется на машине с клиентом. Для согласованной копии мира сначала остановите сервер.

Сверните консоль и закройте вкладки файлов, чтобы открыть ассистента в рабочей области. В боковой панели можно начать новую задачу и открыть историю текущего профиля. Выберите Codex CLI, OpenAI API или Claude Code, затем модель и уровень рассуждений. Перед ответом появляется сворачиваемая сводка запроса. Раскройте её, чтобы увидеть шаги в порядке выполнения, команды и их вывод.

- **Только чтение** разрешает анализ конфигурации, модов и журналов. **С подтверждением** запрашивает разрешение на изменения. **Полный доступ** выполняет обычные действия без подтверждения. Остановка, перезапуск, модерация и правки конфигов требуют явного согласия.
- Предложенная правка отображается построчно. **Применить** сохраняет резервную копию .bak рядом с конфигом. **Откатить** восстанавливает версию до правки, если файл с тех пор не изменился. Для стандартного серверного конфига используйте /backup имя-файла.
- Выделите текст в консоли или редакторе и нажмите кнопку контекста. Меню / содержит команды /status, /logs, /mods, /diff и /backup. Менеджер **«Навыки»** открывает встроенные инструкции игры и пользовательские навыки.

[Макеты и состояния интерфейса](docs/ui-spec.md)

<details>
<summary>Ассистент в Minecraft и Project Zomboid</summary>

<p><img src="modes/minecraft/docs/screenshots/assistant.png" alt="Треды, операции и правка server.properties в ServerDeck · Minecraft" width="100%"></p>
<p><img src="docs/screenshots/zomboid-assistant.png" alt="Треды, операции и правка servertest.ini в ServerDeck · Project Zomboid" width="100%"></p>

</details>

## Обновление

В верхней панели любой игры нажмите **«Проверить обновления»**. Клиент проверяет [стабильный выпуск ServerDeck](https://github.com/Egorik27rum/ServerDeck/releases/latest) и сверяет SHA-256 файла для текущего формата. На Windows запускается Setup. На Linux клиент заменяет AppImage или обновляет пользовательскую установку Flatpak. После обновления на Linux перезапустите приложение. Для обновления Windows-версии 0.2.0 скачайте Setup вручную. Профили обеих игр сохраняются.

<details>
<summary>Деморежим, запуск из исходников и сборка</summary>

Примеры запуска деморежимов из каталога установленного клиента:

```powershell
.\GameServerClient.exe --game minecraft --demo
.\GameServerClient.exe --game zomboid --demo
```

Запуск из исходников:

```powershell
python -m pip install -r modes/zomboid/requirements-qt.txt
python game_server_client.py
```

Для Windows установите PyInstaller и запустите `build.ps1` с путями к `ISCC.exe` и распакованному OpenSSH-Win64. Linux-сборки создаёт [GitHub Actions](.github/workflows/linux.yml) с помощью [скрипта упаковки](packaging/build-linux-formats.sh). Исходные режимы находятся в `modes/minecraft` и `modes/zomboid`.

</details>
