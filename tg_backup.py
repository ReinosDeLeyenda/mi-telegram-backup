import os
import re
import sys
import time
import math
import string
import shutil
import sqlite3
import asyncio
import threading
import subprocess
import configparser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageDraw
import pystray
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from telethon import TelegramClient

# --- DESVINCULAR CONSOLA AUTOMÁTICAMENTE (WINDOWS / LINUX / MACOS) ---
if not getattr(sys, 'frozen', False) and '--detached' not in sys.argv:
    base_check = os.path.dirname(os.path.abspath(__file__))
    has_session = (
        os.path.exists(os.path.join(base_check, 'userbot_session.session')) or
        os.path.exists(os.path.join(base_check, 'bot_session.session'))
    )
    if has_session:
        if sys.platform == 'win32':
            pythonw = sys.executable.replace('python.exe', 'pythonw.exe')
            if not os.path.exists(pythonw):
                pythonw = 'pythonw'
            subprocess.Popen(
                [pythonw, os.path.abspath(__file__), '--detached'],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                close_fds=True
            )
            sys.exit(0)
        else:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), '--detached'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True
            )
            sys.exit(0)

# --- RUTAS BASE ---
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, 'config.conf')
DB_FILE = os.path.join(BASE_DIR, 'backup_history.db')

# --- ANONIMIZACIÓN Y NORMALIZACIÓN MULTIPLATAFORMA ---
def anonymize_path(path):
    """Convierte ruta de usuario en ~/... usando barras / estándar para compatibilidad Win/Linux/Mac"""
    if not path:
        return path
    norm_path = os.path.normpath(path)
    home_dir = os.path.normpath(os.path.expanduser('~'))
    if norm_path.lower() == home_dir.lower():
        return '~'
    if norm_path.lower().startswith(home_dir.lower() + os.sep):
        rel = norm_path[len(home_dir):].replace('\\', '/')
        return '~' + rel
    return norm_path.replace('\\', '/')

def resolve_path(path):
    """Expande ~/... a la ruta nativa del sistema operativo actual (Windows, Linux o macOS)"""
    if not path:
        return path
    expanded = os.path.expanduser(os.path.expandvars(path))
    return os.path.normpath(expanded)

def get_available_drives():
    """Detecta unidades/volúmenes disponibles en Windows, macOS y Linux"""
    drives = []
    if sys.platform == 'win32':
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                drives.append(drive)
    elif sys.platform == 'darwin':
        if os.path.exists('/Volumes'):
            for vol in os.listdir('/Volumes'):
                drives.append(os.path.join('/Volumes', vol))
    else:
        for base in ['/mnt', '/media']:
            if os.path.exists(base):
                for entry in os.listdir(base):
                    full = os.path.join(base, entry)
                    if os.path.isdir(full):
                        drives.append(full)
        if not drives:
            drives.append(os.path.expanduser('~'))
    return drives

# --- GENERACIÓN Y LECTURA DE MARCA DE AGUA (CAPTION) ---
def build_watermark_caption(anon_path, filename, file_size, mtime, part_idx=None, total_parts=None):
    """Genera el caption con marca de agua única: nombre-de-fichero-unixtime.extension"""
    unix_ts = int(mtime)
    stem, ext = os.path.splitext(filename)
    watermark_tag = f"{stem}-{unix_ts}{ext}"
    lines = [
        f"📁 `{anon_path}`",
        f"🏷️ `{watermark_tag}`",
        f"📏 `{file_size}`",
        f"🕒 `{unix_ts}`"
    ]
    if part_idx is not None and total_parts is not None and total_parts > 1:
        lines.append(f"🧩 Parte {part_idx}/{total_parts}")
    return "\n".join(lines), watermark_tag

def parse_backup_caption(caption):
    """Extrae ruta, marca de agua, tamaño original, unixtime y partes del caption de Telegram"""
    if not caption:
        return None
    path_match = re.search(r'📁\s*`?([^`\n]+)`?', caption)
    if not path_match:
        return None
    anon_path = path_match.group(1).strip()

    tag_match = re.search(r'🏷️\s*`?([^`\n]+)`?', caption)
    watermark_tag = tag_match.group(1).strip() if tag_match else None

    size_match = re.search(r'📏\s*`?(\d+)`?', caption)
    orig_size = int(size_match.group(1)) if size_match else None

    time_match = re.search(r'🕒\s*`?(\d+)`?', caption)
    orig_mtime = int(time_match.group(1)) if time_match else None

    part_match = re.search(r'🧩\s*Parte\s*(\d+)/(\d+)', caption)
    part_num = int(part_match.group(1)) if part_match else 1
    total_parts = int(part_match.group(2)) if part_match else 1

    return {
        'anon_path': anon_path,
        'watermark_tag': watermark_tag,
        'orig_size': orig_size,
        'orig_mtime': orig_mtime,
        'part_num': part_num,
        'total_parts': total_parts
    }

# --- CONFIGURACIÓN GLOBAL ---
config = configparser.ConfigParser()
if not os.path.exists(CONFIG_FILE):
    config['TELEGRAM'] = {
        'mode': 'userbot',
        'api_id': '12345678',
        'api_hash': 'tu_api_hash_aqui',
        'phone': '+34600000000',
        'bot_token': '',
        'target_chat': 'me',
        'is_premium': 'false'
    }
    config['BACKUP'] = {
        'operation_mode': 'backup',
        'watch_paths': '',
        'restore_fallback_dir': '~/TelegramRestore',
        'settle_time': '5',
        'media_store_mode': 'true'
    }
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        config.write(f)

