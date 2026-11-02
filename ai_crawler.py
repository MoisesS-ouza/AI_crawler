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

# CONFIG:
'''Email e senha que serão usados para fazer login no app inventor. O email deve ser o mesmo que você usa para acessar o App Inventor.'''
GMAIL = "<Preencha com seu email aqui>" # Email do Google usado para login no App Inventor.
PASS = "<Preencha com sua senha aqui>" # Senha do Google usada para login no App Inventor.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_ROOT = r"C:\temp\ai_crawler"
os.makedirs(TEMP_ROOT, exist_ok=True)
OUTPUT_DIR = os.path.join(TEMP_ROOT, "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUT_FILE = os.path.join(OUTPUT_DIR, "ai_gallery_data")
DOWNLOADED_IDS_FILE = os.path.join(OUTPUT_DIR, "ai_gallery_data_downloaded.txt")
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
logging.basicConfig(filename=os.path.join(DOWNLOAD_PATH, 'ai_downloads.log'), level=logging.DEBUG, format='%(asctime)s %(message)s', datefmt='%d/%m/%Y %H:%M:%S')
logging.getLogger().addHandler(logging.StreamHandler(sys.stdout)) # Adiciona saída para o console
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'} # User-Agent para simular um navegador
START_PAGE = 3000 # Número da página inicial para o crawler. Altere conforme necessário.
FINISH_PAGE = 6000 # Número da página final para o crawler. Altere conforme necessário.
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
        parsed = urlparse(value) # Descompõe a URL em seus componentes (esquema, domínio, caminho, parâmetros, etc.)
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

def login_with_selenium():
    ''' Abre o Chrome com Selenium, faz login no App Inventor e salva os cookies da sessão em um arquivo JSON. '''
    proc = subprocess.Popen([
        CHROME_EXE,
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
    if os.path.exists(TEMP_PATH+'temp'):
        logging.debug("Removing temp")
        shutil.rmtree(TEMP_PATH+'temp')
    with zipfile.ZipFile(io.BytesIO(content)) as thezip:
        logging.debug("Unzip File: " + file_name + " to " + TEMP_PATH+'temp')
        thezip.extractall(TEMP_PATH+'temp')
    logging.debug("Preparing File: " + TEMP_PATH+file_name+'.zip')
    shutil.make_archive(TEMP_PATH+file_name, 'zip', TEMP_PATH+'temp')
    logging.debug("Renaming File to: " + DOWNLOAD_PATH + file_name + '.aia')
    os.rename(TEMP_PATH+file_name+'.zip', DOWNLOAD_PATH+file_name+'.aia')


def download_files():
    file_ids = []
    seen_ids = set()
    already_downloaded = set()
    downloaded_ids = load_downloaded_ids()

    for filename in os.listdir(DOWNLOAD_PATH):
        if filename.lower().endswith(".aia"):
            already_downloaded.add(os.path.splitext(filename)[0])

    try:
        ids_path = OUT_FILE + "_IDs_only.txt"
        logging.debug("Loading file list from " + ids_path)
        with open(ids_path, "r", encoding="utf-8") as file:
            for linha in file:
                project_id = normalize_project_id(linha)
                if project_id and project_id not in seen_ids and project_id not in downloaded_ids and project_id not in already_downloaded:
                    file_ids.append(project_id)
                    seen_ids.add(project_id)
    except Exception as e:
        logging.error(e)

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
            if response.status_code != 200:
                logging.error("Erro ao baixar %s: %s", file_id, response.status_code)
                continue
            unzip(response.content, file_id)
            mark_project_as_downloaded(file_id)
        except zipfile.BadZipFile:
            try:
                if 'response' in locals() and response.text:
                    if response.text.find(OLD_URL) != -1:
                        old_url = response.text[response.text.find(OLD_URL):len(response.text)]
                    else:
                        old_url = response.text[response.text.find(OLD_URL_HTTP):len(response.text)]
                    response = requests.get(old_url, timeout=30)
                    unzip(response.content, file_id)
                    mark_project_as_downloaded(file_id)
            except Exception as e:
                logging.error(e)
        except Exception as e:
            logging.error(e)
        count += 1
        if count >= NUMBER_FILES_TO_DOWNLOAD:
            break
    logging.debug(">>>>>>>>>>>> ALL DONE! <<<<<<<<<<<<")


if __name__ == "__main__":
    options = {'1': crawler, '2': download_files}
    options[input("Choose your option: (1: crawler; 2: download)\n>")]()

