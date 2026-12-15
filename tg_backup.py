import os
import sys
import time
import math
import sqlite3
import asyncio
import threading
import configparser
from PIL import Image, ImageDraw
import pystray
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from telethon import TelegramClient

# --- RUTAS BASE (Compatible con PyInstaller .exe) ---
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, 'config.conf')
DB_FILE = os.path.join(BASE_DIR, 'backup_history.db')
SESSION_FILE = os.path.join(BASE_DIR, 'userbot_session')

# --- CARGA DE CONFIGURACIÓN ---
config = configparser.ConfigParser()
if not os.path.exists(CONFIG_FILE):
    print(f"ERROR: No se encuentra {CONFIG_FILE}")
    sys.exit(1)

config.read(CONFIG_FILE, encoding='utf-8')
API_ID = int(config['TELEGRAM']['api_id'])
API_HASH = config['TELEGRAM']['api_hash']
PHONE = config['TELEGRAM']['phone']
TARGET_CHAT = config['TELEGRAM']['target_chat']
IS_PREMIUM = config.getboolean('TELEGRAM', 'is_premium')
WATCH_PATHS = [p.strip() for p in config['BACKUP']['watch_paths'].split(',') if p.strip()]
SETTLE_TIME = int(config['BACKUP'].get('settle_time', 5))
MEDIA_STORE_MODE = config.getboolean('BACKUP', 'media_store_mode', fallback=True)

CHUNK_SIZE = (3950 * 1024 * 1024) if IS_PREMIUM else (1950 * 1024 * 1024)

MEDIA_EXTS = {
    '.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.raw', '.cr2', '.nef', '.arw', '.dng',
    '.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.wmv', '.m4v',
    '.mp3', '.flac', '.wav', '.aac', '.ogg', '.m4a'
}

