# AGPatcher

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?style=flat-square&logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-GPLv3-18181B?style=flat-square)
![Version](https://img.shields.io/badge/Version-2.0.0-238636?style=flat-square)

> **English Summary:** Universal GUI & CLI patcher for Antigravity products (App 2.0, IDE, CLI, and VS Code Extension) written in Python (`tkinter` + `Pillow`). Supports automatic target detection, safe `.bak` backups and one-click restore, JSON output for automation, and self-updating via GitHub Releases with SHA-256 verification.

Универсальный патчер с GUI и CLI для обхода локальных проверок в продуктах **Antigravity**. Автоматически находит установленные компоненты, создаёт резервные копии перед изменением и поддерживает безопасный откат.

---

## Поддерживаемые продукты

| Продукт | Целевые компоненты | Версии |
|---|---|---|
| **Antigravity App (2.0)** | `language_server` | `2.0` / `2.40+` / `2.41+` |
| **Antigravity IDE** | `main.js` + встроенный `agy.exe` + загрузчик | `2.10.0+` |
| **Antigravity CLI** | `agy` / `antigravity` | `1.5.31+` |
| **VS Code Extension** | `extension.js` + `agy` | Актуальные сборки |

---

## Особенности интерфейса (GUI)

- **Тёмная тема** в стиле GitHub Dark (`#0F1117` / `#161B22`) со шрифтами `Montserrat` и иконками `Font Awesome`.
- **Автопоиск и ручной выбор путей:** отображение статуса каждого продукта (`Патч применён`, `Патч не применён`, `Применён частично`, `Не найдено`) и кнопка выбора папки/файла вручную.
- **Патч и откат в один клик:** применение патча ко всем найденным продуктам или выборочно, а также полное восстановление из резервных копий.
- **Автообновление:** встроенная проверка новых версий через GitHub Releases (`florichdev/AGPatcher`) с проверкой `SHA-256` перед загрузкой.
- **Сверка с актуальными версиями Google:** проверка `antigravity.google/docs/changelog/`.

---

## Установка и запуск

### 1. Готовый EXE (рекомендуется)
Скачайте `AGPatcher.exe` из раздела [Releases](https://github.com/florichdev/AGPatcher/releases) и запустите от имени администратора (если целевые файлы находятся в защищённых системных каталогах).

### 2. Запуск из исходников
Требуется **Python 3.10+** и установленный пакет `Pillow` (для GUI):

```bash
git clone https://github.com/florichdev/AGPatcher.git
cd AGPatcher
pip install pillow
python -m ag_patcher
```

### 3. Сборка `dist/AGPatcher.exe`
Требуется `PyInstaller` (`pip install pyinstaller pillow`):

```powershell
.\build_exe.ps1
```

Собранный исполняемый файл появится по пути `dist/AGPatcher.exe`.

---

## CLI-режим и флаги

При запуске без аргументов открывается графический интерфейс. Для работы в консоли доступны команды и флаги:

```bash
# Интерактивное консольное меню
python -m ag_patcher --cli

# Проверить статус всех продуктов
python -m ag_patcher check

# Применить патч ко всем найденным продуктам
python -m ag_patcher patch

# Восстановить исходные файлы из бэкапов
python -m ag_patcher restore
```

Дополнительные параметры:
- `--target {ide,manager,cli,vscode}` — выбрать конкретный продукт вместо проверки всех сразу.
- `--path "<путь>"` — указать путь к файлу или папке установки вручную.
- `--json` — вывести результат в формате JSON (удобно для скриптов и CI).

Пример точечной проверки в JSON:
```bash
python -m ag_patcher check --target ide --json
```

---

## Тестирование

```bash
python -m unittest discover -s tests -v
```

---

## Лицензия

Проект распространяется под лицензией **GNU GPL v3.0** — подробности в файле [LICENSE](LICENSE).

---

## Поддержать проект

Если инструмент оказался полезен:
- **USDT (TON):** `UQDpgPWBsoRrKDh8IYR0Y3G1KkPkhQ6aXCGeJMO9wjojchkB`
- **USDT (TRC20):** `TULPxAHKiPVCijoh2KvbAgj5HToX3z7Z6M`
