import json
import locale
import os
import re
from pathlib import Path

from gi.repository import GLib

RU = {
    "Favorites": "Избранное", "Add to favorites": "Добавить в избранное",
    "Remove from favorites": "Убрать из избранного",
    "Packages per page": "Пакетов на странице",
    "Add {} packages to the cart?": "Добавить в корзину пакетов: {}?",
    "That is a lot. Installing or removing them all can take a long time and change the system considerably.":
    "Это много. Установка или удаление всего этого займёт много времени и сильно изменит систему.",
    "Add": "Добавить",
    "Calculating size…": "Считаю размер…", "Size unknown": "Размер неизвестен",
    "With dependencies": "С зависимостями", "Disk usage": "Займёт на диске", "Free": "Свободно",
    "Low disk space": "Мало места на диске", "Not enough disk space": "Не хватает места на диске",
    "Need {}, free {}": "Нужно {}, свободно {}",
    "Some sizes are unknown, the check is incomplete.": "Часть размеров неизвестна, проверка неполная.",
    "The file changed after it was checked.": "Файл изменился после проверки.",
    "Invalid package name": "Недопустимое имя пакета",
    "Cart behavior": "Поведение корзины",
    "Open when the first package is added": "Открывать при добавлении первого пакета",
    "Open at startup": "Открывать при запуске",
    "Close when emptied": "Закрывать, когда опустела",
    "Close after applying": "Закрывать после выполнения",
    "Previous page": "Предыдущая страница", "Next page": "Следующая страница",
    "Page {} of {}": "Страница {} из {}",
    "Updating": "Обновление", "Installing": "Установка", "Uninstalling": "Удаление",
    "Cart": "Корзина", "Clear": "Очистить", "No action": "Без действия", "Apply": "Выполнить",
    "All here": "Все сюда",
    "No internet connection. Installing and updating are disabled.":
    "Нет интернета. Установка и обновление отключены.",
    "Select all": "Выбрать все", "Deselect all": "Снять выбор", "Selected": "Выбрано",
    "Update all": "Обновить все", "Nothing to do": "Нечего делать",
    "No updates. Refresh the lists first.": "Обновлений нет. Сначала обновите списки.",
    "Refusing to remove system packages": "Отказ: нельзя удалять системные пакеты",
    "Open DEB package": "Открыть DEB-пакет", "This is not a local .deb file.": "Это не локальный .deb-файл.",
    "Reinstall": "Переустановить", "Downgrade": "Понизить версию", "Installed version": "Установленная версия",
    "A .deb file runs its scripts as root. Install only files from sources you trust.":
    "Скрипты из .deb выполняются с правами root. Ставьте только файлы из источников, которым доверяете.",
    "Still running. The cancel button offers stronger signals.":
    "Операция всё ещё идёт. Кнопка отмены предлагает более сильные сигналы.",
    "Raw output": "Без обработки", "pkexec not found": "pkexec не найден: операции с правами root недоступны",
    "The operation is still running": "Операция ещё выполняется", "Stop and close": "Остановить и закрыть",
    "Close finished only": "Закрыть только завершённые",
    "Closing stops it, which can harm the system. An installation may ignore the stop request.":
    "Закрытие остановит её, что может навредить системе. Установка может проигнорировать просьбу остановиться.",
    "General": "Основные", "About": "О программе", "Version": "Версия",
    "Developer": "Разработчик", "License": "Лицензия", "Website": "Сайт", "cat-in-a-bucket :3": "Кот в ведре :3",
    "Animations": "Анимации",
    "Sounds": "Звуки", "Close all tabs": "Закрыть все вкладки", "Cancel operation": "Отменить операцию",
    "Repair dpkg": "Починить dpkg", "Keep running": "Не отменять", "Cancelled": "Отменено",
    "Abort snap change": "Прервать изменение snap", "Cannot cancel": "Не удалось отменить",
    "Interrupting an installation can leave the system broken (fix: Settings, Repair dpkg). SIGINT asks politely and may be ignored. SIGTERM stops the process. SIGKILL kills it instantly and is the most dangerous. SIGTERM and SIGKILL for root processes ask for the password again.":
    "Прерывание установки может сломать систему (исправление: Настройки, «Починить dpkg»). SIGINT — мягкая просьба, её могут проигнорировать. SIGTERM завершает процесс. SIGKILL убивает мгновенно и опаснее всего. Для SIGTERM и SIGKILL процессов root пароль спросят ещё раз.",
    "Refresh": "Обновить списки", "Log": "Журнал", "Queued": "В очереди", "Running": "Выполняется",
    "Send": "Отправить", "Answer the program…": "Ответ программе…", "Interactive input": "Интерактивный ввод",
    "Enable": "Включить", "Already in queue": "Уже выполняется или в очереди",
    "The list is loading, try again.": "Список загружается, повторите.",
    "Finished with errors": "Завершено с ошибками",
    "Input goes to programs running as root. A wrong answer can remove system packages or break the system. Never paste commands you do not understand.":
    "Ввод передаётся программам с правами root. Неверный ответ может удалить системные пакеты или сломать систему. Не вставляйте то, чего не понимаете.",
    "App Store": "Магазин приложений", "Installed": "Установленное", "Store": "Магазин",
    "Settings": "Настройки", "Search…": "Поиск…", "All sources": "Все источники",
    "Install": "Установить", "Remove": "Удалить", "Update": "Обновить", "Cancel": "Отмена",
    "Updates only": "Только обновления", "Nothing found": "Ничего не найдено",
    "Loading…": "Загрузка…", "Show logs": "Показать логи", "Hide logs": "Скрыть логи",
    "Copy log": "Копировать лог", "Language": "Язык", "Sources": "Источники",
    "Not installed in the system": "Не установлен в системе", "Add Flathub": "Подключить Flathub",
    "Update APT lists": "Обновить списки APT", "Run": "Запустить",
    "free of": "свободно из", "Disk space": "Место на диске",
    "Waiting…": "Ожидание…", "Downloading": "Скачивание", "Working": "Выполнение",
    "Done": "Готово", "Failed (code {})": "Ошибка (код {})", "of": "из",
    "Will install or update": "Будет установлено или обновлено",
    "WILL BE REMOVED": "БУДЕТ УДАЛЕНО", "Download": "Скачать",
    "Classic snap: full access to the system.": "Classic-snap: полный доступ к системе.",
    "Wait for the operation to finish.": "Дождитесь завершения операции.",
    "Shown: {} of {}. Use search.": "Показано: {} из {}. Уточните поиск.",
    "All categories": "Все категории", "Games": "Игры", "Graphics": "Графика", "Sound": "Звук",
    "Video": "Видео", "Internet": "Интернет", "Development": "Разработка",
    "Editors": "Редакторы", "Utilities": "Утилиты",
}
CATEGORIES = [("Favorites", "favorite"), ("All categories", None), ("Games", "games"), ("Graphics", "graphics"),
              ("Sound", "sound"), ("Video", "video"), ("Internet", "web"),
              ("Development", "devel"), ("Editors", "editors"), ("Utilities", "utils")]
