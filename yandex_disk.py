from pathlib import PurePosixPath

import requests


class YandexDisk:
    """Клиент для работы с файлами Яндекс.Диска."""

    API_URL = "https://cloud-api.yandex.net/v1/disk"
    TIMEOUT = 30

    def __init__(self, token, remote_folder):
        """Инициализирует клиент токеном и удалённой папкой."""
        self.token = token
        self.remote_folder = self._normalize_remote_folder(remote_folder)
        self.headers = {"Authorization": "OAuth " + token}

    def _normalize_remote_folder(self, remote_folder):
        """Преобразует имя удалённой папки в формат API."""
        folder = str(remote_folder).strip().strip("/")
        if not folder:
            raise ValueError("Имя папки в облачном хранилище не задано")
        return "/" + folder

    def _request(self, method, url, **kwargs):
        """Выполняет HTTP-запрос и перехватывает сетевые ошибки."""
        try:
            kwargs.setdefault("timeout", self.TIMEOUT)
            kwargs.setdefault("headers", self.headers)
            return method(url, **kwargs)
        except requests.RequestException as error:
            print("Ошибка подключения к облачному хранилищу: " + str(error))
            return None

    def validate_token(self):
        """Проверяет действительность токена доступа."""
        url = self.API_URL + "/"
        response = self._request(requests.get, url)
        if response is None:
            return False
        if response.status_code == 200:
            return True
        print("Неверный токен доступа к облачному хранилищу")
        return False

    def ensure_folder(self):
        """Проверяет удалённую папку и создаёт её при отсутствии."""
        url = self.API_URL + "/resources"
        params = {"path": self.remote_folder}
        response = self._request(requests.get, url, params=params)
        if response is not None and response.status_code == 200:
            return True
        create_response = self._request(
            requests.put,
            url,
            params=params,
        )
        if create_response is not None and create_response.status_code in (201, 409):
            return True
        return False

    def _remote_path(self, path):
        """Формирует полный путь файла в облачном хранилище."""
        filename = PurePosixPath(str(path)).name
        return self.remote_folder + "/" + filename

    def _upload(self, path, overwrite):
        """Загружает локальный файл в удалённую папку."""
        remote_path = self._remote_path(path)
        url = self.API_URL + "/resources/upload"
        params = {"path": remote_path, "overwrite": str(overwrite).lower()}
        response = self._request(requests.get, url, params=params)
        if response is None or response.status_code != 200:
            return False
        upload_url = response.json().get("href")
        if not upload_url:
            return False
        try:
            with open(path, "rb") as source:
                upload_response = requests.put(
                    upload_url,
                    data=source,
                    timeout=self.TIMEOUT,
                )
            return upload_response.status_code in (201, 202)
        except (OSError, requests.RequestException) as error:
            print("Не удалось загрузить файл " + str(path) + ": " + str(error))
            return False

    def load(self, path):
        """Загружает новый файл в облачное хранилище."""
        return self._upload(path, overwrite=False)

    def reload(self, path):
        """Перезаписывает существующий файл в облачном хранилище."""
        return self._upload(path, overwrite=True)

    def delete(self, filename):
        """Удаляет файл из облачного хранилища."""
        remote_path = self._remote_path(filename)
        url = self.API_URL + "/resources"
        params = {"path": remote_path, "permanently": "true"}
        response = self._request(requests.delete, url, params=params)
        if response is None:
            return False
        return response.status_code in (204, 202)

    def get_info(self):
        """Возвращает информацию о файлах в удалённой папке."""
        url = self.API_URL + "/resources"
        params = {
            "path": self.remote_folder,
            "limit": 1000,
            "fields": "_embedded.items.name,_embedded.items.path,"
                      "_embedded.items.type,_embedded.items.size,"
                      "_embedded.items.md5",
        }
        response = self._request(requests.get, url, params=params)
        if response is None or response.status_code != 200:
            return []
        payload = response.json()
        items = payload.get("_embedded", {}).get("items", [])
        files = [item for item in items if item.get("type") == "file"]
        return files
