# OptiCraft Heritage 1.2.5 — Constructor legal de `assets.pak`

Reconstruye los `.pak` de **OptiCraft Heritage** (build PS2 105.0 USB, juego
base Minecraft **1.2.5**) descargando los assets oficiales **directamente
desde la API de Mojang** y sumándoles **solo la diferencia propia** de
OptiCraft Heritage, que es lo único que vive en este repositorio.

> **Ningún archivo de Mojang/Microsoft está en este repo.** Ni el
> `client.jar`, ni texturas, ni sonidos: todo eso lo baja el script en
> tiempo de ejecución desde los endpoints oficiales, verificando el SHA-1
> que declara Mojang — igual que hace el launcher oficial. Para usar los
> `.pak` resultantes hace falta una copia legítima de Minecraft (EULA de
> Mojang/Microsoft).

| `.pak` | Entradas | Origen |
|---|---|---|
| `assets.pak` | 812 | 703 reproducidos desde Mojang + 109 exclusivos de `diff/` |
| `newfeatures.pak` | 23 | 100 % `diff/` (bloques/items/armaduras/señales nuevos) |
| `proto.pak` | 27 | 100 % `diff/` (formatos de mundo `.ocproto`) |

`assets.pak` es el **único obligatorio**; los otros dos son opcionales.

## Cómo funciona

```
API de Mojang                                              diff/ (este repo)
─────────────────                                          ─────────────────
version_manifest_v2.json
 └─ 1.2.5.json ─┬─ client.jar (SHA-1) ── texturas/textos ─┐
                └─ índice pre-1.6 ── .ogg/.mus ──> .adp/.pcm ─┤
                                                              ├─► MCPK (.pak)
                              solo OptiCraft: skins, menú, ──┘
                              tutorial, irx/, legacy, botones,
                              panoramas, newfeatures, proto
```

1. **Mojang (oficial, verificado por SHA-1)**
   - `client.jar` 1.2.5 → `assets/...` (en 1.2.5 las texturas vivían en el jar).
   - Índice `pre-1.6` → objetos por hash desde
     `resources.download.minecraft.net/<aa>/<hash>` (como el launcher).
   - `newsound/*.ogg` y `sound/*.ogg` → **`.adp`** (SPU2-ADPCM mono 22050 Hz;
     encoder propio en el script, reemplaza a `adpenc` de PS2SDK).
   - `music/*.ogg`, `newmusic/*.ogg` y `streaming/*.mus` → **`.pcm`**
     (s16 mono 22050 Hz, el formato que lee `Ps2MusicStream`).
     Los `.mus` vienen con el XOR rodante histórico de Minecraft
     (`MusInputStream`): el script los descifra igual que el juego
     original antes de pasarlos por ffmpeg.
   - `pe/humble.png` se copia tal cual.
   - El índice `pre-1.6` es compartido 1.2.x–1.5.x: trae objetos agregados
     *después* de la 1.2.5 (gatos/golem de hierro, zombie de la 1.4, disco
     «where are we now»). Se excluyen explícitamente para conformar el
     mismo `assets.pak` (250 `newsound`, 12 discos).
2. **`diff/` (OptiCraft Heritage, 166 archivos — ver `diff/MANIFEST.txt`)**
   - `onlypak`: entradas que están en el `.pak` pero **no existen** en el
     `client.jar` 1.2.5 ni en el índice de Mojang (skins, menú nuevo,
     mundo tutorial, `irx/audsrv.irx`, `irx/fileXio.irx`, sonidos
     `resources/legacy/*.adp`, todo `newfeatures.pak` y `proto.pak`, …).
   - `overlay-*`: entradas que en Mojang existen con otro contenido y
     `diff/` reemplaza: `assets/gui/gui.png` (filas de botones Heritage:
     gris / verde hover / gris deshabilitado) y
     `assets/title/bg/panorama0–5.png`.
   - Si la carpeta `diff/` no está junto al script (por ejemplo si solo
     se compartió `build_assets_gui.py`), el script la busca en este
     repo público de GitHub: baja **solo los archivos que faltan**
     verificando el SHA-256 de cada uno contra `diff/MANIFEST.txt`, y
     **nunca pisa** un archivo local existente. Queda guardada en
     `diff/` junto al script (o en `cache/diff` si esa carpeta no se
     puede escribir), así que la próxima corrida ya la usa local.
     Se desactiva con `--no-download-diff` / desmarcando el checkbox
     de la ventana; otro fork se puede indicar con `--diff-url`.