NAMES = {"apt": "APT", "flatpak": "Flatpak", "snap": "Snap"}
ABOUT = Path(__file__).with_name("about.json")
CONFIG = Path(GLib.get_user_config_dir()) / "aptstore.json"
STATUS_RE = re.compile(r"^(dlstatus|pmstatus|pmerror):(.+?):(\d+(?:\.\d+)?):(.*)$")
GET_RE = re.compile(r"^Get:(\d+) \S+ \S+ \S+ (\S+) \S+ (\S+) \[(.+)\]$")
ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Z0-9]")
FLATPAK_RE = re.compile(r"^\s*([^\d…]+?)\s*(?:(\d+)/(\d+))?…(.*?(\d{1,3})%.*)$")
SPEED_RE = re.compile(r"[\d.,]+\s*(?:bytes|[kKMGT]B)/s")
NOISE_RE = re.compile(r"\d+([.,]\d+)?\s*(%|[kKMG]?B(/s)?|m?s\b)?|[\s█▉▊▋▌▍▎▏#=|/\\.\-]+")


def load_config():
    lang = "ru" if (locale.getlocale()[0] or os.environ.get("LANG", "")).lower().startswith("ru") else "en"
    cfg = {"lang": lang, "apt": True, "flatpak": True, "snap": True, "sounds": True, "animations": True,
           "cart_auto_open": True, "cart_open_start": False, "cart_close_empty": False,
           "cart_close_apply": False, "page_size": 150}
    try:
        data = json.loads(CONFIG.read_text())
        cfg.update({k: v for k, v in data.items() if k in cfg and type(v) is type(cfg[k])})
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    cfg["page_size"] = max(25, min(500, cfg["page_size"]))
    return cfg