# --- BASE DE DATOS SQLITE3 ---
def init_db():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS uploaded_files (
            filepath TEXT PRIMARY KEY,
            size INTEGER,
            mtime REAL,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    return conn

db_conn = init_db()
db_lock = threading.Lock()

def is_file_uploaded(filepath, size, mtime):
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('SELECT size, mtime FROM uploaded_files WHERE filepath = ?', (filepath,))
        row = cursor.fetchone()
        if row and row[0] == size and math.isclose(row[1], mtime, rel_tol=1e-5):
            return True
    return False

def mark_file_uploaded(filepath, size, mtime):
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO uploaded_files (filepath, size, mtime)
            VALUES (?, ?, ?)
        ''', (filepath, size, mtime))
        db_conn.commit()

# --- LECTOR DE TROZOS AL VUELO ---
class FilePartReader:
    def __init__(self, filepath, offset, length, part_name):
        self.file = open(filepath, 'rb')
        self.offset = offset
        self.length = length
        self.pos = 0
        self.name = part_name
        self.file.seek(offset)

    def read(self, size=-1):
        if self.pos >= self.length:
            return b''
        if size < 0 or self.pos + size > self.length:
            size = self.length - self.pos
        data = self.file.read(size)
        self.pos += len(data)
        return data

    def seek(self, offset, whence=0):
        if whence == 0:
            self.pos = max(0, min(offset, self.length))
        elif whence == 1:
            self.pos = max(0, min(self.pos + offset, self.length))
        elif whence == 2:
            self.pos = max(0, min(self.length + offset, self.length))
        self.file.seek(self.offset + self.pos)
        return self.pos

    def tell(self):
        return self.pos

    def close(self):
        self.file.close()

# --- LÓGICA DEL USERBOT Y COLA DE SUBIDA ---
upload_queue = asyncio.Queue()
loop = asyncio.new_event_loop()
is_running = True

async def upload_worker(client):
    global TARGET_CHAT
    if TARGET_CHAT != 'me':
        try:
            TARGET_CHAT = int(TARGET_CHAT)
        except ValueError:
            pass

    while is_running:
        filepath = await upload_queue.get()
        try:
            if not os.path.exists(filepath) or os.path.isdir(filepath):
                continue

            await asyncio.sleep(SETTLE_TIME)
            if not os.path.exists(filepath):
                continue

            stat = os.stat(filepath)
            file_size = stat.st_size
            mtime = stat.st_mtime

            if file_size == 0 or is_file_uploaded(filepath, file_size, mtime):
                continue

            filename = os.path.basename(filepath)
            ext = os.path.splitext(filename)[1].lower()
            is_media = ext in MEDIA_EXTS

            # En modo store, forzamos documento sin streaming ni generación de thumbnails
            use_force_doc = True if (MEDIA_STORE_MODE or not is_media) else False
            caption_base = f"📁 `{filepath}`"

            if file_size <= CHUNK_SIZE:
                await client.send_file(
                    TARGET_CHAT,
                    filepath,
                    caption=caption_base,
                    force_document=use_force_doc,
                    supports_streaming=False,
                    thumb=None
                )
            else:
                total_parts = math.ceil(file_size / CHUNK_SIZE)
                for part_idx in range(total_parts):
                    offset = part_idx * CHUNK_SIZE
                    length = min(CHUNK_SIZE, file_size - offset)
                    part_name = f"{filename}.part{part_idx + 1:03d}"
                    
                    reader = FilePartReader(filepath, offset, length, part_name)
                    try:
                        await client.send_file(
                            TARGET_CHAT,
                            reader,
                            caption=f"{caption_base}\n🧩 Parte {part_idx + 1}/{total_parts}",
                            force_document=True,
                            supports_streaming=False,
                            thumb=None,
                            file_size=length
                        )
                    finally:
                        reader.close()

            mark_file_uploaded(filepath, file_size, mtime)

        except Exception as e:
            print(f"Error subiendo {filepath}: {e}")
        finally:
            upload_queue.task_done()

def initial_scan():
    for base_path in WATCH_PATHS:
        if not os.path.exists(base_path):
            continue
        for root, _, files in os.walk(base_path):
            for f in files:
                full_path = os.path.join(root, f)
                if f.endswith(('.tmp', '.crdownload', '.part')) or f.startswith('~$'):
                    continue
                loop.call_soon_threadsafe(upload_queue.put_nowait, full_path)

# --- MONITORIZACIÓN EN TIEMPO REAL (WATCHDOG) ---
class BackupEventHandler(FileSystemEventHandler):
    def on_created(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def _enqueue(self, path):
        filename = os.path.basename(path)
        if filename.endswith(('.tmp', '.crdownload', '.part')) or filename.startswith('~$'):
            return
        loop.call_soon_threadsafe(upload_queue.put_nowait, path)

def start_telethon_loop():
    asyncio.set_event_loop(loop)
    client = TelegramClient(SESSION_FILE, API_ID, API_HASH)
    
    async def runner():
        await client.start(phone=PHONE)
        initial_scan()
        await upload_worker(client)

    loop.run_until_complete(runner())

# --- SYSTEM TRAY (BANDEJA DE WINDOWS) ---
def create_tray_icon():
    image = Image.new('RGB', (64, 64), color=(36, 161, 222))
    draw = ImageDraw.Draw(image)
    draw.polygon([(16, 32), (48, 16), (40, 48), (30, 36)], fill=(255, 255, 255))
    return image

def on_quit(icon, item):
    global is_running
    is_running = False
    icon.stop()
    os._exit(0)

def on_rescan(icon, item):
    threading.Thread(target=initial_scan, daemon=True).start()

def main():
    tg_thread = threading.Thread(target=start_telethon_loop, daemon=True)
    tg_thread.start()

    observer = Observer()
    handler = BackupEventHandler()
    for path in WATCH_PATHS:
        if os.path.exists(path):
            observer.schedule(handler, path, recursive=True)
    observer.start()

    menu = pystray.Menu(
        pystray.MenuItem('Telegram Backup (Store Mode)', lambda: None, enabled=False),
        pystray.MenuItem('Forzar re-escaneo ahora', on_rescan),
        pystray.MenuItem('Salir', on_quit)
    )
    icon = pystray.Icon("TGBackup", create_tray_icon(), "Telegram Auto-Backup", menu)
    icon.run()

if __name__ == '__main__':
    main()