3. **Empaquetado MCPK** idéntico al de `make_pak.py` del proyecto
   (tabla FNV-1a ordenada, datos alineados: 64 en `assets`/`newfeatures`,
   16 en `proto`, como la build original).

### Notas de reconstrucción (diferencias de bytes esperadas)

- Las PNG del jar se copian **tal cual** (el loader PS2 usa stb_image y
  acepta RGBA/paleta). El `assets.pak` original traía muchas PNG
  re-codificadas a paleta: 284 son píxel-idénticas a las de Mojang y el
  resto difiere solo por cuantización a 256 colores (ruido), así que el
  script no reproduce esa re-codificación — reproduce el original de
  Mojang, que es lo correcto.
- Los `.adp` se codifican con el encoder propio: misma estructura y
  tamaño que los de `adpenc`, SNR medida igual o mejor sobre los efectos.
- Los `.pcm` de música/discos salen **byte-idénticos** a los de la build
  105.0 USB (ffmpeg, mono 22050).

## Requisitos

- **Python 3.9+** — <https://www.python.org/downloads/> (Windows: tildar
  «tkinter» en el instalador, viene por defecto).
- **ffmpeg** en el PATH (o la ruta a mano en la GUI / `--ffmpeg`).
  En Windows: `winget install Gyan.FFmpeg` o <https://ffmpeg.org/download.html>.
  Como fallback acepta el paquete `imageio-ffmpeg` si está instalado.
- Internet (para bajar ~50 MB desde Mojang la primera vez; queda en `cache/`.
  Si falta `diff/` local, también baja esos 15 MB desde este repo).

## Uso

### Windows (GUI clásica, doble clic)

```
build_assets.bat          → ventana clásica (tkinter estilo Windows clásico)
build_assets_cli.bat      → lo mismo por consola, deja los .pak en salida\
```

En la ventana: carpeta de salida, carpeta `diff`, caché, qué `.pak`
construir (`assets.pak` obligatorio) y botón **Construir los .pak**,
con barra de progreso y registro en vivo.

### Consola (Windows / Linux / macOS)

```bash
python build_assets_gui.py                                  # GUI
python build_assets_gui.py --gui                            # GUI explícita
python build_assets_gui.py --cli --out ./salida             # los 3 .pak
python build_assets_gui.py --cli --out ./salida --only assets.pak
python build_assets_gui.py --cli --ffmpeg /ruta/a/ffmpeg --refresh
```

Opciones: `--out` (salida, default `salida/`), `--diff` (`diff/` del repo;
si falta, se baja del repo salvo `--no-download-diff`), `--diff-url`
(otro repo raw para `diff/`), `--cache` (`cache/`, descargas verificadas
reutilizables), `--refresh` (bajar de nuevo ignorando la caché),
`--only a.pak,b.pak` (omite el resto; `assets.pak` es el único obligatorio).

> **Compartir solo el script:** `build_assets_gui.py` alcanza. La primera
> corrida baja `diff/` desde este repo (SHA-256 verificado) y lo deja
> junto al script; no hace falta clonar el repo entero. Probado: copia
> del `.py` solo en una carpeta vacía construye los 3 `.pak` (812/23/27).

Al terminar, copiá los `.pak` junto al ELF de la build (carpeta de la
105.0 USB) y listo.

## Estructura del repo

```
build_assets_gui.py     script constructor, GUI + CLI (stdlib + ffmpeg)
build_assets.bat        lanzador Windows (GUI)
build_assets_cli.bat    lanzador Windows (consola)
diff/
  MANIFEST.txt          sha256, tamaño, categoría y origen de cada archivo
  assets.pak/...        116 archivos (109 onlypak + gui.png + 6 panoramas)
  newfeatures.pak/...   23 archivos
  proto.pak/...         27 archivos (.ocproto)
LICENSE                 MIT para el código; nota sobre diff/ y Mojang
```

`cache/` y `salida/` están en `.gitignore`: lo descargado de Mojang y los
`.pak` generados no se versionan.

## Problemas frecuentes

- **«No se encontró ffmpeg»** → instalalo y ponelo en el PATH, o indicalo
  con el botón Examinar de la ventana / `--ffmpeg`.
- **SHA-1 no coincide** → borrá `cache/` y reintentá (descarga corrupta).
- **`assets.pak` con menos entradas que la build** → revisá que
  `diff/assets.pak` esté completo (el script avisa si falta).
- **Sin ventana en Linux** → `python3 build_assets_gui.py --cli`
  (o instalá `python3-tk`).
