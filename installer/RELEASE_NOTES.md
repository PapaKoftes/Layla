Layla is a private AI companion that runs entirely on your own computer — no account, no cloud, nothing leaves your machine.

*Layla es una compañera de IA privada que funciona completamente en tu propia computadora — sin cuenta, sin nube, nada sale de tu equipo.*

---

## 🇬🇧 English

### Easiest — one-click Windows installer (recommended)

1. Under **Assets** below, download **`Layla-Setup-<version>.exe`** (the `.exe`; the `Layla-agent-….zip` is for in-app updates).
2. **Double-click it.** No Python and no developer tools needed — everything Layla needs (including its own Python) is inside the installer. It installs just for you, so it needs no administrator permission. The installer is not code-signed yet, so Windows SmartScreen may say "Windows protected your PC": click **More info**, then **Run anyway**. To check the download first, compare its SHA256 with `SHA256SUMS.txt`.
3. When it finishes, click **Launch Layla**. She opens in your browser at **http://127.0.0.1:8000**.

The **first time** she starts, Layla downloads a model sized to your computer (about **2–5 GB**, which can take **10–40 minutes**) — that is the only time she needs the internet. After that, Layla runs **100% offline**. To open her again later, use the **Layla** shortcut in your Start Menu.

### Alternative — from source (Windows, macOS, or Linux)

Prefer not to run the installer, or not on Windows? Under **Assets**, download **`Source code (zip)`**, unzip it anywhere, then double-click:

- **`INSTALL.bat`** on Windows, or
- **`Install Layla.command`** on a Mac (`install.sh` on Linux).

It sets everything up and picks a model automatically. When it finishes, Layla opens at **http://127.0.0.1:8000**. To reopen her later, double-click **`START.bat`**. If anything goes wrong, the window **stays open with the error** so you can read it.

---

## 🇪🇸 Español

### Lo más fácil — instalador de Windows con un clic (recomendado)

1. En **Assets** aquí abajo, descarga **`Layla-Setup-<versión>.exe`** (el `.exe`; el `Layla-agent-….zip` es para las actualizaciones desde la app).
2. **Haz doble clic.** No necesitas Python ni herramientas de programación — todo lo que Layla necesita (incluido su propio Python) va dentro del instalador. Se instala solo para ti, así que no necesita permiso de administrador. El instalador aún no está firmado, así que Windows SmartScreen puede decir "Windows protegió tu PC": haz clic en **Más información** y luego en **Ejecutar de todas formas**. Para comprobar la descarga, compara su SHA256 con `SHA256SUMS.txt`.
3. Al terminar, haz clic en **Launch Layla**. Se abre en tu navegador en **http://127.0.0.1:8000**.

La **primera vez** que arranca, Layla descarga un modelo adecuado para tu computadora (unos **2–5 GB**, puede tardar **10–40 minutos**) — es la única vez que necesita internet. Después funciona **100% sin conexión**. Para volver a abrirla, usa el acceso directo **Layla** en el menú Inicio.

### Alternativa — desde el código fuente (Windows, macOS o Linux)

¿Prefieres no usar el instalador, o no estás en Windows? En **Assets**, descarga **`Source code (zip)`**, descomprímelo donde quieras y haz doble clic en:

- **`INSTALL.bat`** en Windows, o
- **`Install Layla.command`** en una Mac (`install.sh` en Linux).

Instala todo y elige un modelo automáticamente. Al terminar, Layla se abre en **http://127.0.0.1:8000**. Para reabrirla luego, haz doble clic en **`START.bat`**. Si algo falla, la ventana **permanece abierta con el error** para que puedas leerlo.

---

**Heads up / Aviso:** Windows SmartScreen or antivirus may warn about a new app — choose *"More info → Run anyway."* · *Windows SmartScreen o el antivirus pueden advertir sobre una app nueva — elige "Más información → Ejecutar de todas formas."*

**Verify the download / Verifica la descarga:** the `SHA256SUMS.txt` asset lists the exact checksum of each file. On Windows: `certutil -hashfile Layla-Setup-<version>.exe SHA256`.

**Full Changelog:** https://github.com/PapaKoftes/Layla/blob/master/CHANGELOG.md