def load_config_values():
    config.read(CONFIG_FILE, encoding='utf-8')
    raw_paths = [p.strip() for p in config['BACKUP'].get('watch_paths', '').split(',') if p.strip()]
    op_mode = config['BACKUP'].get('operation_mode', config['TELEGRAM'].get('operation_mode', 'backup')).strip().lower()
    return {
        'mode': config['TELEGRAM'].get('mode', 'userbot').strip().lower(),
        'operation_mode': op_mode,
        'api_id': int(config['TELEGRAM'].get('api_id', 0)),
        'api_hash': config['TELEGRAM'].get('api_hash', '').strip(),
        'phone': config['TELEGRAM'].get('phone', '').strip(),
        'bot_token': config['TELEGRAM'].get('bot_token', '').strip(),
        'target_chat': config['TELEGRAM'].get('target_chat', 'me').strip(),
        'is_premium': config.getboolean('TELEGRAM', 'is_premium', fallback=False),
        'watch_paths': [anonymize_path(p) for p in raw_paths],
        'restore_fallback_dir': anonymize_path(config['BACKUP'].get('restore_fallback_dir', '~/TelegramRestore')),
        'settle_time': int(config['BACKUP'].get('settle_time', 5)),
        'media_store_mode': config.getboolean('BACKUP', 'media_store_mode', fallback=True)
    }

