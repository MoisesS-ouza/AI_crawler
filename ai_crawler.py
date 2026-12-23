import requests
import shutil
import os
import io
import re
from urllib.parse import urlparse, parse_qs
from bs4 import BeautifulSoup
import zipfile
import logging
import sys
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
import json
import subprocess
import time

from google.auth.transport.requests import AuthorizedSession, Request
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# CONFIG:
# Credenciais de login do App Inventor não devem ficar no código. Use o login do navegador quando o script pedir.
# Para subir arquivos no Google Drive, o código usa OAuth. Crie um arquivo "google_drive_credentials.json"
# em uma pasta fora do repositório ou defina a variável de ambiente GOOGLE_DRIVE_CREDENTIALS_FILE.
# O programa salva o token em TEMP_ROOT/google_drive_token.json após a primeira autenticação.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_ROOT = r"C:\temp\ai_crawler"
os.makedirs(TEMP_ROOT, exist_ok=True)
OUTPUT_DIR = os.path.join(TEMP_ROOT, "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUT_FILE = os.path.join(OUTPUT_DIR, "ai_gallery_data")
DOWNLOADED_IDS_FILE = os.path.join(OUTPUT_DIR, "ai_gallery_data_downloaded.txt")
FAILED_PROJECTS_FILE = os.path.join(OUTPUT_DIR, "ai_gallery_data_failures.json")
FAILURES_BEFORE_SKIP = 3
PROFILE_PATH = os.path.join(TEMP_ROOT, "chrome_profile")
COOKIES_FILE = os.path.join(TEMP_ROOT, "gallery_cookies.json")
POST_URL = "http://ai2.appinventor.mit.edu/"  # URL para login
DOWNLOAD_URL = "https://gallery.appinventor.mit.edu/aia/" # URL para download dos arquivos .aia do Gallery.
OLD_URL = "https://storage.googleapis.com/mitai2gallery/gallery/apps/" # URL antiga para download dos arquivos .aia do Gallery.
OLD_URL_HTTP = "http://storage.googleapis.com/mitai2gallery/gallery/apps" # URL antiga para download dos arquivos .aia do Gallery via HTTP.
DOWNLOAD_PATH = os.path.join(TEMP_ROOT, "downloads")
os.makedirs(DOWNLOAD_PATH, exist_ok=True)
TEMP_PATH = os.path.join(TEMP_ROOT, "temp")
os.makedirs(TEMP_PATH, exist_ok=True)
GALLERY_URL = "https://gallery.appinventor.mit.edu/time?offset=" # URL para acessar a página da Gallery com offset de páginas.
GOOGLE_DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.file']
GOOGLE_DRIVE_TOKEN_FILE = os.environ.get('GOOGLE_DRIVE_TOKEN_FILE', os.path.join(TEMP_ROOT, 'google_drive_token.json'))
GOOGLE_DRIVE_CREDENTIALS_FILE = os.environ.get('GOOGLE_DRIVE_CREDENTIALS_FILE', r'C:\temp\google_drive_credentials.json')
GOOGLE_DRIVE_FOLDER_NAME = 'Projetos_gallery_app_inventor'
GOOGLE_DRIVE_FOLDER_ID = os.environ.get('GOOGLE_DRIVE_FOLDER_ID', '') # Preencha com o ID de sua pasta do Google Drive

logging.basicConfig(filename=os.path.join(DOWNLOAD_PATH, 'ai_downloads.log'), level=logging.DEBUG, format='%(asctime)s %(message)s', datefmt='%d/%m/%Y %H:%M:%S')
logging.getLogger().addHandler(logging.StreamHandler(sys.stdout)) # Adiciona saída para o console
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'} # User-Agent para simular um navegador
START_PAGE = 66600 # Número da página inicial para o crawler. Altere conforme necessário.
FINISH_PAGE = 69600 # Número da página final para o crawler. Altere conforme necessário.
NUMBER_FILES_TO_DOWNLOAD = 999999 # Número máximo de arquivos a serem baixados. Altere conforme necessário.
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe" # Caminho para o executável do Google Chrome. Altere conforme necessário.
DEBUG_PORT = 9222 # Porta para depuração remota do Chrome.


class ProjectAI:
    def __init__(self, name: str = "", url: str = "", date: str = ""):
        self.name = name
        self.url = url
        self.date = date

def normalize_project_id(raw_value: str) -> str:
    ''' Normaliza o ID do projeto a partir da URL ou do valor bruto fornecido.
    Se o valor começar com "http://" ou "https://", ele tentará extrair o parâmetro "ng" da query string. Caso contrário, ele tentará extrair o parâmetro
    "ng" diretamente do valor bruto. Se não encontrar, retornará o valor bruto sem barras no início ou no final.'''
    value = (raw_value or "").strip()
    if not value:
        return ""

    if value.startswith("http://") or value.startswith("https://"):
        parsed = urlparse(value) # Decompõe a URL em seus componentes (esquema, domínio, caminho, parâmetros, etc.)
        params = parse_qs(parsed.query) # Analisa a query (consulta) da string da URL e retorna um dicionário com os parâmetros e seus valores. A chave terá de ser 'ng' com um código específico (valor).
        if "ng" in params and params["ng"]:
            return params["ng"][0]
        
        match = re.search(r"[?&]ng=([^&]+)", value) # Se não encontrar o parâmetro 'ng' na query string, ele tentará extrair o valor diretamente da URL usando uma expressão regular.
        if match:
            return match.group(1)
        return ""

    match = re.search(r"[?&]ng=([^&]+)", value) # Se o valor não for uma URL, ele tentará extrair o parâmetro 'ng' diretamente do valor bruto usando uma expressão regular.
    if match:
        return match.group(1)

    return value.strip("/") # Se não encontrar o parâmetro 'ng', ele retornará o valor bruto sem barras no início ou no final.


def load_saved_project_ids(file_path: str) -> set[str]:
    '''Lê os IDs já gravados em um arquivo e devolve um conjunto com eles.'''
    saved_ids = set()
    if not os.path.exists(file_path):
        return saved_ids

    with open(file_path, "r", encoding="utf-8") as file:
        for line in file:
            project_id = normalize_project_id(line.strip())
            if project_id:
                saved_ids.add(project_id)
    return saved_ids


def load_downloaded_ids() -> set[str]:
    '''Lê os IDs dos projetos que já foram baixados com sucesso.'''
    return load_saved_project_ids(DOWNLOADED_IDS_FILE)


def mark_project_as_downloaded(project_id: str):
    '''Registra um ID como já baixado para não repetir o download.'''
    if not project_id:
        return

    with open(DOWNLOADED_IDS_FILE, "a+", encoding="utf-8") as file:
        file.write(project_id + "\n")


def load_failed_project_counts() -> dict[str, int]:
    '''Lê o número de falhas consecutivas registrado para cada projeto.'''
    if not os.path.exists(FAILED_PROJECTS_FILE):
        return {}

    with open(FAILED_PROJECTS_FILE, "r", encoding="utf-8") as file:
        failure_counts = json.load(file)

    if not isinstance(failure_counts, dict):
        raise ValueError(f"Formato inválido no arquivo {FAILED_PROJECTS_FILE}.")

    for project_id, count in failure_counts.items():
        if (
            not isinstance(project_id, str)
            or not isinstance(count, int)
            or isinstance(count, bool)
            or count < 1
        ):
            raise ValueError(f"Contagem inválida de falhas no arquivo {FAILED_PROJECTS_FILE}.")
    return failure_counts


def save_failed_project_counts(failure_counts: dict[str, int]):
    temp_file = FAILED_PROJECTS_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(failure_counts, file, ensure_ascii=False, indent=2)
    os.replace(temp_file, FAILED_PROJECTS_FILE)


def record_project_failure(project_id: str, failure_counts: dict[str, int]) -> int:
    failure_count = failure_counts.get(project_id, 0) + 1
    failure_counts[project_id] = failure_count
    save_failed_project_counts(failure_counts)
    return failure_count


def clear_project_failures(project_id: str, failure_counts: dict[str, int]):
    if project_id in failure_counts:
        del failure_counts[project_id]
        save_failed_project_counts(failure_counts)


# Arquivo CSV com dados salvos na pasta OUTPUT_DIR. Ele usa a base OUT_FILE para gerar ai_gallery_data.csv e ai_gallery_data_IDs_only.txt.
def save_to_csv_file(projects: list[ProjectAI]):
    ''' Salva os dados dos projetos em um arquivo CSV e em um arquivo de texto com apenas os IDs dos projetos. Se os diretórios não existirem, eles serão criados. '''
    output_dir = os.path.dirname(OUT_FILE) or "."
    os.makedirs(output_dir, exist_ok=True)

    csv_path = OUT_FILE + ".csv"
    ids_path = OUT_FILE + "_IDs_only.txt"
    existing_ids = load_saved_project_ids(ids_path)
    new_projects = []
    seen_ids = set()

    for project in projects:
        project_id = normalize_project_id(project.url)
        if not project_id:
            continue
        if project_id in existing_ids or project_id in seen_ids:
            continue
        seen_ids.add(project_id)
        new_projects.append((project, project_id))

    if not new_projects:
        return

    with open(csv_path, "a+", encoding="utf-8") as file:
        for project, _ in new_projects:
            file.write(project.url + " ; " + project.name + " ; " + project.date + "\n")

    with open(ids_path, "a+", encoding="utf-8") as file_urls:
        for _, project_id in new_projects:
            file_urls.write(project_id + "\n")


def get_google_drive_credentials_path() -> str:
    '''Busca o arquivo de credenciais OAuth do Google Drive. Não armazena email nem senha no código.'''
    env_path = os.environ.get('GOOGLE_DRIVE_CREDENTIALS_FILE')
    if env_path:
        return env_path

    candidates = [
        GOOGLE_DRIVE_CREDENTIALS_FILE,
        os.path.join(TEMP_ROOT, 'google_drive_credentials.json'),
        os.path.join('C:\\temp', 'google_drive_credentials.json'),
        os.path.join(BASE_DIR, 'google_drive_credentials.json'),
    ]

    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate

    return GOOGLE_DRIVE_CREDENTIALS_FILE


def get_drive_service():
    '''Cria o serviço de acesso ao Google Drive com OAuth. O primeiro acesso abre a página de autorização.'
    O token fica salvo em GOOGLE_DRIVE_TOKEN_FILE para não precisar logar novamente na próxima vez.'''
    creds = None
    if os.path.exists(GOOGLE_DRIVE_TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(GOOGLE_DRIVE_TOKEN_FILE, GOOGLE_DRIVE_SCOPES)
        except ValueError:
            logging.warning('Token do Google Drive inválido; será regenerado.')
            os.remove(GOOGLE_DRIVE_TOKEN_FILE)
            creds = None

    if creds and not creds.valid and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            error_response = next(
                (arg for arg in exc.args if isinstance(arg, dict)),
                {},
            )
            if error_response.get('error') != 'invalid_grant':
                raise
            logging.warning('Token do Google Drive expirado ou revogado; será necessária nova autorização.')
            creds = None

    if not creds or not creds.valid:
        credentials_path = get_google_drive_credentials_path()
        if not os.path.exists(credentials_path):
            raise FileNotFoundError(
                "Arquivo de credenciais do Google Drive não encontrado. "
                "Crie o arquivo google_drive_credentials.json (ou defina GOOGLE_DRIVE_CREDENTIALS_FILE) "
                "com as credenciais OAuth do Google Cloud."
            )
        flow = InstalledAppFlow.from_client_secrets_file(credentials_path, GOOGLE_DRIVE_SCOPES)
        creds = flow.run_local_server(port=0)
        with open(GOOGLE_DRIVE_TOKEN_FILE, 'w', encoding='utf-8') as token_file:
            token_file.write(creds.to_json())

    return AuthorizedSession(creds)


def reauthenticate_google_drive():
    '''Força uma nova autorização OAuth e substitui o token salvo somente após a conclusão do login.'''
    credentials_path = get_google_drive_credentials_path()
    if not os.path.exists(credentials_path):
        raise FileNotFoundError(
            "Arquivo de credenciais do Google Drive não encontrado. "
            "Crie o arquivo google_drive_credentials.json (ou defina GOOGLE_DRIVE_CREDENTIALS_FILE) "
            "com as credenciais OAuth do Google Cloud."
        )

    flow = InstalledAppFlow.from_client_secrets_file(credentials_path, GOOGLE_DRIVE_SCOPES)
    creds = flow.run_local_server(port=0, prompt='consent', access_type='offline')
    token_directory = os.path.dirname(GOOGLE_DRIVE_TOKEN_FILE)
    if token_directory:
        os.makedirs(token_directory, exist_ok=True)
    with open(GOOGLE_DRIVE_TOKEN_FILE, 'w', encoding='utf-8') as token_file:
        token_file.write(creds.to_json())

    logging.info('Autenticação do Google Drive renovada.')
    print('Autenticação do Google Drive concluída.')


def find_or_create_drive_folder(service, folder_name: str):
    '''Procura ou cria a pasta específica no Google Drive. Se houver múltiplas pastas com o mesmo nome, usa a primeira existente e não cria outra.'''
    if GOOGLE_DRIVE_FOLDER_ID:
        return GOOGLE_DRIVE_FOLDER_ID

    query = "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    response = service.get(
        'https://www.googleapis.com/drive/v3/files',
        params={
            'q': query,
            'spaces': 'drive',
            'fields': 'files(id, name, createdTime)',
            'pageSize': 1000,
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    files = response.json().get('files', [])
    target_name = folder_name.casefold()
    matches = []

    for file in files:
        if file.get('name', '').casefold() == target_name:
            matches.append(file)

    if matches:
        matches.sort(key=lambda item: item.get('createdTime', ''))
        return matches[0]['id']

    folder_metadata = {'name': folder_name, 'mimeType': 'application/vnd.google-apps.folder'}
    response = service.post(
        'https://www.googleapis.com/drive/v3/files',
        params={'fields': 'id'},
        json=folder_metadata,
        timeout=(10, 30),
    )
    response.raise_for_status()
    return response.json().get('id')


def upload_aia_to_drive(file_path: str, folder_id: str, service=None):
    '''Faz upload de um arquivo .aia para a pasta do Google Drive e retorna o id do arquivo.'''
    if not os.path.exists(file_path):
        return None

    if service is None:
        service = get_drive_service()
    file_name = os.path.basename(file_path)
    metadata = {'name': file_name, 'parents': [folder_id]}
    file_size = os.path.getsize(file_path)
    response = service.post(
        'https://www.googleapis.com/upload/drive/v3/files',
        params={'uploadType': 'resumable', 'fields': 'id'},
        json=metadata,
        headers={
            'X-Upload-Content-Type': 'application/octet-stream',
            'X-Upload-Content-Length': str(file_size),
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    upload_url = response.headers.get('Location')
    if not upload_url:
        raise RuntimeError('O Google Drive não retornou o endereço da sessão de upload.')

    with open(file_path, 'rb') as file:
        response = service.put(
            upload_url,
            data=file,
            headers={
                'Content-Type': 'application/octet-stream',
                'Content-Length': str(file_size),
            },
            timeout=(10, 120),
        )
    response.raise_for_status()
    if response.status_code not in (200, 201):
        raise RuntimeError(
            f'Upload do arquivo {file_name} não foi concluído (HTTP {response.status_code}).'
        )
    return response.json().get('id')


def upload_downloaded_files_to_drive():
    '''Envia todos os .aia baixados para a pasta do Google Drive e remove os arquivos locais depois do upload.'
    Útil para processar itens já baixados sem precisar baixar novamente.'''
    service = get_drive_service()
    folder_id = find_or_create_drive_folder(service, GOOGLE_DRIVE_FOLDER_NAME)
    total_uploaded = 0

    for filename in sorted(os.listdir(DOWNLOAD_PATH)):
        if not filename.lower().endswith('.aia'):
            continue
        local_file = os.path.join(DOWNLOAD_PATH, filename)
        try:
            uploaded_id = upload_aia_to_drive(local_file, folder_id, service=service)
            if uploaded_id:
                os.remove(local_file)
                total_uploaded += 1
                logging.debug('Arquivo enviado ao Drive e removido do disco local: %s', local_file)
        except Exception as exc:
            logging.error('Erro ao enviar %s para o Google Drive: %s', local_file, exc)

    logging.debug('Arquivos enviados ao Drive: %s', total_uploaded)
    return total_uploaded


def get_chrome_executable() -> str:
    '''Resolve o executável do Chrome/Chromium em locais comuns, permitindo sobrescrita por variável de ambiente.'''
    candidate_paths = [
        os.environ.get('CHROME_EXE'),
        os.environ.get('CHROME_PATH'),
        CHROME_EXE,
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Chromium\Application\chrome.exe",
        r"C:\Program Files (x86)\Chromium\Application\chrome.exe",
    ]

    for candidate in candidate_paths:
        if not candidate:
            continue
        if os.path.exists(candidate):
            return candidate

    return CHROME_EXE


def login_with_selenium():
    ''' Abre o Chrome com Selenium, faz login no App Inventor e salva os cookies da sessão em um arquivo JSON. '''
    chrome_exe = get_chrome_executable()
    if not os.path.exists(chrome_exe):
        raise FileNotFoundError(
            f"Google Chrome/Chromium não encontrado em '{chrome_exe}'. "
            "Instale o Chrome ou defina a variável de ambiente CHROME_EXE/CHROME_PATH."
        )

    proc = subprocess.Popen([
        chrome_exe,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={PROFILE_PATH}",
        "https://ai2.appinventor.mit.edu/",
    ]) # Abre o Chrome com depuração remota e perfil específico para login no App Inventor.
    time.sleep(4)

    opts = Options() # Configurações do Selenium para se conectar ao Chrome já aberto com depuração remota.
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{DEBUG_PORT}") # Especifica o endereço do depurador remoto.
    driver = webdriver.Chrome(options=opts) # Conecta o Selenium ao Chrome já aberto com depuração remota.

    print("Abra o Chrome e acesse o App Inventor.")
    print("Faça login no Google/App Inventor e depois clique no botão de Gallery.")
    print("Quando estiver na página da Gallery, pressione Enter para continuar.")
    input()

    driver.get("https://ai2.appinventor.mit.edu/") # Acessa a página do App Inventor para garantir que a sessão esteja ativa.
    time.sleep(4)

    if "Sign in" in driver.page_source or "log in" in driver.page_source.lower():
        print("Você ainda não está autenticado no App Inventor.")
        print("Faça o login e clique no botão de Gallery antes de continuar.")
        input()
        driver.get("https://ai2.appinventor.mit.edu/") # Acessa novamente a página do App Inventor para garantir que a sessão esteja ativa.
        time.sleep(4)

    driver.get("https://gallery.appinventor.mit.edu/") # Acessa a página da Gallery para garantir que a sessão esteja ativa.
    time.sleep(5)

    if "You are not logged in" in driver.page_source:
        print("A página da Gallery ainda não reconheceu a sessão autenticada.")
        print("Confirme que você clicou em Gallery após entrar no App Inventor e pressione Enter.")
        input()
        driver.get("https://gallery.appinventor.mit.edu/") # Acessa novamente a página da Gallery para garantir que a sessão esteja ativa.
        time.sleep(5)

    if "You are not logged in" in driver.page_source:
        raise RuntimeError("Login não foi reconhecido pela galeria mesmo após abrir o Chrome e autenticar no App Inventor.")

    cookies = driver.get_cookies() # Obtém os cookies da sessão do navegador para salvar em um arquivo JSON.
    with open(COOKIES_FILE, "w") as f:
        json.dump(cookies, f) # Salva os cookies da sessão em um arquivo JSON para uso posterior.
    logging.debug("Cookies salvos: %s", [c["name"] for c in cookies]) # Registra no log os nomes dos cookies salvos para referência futura.
    return driver, proc


def load_cookies(session):
    if not os.path.exists(COOKIES_FILE):
        return False
    with open(COOKIES_FILE) as f:
        for c in json.load(f):
            session.cookies.set(c['name'], c['value'], domain=c.get('domain'), path=c.get('path', '/')) # Carrega os cookies salvos em um arquivo JSON e os adiciona à sessão do requests para manter a autenticação.
    return True


def session_is_valid(session):
    r = session.get("https://gallery.appinventor.mit.edu/featured/") # Faz uma requisição GET para a página de destaque da Gallery para verificar se a sessão ainda é válida.
    logado = "You are not logged in" not in r.text # Verifica se a resposta da página contém a mensagem de não autenticado para determinar se a sessão ainda é válida.
    logging.debug("Logado: %s | cookies enviados: %s", logado, list(session.cookies.get_dict().keys())) # Registra no log se a sessão está logada e quais cookies foram enviados na requisição para referência futura.
    return logado


def crawler():
    driver = None
    proc = None
    saved_ids = load_saved_project_ids(OUT_FILE + "_IDs_only.txt")

    try:
        logging.debug("Abrindo Chrome e autenticando primeiro no App Inventor...")
        driver, proc = login_with_selenium()

        page = START_PAGE
        logging.debug("Starting Crawler ... ")
        while page <= FINISH_PAGE:
            try:
                logging.debug("Crawling Page: " + str(page))
                driver.get(GALLERY_URL + str(page))
                time.sleep(2)
                soup = BeautifulSoup(driver.page_source, 'html.parser')
                print(soup.get_text()[:500])

                projects = []
                links = soup.select('a[href*="ai2.appinventor.mit.edu/?ng="]')
                if not links:
                    links = soup.select('a[href*="?ng="]')

                seen_on_page = set()
                for link in links:
                    href = link.get('href')
                    if not href or "?ng=" not in href:
                        continue
                    project_id = normalize_project_id(href)
                    if not project_id or project_id in saved_ids or project_id in seen_on_page:
                        continue
                    seen_on_page.add(project_id)
                    parent = link.parent
                    card_texts = parent.find_all(class_="card-text") if parent else []
                    date_text = card_texts[0].i.text if card_texts and card_texts[0].find('i') else ""
                    name_text = link.get_text(strip=True) or (parent.h4.get_text(strip=True) if parent and parent.find('h4') else "")
                    if not name_text:
                        continue
                    projects.append(ProjectAI(name=name_text, url=href, date=date_text))

                print(f"Página {page}: {len(projects)} projetos novos encontrados")
                save_to_csv_file(projects)

                for project in projects:
                    project_id = normalize_project_id(project.url)
                    if project_id:
                        saved_ids.add(project_id)
            except Exception as e:
                logging.debug(e)
            page += 10
    finally:
        if driver is not None:
            driver.quit()
        if proc is not None:
            proc.terminate()
 

def unzip(content, file_name):
    temp_dir = os.path.join(TEMP_PATH, 'temp')
    if os.path.exists(temp_dir):
        logging.debug("Removing temp")
        shutil.rmtree(temp_dir)
    os.makedirs(temp_dir, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(content)) as thezip:
        logging.debug("Unzip File: %s to %s", file_name, temp_dir)
        thezip.extractall(temp_dir)
    zip_base = os.path.join(TEMP_PATH, file_name)
    logging.debug("Preparing File: %s.zip", zip_base)
    shutil.make_archive(zip_base, 'zip', temp_dir)
    output_file = os.path.join(DOWNLOAD_PATH, file_name + '.aia')
    logging.debug("Renaming File to: %s", output_file)
    os.rename(zip_base + '.zip', output_file)


def download_files():
    file_ids = []
    seen_ids = set()
    already_downloaded = set()
    downloaded_ids = load_downloaded_ids()
    failure_counts = load_failed_project_counts()
    failed_ids = {
        project_id
        for project_id, failure_count in failure_counts.items()
        if failure_count >= FAILURES_BEFORE_SKIP
    }

    for filename in os.listdir(DOWNLOAD_PATH):
        if filename.lower().endswith(".aia"):
            already_downloaded.add(os.path.splitext(filename)[0])

    try:
        ids_path = OUT_FILE + "_IDs_only.txt"
        logging.debug("Loading file list from " + ids_path)
        with open(ids_path, "r", encoding="utf-8") as file:
            for linha in file:
                project_id = normalize_project_id(linha)
                if (
                    project_id
                    and project_id not in seen_ids
                    and project_id not in downloaded_ids
                    and project_id not in already_downloaded
                    and project_id not in failed_ids
                ):
                    file_ids.append(project_id)
                    seen_ids.add(project_id)
    except Exception as e:
        logging.error(e)

    if failed_ids:
        logging.info(
            "Ignorando %s projeto(s) com %s falhas; remova o ID de %s para tentar novamente.",
            len(failed_ids),
            FAILURES_BEFORE_SKIP,
            FAILED_PROJECTS_FILE,
        )

    drive_service = None
    folder_id = None
    try:
        drive_service = get_drive_service()
        folder_id = find_or_create_drive_folder(drive_service, GOOGLE_DRIVE_FOLDER_NAME)
    except Exception as exc:
        logging.warning('Google Drive indisponível; os .aia ficarão apenas no disco local: %s', exc)

    count = 1
    logging.debug("Downloading Files")
    for file_id in file_ids:
        try:
            if not file_id:
                continue
            download_url = DOWNLOAD_URL + file_id
            logging.debug("------ File number: " + str(count))
            logging.debug(download_url)
            response = requests.get(download_url, timeout=30)
            response.raise_for_status()
            try:
                unzip(response.content, file_id)
            except zipfile.BadZipFile:
                old_url = ""
                if response.text:
                    for marker in (OLD_URL, OLD_URL_HTTP):
                        url_match = re.search(
                            re.escape(marker) + r"[^\s\"'<>]*",
                            response.text,
                        )
                        if url_match:
                            old_url = url_match.group(0)
                            break
                if not old_url:
                    raise RuntimeError("A resposta não contém uma URL antiga de download válida.")

                response = requests.get(old_url, timeout=30)
                response.raise_for_status()
                unzip(response.content, file_id)

            local_file = os.path.join(DOWNLOAD_PATH, file_id + '.aia')
            if not os.path.exists(local_file):
                raise FileNotFoundError(f"O arquivo .aia não foi criado: {local_file}")
        except Exception as e:
            failure_count = record_project_failure(file_id, failure_counts)
            if failure_count >= FAILURES_BEFORE_SKIP:
                logging.error(
                    "Projeto %s falhou %s vezes e será ignorado nas próximas execuções: %s",
                    file_id,
                    failure_count,
                    e,
                )
            else:
                logging.error(
                    "Falha %s/%s ao baixar o projeto %s; será tentado novamente: %s",
                    failure_count,
                    FAILURES_BEFORE_SKIP,
                    file_id,
                    e,
                )
        else:
            clear_project_failures(file_id, failure_counts)
            mark_project_as_downloaded(file_id)
            if drive_service and folder_id and os.path.exists(local_file):
                try:
                    uploaded_id = upload_aia_to_drive(local_file, folder_id, service=drive_service)
                    if uploaded_id:
                        os.remove(local_file)
                        logging.debug('Arquivo enviado para o Drive e removido localmente: %s', local_file)
                except Exception as e:
                    logging.error(
                        'Falha ao enviar %s para o Drive; o arquivo local foi mantido: %s',
                        local_file,
                        e,
                    )
        count += 1
        if count >= NUMBER_FILES_TO_DOWNLOAD:
            break
    logging.debug(">>>>>>>>>>>> ALL DONE! <<<<<<<<<<<<")


if __name__ == "__main__":
    options = {
        '1': crawler,
        '2': download_files,
        '3': upload_downloaded_files_to_drive,
        '4': reauthenticate_google_drive,
    }
    choice = input("Choose your option: (1: crawler; 2: download + upload to Drive; 3: upload local files to Drive; 4: reauthenticate Google Drive)\n>").strip()
    handler = options.get(choice)
    if handler is None:
        print(f"Opção inválida: '{choice}'. Escolha uma das opções: 1, 2, 3 ou 4.")
        raise SystemExit(1)
    handler()

