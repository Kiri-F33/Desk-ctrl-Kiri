"""Identidade do app: o nome e tudo o que deriva dele, numa constante só.

Trocar `APP_NAME` aqui troca a pasta de
dados, o mutex, o valor da chave Run, o servidor local e os textos visíveis de uma vez.

Os nomes de outros apps ficam em `FOREIGN_APP_NAMES` só para os testes provarem que nada aqui
lê ou grava neles: o BatteryHub original está instalado e em uso.
"""

APP_NAME = "Desk-ctrl"
OLD_APP_NAME = "TrayHub"  # nome provisório anterior: só para trazer os dados e o início automático

DATA_DIR_NAME = APP_NAME  # %APPDATA%\<nome>: config.json, cores, etc.
MUTEX_NAME = rf"Local\{APP_NAME}.Tray"  # uma instância por sessão
RUN_VALUE_NAME = APP_NAME  # valor em HKCU\...\Run (Iniciar com o Windows)
INSTANCE_SERVER_NAME = f"{APP_NAME}_single_instance"  # servidor local: a 2ª instância o chama
APP_USER_MODEL_ID = f"{APP_NAME}.Tray"
TASKBAR_WINDOW_TITLE = f"{APP_NAME}Taskbar"

FOREIGN_APP_NAMES = ("BatteryHub",)
APP_VERSION = "0.2.2"  # a mesma do pyproject.toml
RELEASES_URL = "https://github.com/Kiri-F33/Desk-ctrl-Kiri/releases"
LATEST_RELEASE_URL = f"{RELEASES_URL}/latest"  # redireciona para a página da última versão
