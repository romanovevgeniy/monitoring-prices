<div align="center">

<img src="assets/icon.png" width="96" alt="Иконка приложения «Мониторинг цен»">

# Мониторинг цен

**Собирайте цены на технику Samsung и сравнивайте их с ценами НОСИМО в Excel.**

ТВ и саундбары · Смартфоны и планшеты · Часы и наушники

[Установка](#установка) · [Первый запуск](#первый-запуск) · [Результаты](#результаты) · [Разработка](#разработка)

</div>

## Установка

| Система | Скачать | Как установить |
| --- | --- | --- |
| Windows 10 / 11 | [EXE][windows] | Запустите установщик |
| macOS 26+ · Apple Silicon | [DMG][macos] | Откройте образ и перенесите приложение в «Программы» |
| Ubuntu 24.04 LTS · x86-64 | [DEB][ubuntu] | `sudo apt install ./MonitoringPrices-Linux-ubuntu-x86_64.deb` |
| Fedora 43 · x86-64 | [RPM][fedora] | `sudo dnf install ./MonitoringPrices-Linux-fedora-x86_64.rpm` |
| Arch Linux · x86-64 | [PKG][arch] | `sudo pacman -U ./MonitoringPrices-Linux-arch-x86_64.pkg.tar.zst` |

Ссылки ведут на последний опубликованный релиз. [Все версии][releases] · Зеркало GitLab для [Windows][mirror-win] и [macOS][mirror-mac].

Для сбора по шаблону **«Все магазины»** нужен Google Chrome. Сбор по шаблону **samsungstore · Санкт-Петербург** работает без браузера. В Linux для экспорта PNG подойдёт Google Chrome или системный Chromium. Запустить приложение в Linux можно из меню или командой `monitoring-prices`.

<details>
<summary>Сообщения при первом запуске</summary>

На Windows SmartScreen может показать сообщение «Windows защитила ваш компьютер». Для установщика, скачанного со страницы релизов, выберите **Подробнее → Выполнить в любом случае**.

На macOS при сообщении о непроверенном разработчике откройте **Системные настройки → Конфиденциальность и безопасность → Всё равно открыть**.

</details>

## Первый запуск

1. **Таблица.** Нажмите **«Выбрать таблицу…»**, укажите файл и основную папку мониторинга. Для ТВ выберите шаблон и магазины. В меню **«Папка и ссылки»** можно запустить подбор ссылок.
2. **Наши цены.** Внесите цены НОСИМО прямо в предпросмотре или загрузите их с galaxystore.ru. При переходе дальше приложение сохранит правки.
3. **Сбор цен.** Проверьте настройки и запустите мониторинг. В этом же окне появятся прогресс, итог и ссылки на готовые файлы.

На шаге **«Сбор цен»** можно включить **«Не засыпать во время сбора цен»**. Настройка запоминается, а блокировка сна снимается после завершения или остановки сбора.

Чтобы подготовить ссылки вручную, откройте **«Папка и ссылки» → «Создать файл ссылок»**. Для ТВ выберите шаблон **«Все магазины»**. В режиме **samsungstore · Санкт-Петербург** приложение подбирает карточки во время сбора.

В [папке «Таблицы»](Таблицы/) лежат три исходные книги. В сборках с комплектными таблицами приложение открывает их при первом выборе файла и сохраняет рабочую копию в выбранной папке мониторинга. Уже имеющуюся одноимённую книгу можно оставить или заменить с резервной копией. Рабочие таблицы сохраняются при обновлении установщика.

| Исходная книга | Когда выбрать |
| --- | --- |
| **ТВ и акустика · все магазины** | Для проверки М.Видео, DNS, Ozon и Wildberries или для сбора по шаблону Samsungstore СПБ |
| **ТВ и акустика · Samsungstore СПБ** | Для сравнения НОСИМО с ценами петербургского каталога Samsungstore. В книге три колонки: артикул, Samsungstore СПБ и НОСИМО |
| **Смартфоны и планшеты** | Для мониторинга мобильной техники в М.Видео, DNS, МТС и Samsungstore |

Подробное руководство доступно через кнопку **«Справка»** и в [репозитории](docs/guide.html).

## Результаты

Приложение сохраняет оформление и красным выделяет цены конкурентов ниже НОСИМО. В предпросмотре видны статусы цен, ошибки и максимальная разница в рублях. Фильтр **«Конкурент дешевле»** учитывает подтверждённые сегодня цены при положительной цене НОСИМО.

**«Повторить ошибки»** повторяет только проблемные пары товар–магазин. При сбое сайта в таблице остаётся прежняя цена со статусом ошибки. Отсутствие ссылки отмечается отдельно, а прочерк означает отсутствие товара. Для переноса результата со статусами копируйте книгу вместе с файлом `<имя>.xlsx.monitoring.json`.

```text
Мониторинг цен/
├── Таблицы/       рабочие книги
├── Ссылки/        links_tv.xlsx и links_smart.xlsx
└── YYYY-MM-DD/
    ├── ТВ/        результаты по ТВ и акустике
    ├── Смартфоны/ результаты по мобильной технике
    ├── Ссылки/    копии ссылок, использованных при сборе
    ├── Скриншоты/ PNG таблиц
    └── Логи/      подробности сбора
```

При переустановке или переходе на другой компьютер выберите эту основную папку снова. Для переноса скопируйте её целиком.

<details>
<summary>Правила сбора и редактирования</summary>

- **М.Видео, DNS, МТС и Samsungstore.** Карточки проверяются по артикулу ТВ либо по модели, памяти и связи смартфона. Для смартфонов ссылки М.Видео обновляются перед сбором.
- **Ozon и Wildberries.** Среди первых 15 карточек по артикулу выбирается минимальная цена среди товаров с отзывами. Если отзывов нет, берётся минимальная цена среди подходящих карточек. Для Ozon используется цена с Ozon Картой, уценённые и зарубежные предложения исключаются.
- **Samsungstore СПБ.** Приложение проверяет регион и полный артикул, а отдельный результат сохраняет с суффиксом `— samsungstore СПБ.xlsx`. Ссылки подбираются автоматически. Если формула ссылается на колонку, убранную из отчёта, сохраняется рассчитанное значение. При его отсутствии исходник нужно пересчитать в Excel.
- **Встроенный редактор.** В Windows кнопка **«Просмотр / НОСИМО»** открывает книгу без Office. Двойной щелчок или F2 редактирует цену НОСИМО. Ctrl+S сохраняет книгу с резервной копией. В файле ссылок редактируются колонки магазинов. Формулы отображаются по сохранённым значениям.

</details>

## Разработка

<details>
<summary>Запуск из исходников и проверки</summary>

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python run.py --file "ТВ.xlsx" --root "$HOME/Documents/Мониторинг" --template tv-spb
```

Для выбора магазинов используйте `--template all --stores mvideo,dns`. Без `--template` действует `all`, без `--root` результаты пишутся в `results/`. Ссылки можно обновить через `fill_links.py`, цены НОСИМО через `nosimo.py`. Флаг `--no-links-refresh` отключает обновление ссылок М.Видео перед сбором цен на смартфоны.

</details>

<details>
<summary>Сборка и релиз</summary>

| Цель | Команда |
| --- | --- |
| Windows с Python 3.12 и Inno Setup 6 | `powershell -ExecutionPolicy Bypass -File build_windows.ps1` |
| Windows на Mac через Wine | `APP_VERSION=1.6.0 ./build_windows_wine.sh` |
| macOS | `./build_dmg.sh` |
| Linux x86-64 с Docker | `APP_VERSION=1.6.0 bash build_linux.sh ubuntu` или цель `fedora` / `arch` |

Для сборки без публикации запустите workflow [«Сборка»](.github/workflows/build.yml) вручную и скачайте файлы из Artifacts. Для релиза выполните `./release.sh <версия>`. Режим `--local` собирает macOS и Windows на Mac и использует три готовых Linux-пакета из `dist/`.

</details>

[Планы развития](docs/BACKLOG.md)

[windows]: https://github.com/romanovevgeniy/monitoring-prices/releases/latest/download/MonitoringPrices-Windows-Setup.exe
[macos]: https://github.com/romanovevgeniy/monitoring-prices/releases/latest/download/MonitoringPrices-macOS.dmg
[ubuntu]: https://github.com/romanovevgeniy/monitoring-prices/releases/latest/download/MonitoringPrices-Linux-ubuntu-x86_64.deb
[fedora]: https://github.com/romanovevgeniy/monitoring-prices/releases/latest/download/MonitoringPrices-Linux-fedora-x86_64.rpm
[arch]: https://github.com/romanovevgeniy/monitoring-prices/releases/latest/download/MonitoringPrices-Linux-arch-x86_64.pkg.tar.zst
[releases]: https://github.com/romanovevgeniy/monitoring-prices/releases
[mirror-win]: https://gitlab.com/romanov.evgeniy86/monitoring-prices/-/releases/permalink/latest/downloads/MonitoringPrices-Windows-Setup.exe
[mirror-mac]: https://gitlab.com/romanov.evgeniy86/monitoring-prices/-/releases/permalink/latest/downloads/MonitoringPrices-macOS.dmg
