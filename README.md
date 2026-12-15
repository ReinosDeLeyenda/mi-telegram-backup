# Telegram Auto-Backup (Windows Tray Userbot)

Herramienta ligera para Windows que se ejecuta en segundo plano (bandeja del sistema) y realiza copias de seguridad automáticas hacia Telegram en tiempo real de uno o varios discos/carpetas.

## Características
- **Detección en tiempo real:** Usa `watchdog` para detectar archivos nuevos o modificados al instante.
- **Partición al vuelo sin archivos temporales:** Divide archivos mayores de 2 GB (cuentas normales) o 4 GB (cuentas Premium) leyendo directamente por bloques sin gastar espacio extra en disco.
- **Modo Store (Sin compresión):** Sube fotos, vídeos y audios como documentos originales sin pérdida de calidad ni generación de miniaturas, maximizando la velocidad de subida.
- **Registro ultrarrápido:** Almacena el historial en `SQLite3` para evitar duplicados de forma instantánea.
- **Discreto:** Se ejecuta en la bandeja del sistema (System Tray) de Windows.

---

## Instalación y Configuración

### 1. Requisitos previos
- Python 3.9 o superior instalado en Windows.
- Tus credenciales `api_id` y `api_hash` obtenidas en [my.telegram.org](https://telegram.org).

### 2. Instalar dependencias
```powershell
pip install -r requirements.txt
```

### 3. Configurar credenciales
Copia la plantilla de configuración y edítala con tus datos:
```powershell
Copy-Item config.dist.conf config.conf
```
Abre `config.conf` con el Bloc de notas y rellena tu `api_id`, `api_hash`, teléfono y las rutas en `watch_paths`.

### 4. Primer inicio de sesión
Ejecuta el script una primera vez desde consola para autenticar tu cuenta de Telegram y generar el archivo de sesión:
```powershell
python tg_backup.py
```
Introduce el código enviado a tu Telegram (y tu contraseña 2FA si aplica). Cuando aparezca el icono azul en la bandeja del sistema, haz clic derecho sobre él -> **Salir**.

---

## Compilar a ejecutable (`.exe`) para Windows

Para generar un único archivo ejecutable sin ventana de consola:

```powershell
pyinstaller --onefile --noconsole --name "TelegramBackup" tg_backup.py
```

El ejecutable estará en `dist\TelegramBackup.exe`. Para usarlo, asegúrate de tener en la misma carpeta:
- `TelegramBackup.exe`
- `config.conf`
- `userbot_session.session`

### Arranque automático con Windows
1. Pulsa `Win + R`, escribe `shell:startup` y pulsa Enter.
2. Crea un acceso directo de `TelegramBackup.exe` dentro de esa carpeta.

---

## Cómo unir archivos partidos

Si un archivo grande se dividió en `.part001`, `.part002`, etc., descárgalos en una misma carpeta y únelos desde CMD con:

```cmd
copy /b archivo.ext.part001 + archivo.ext.part002 archivo.ext
```