cfg = load_config_values()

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
        CREATE TABLE IF NOT EXISTS synced_files (
            filepath TEXT PRIMARY KEY,
            watermark_tag TEXT,
            size INTEGER,
            mtime INTEGER,
            direction TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute("PRAGMA table_info(synced_files)")
    cols = [c[1] for c in cursor.fetchall()]
    if 'watermark_tag' not in cols:
        cursor.execute("ALTER TABLE synced_files ADD COLUMN watermark_tag TEXT")
    conn.commit()
    return conn

db_conn = init_db()
db_lock = threading.Lock()

def get_expected_watermark(filepath, mtime):
    filename = os.path.basename(filepath)
    stem, ext = os.path.splitext(filename)
    return f"{stem}-{int(mtime)}{ext}"

def is_file_synced(filepath, size, mtime):
    anon_fp = anonymize_path(filepath)
    expected_tag = get_expected_watermark(filepath, mtime)
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('SELECT size, watermark_tag, mtime FROM synced_files WHERE filepath IN (?, ?)', (anon_fp, filepath))
        row = cursor.fetchone()
        if row:
            db_size, db_tag, db_mtime = row
            if db_size == size and (db_tag == expected_tag or int(db_mtime or 0) == int(mtime)):
                return True
    return False

def mark_file_synced(filepath, size, mtime, watermark_tag=None, direction='upload'):
    anon_fp = anonymize_path(filepath)
    tag = watermark_tag or get_expected_watermark(filepath, mtime)
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO synced_files (filepath, watermark_tag, size, mtime, direction)
            VALUES (?, ?, ?, ?, ?)
        ''', (anon_fp, tag, size, int(mtime), direction))
        db_conn.commit()

# --- RESOLUCIÓN DE CONFLICTOS (RENOMBRADO CON UNIXTIME) ---
def backup_conflict_copy(real_path):
    """Si el archivo local existe y difiere del remoto, lo renombra a nombre.copia-unixtime.ext"""
    if not os.path.exists(real_path):
        return None
    directory = os.path.dirname(real_path)
    filename = os.path.basename(real_path)
    stem, ext = os.path.splitext(filename)
    unix_ts = int(time.time())
    conflict_name = f"{stem}.copia-{unix_ts}{ext}"
    conflict_path = os.path.join(directory, conflict_name)
    
    counter = 1
    while os.path.exists(conflict_path):
        conflict_path = os.path.join(directory, f"{stem}.copia-{unix_ts}_{counter}{ext}")
        counter += 1

    shutil.move(real_path, conflict_path)
    log_msg(f"Conflicto resuelto: local renombrado a {os.path.basename(conflict_path)}")
    return conflict_path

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

# --- VARIABLES GLOBALES DE CONTROL ---
upload_queue = asyncio.Queue()
loop = asyncio.new_event_loop()
is_running = True
observer = None
app_gui = None
tray_icon = None
tg_client = None

def log_msg(text):
    timestamp = time.strftime("%H:%M:%S")
    formatted = f"[{timestamp}] {text}"
    if app_gui:
        app_gui.append_log(formatted)

def get_resolved_target():
    target = cfg['target_chat']
    if target.lower() != 'me':
        try:
            return int(target)
        except ValueError:
            pass
    return target

# --- WORKER DE SUBIDA (MODO BACKUP Y SYNC) ---
async def upload_worker(client):
    while is_running:
        filepath = await upload_queue.get()
        try:
            if cfg['operation_mode'] not in ('backup', 'sync'):
                continue

            real_path = resolve_path(filepath)
            if not os.path.exists(real_path) or os.path.isdir(real_path):
                continue

            await asyncio.sleep(cfg['settle_time'])
            if not os.path.exists(real_path):
                continue

            stat = os.stat(real_path)
            file_size = stat.st_size
            mtime = stat.st_mtime

            if file_size == 0 or is_file_synced(real_path, file_size, mtime):
                continue

            target = get_resolved_target()
            if cfg['mode'] == 'bot' and str(target).lower() == 'me':
                log_msg("ERROR: En modo 'bot' no puedes usar 'me'. Pon el ID del canal en Opciones.")
                continue

            is_eff_premium = cfg['is_premium'] and (cfg['mode'] == 'userbot')
            chunk_size = (3950 * 1024 * 1024) if is_eff_premium else (1950 * 1024 * 1024)

            filename = os.path.basename(real_path)
            ext = os.path.splitext(filename)[1].lower()
            is_media = ext in MEDIA_EXTS
            use_force_doc = True if (cfg['media_store_mode'] or not is_media) else False
            
            anon_path = anonymize_path(real_path)
            caption_single, watermark_tag = build_watermark_caption(anon_path, filename, file_size, mtime)

            log_msg(f"⬆ Subiendo [{watermark_tag}] ({file_size / (1024*1024):.2f} MB)")
            start_time = time.time()

            def make_progress_cb(display_name, offset_bytes, total_file_bytes):
                def _cb(current, total):
                    elapsed = time.time() - start_time
                    total_sent = offset_bytes + current
                    speed_mb = (total_sent / (1024 * 1024)) / elapsed if elapsed > 0.1 else 0.0
                    pct = (total_sent / total_file_bytes) * 100 if total_file_bytes > 0 else 0
                    if app_gui:
                        app_gui.update_progress(f"⬆ {display_name}", pct, total_sent, total_file_bytes, speed_mb)
                return _cb

            if file_size <= chunk_size:
                await client.send_file(
                    target,
                    real_path,
                    caption=caption_single,
                    force_document=use_force_doc,
                    supports_streaming=False,
                    thumb=None,
                    progress_callback=make_progress_cb(watermark_tag, 0, file_size)
                )
            else:
                total_parts = math.ceil(file_size / chunk_size)
                for part_idx in range(total_parts):
                    offset = part_idx * chunk_size
                    length = min(chunk_size, file_size - offset)
                    part_name = f"{filename}.part{part_idx + 1:03d}"
                    caption_part, _ = build_watermark_caption(anon_path, filename, file_size, mtime, part_idx + 1, total_parts)
                    
                    log_msg(f"  -> Parte {part_idx + 1}/{total_parts}: {part_name}")
                    reader = FilePartReader(real_path, offset, length, part_name)
                    try:
                        await client.send_file(
                            target,
                            reader,
                            caption=caption_part,
                            force_document=True,
                            supports_streaming=False,
                            thumb=None,
                            file_size=length,
                            progress_callback=make_progress_cb(f"{watermark_tag} (Parte {part_idx + 1}/{total_parts})", offset, file_size)
                        )
                    finally:
                        reader.close()

            mark_file_synced(real_path, file_size, mtime, watermark_tag, 'upload')
            log_msg(f"✔ Subido con marca: {watermark_tag}")
            if app_gui:
                app_gui.reset_progress()

        except Exception as e:
            log_msg(f"ERROR subiendo {os.path.basename(filepath)}: {e}")
            if app_gui:
                app_gui.reset_progress()
        finally:
            upload_queue.task_done()

# --- ITERADOR UNIVERSAL DE MENSAJES (SOPORTA USERBOT Y BARRIDO SECUENCIAL PARA BOT) ---
async def fetch_channel_messages(client, target):
    """
    - En modo userbot: usa iter_messages directo.
    - En modo bot: sondea el último ID del canal y barre por bloques de 100 IDs (1..N)
      esquivando la restricción getHistory de Telegram para bots.
    """
    if cfg['mode'] == 'userbot':
        async for msg in client.iter_messages(target, reverse=True):
            yield msg
    else:
        log_msg("🤖 Modo Bot: sondeando último ID del canal para barrido secuencial...")
        try:
            probe_msg = await client.send_message(target, "🔍 Sincronizando índice...")
            max_id = probe_msg.id
            await probe_msg.delete()
        except Exception as e:
            log_msg(f"ERROR: El bot necesita permiso para enviar/borrar mensajes en el canal para escanear IDs ({e})")
            return

        log_msg(f"🤖 Barriendo mensajes desde ID 1 hasta {max_id} en lotes de 100...")
        batch_size = 100
        for start_id in range(1, max_id, batch_size):
            if not is_running:
                break
            id_list = list(range(start_id, min(start_id + batch_size, max_id)))
            try:
                messages = await client.get_messages(target, ids=id_list)
                for msg in messages:
                    if msg is not None:
                        yield msg
            except Exception as e:
                log_msg(f"Aviso leyendo lote {start_id}-{start_id+batch_size}: {e}")
            await asyncio.sleep(0.15)  # Pausa preventiva anti-FloodWait

# --- WORKER DE DESCARGA / RESTORE / SYNC USANDO MARCA DE AGUA ---
def map_remote_path_to_local(anon_path):
    """Traduce la ruta guardada en Telegram a una ruta local válida en este SO"""
    if anon_path.startswith('~/') or anon_path == '~':
        return resolve_path(anon_path)
    if re.match(r'^[a-zA-Z]:[/\\]', anon_path):
        drive = anon_path[:2]
        if sys.platform != 'win32' or not os.path.exists(drive + '\\'):
            rel_without_drive = anon_path[3:].lstrip('/\\')
            fallback = resolve_path(cfg['restore_fallback_dir'])
            return os.path.join(fallback, anon_path[0].upper(), os.path.normpath(rel_without_drive))
    return resolve_path(anon_path)

async def run_remote_sync_or_restore(client):
    """Lee las marcas de agua en Telegram (Userbot o Bot) y descarga/sincroniza lo que falte o sea distinto"""
    op_mode = cfg['operation_mode']
    if op_mode not in ('restore', 'sync'):
        return

    target = get_resolved_target()
    if cfg['mode'] == 'bot' and str(target).lower() == 'me':
        log_msg("ERROR: En modo 'bot' debes configurar el ID numérico del canal (-100...).")
        return

    log_msg(f"🔍 Leyendo marcas de agua en Telegram ({op_mode.upper()} | {cfg['mode'].upper()})...")

    latest_remote_versions = {}
    async for msg in fetch_channel_messages(client, target):
        if not msg.document and not msg.photo:
            continue
        parsed = parse_backup_caption(msg.text or msg.message)
        if not parsed:
            continue

        anon_path = parsed['anon_path']
        watermark_tag = parsed['watermark_tag'] or f"legacy_{msg.id}"

        if anon_path not in latest_remote_versions:
            latest_remote_versions[anon_path] = {}

        if watermark_tag not in latest_remote_versions[anon_path]:
            latest_remote_versions[anon_path][watermark_tag] = {
                'watermark_tag': watermark_tag,
                'orig_size': parsed['orig_size'],
                'orig_mtime': parsed['orig_mtime'],
                'total_parts': parsed['total_parts'],
                'msg_date': msg.date.timestamp(),
                'parts': {}
            }
        latest_remote_versions[anon_path][watermark_tag]['parts'][parsed['part_num']] = msg

    downloaded_count = 0
    for anon_path, versions_dict in latest_remote_versions.items():
        if not is_running:
            break

        latest_ver = max(versions_dict.values(), key=lambda v: v['orig_mtime'] or v['msg_date'])
        total_parts = latest_ver['total_parts']
        watermark_tag = latest_ver['watermark_tag']

        if len(latest_ver['parts']) < total_parts:
            log_msg(f"⚠ Versión incompleta en Telegram ({len(latest_ver['parts'])}/{total_parts}): {watermark_tag}")
            continue

        local_target = map_remote_path_to_local(anon_path)
        remote_total_size = latest_ver['orig_size'] or sum(m.file.size for m in latest_ver['parts'].values() if m.file)
        remote_mtime = latest_ver['orig_mtime'] or int(latest_ver['msg_date'])

        if os.path.exists(local_target):
            local_stat = os.stat(local_target)
            local_tag = get_expected_watermark(local_target, local_stat.st_mtime)

            if (is_file_synced(local_target, local_stat.st_size, local_stat.st_mtime) or
                (local_tag == watermark_tag and local_stat.st_size == remote_total_size) or
                (local_stat.st_size == remote_total_size and abs(int(local_stat.st_mtime) - remote_mtime) <= 2)):
                mark_file_synced(local_target, local_stat.st_size, local_stat.st_mtime, watermark_tag, 'verified')
                continue
            else:
                backup_conflict_copy(local_target)

        os.makedirs(os.path.dirname(local_target), exist_ok=True)
        filename = os.path.basename(local_target)
        log_msg(f"⬇ Bajando [{watermark_tag}] -> {local_target}")

        start_time = time.time()
        accumulated_bytes = 0

        try:
            if total_parts == 1:
                msg = latest_ver['parts'][1]
                tmp_download = local_target + ".tgdownloading"

                def dl_cb(current, total):
                    elapsed = time.time() - start_time
                    speed_mb = (current / (1024 * 1024)) / elapsed if elapsed > 0.1 else 0.0
                    pct = (current / total) * 100 if total > 0 else 0
                    if app_gui:
                        app_gui.update_progress(f"⬇ {watermark_tag}", pct, current, total, speed_mb)

                await client.download_media(msg, file=tmp_download, progress_callback=dl_cb)
                if os.path.exists(local_target):
                    backup_conflict_copy(local_target)
                os.replace(tmp_download, local_target)
            else:
                tmp_assembled = local_target + ".tgdownloading"
                with open(tmp_assembled, 'wb') as outfile:
                    for p_idx in range(1, total_parts + 1):
                        msg = latest_ver['parts'][p_idx]
                        part_tmp = f"{local_target}.part{p_idx:03d}.tmp"

                        def part_dl_cb(current, total, offset=accumulated_bytes):
                            elapsed = time.time() - start_time
                            tot_now = offset + current
                            speed_mb = (tot_now / (1024 * 1024)) / elapsed if elapsed > 0.1 else 0.0
                            pct = (tot_now / remote_total_size) * 100 if remote_total_size > 0 else 0
                            if app_gui:
                                app_gui.update_progress(f"⬇ {watermark_tag} (Parte {p_idx}/{total_parts})", pct, tot_now, remote_total_size, speed_mb)

                        await client.download_media(msg, file=part_tmp, progress_callback=part_dl_cb)
                        accumulated_bytes += os.path.getsize(part_tmp)
                        with open(part_tmp, 'rb') as pf:
                            shutil.copyfileobj(pf, outfile)
                        os.remove(part_tmp)

                if os.path.exists(local_target):
                    backup_conflict_copy(local_target)
                os.replace(tmp_assembled, local_target)

            if latest_ver['orig_mtime']:
                os.utime(local_target, (latest_ver['orig_mtime'], latest_ver['orig_mtime']))

            new_stat = os.stat(local_target)
            mark_file_synced(local_target, new_stat.st_size, new_stat.st_mtime, watermark_tag, 'download')
            downloaded_count += 1
            log_msg(f"✔ Bajado con marca: {watermark_tag}")
            if app_gui:
                app_gui.reset_progress()

        except Exception as e:
            log_msg(f"ERROR bajando {filename}: {e}")
            if app_gui:
                app_gui.reset_progress()

    log_msg(f"Sincronización/Restauración remota finalizada. Archivos bajados: {downloaded_count}")

# --- ESCANEO LOCAL ---
def initial_scan():
    op_mode = cfg['operation_mode']
    if op_mode in ('restore', 'sync'):
        loop.call_soon_threadsafe(lambda: asyncio.create_task(run_remote_sync_or_restore(tg_client)))

    if op_mode in ('backup', 'sync'):
        log_msg("Iniciando escaneo local de carpetas y discos...")
        count = 0
        for anon_base in cfg['watch_paths']:
            real_base = resolve_path(anon_base)
            if not os.path.exists(real_base):
                log_msg(f"Aviso: La ruta no existe -> {anon_base}")
                continue
            for root, dirs, files in os.walk(real_base):
                dirs[:] = [d for d in dirs if d.lower() not in {'$recycle.bin', 'system volume information', 'windows', 'program files', 'program files (x86)'}]
                for f in files:
                    full_path = os.path.join(root, f)
                    if f.endswith(('.tmp', '.crdownload', '.part', '.tgdownloading')) or f.startswith('~$'):
                        continue
                    loop.call_soon_threadsafe(upload_queue.put_nowait, full_path)
                    count += 1
        log_msg(f"Escaneo local finalizado. Archivos verificados en cola: {count}")

# --- MONITORIZACIÓN EN TIEMPO REAL (WATCHDOG) ---
class BackupEventHandler(FileSystemEventHandler):
    def on_created(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def _enqueue(self, path):
        if cfg['operation_mode'] not in ('backup', 'sync'):
            return
        lower_path = path.lower()
        if '$recycle.bin' in lower_path or 'system volume information' in lower_path:
            return
        filename = os.path.basename(path)
        if filename.endswith(('.tmp', '.crdownload', '.part', '.tgdownloading')) or filename.startswith('~$'):
            return
        loop.call_soon_threadsafe(upload_queue.put_nowait, path)

def restart_watchdog():
    global observer
    if observer:
        observer.stop()
        observer.join()
    observer = Observer()
    handler = BackupEventHandler()
    for anon_path in cfg['watch_paths']:
        real_path = resolve_path(anon_path)
        if os.path.exists(real_path):
            observer.schedule(handler, real_path, recursive=True)
    observer.start()
    log_msg("Monitorización en tiempo real actualizada.")

def start_telethon_loop():
    global tg_client
    asyncio.set_event_loop(loop)
    session_name = 'bot_session' if cfg['mode'] == 'bot' else 'userbot_session'
    session_path = os.path.join(BASE_DIR, session_name)
    tg_client = TelegramClient(session_path, cfg['api_id'], cfg['api_hash'])
    
    async def runner():
        try:
            if cfg['mode'] == 'bot':
                if not cfg['bot_token']:
                    log_msg("ERROR: Modo 'bot' seleccionado pero falta el Bot Token en Opciones.")
                    return
                await tg_client.start(bot_token=cfg['bot_token'])
                log_msg("Conectado como BOT convencional correctamente.")
            else:
                await tg_client.start(phone=cfg['phone'])
                log_msg("Conectado como USERBOT correctamente.")

            initial_scan()
            await upload_worker(tg_client)
        except Exception as e:
            log_msg(f"Error crítico de conexión Telegram ({cfg['mode']}): {e}")

    loop.run_until_complete(runner())

# --- INTERFAZ GRÁFICA (TKINTER) ---
class BackupGUI:
    def __init__(self, root):
        self.root = root
        self.update_window_title()
        self.root.geometry("690x540")
        self.root.minsize(580, 450)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        style = ttk.Style()
        style.theme_use('clam')

        top_frame = ttk.LabelFrame(root, text=" Discos / Carpetas Monitorizadas ", padding=10)
        top_frame.pack(fill="x", padx=12, pady=(10, 5))

        self.paths_listbox = tk.Listbox(top_frame, height=5, font=("Segoe UI", 9), bg="#f9f9f9", relief="flat", borderwidth=1)
        self.paths_listbox.pack(side="left", fill="both", expand=True)

        scrollbar_paths = ttk.Scrollbar(top_frame, orient="vertical", command=self.paths_listbox.yview)
        scrollbar_paths.pack(side="right", fill="y")
        self.paths_listbox.config(yscrollcommand=scrollbar_paths.set)

        btn_frame = ttk.Frame(root, padding=(12, 5))
        btn_frame.pack(fill="x")

        self.btn_options = ttk.Button(btn_frame, text="⚙ Opciones y Modos", command=self.open_options)
        self.btn_options.pack(side="left", padx=(0, 8))

        self.btn_rescan = ttk.Button(btn_frame, text="🔄 Ejecutar / Sincronizar Ahora", command=lambda: threading.Thread(target=initial_scan, daemon=True).start())
        self.btn_rescan.pack(side="left", padx=(0, 8))

        self.btn_hide = ttk.Button(btn_frame, text="🗕 Minimizar al Tray", command=self.hide_window)
        self.btn_hide.pack(side="right")

        prog_frame = ttk.LabelFrame(root, text=" Transferencia Actual ", padding=10)
        prog_frame.pack(fill="x", padx=12, pady=5)

        prog_info_row = ttk.Frame(prog_frame)
        prog_info_row.pack(fill="x", pady=(0, 4))

        self.prog_file_var = tk.StringVar(value="En espera...")
        ttk.Label(prog_info_row, textvariable=self.prog_file_var, font=("Segoe UI", 9, "bold")).pack(side="left")

        self.prog_speed_var = tk.StringVar(value="0.00 MB/s")
        ttk.Label(prog_info_row, textvariable=self.prog_speed_var, font=("Consolas", 9, "bold"), foreground="#0078d7").pack(side="right")

        self.progress_bar = ttk.Progressbar(prog_frame, orient="horizontal", mode="determinate", maximum=100)
        self.progress_bar.pack(fill="x")

        self.prog_detail_var = tk.StringVar(value="0.00 MB / 0.00 MB (0.0%)")
        ttk.Label(prog_frame, textvariable=self.prog_detail_var, font=("Segoe UI", 8), foreground="#555555").pack(anchor="e", pady=(2, 0))

        log_frame = ttk.LabelFrame(root, text=" Registro de Actividad ", padding=10)
        log_frame.pack(fill="both", expand=True, padx=12, pady=(5, 12))

        self.log_text = tk.Text(log_frame, state="disabled", font=("Consolas", 8), bg="#1e1e1e", fg="#d4d4d4", wrap="word")
        self.log_text.pack(side="left", fill="both", expand=True)

        scrollbar_log = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        scrollbar_log.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=scrollbar_log.set)

        self.refresh_paths_list()

    def update_window_title(self):
        op_names = {'backup': 'BACKUP (Solo Subida)', 'restore': 'RESTORE (Solo Bajada)', 'sync': 'SINCRONIZACIÓN (Bidireccional)'}
        op_label = op_names.get(cfg['operation_mode'], cfg['operation_mode'].upper())
        self.root.title(f"Telegram Auto-Backup | {op_label} [{cfg['mode'].upper()}]")

    def update_progress(self, filename, pct, sent_bytes, total_bytes, speed_mb):
        def _upd():
            short_name = filename if len(filename) <= 50 else filename[:47] + "..."
            self.prog_file_var.set(short_name)
            self.prog_speed_var.set(f"{speed_mb:.2f} MB/s")
            self.progress_bar['value'] = pct
            sent_mb = sent_bytes / (1024 * 1024)
            tot_mb = total_bytes / (1024 * 1024)
            self.prog_detail_var.set(f"{sent_mb:.2f} MB / {tot_mb:.2f} MB ({pct:.1f}%)")
        self.root.after(0, _upd)

    def reset_progress(self):
        def _rst():
            self.prog_file_var.set("En espera...")
            self.prog_speed_var.set("0.00 MB/s")
            self.progress_bar['value'] = 0
            self.prog_detail_var.set("0.00 MB / 0.00 MB (0.0%)")
        self.root.after(0, _rst)

    def refresh_paths_list(self):
        self.paths_listbox.delete(0, tk.END)
        if not cfg['watch_paths']:
            self.paths_listbox.insert(tk.END, "  (No hay carpetas ni discos configurados. Pulsa 'Opciones y Modos' para añadir)")
        else:
            for p in cfg['watch_paths']:
                real_p = resolve_path(p)
                status = "✔" if os.path.exists(real_p) else "❌ (No encontrada)"
                self.paths_listbox.insert(tk.END, f"  {status}  {p}")

    def append_log(self, msg):
        def _insert():
            self.log_text.config(state="normal")
            self.log_text.insert(tk.END, msg + "\n")
            self.log_text.see(tk.END)
            self.log_text.config(state="disabled")
        self.root.after(0, _insert)

    def hide_window(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def open_options(self):
        OptionsWindow(self.root, self)

# --- DIÁLOGO SELECTOR DE DISCOS COMPLETOS ---
class DriveSelectorDialog(tk.Toplevel):
    def __init__(self, parent, callback):
        super().__init__(parent)
        self.callback = callback
        self.title("Seleccionar Unidad / Volumen")
        self.geometry("340x250")
        self.resizable(False, False)
        self.grab_set()

        ttk.Label(self, text="Unidades detectadas en el sistema:", font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=12, pady=(10, 5))

        self.drive_listbox = tk.Listbox(self, font=("Segoe UI", 10), height=7)
        self.drive_listbox.pack(fill="both", expand=True, padx=12, pady=5)

        for d in get_available_drives():
            label = f"💾  {d}"
            if d.upper() == "C:\\":
                label += "  (Sistema - No recomendado)"
            self.drive_listbox.insert(tk.END, label)

        btn_row = ttk.Frame(self, padding=(12, 8))
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Añadir Disco", command=self.confirm).pack(side="right", padx=(5, 0))
        ttk.Button(btn_row, text="Cancelar", command=self.destroy).pack(side="right")

    def confirm(self):
        sel = self.drive_listbox.curselection()
        if not sel:
            return
        text = self.drive_listbox.get(sel[0])
        drive_path = text.replace("💾  ", "").split("  (Sistema")[0].strip()
        if drive_path.upper() == "C:\\":
            ans = messagebox.askyesno(
                "Advertencia de Sistema",
                "Has seleccionado el disco C:\\ completo. Windows modifica miles de archivos temporales por segundo.\n\n¿Seguro que quieres añadir C:\\ entero?",
                parent=self
            )
            if not ans:
                return
        self.callback(drive_path)
        self.destroy()

# --- VENTANA DE OPCIONES ---
class OptionsWindow(tk.Toplevel):
    def __init__(self, parent, main_gui):
        super().__init__(parent)
        self.main_gui = main_gui
        self.title("Opciones de Telegram Auto-Backup")
        self.geometry("580x550")
        self.resizable(False, False)
        self.grab_set()

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        tab_backup = ttk.Frame(notebook, padding=10)
        notebook.add(tab_backup, text="Modo y Carpetas")

        mode_box = ttk.LabelFrame(tab_backup, text=" Modo de Operación ", padding=8)
        mode_box.pack(fill="x", pady=(0, 8))

        self.op_mode_var = tk.StringVar(value=cfg['operation_mode'])
        ttk.Radiobutton(mode_box, text="Backup (Solo sube archivos nuevos/modificados a Telegram)", variable=self.op_mode_var, value="backup").pack(anchor="w")
        ttk.Radiobutton(mode_box, text="Restore (Solo descarga archivos desde Telegram a este PC)", variable=self.op_mode_var, value="restore").pack(anchor="w")
        ttk.Radiobutton(mode_box, text="Sincronización (Sube y baja; nunca borra, renombra conflictos .copia-unixtime)", variable=self.op_mode_var, value="sync").pack(anchor="w")

        ttk.Label(tab_backup, text="Rutas vigiladas (carpeta personal anonimizada como ~):", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        
        list_frame = ttk.Frame(tab_backup)
        list_frame.pack(fill="both", expand=True, pady=5)

        self.opt_listbox = tk.Listbox(list_frame, height=5, font=("Segoe UI", 9))
        self.opt_listbox.pack(side="left", fill="both", expand=True)
        for p in cfg['watch_paths']:
            self.opt_listbox.insert(tk.END, anonymize_path(p))

        btn_col = ttk.Frame(list_frame)
        btn_col.pack(side="right", fill="y", padx=(5, 0))
        ttk.Button(btn_col, text="💾 + Añadir Disco", command=self.open_drive_picker).pack(fill="x", pady=(0, 4))
        ttk.Button(btn_col, text="📁 + Añadir Carpeta", command=self.add_folder).pack(fill="x", pady=(0, 4))
        ttk.Button(btn_col, text="🗑 - Quitar", command=self.remove_folder).pack(fill="x")

        settings_grid = ttk.Frame(tab_backup)
        settings_grid.pack(fill="x", pady=5)

        ttk.Label(settings_grid, text="Carpeta alternativa Restore (si unidad no existe):").grid(row=0, column=0, sticky="w", pady=3)
        self.fallback_var = tk.StringVar(value=cfg['restore_fallback_dir'])
        ttk.Entry(settings_grid, textvariable=self.fallback_var, width=28).grid(row=0, column=1, sticky="w", padx=8)

        ttk.Label(settings_grid, text="Espera tras detectar archivo (seg):").grid(row=1, column=0, sticky="w", pady=3)
        self.settle_var = tk.StringVar(value=str(cfg['settle_time']))
        ttk.Entry(settings_grid, textvariable=self.settle_var, width=10).grid(row=1, column=1, sticky="w", padx=8)

        self.store_var = tk.BooleanVar(value=cfg['media_store_mode'])
        ttk.Checkbutton(settings_grid, text="Modo Store (subir multimedia original sin compresión)", variable=self.store_var).grid(row=2, column=0, columnspan=2, sticky="w", pady=2)

        self.premium_var = tk.BooleanVar(value=cfg['is_premium'])
        ttk.Checkbutton(settings_grid, text="Cuenta Telegram Premium (límite 4 GB en modo Userbot)", variable=self.premium_var).grid(row=3, column=0, columnspan=2, sticky="w", pady=2)

        tab_tg = ttk.Frame(notebook, padding=15)
        notebook.add(tab_tg, text="Cuenta Telegram")

        ttk.Label(tab_tg, text="Tipo de Cliente:", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", pady=6)
        self.mode_var = tk.StringVar(value=cfg['mode'])
        mode_combo = ttk.Combobox(tab_tg, textvariable=self.mode_var, values=["userbot", "bot"], state="readonly", width=32)
        mode_combo.grid(row=0, column=1, sticky="w", padx=10)
        mode_combo.bind("<<ComboboxSelected>>", self.on_mode_change)

        ttk.Label(tab_tg, text="API ID:").grid(row=1, column=0, sticky="w", pady=6)
        self.api_id_var = tk.StringVar(value=str(cfg['api_id']))
        ttk.Entry(tab_tg, textvariable=self.api_id_var, width=35).grid(row=1, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="API Hash:").grid(row=2, column=0, sticky="w", pady=6)
        self.api_hash_var = tk.StringVar(value=cfg['api_hash'])
        ttk.Entry(tab_tg, textvariable=self.api_hash_var, width=35).grid(row=2, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="Teléfono (Solo Userbot):").grid(row=3, column=0, sticky="w", pady=6)
        self.phone_var = tk.StringVar(value=cfg['phone'])
        self.phone_entry = ttk.Entry(tab_tg, textvariable=self.phone_var, width=35)
        self.phone_entry.grid(row=3, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="Bot Token (Solo Bot):").grid(row=4, column=0, sticky="w", pady=6)
        self.token_var = tk.StringVar(value=cfg['bot_token'])
        self.token_entry = ttk.Entry(tab_tg, textvariable=self.token_var, width=35)
        self.token_entry.grid(row=4, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="Chat Destino ('me' o ID canal):").grid(row=5, column=0, sticky="w", pady=6)
        self.target_var = tk.StringVar(value=str(cfg['target_chat']))
        ttk.Entry(tab_tg, textvariable=self.target_var, width=35).grid(row=5, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="* En modo 'bot', el bot debe ser admin del canal con permiso para publicar y borrar mensajes.\n* Si cambias de tipo de cliente o credenciales, reinicia la aplicación.", foreground="#666666", font=("Segoe UI", 8)).grid(row=6, column=0, columnspan=2, sticky="w", pady=12)

        self.on_mode_change()

        bottom_frame = ttk.Frame(self, padding=(10, 0, 10, 10))
        bottom_frame.pack(fill="x")
        ttk.Button(bottom_frame, text="Guardar y Aplicar", command=self.save_settings).pack(side="right", padx=(5, 0))
        ttk.Button(bottom_frame, text="Cancelar", command=self.destroy).pack(side="right")

    def on_mode_change(self, event=None):
        if self.mode_var.get() == "bot":
            self.phone_entry.config(state="disabled")
            self.token_entry.config(state="normal")
        else:
            self.phone_entry.config(state="normal")
            self.token_entry.config(state="disabled")

    def open_drive_picker(self):
        def _on_drive_selected(drive_path):
            existing = self.opt_listbox.get(0, tk.END)
            if drive_path not in existing:
                self.opt_listbox.insert(tk.END, drive_path)
        DriveSelectorDialog(self, _on_drive_selected)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Selecciona carpeta")
        if folder:
            anon_folder = anonymize_path(folder)
            existing = self.opt_listbox.get(0, tk.END)
            if anon_folder not in existing:
                self.opt_listbox.insert(tk.END, anon_folder)

    def remove_folder(self):
        sel = self.opt_listbox.curselection()
        if sel:
            self.opt_listbox.delete(sel[0])

    def save_settings(self):
        global cfg
        try:
            settle = int(self.settle_var.get())
            api_id = int(self.api_id_var.get())
        except ValueError:
            messagebox.showerror("Error", "API ID y Tiempo de espera deben ser números enteros.", parent=self)
            return

        selected_mode = self.mode_var.get().strip().lower()
        selected_op = self.op_mode_var.get().strip().lower()
        target_val = self.target_var.get().strip()

        if selected_mode == "bot" and target_val.lower() == "me":
            messagebox.showwarning("Destino inválido para Bot", "Un bot no puede usar 'me'. Introduce el ID numérico de tu canal o grupo (-100...).", parent=self)
            return

        paths = [anonymize_path(p) for p in self.opt_listbox.get(0, tk.END)]
        
        config['TELEGRAM']['mode'] = selected_mode
        config['TELEGRAM']['api_id'] = str(api_id)
        config['TELEGRAM']['api_hash'] = self.api_hash_var.get().strip()
        config['TELEGRAM']['phone'] = self.phone_var.get().strip()
        config['TELEGRAM']['bot_token'] = self.token_var.get().strip()
        config['TELEGRAM']['target_chat'] = target_val
        config['TELEGRAM']['is_premium'] = str(self.premium_var.get()).lower()

        config['BACKUP']['operation_mode'] = selected_op
        config['BACKUP']['watch_paths'] = ', '.join(paths)
        config['BACKUP']['restore_fallback_dir'] = anonymize_path(self.fallback_var.get().strip())
        config['BACKUP']['settle_time'] = str(settle)
        config['BACKUP']['media_store_mode'] = str(self.store_var.get()).lower()

        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)

        cfg = load_config_values()
        self.main_gui.update_window_title()
        self.main_gui.refresh_paths_list()
        restart_watchdog()
        log_msg(f"Configuración aplicada. Modo activo: {selected_op.upper()}")
        threading.Thread(target=initial_scan, daemon=True).start()
        self.destroy()

# --- SYSTEM TRAY ---
def create_tray_icon():
    image = Image.new('RGBA', (64, 64), color=(36, 161, 222, 255))
    draw = ImageDraw.Draw(image)
    draw.polygon([(14, 32), (50, 14), (42, 50), (30, 36)], fill=(255, 255, 255, 255))
    return image

def setup_tray():
    global tray_icon
    def on_open(icon, item):
        if app_gui:
            app_gui.root.after(0, app_gui.show_window)

    def on_rescan(icon, item):
        threading.Thread(target=initial_scan, daemon=True).start()

    def on_quit(icon, item):
        global is_running
        is_running = False
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem('Abrir Panel', on_open, default=True),
        pystray.MenuItem('Sincronizar / Escanear ahora', on_rescan),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Salir', on_quit)
    )
    tray_icon = pystray.Icon("TGBackup", create_tray_icon(), "Telegram Auto-Backup", menu)
    tray_icon.run_detached()

def main():
    global app_gui
    root = tk.Tk()
    app_gui = BackupGUI(root)

    setup_tray()

    tg_thread = threading.Thread(target=start_telethon_loop, daemon=True)
    tg_thread.start()

    restart_watchdog()

    root.mainloop()

if __name__ == '__main__':
    main()
