"""Сервис синхронизации локальной папки с облачным хранилищем."""

import configparser
import hashlib
import logging
import os
import sys
import time

from yandex_disk import YandexDisk


SECTION = "Settings"


def read_config(config_path):
    """Читает настройки приложения из файла конфигурации."""
    parser = configparser.ConfigParser()
    loaded = parser.read(config_path)
    if not loaded:
        raise ValueError("Не найден файл config.ini рядом с main.py")
    if not parser.has_section(SECTION):
        raise ValueError("В config.ini отсутствует секция [Settings]")
    return parser[SECTION]


def get_setting(settings, names, default=None):
    """Возвращает первое установленное значение из списка имён параметров."""
    for name in names:
        if settings.get(name) is not None:
            return settings.get(name)
    return default


def parse_settings(settings):
    """Проверяет и преобразует параметры работы приложения."""
    local_folder = get_setting(
        settings,
        ("local_folder", "folder_path", "sync_folder", "local_dir"),
    )
    cloud_folder = get_setting(
        settings,
        ("cloud_folder", "remote_folder", "cloud_dir"),
    )
    token = get_setting(settings, ("token", "access_token"))
    log_file = get_setting(settings, ("log_file", "log_path"))
    sync_period = get_setting(
        settings,
        ("sync_period", "period", "sync_interval", "interval"),
        "60",
    )
    if not local_folder:
        raise ValueError("В config.ini не задан local_folder")
    if not cloud_folder:
        raise ValueError("В config.ini не задан cloud_folder")
    if not token:
        raise ValueError("В config.ini не задан token")
    if not log_file:
        raise ValueError("В config.ini не задан log_file")
    try:
        period = int(sync_period)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Параметр sync_period должен быть целым числом"
        ) from error
    if period <= 0:
        raise ValueError("Параметр sync_period должен быть больше нуля")
    return os.path.abspath(local_folder), cloud_folder, token, period, log_file


def configure_logging(log_file):
    """Настраивает запись событий в файл и консоль."""
    log_directory = os.path.dirname(os.path.abspath(log_file))
    os.makedirs(log_directory, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def calculate_hash(file_path):
    """Возвращает MD5-хеш содержимого файла или None при ошибке чтения."""
    digest = hashlib.md5()
    try:
        with open(file_path, "rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError as error:
        logging.error("Ошибка чтения файла %s: %s", file_path, error)
        return None


def list_local_files(local_folder):
    """Возвращает список файлов непосредственно в отслеживаемой папке."""
    try:
        names = os.listdir(local_folder)
        paths = [os.path.join(local_folder, name) for name in names]
        return [path for path in paths if os.path.isfile(path)]
    except OSError as error:
        logging.error(
            "Ошибка чтения отслеживаемой папки %s: %s",
            local_folder,
            error,
        )
        return []


def build_local_state(local_folder):
    """Создаёт словарь имён локальных файлов и их хешей."""
    file_paths = list_local_files(local_folder)
    state = {}
    for path in file_paths:
        file_hash = calculate_hash(path)
        if file_hash is not None:
            state[os.path.basename(path)] = file_hash
    return state


def remote_info_by_name(remote_files):
    """Индексирует информацию о удалённых файлах по их именам."""
    return {
        item.get("name"): item
        for item in remote_files
        if item.get("name")
    }


def reconcile_initial(local_folder, cloud):
    """Приводит удалённую папку в соответствие с локальной при запуске."""
    local_paths = list_local_files(local_folder)
    remote_files = cloud.get_info()
    remote_by_name = remote_info_by_name(remote_files)
    for path in local_paths:
        filename = os.path.basename(path)
        remote = remote_by_name.get(filename)
        if remote is None:
            result = cloud.load(path)
            log_upload(filename, "загрузка", result)
            continue
        result = cloud.reload(path)
        log_upload(filename, "перезапись", result)
    local_names = {os.path.basename(path) for path in local_paths}
    remote_names = set(remote_by_name)
    for filename in remote_names - local_names:
        result = cloud.delete(filename)
        log_delete(filename, result)


def log_upload(filename, action, result):
    """Записывает результат загрузки или обновления файла в лог."""
    message = "Файл %s: %s в облачное хранилище"
    if result:
        logging.info(message, filename, action)
    else:
        logging.error(message, filename, action)


def log_delete(filename, result):
    """Записывает результат удаления файла в лог."""
    if result:
        logging.info("Удалён файл %s из облачного хранилища", filename)
    else:
        logging.error(
            "Не удалось удалить файл %s из облачного хранилища",
            filename,
        )


def get_changed_names(previous_state, current_state):
    """Возвращает имена файлов, содержимое которых изменилось."""
    common_names = set(previous_state) & set(current_state)
    return {
        name for name in common_names
        if previous_state[name] != current_state[name]
    }


def process_changes(local_folder, previous_state, cloud):
    """Обнаруживает изменения и синхронизирует их с облачным хранилищем."""
    current_state = build_local_state(local_folder)
    added_names = set(current_state) - set(previous_state)
    deleted_names = set(previous_state) - set(current_state)
    for filename in added_names:
        path = os.path.join(local_folder, filename)
        result = cloud.load(path)
        log_upload(filename, "добавление", result)
    for filename in deleted_names:
        result = cloud.delete(filename)
        log_delete(filename, result)
    changed_names = get_changed_names(previous_state, current_state)
    for filename in changed_names:
        path = os.path.join(local_folder, filename)
        result = cloud.reload(path)
        log_upload(filename, "обновление", result)
    return current_state


def run():
    """Запускает проверку настроек и циклическую синхронизацию файлов."""
    base_directory = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(base_directory, "config.ini")
    try:
        settings = read_config(config_path)
        values = parse_settings(settings)
        local_folder, cloud_folder, token, period, log_file = values
    except (configparser.Error, ValueError, OSError) as error:
        print("Ошибка параметров запуска: " + str(error))
        return 1
    if not os.path.isdir(local_folder):
        print("Синхронизируемая папка не найдена: " + local_folder)
        print("Укажите существующий путь в параметре local_folder.")
        return 1
    try:
        configure_logging(log_file)
    except OSError as error:
        print("Не удалось открыть файл лога: " + str(error))
        return 1
    logging.info(
        "Программа запущена. Синхронизируемая папка: %s",
        local_folder,
    )
    cloud = YandexDisk(token, cloud_folder)
    if not cloud.validate_token():
        logging.error("Неверный токен доступа к облачному хранилищу")
        return 1
    if not cloud.ensure_folder():
        logging.error("Не удалось открыть папку в облачному хранилище")
        return 1
    reconcile_initial(local_folder, cloud)
    previous_state = build_local_state(local_folder)
    while True:
        try:
            time.sleep(period)
            previous_state = process_changes(
                local_folder,
                previous_state,
                cloud,
            )
        except KeyboardInterrupt:
            logging.info("Программа остановлена пользователем")
            return 0
        except Exception as error:
            logging.error("Ошибка синхронизации: %s", error)


if __name__ == "__main__":
    sys.exit(run())
