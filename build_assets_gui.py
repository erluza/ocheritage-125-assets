#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OptiCraft Heritage (Minecraft 1.2.5) - Constructor legal de los .pak.

Este script NO distribuye ningun asset de Mojang/Microsoft. Lo que hace,
cuando el usuario lo ejecuta, es exactamente lo que hace el launcher
oficial de Minecraft:

  1. Consulta la API publica de Mojang
       https://piston-meta.mojang.com/mc/game/version_manifest_v2.json
     busca la version 1.2.5 y baja su JSON. De ahi sale, con su SHA-1:
       * el client.jar oficial (de donde salen las texturas/idiomas/sonidos
         de texto que en 1.2.5 vivian dentro del jar), y
       * el indice de assets "pre-1.6" (de donde salen los .ogg de
         sonido/musica, que en 1.2.5 se descargaban aparte).
  2. Verifica el SHA-1 de cada descarga contra el que declara Mojang.
  3. Convierte esos archivos al formato que usa la build PS2 105.0 USB:
       * texturas y textos del jar  -> assets/... tal cual vienen en el jar
       * newsound/*.ogg, sound/*.ogg -> resources/.../*.adp
           (SPU2-ADPCM mono 22050 Hz, encoder propio en este archivo;
            es el formato APCM que escribe adpenc de PS2SDK)
       * music/*.ogg, newmusic/*.ogg y streaming/*.mus -> *.pcm
           (PCM s16 mono 22050 Hz, tal cual los lee Ps2MusicStream)
         Los .mus vienen "cifrados" con el XOR rodante historico de
         Minecraft (MusInputStream): aca se descifran igual que en el
         juego original antes de decodificarlos con ffmpeg.
  4. Le suma la diferencia propia de OptiCraft Heritage que viene en la
     carpeta diff/ de este repositorio (skins, menu nuevo, mundo tutorial,
     irx/, sonidos legacy, arte de botones de gui/gui.png, panoramas,
     newfeatures.pak y proto.pak). diff/ no contiene ningun archivo de
     Mojang: son solo las entradas que no se pueden reproducir desde la
     API de Mojang (ver diff/MANIFEST.txt). Si diff/ no esta junto al
     script (p. ej. se compartio solo este .py), el script baja los
     archivos que falten desde el repo publico de GitHub, verificando
     el SHA-256 de cada uno contra diff/MANIFEST.txt del repo; nunca
     pisa archivos locales existentes. Se puede desactivar con
     --no-download-diff / el checkbox de la ventana.
  5. Empaqueta todo en formato MCPK (el mismo de make_pak.py):
     assets.pak (obligatorio), newfeatures.pak y proto.pak.

Uso:
  * Con GUI estilo Windows clasico (tkinter):
        python build_assets_gui.py
        python build_assets_gui.py --gui
    En Windows tambien esta build_assets.bat (doble clic).
  * Por consola:
        python build_assets_gui.py --cli --out ./salida
        python build_assets_gui.py --cli --out ./salida --only assets.pak
        python build_assets_gui.py --cli --ffmpeg C:\\ffmpeg\\bin\\ffmpeg.exe

Requisitos: Python 3.9+ y ffmpeg (en PATH, con imageio-ffmpeg como
fallback, o indicando la ruta a mano en la GUI / con --ffmpeg).
Las descargas de Mojang se guardan en cache/ junto a este script y se
reutilizan si el SHA-1 coincide; nada de Mojang queda en el repositorio.

Licencia del codigo: MIT (ver LICENSE). Los assets originales de
Minecraft pertenecen a Mojang/Microsoft y se rigen por su EULA; para
usar los .pak generados hace falta una copia legitima de Minecraft.
"""

import argparse
import array
import concurrent.futures
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import urllib.error
import wave
import zipfile

# --------------------------------------------------------------------------
# Constantes del formato y de la version
# --------------------------------------------------------------------------

MC_VERSION = "1.2.5"
VERSION_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
OBJECTS_BASE_URL = "https://resources.download.minecraft.net"
# Repo publico de OptiCraft Heritage con la diferencia (diff/). Se usa
# solo si la carpeta diff/ local no esta o esta incompleta, para que
# compartir este .py solo tambien funcione. El MANIFEST.txt del repo
# trae el SHA-256 de cada archivo para verificar lo descargado.
DIFF_REPO_RAW_BASE = "https://raw.githubusercontent.com/erluza/ocheritage-125-assets/main"
USER_AGENT = "OptiCraft-Heritage-1.2.5-assets-builder/1.0"
SAMPLE_RATE = 22050

PAK_MAGIC = b"MCPK"
PAK_VERSION = 1
PAK_HEADER_BYTES = 32
PAK_ENTRY_BYTES = 16

# Alineacion de datos de cada .pak tal cual viene en la build 105.0 USB
# (assets/newfeatures usan 64, como make_pak.py; proto.pak usa 16).
PAK_ALIGN = {"assets.pak": 64, "newfeatures.pak": 64, "proto.pak": 16}
# Cantidad de entradas de cada .pak en la build 105.0 USB (verificacion).
PAK_EXPECTED_ENTRIES = {"assets.pak": 812, "newfeatures.pak": 23, "proto.pak": 27}

# Igual que el make_pak.py del proyecto: el tutorial se abre read-only
# desde el pak, asi que su lock de sesion y backups quedan fuera.
PAK_EXCLUDED_PREFIXES = (
    "assets/legacy/tutorial/session.lock",
    "assets/legacy/tutorial/level.dat_old",
    "assets/legacy/tutorial/level.dat_mcr",
)

# Archivos sin los cuales el jar no puede ser el cliente 1.2.5.
JAR_REQUIRED = ("terrain.png", "gui/gui.png", "gui/items.png", "gui/icons.png",
                "font/default.png", "mob/char.png", "particles.png")
# Codigo/librerias del jar: nunca son assets del juego.
JAR_SKIP_PREFIXES = ("META-INF/", "net/", "com/", "paulscode/", "org/", "argo/", "javax/")

# El indice "pre-1.6" es compartido por todas las releases 1.2.x-1.5.x, asi
# que trae objetos que se agregaron DESPUES de la 1.2.5 (gatos/golem de
# hierro y los sonidos de zombie de la 1.4, el disco "where are we now").
# La build OptiCraft no los incluye; se excluyen para conformar el mismo
# assets.pak (250 newsound en vez de 283, 12 streaming en vez de 13).
EXCLUDED_NEWSOUND = {
    "mob/cat/hiss1", "mob/cat/hiss2", "mob/cat/hiss3",
    "mob/cat/hitt1", "mob/cat/hitt2", "mob/cat/hitt3",
    "mob/cat/meow1", "mob/cat/meow2", "mob/cat/meow3", "mob/cat/meow4",
    "mob/cat/purr1", "mob/cat/purr2", "mob/cat/purr3",
    "mob/cat/purreow1", "mob/cat/purreow2",
    "mob/irongolem/death", "mob/irongolem/hit1", "mob/irongolem/hit2",
    "mob/irongolem/hit3", "mob/irongolem/hit4", "mob/irongolem/throw",
    "mob/irongolem/walk1", "mob/irongolem/walk2",
    "mob/irongolem/walk3", "mob/irongolem/walk4",
    "mob/zombie/metal1", "mob/zombie/metal2", "mob/zombie/metal3",
    "mob/zombie/wood1", "mob/zombie/wood2", "mob/zombie/wood3",
    "mob/zombie/wood4", "mob/zombie/woodbreak",
}
EXCLUDED_STREAMING = {"where are we now"}

MUSIC_DIRS = ("music", "newmusic")      # -> .pcm
STREAMING_DIR = "streaming"             # -> .pcm (desde .mus descifrado)
EFFECT_DIRS = ("newsound", "sound")     # -> .adp


# --------------------------------------------------------------------------
# Utilidades chicas
# --------------------------------------------------------------------------

def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_bytes(data):
    return hashlib.sha1(data).hexdigest()


def http_get_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def download_verified(url, dest, expected_sha1=None, expected_size=None, refresh=False, log=None):
    """Baja `url` a `dest` (con .part y verificacion SHA-1). True si descargo."""
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    if not refresh and os.path.isfile(dest):
        if expected_sha1 is None or sha1_file(dest) == expected_sha1:
            return False
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as out:
            shutil.copyfileobj(r, out, 1 << 20)
    except (urllib.error.URLError, OSError) as e:
        if os.path.exists(part):
            os.remove(part)
        raise RuntimeError("no se pudo descargar %s\n%s" % (url, e))
    if expected_size is not None and os.path.getsize(part) != expected_size:
        os.remove(part)
        raise RuntimeError("tamano inesperado al descargar %s" % url)
    if expected_sha1 is not None and sha1_file(part) != expected_sha1:
        os.remove(part)
        raise RuntimeError("SHA-1 no coincide al descargar %s (descarga corrupta)" % url)
    os.replace(part, dest)
    return True


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_diff_file(url, dest, expected_size, expected_sha256):
    """Baja un archivo de diff/ verificando tamano y SHA-256 del MANIFEST."""
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as out:
            shutil.copyfileobj(r, out, 1 << 20)
    except (urllib.error.URLError, OSError) as e:
        if os.path.exists(part):
            os.remove(part)
        raise RuntimeError("no se pudo descargar la diferencia desde %s\n%s" % (url, e))
    if expected_size is not None and os.path.getsize(part) != expected_size:
        os.remove(part)
        raise RuntimeError("tamano inesperado al descargar %s" % url)
    if expected_sha256 is not None and sha256_file(part) != expected_sha256:
        os.remove(part)
        raise RuntimeError("SHA-256 no coincide al descargar %s "
                           "(el MANIFEST del repo no coincide)" % url)
    os.replace(part, dest)


def java_string_hash(text):
    """String.hashCode() de Java (sobre unidades UTF-16)."""
    h = 0
    for ch in text:
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    return h


def decrypt_mus(data, filename):
    """
    MusInputStream de Minecraft 1.2.5: cada byte va XOR con el byte alto
    del hash rodante, y el hash se actualiza con el byte ya descifrado:
        hash = hash * 0x1dba038f + 0x14ee3 * (byte con signo)
    `filename` es solo el basename, p. ej. "cat.mus".
    """
    h = java_string_hash(filename)
    out = bytearray(len(data))
    for i, enc in enumerate(data):
        b = enc ^ ((h >> 8) & 0xFF)
        out[i] = b
        sb = b - 256 if b >= 128 else b
        h = (h * 0x001DBA038F + 0x00014EE3 * (sb & 0xFFFFFFFF)) & 0xFFFFFFFF
    return bytes(out)


# --------------------------------------------------------------------------
# Encoder SPU2-ADPCM (.adp / APCM) - reemplazo propio de adpenc
# --------------------------------------------------------------------------
# Formato (el mismo que decodifica Ps2AdpcmStreamDecoder del juego):
#   header 16 bytes: "APCM", version, canales, loop, 0, pitch, muestras
#                    pitch = sampleRate * 4096 / 48000  (22050 -> 1881)
#   bloques de 16 bytes: [predictor<<4|shift, flags, 28 nibbles ...]
#                    2 nibbles por byte, nibble bajo primero, con signo.
# El juego (SoundManager_PS2) reescribe la cola al cargar (bloque final
# en silencio con flags 0x07), igual que con los .adp de adpenc.

_ADP_PREDICTORS = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))
_ADP_SAMPLES_PER_BLOCK = 28


def _adp_asr(value, shift):
    """El arithmeticShiftRight del decoder C++ del juego (con redondeo)."""
    if shift <= 0:
        return value
    if value >= 0:
        return value >> shift
    return -(((-value) + ((1 << shift) - 1)) >> shift)


def encode_adp(samples, sample_rate=SAMPLE_RATE, channels=1):
    """
    samples: secuencia de enteros s16 de UN canal (mono).
    Devuelve el .adp completo (header + bloques + bloque terminador).
    Elige predictor y shift por bloque minimizando el error residual
    (SNR medida sobre los efectos de 1.2.5: igual o mejor que adpenc).
    """
    if channels != 1:
        raise ValueError("encode_adp solo implementa mono (los efectos van mono)")
    n = len(samples)
    if n == 0:
        raise ValueError("muestra vacia: no se puede codificar un .adp")
    pitch = int(sample_rate * 4096 / 48000)
    out = bytearray(struct.pack("<4sBBBBII", b"APCM", 1, channels, 0, 0, pitch, n))
    blocks = (n + _ADP_SAMPLES_PER_BLOCK - 1) // _ADP_SAMPLES_PER_BLOCK
    h1 = h2 = 0
    for bi in range(blocks):
        blk = list(samples[bi * 28:(bi + 1) * 28])
        if len(blk) < 28:
            blk += [0] * (28 - len(blk))
        # --- elegir predictor: menor energia residual (lazo abierto) ---
        best_err = None
        best_pred = 0
        best_res = None
        for pi, (p1, p2) in enumerate(_ADP_PREDICTORS):
            hh1, hh2 = h1, h2
            err = 0
            res = []
            for x in blk:
                r = x - _adp_asr(hh1 * p1 + hh2 * p2 + 32, 6)
                res.append(r)
                err += r * r
                hh2 = hh1
                hh1 = x
            if best_err is None or err < best_err:
                best_err, best_pred, best_res = err, pi, res
        p1, p2 = _ADP_PREDICTORS[best_pred]
        # --- elegir shift: paso de cuantizacion acorde al mayor residual ---
        maxr = max(abs(r) for r in best_res) if best_res else 0
        q = (maxr + 6) // 7
        step_exp = (q - 1).bit_length() if q > 1 else 0
        step_exp = max(0, min(12, step_exp))
        shift = 12 - step_exp
        step = 1 << (12 - shift)
        half = step // 2
        # --- codificar en lazo cerrado (la historia es lo DECODIFICADO) ---
        nibbles = []
        hh1, hh2 = h1, h2
        for x in blk:
            pred = _adp_asr(hh1 * p1 + hh2 * p2 + 32, 6)
            need = x - pred
            if need >= 0:
                nib = (need + half) // step
            else:
                nib = -(((-need) + half) // step)
            nib = -8 if nib < -8 else (7 if nib > 7 else nib)
            nibbles.append(nib)
            decoded = pred + nib * step
            if decoded > 32767:
                decoded = 32767
            elif decoded < -32768:
                decoded = -32768
            hh2 = hh1
            hh1 = decoded
        h1, h2 = hh1, hh2
        block = bytearray(16)
        block[0] = (best_pred << 4) | shift
        block[1] = 0x01 if bi == blocks - 1 else 0x00
        for i in range(14):
            block[2 + i] = (nibbles[2 * i] & 0x0F) | ((nibbles[2 * i + 1] & 0x0F) << 4)
        out += block
    # Bloque terminador: silencio con End+Repeat+LoopStart, como adpenc.
    out += bytes((0x0C, 0x07)) + b"\x00" * 14
    return bytes(out)


# --------------------------------------------------------------------------
# ffmpeg: decodificar .ogg (y .mus descifrado) a WAV/PCM
# --------------------------------------------------------------------------

def find_ffmpeg(explicit=None):
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        found = shutil.which(explicit)
        if found:
            return found
        raise RuntimeError("no se encontro ffmpeg en: %s\n"
                           "Indica la ruta a ffmpeg.exe (GUI) o instala ffmpeg." % explicit)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # opcional, si el usuario lo instalo
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _run_ffmpeg(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        tail = (r.stderr or "").strip().splitlines()[-5:]
        raise RuntimeError("ffmpeg fallo convirtiendo %s:\n%s" % (what, "\n".join(tail)))


def decode_ogg_to_samples(ffmpeg, src, tmp_wav):
    """Decodifica un audio a samples s16 mono 22050 (via WAV temporal)."""
    _run_ffmpeg([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", src,
                 "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                 "-c:a", "pcm_s16le", tmp_wav], src)
    with wave.open(tmp_wav, "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != SAMPLE_RATE:
            raise RuntimeError("salida de ffmpeg inesperada para %s "
                               "(%d canales, %d Hz)" % (src, w.getnchannels(), w.getframerate()))
        raw = w.readframes(w.getnframes())
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def decode_ogg_to_pcm_file(ffmpeg, src, dst):
    """Decodifica un audio a .pcm crudo s16 mono 22050 (formato del juego)."""
    _run_ffmpeg([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", src,
                 "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                 "-c:a", "pcm_s16le", "-f", "s16le", dst], src)


# --------------------------------------------------------------------------
# Empaquetado MCPK (mismo formato que make_pak.py del proyecto)
# --------------------------------------------------------------------------

def _fnv1a32(text):
    v = 0x811C9DC5
    for b in text.encode("utf-8"):
        v ^= b
        v = (v * 0x01000193) & 0xFFFFFFFF
    return v


def _align(value, alignment):
    return (value + alignment - 1) // alignment * alignment


def collect_pak_files(root):
    """(clave, ruta, tamano) de cada archivo regular bajo `root`, ordenado."""
    entries = []
    seen = {}
    for directory, _, names in os.walk(root):
        for name in names:
            full = os.path.join(directory, name)
            key = os.path.relpath(full, root).replace(os.sep, "/")
            if key.lower().startswith(PAK_EXCLUDED_PREFIXES):
                continue
            lowered = key.lower()
            if lowered in seen:
                raise RuntimeError("colision de mayusculas en el pak: %s y %s "
                                   "serian la misma entrada" % (seen[lowered], key))
            seen[lowered] = key
            entries.append((key, full, os.path.getsize(full)))
    entries.sort(key=lambda e: e[0])
    return entries


def build_pak(root, output, data_align=64):
    """Empaqueta el arbol `root` en `output` (.pak MCPK). Devuelve (entradas, bytes)."""
    files = collect_pak_files(root)
    if not files:
        raise RuntimeError("no hay archivos para empaquetar en %s" % root)
    names = bytearray()
    records = []
    for key, full, size in files:
        name_offset = len(names)
        names += key.encode("utf-8") + b"\x00"
        records.append([_fnv1a32(key.lower()), name_offset, 0, size, key, full])
    records.sort(key=lambda r: (r[0], r[4]))
    table_offset = PAK_HEADER_BYTES
    names_offset = table_offset + len(records) * PAK_ENTRY_BYTES
    data_offset = _align(names_offset + len(names), data_align)
    cursor = data_offset
    for record in records:
        record[2] = cursor
        cursor = _align(cursor + record[3], data_align)
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with open(output, "wb") as out:
        out.write(struct.pack(">4sIIIIIII", PAK_MAGIC, PAK_VERSION, len(records),
                              table_offset, names_offset, len(names), data_align, 0))
        for hash_value, name_offset, offset, size, _, _ in records:
            out.write(struct.pack(">IIII", hash_value, name_offset, offset, size))
        out.write(bytes(names))
        out.write(b"\x00" * (data_offset - out.tell()))
        for _, _, offset, size, key, full in records:
            out.write(b"\x00" * (offset - out.tell()))
            with open(full, "rb") as src:
                copied = 0
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    copied += len(chunk)
            if copied != size:
                raise RuntimeError("%s cambio de tamano mientras se empaquetaba" % key)
        out.write(b"\x00" * (_align(out.tell(), data_align) - out.tell()))
        total = out.tell()
    return len(records), total


# --------------------------------------------------------------------------
# Descarga desde la API de Mojang
# --------------------------------------------------------------------------

class Mojang125(object):
    def __init__(self, cache_dir, log, refresh=False):
        self.cache = cache_dir
        self.log = log
        self.refresh = refresh
        self.objects_dir = os.path.join(cache_dir, "objects")
        os.makedirs(self.objects_dir, exist_ok=True)

    def resolve(self):
        """Devuelve (cliente, indice_recursos) verificados por SHA-1."""
        self.log("Consultando la API de Mojang (version_manifest_v2)...")
        manifest = json.loads(http_get_bytes(VERSION_MANIFEST_URL).decode("utf-8"))
        entry = None
        for v in manifest.get("versions", []):
            if v.get("id") == MC_VERSION:
                entry = v
                break
        if entry is None:
            raise RuntimeError("la version %s no aparece en el manifiesto de Mojang" % MC_VERSION)
        raw = http_get_bytes(entry["url"])
        if sha1_bytes(raw) != entry.get("sha1"):
            raise RuntimeError("SHA-1 del JSON de la %s no coincide con el manifiesto" % MC_VERSION)
        doc = json.loads(raw.decode("utf-8"))
        client = doc["downloads"]["client"]
        aidx = doc["assetIndex"]
        raw_idx = http_get_bytes(aidx["url"])
        if sha1_bytes(raw_idx) != aidx.get("sha1"):
            raise RuntimeError("SHA-1 del indice de assets %s no coincide" % aidx.get("id"))
        index = json.loads(raw_idx.decode("utf-8"))
        return client, index

    def client_jar(self, client):
        dest = os.path.join(self.cache, "client-%s.jar" % MC_VERSION)
        if download_verified(client["url"], dest, client.get("sha1"),
                             client.get("size"), self.refresh, self.log):
            self.log("client.jar %s descargado y verificado (SHA-1 ok)" % MC_VERSION)
        else:
            self.log("client.jar %s ya estaba en cache (SHA-1 ok)" % MC_VERSION)
        return dest

    def object_path(self, hash_):
        return os.path.join(self.objects_dir, hash_[:2], hash_)

    def ensure_objects(self, objects, keys, progress=None):
        """Baja (concurrencia) todos los objetos `keys` del indice a cache/objects."""
        hashes = {}
        for key in keys:
            h = objects[key]["hash"]
            hashes[h] = objects[key].get("size")
        todo = []
        for h, size in hashes.items():
            dest = self.object_path(h)
            if self.refresh or not (os.path.isfile(dest) and sha1_file(dest) == h):
                todo.append((h, size, dest))
        if not todo:
            self.log("recursos: los %d objetos ya estan en cache" % len(hashes))
            return
        self.log("recursos: descargando %d de %d objetos desde Mojang..."
                 % (len(todo), len(hashes)))
        done = [0]
        lock = threading.Lock()

        def job(item):
            h, size, dest = item
            download_verified("%s/%s/%s" % (OBJECTS_BASE_URL, h[:2], h), dest, h, size, True)
            with lock:
                done[0] += 1
                return done[0]

        workers = max(1, min(8, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for n in pool.map(job, todo):
                if progress:
                    progress(n, len(todo), "descargando recursos")
                if n % 50 == 0 or n == len(todo):
                    self.log("  recursos: %d/%d objetos" % (n, len(todo)))


def extract_jar_assets(jar_path, dest_assets, log):
    """Vuelca los archivos de datos del client.jar a dest_assets (= assets/)."""
    count = 0
    try:
        zf = zipfile.ZipFile(jar_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise RuntimeError("%s no es un jar legible (%s)" % (jar_path, e))
    names = set(zf.namelist())
    missing = [n for n in JAR_REQUIRED if n not in names]
    if missing:
        raise RuntimeError("el jar no parece el cliente %s de Minecraft "
                           "(faltan %s)" % (MC_VERSION, ", ".join(missing)))
    for info in zf.infolist():
        name = info.filename
        if info.is_dir() or name.endswith(".class") or name.startswith(JAR_SKIP_PREFIXES):
            continue
        target = os.path.join(dest_assets, *name.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        count += 1
    log("client.jar: %d archivos de assets extraidos" % count)
    return count


def copy_tree_over(src_root, dst_root, log, what):
    count = 0
    for directory, _, names in os.walk(src_root):
        for name in names:
            s = os.path.join(directory, name)
            rel = os.path.relpath(s, src_root)
            d = os.path.join(dst_root, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            count += 1
    log("%s: %d archivos" % (what, count))
    return count


def parse_diff_manifest(raw_bytes):
    """MANIFEST.txt de diff/: sha256, bytes, categoria, pak, entrada."""
    entries = []
    for line in raw_bytes.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        sha256, size, category, pak, entry = parts
        try:
            size = int(size)
        except ValueError:
            continue
        entries.append({"sha256": sha256, "size": size, "category": category,
                        "pak": pak, "entry": entry.strip()})
    return entries


def ensure_diff_from_repo(diff_dir, cache_dir, paks, enabled, raw_base, log, progress):
    """
    Devuelve la carpeta diff/ efectiva. Si la diferencia local esta
    completa la usa tal cual; si falta (o esta incompleta) y `enabled`,
    baja solo los archivos que faltan desde el repo publico (GitHub raw),
    verificando SHA-256 contra su MANIFEST.txt. Nunca pisa un archivo
    local existente: una carpeta diff/ propia/modificada se respeta.
    Si `diff_dir` no se puede escribir, baja en cache_dir/diff.
    """
    if not diff_dir:
        diff_dir = os.path.join(cache_dir, "diff")

    def pak_present(base, pak):
        root = os.path.join(base, pak)
        if not os.path.isdir(root):
            return False
        for _dir, _sub, names in os.walk(root):
            if names:
                return True
        return False

    def entry_path(base, e):
        return os.path.join(base, e["pak"], *e["entry"].split("/"))

    # ¿Se conoce (por el MANIFEST local) algun archivo faltante?
    missing_known = False
    local_manifest = os.path.join(diff_dir, "MANIFEST.txt")
    if os.path.isfile(local_manifest):
        try:
            with open(local_manifest, "rb") as f:
                for e in parse_diff_manifest(f.read()):
                    if e["pak"] in paks and not os.path.isfile(entry_path(diff_dir, e)):
                        missing_known = True
                        break
        except OSError:
            pass
    if all(pak_present(diff_dir, p) for p in paks) and not missing_known:
        return diff_dir
    if not enabled:
        return diff_dir

    raw_base = (raw_base or DIFF_REPO_RAW_BASE).rstrip("/")
    log("La diferencia OptiCraft no esta completa en %s" % diff_dir)
    log("Buscandola en el repo: %s/diff/MANIFEST.txt ..." % raw_base)
    try:
        raw_manifest = http_get_bytes(raw_base + "/diff/MANIFEST.txt", timeout=60)
    except Exception as e:
        raise RuntimeError(
            "No se encontro diff/ local y tampoco se pudo bajar el "
            "MANIFEST.txt del repo (%s).\n%s\n"
            "Clona https://github.com/erluza/ocheritage-125-assets o "
            "pone la carpeta diff/ junto al script." % (raw_base, e))
    entries = parse_diff_manifest(raw_manifest)
    wanted = [e for e in entries if e["pak"] in paks]
    if not wanted:
        raise RuntimeError("el MANIFEST del repo no lista archivos para: %s"
                           % ", ".join(paks))

    # Carpeta efectiva escribible (si diff/ esta en una ruta de solo
    # lectura, se usa cache/diff y se copian primero los locales que haya).
    effective = diff_dir
    try:
        os.makedirs(effective, exist_ok=True)
        probe = os.path.join(effective, ".och-write-test")
        with open(probe, "wb") as f:
            f.write(b"")
        os.remove(probe)
    except OSError:
        effective = os.path.join(cache_dir, "diff")
        os.makedirs(effective, exist_ok=True)
        log("AVISO: %s no es escribible; la diferencia se baja en %s"
            % (diff_dir, effective))
        for pak in paks:
            src = os.path.join(diff_dir, pak)
            if os.path.isdir(src):
                copy_tree_over(src, os.path.join(effective, pak), log,
                               "diferencia local existente (%s)" % pak)

    todo = [e for e in wanted if not os.path.isfile(entry_path(effective, e))]
    if todo:
        log("descargando %d archivos de diff/ desde el repo..." % len(todo))
        done = [0]
        lock = threading.Lock()

        def job(e):
            rel = e["pak"] + "/" + e["entry"]
            url = raw_base + "/diff/" + urllib.parse.quote(rel, safe="/")
            download_diff_file(url, entry_path(effective, e), e["size"], e["sha256"])
            with lock:
                done[0] += 1
                return done[0]

        workers = max(1, min(8, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for n in pool.map(job, todo):
                if progress:
                    progress(0.02 * (n / float(len(todo))), "bajando diff/ del repo")
                if n % 50 == 0 or n == len(todo):
                    log("  diff/: %d/%d archivos" % (n, len(todo)))
    # Guardar el MANIFEST solo si no habia uno local (si habia, se respeta).
    local_mp = os.path.join(effective, "MANIFEST.txt")
    if not os.path.isfile(local_mp):
        with open(local_mp, "wb") as f:
            f.write(raw_manifest)
    present = sum(1 for e in wanted if os.path.isfile(entry_path(effective, e)))
    log("diferencia lista en %s (%d/%d archivos)" % (effective, present, len(wanted)))
    return effective


# --------------------------------------------------------------------------
# Construccion
# --------------------------------------------------------------------------

def build_all(out_dir, diff_dir, cache_dir, ffmpeg_explicit, only, log, progress,
              refresh=False, download_diff=True, diff_raw_base=None):
    """
    Construye los .pak pedidos en `only` dentro de `out_dir`.
    log(msg) y progress(fraccion_o_None, msg) son callbacks de GUI/CLI.
    Si download_diff y la diferencia local esta incompleta, se baja lo
    que falta desde el repo (ver ensure_diff_from_repo).
    Devuelve la lista de (pak, entradas, bytes, ruta) construidos.
    """
    results = []
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(cache_dir, exist_ok=True)
    if not diff_dir:
        diff_dir = os.path.join(cache_dir, "diff")
    # Orden fijo: assets.pak primero (es el obligatorio).
    ordered = [p for p in ("assets.pak", "newfeatures.pak", "proto.pak") if p in only]
    if ordered:
        diff_dir = ensure_diff_from_repo(diff_dir, cache_dir, ordered,
                                         download_diff, diff_raw_base, log, progress)

    ffmpeg = None
    mojang = None
    index = None
    jar_path = None
    if "assets.pak" in ordered:
        ffmpeg = find_ffmpeg(ffmpeg_explicit)
        if not ffmpeg:
            raise RuntimeError(
                "No se encontro ffmpeg.\n"
                "Instala ffmpeg (https://ffmpeg.org/download.html), ponelo en el PATH,\n"
                "o indicalo a mano con --ffmpeg / el campo ffmpeg de la ventana.")
        log("ffmpeg: %s" % ffmpeg)
        mojang = Mojang125(cache_dir, log, refresh)
        progress(0.02, "consultando Mojang")
        client, index = mojang.resolve()
        jar_path = mojang.client_jar(client)

    with tempfile.TemporaryDirectory(prefix="och125-") as tmp:
        # ---------------- assets.pak ----------------
        if "assets.pak" in ordered:
            data_root = os.path.join(tmp, "assets-data")
            assets_root = os.path.join(data_root, "assets")
            os.makedirs(assets_root)
            progress(0.06, "extrayendo client.jar")
            extract_jar_assets(jar_path, assets_root, log)
            objects = index["objects"]

            # --- clasificar objetos del indice pre-1.6 ---
            adp_jobs = []       # (clave_indice, destino_rel) .ogg -> .adp
            pcm_jobs = []       # (clave_indice, destino_rel, es_mus)
            for key in sorted(objects):
                if key.startswith("newsound/") and key.endswith(".ogg"):
                    rel = key[len("newsound/"):]
                    stem = rel[:-4]
                    if stem in EXCLUDED_NEWSOUND:
                        continue
                    adp_jobs.append((key, "resources/newsound/" + stem + ".adp"))
                elif key.startswith("sound/") and key.endswith(".ogg"):
                    rel = key[len("sound/"):]
                    adp_jobs.append((key, "resources/sound/" + rel[:-4] + ".adp"))
                elif key.startswith("music/") and key.endswith(".ogg"):
                    rel = key[len("music/"):]
                    pcm_jobs.append((key, "resources/music/" + rel[:-4] + ".pcm", False))
                elif key.startswith("newmusic/") and key.endswith(".ogg"):
                    rel = key[len("newmusic/"):]
                    pcm_jobs.append((key, "resources/newmusic/" + rel[:-4] + ".pcm", False))
                elif key.startswith("pe/") and key.endswith(".png"):
                    rel = key[len("pe/"):]
                    pcm_jobs.append((key, "resources/pe/" + rel, False))  # copia tal cual
            # streaming: un solo .pcm por tema; se prefiere el .mus
            # (descifrado) y si no hay, el .ogg del mismo tema.
            stems = {}
            for key in sorted(objects):
                if not key.startswith("streaming/"):
                    continue
                fname = key[len("streaming/"):]
                stem, ext = os.path.splitext(fname)
                if stem in EXCLUDED_STREAMING:
                    continue
                if ext == ".mus" or stem not in stems:
                    stems[stem] = (key, ext == ".mus")
            for stem in sorted(stems):
                key, is_mus = stems[stem]
                pcm_jobs.append((key, "resources/streaming/%s.pcm" % stem, is_mus))

            # --- descargar objetos (cache tipo launcher, por hash) ---
            def dl_progress(done, total, _msg):
                progress(0.08 + 0.22 * (done / float(total)) if total else 0.30,
                         "descargando recursos de Mojang")
            mojang.ensure_objects(objects, [k for k, _ in adp_jobs] +
                                  [k for k, _, _ in pcm_jobs], dl_progress)

            tmp_wav = os.path.join(tmp, "tmp.wav")
            tmp_ogg = os.path.join(tmp, "tmp-from-mus.ogg")
            total_jobs = len(adp_jobs) + len(pcm_jobs)
            done_jobs = 0

            def job_progress():
                progress(0.30 + 0.55 * (done_jobs / float(total_jobs)) if total_jobs else 0.85,
                         "convirtiendo sonidos")

            # --- efectos: .ogg -> .adp ---
            log("convirtiendo efectos a .adp (SPU2-ADPCM mono 22050)...")
            for key, rel in adp_jobs:
                src = mojang.object_path(objects[key]["hash"])
                samples = decode_ogg_to_samples(ffmpeg, src, tmp_wav)
                adp = encode_adp(samples)
                dst = os.path.join(data_root, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as out:
                    out.write(adp)
                done_jobs += 1
                if done_jobs % 25 == 0 or done_jobs == len(adp_jobs):
                    log("  .adp: %d/%d" % (done_jobs, len(adp_jobs)))
                job_progress()
            # --- musica/discos: .ogg/.mus -> .pcm mono; pe/*.png copia ---
            log("convirtiendo musica y discos a .pcm mono 22050...")
            for key, rel, is_mus in pcm_jobs:
                src = mojang.object_path(objects[key]["hash"])
                dst = os.path.join(data_root, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if rel.endswith(".png"):
                    shutil.copyfile(src, dst)
                else:
                    if is_mus:
                        with open(src, "rb") as f:
                            raw = f.read()
                        with open(tmp_ogg, "wb") as f:
                            f.write(decrypt_mus(raw, os.path.basename(key)))
                        src = tmp_ogg
                    decode_ogg_to_pcm_file(ffmpeg, src, dst)
                done_jobs += 1
                job_progress()
            log("  .pcm: listos")

            # --- diferencia OptiCraft (diff/assets.pak/**) ---
            diff_assets = os.path.join(diff_dir, "assets.pak") if diff_dir else None
            if diff_assets and os.path.isdir(diff_assets):
                copy_tree_over(diff_assets, data_root, log,
                               "diferencia OptiCraft (diff/assets.pak)")
            else:
                log("AVISO: no se encontro diff/assets.pak; assets.pak "
                    "queda solo con lo de Mojang (sin skins/menu/tutorial).")

            progress(0.88, "empaquetando assets.pak")
            out_path = os.path.join(out_dir, "assets.pak")
            n, size = build_pak(data_root, out_path, PAK_ALIGN["assets.pak"])
            results.append(("assets.pak", n, size, out_path))
            log("assets.pak: %d entradas, %.1f MB -> %s" % (n, size / 1048576.0, out_path))
            exp = PAK_EXPECTED_ENTRIES["assets.pak"]
            if n != exp:
                log("AVISO: assets.pak tiene %d entradas y la build "
                    "105.0 USB tiene %d (revisar diff/ y exclusiones)." % (n, exp))

        # ---------------- newfeatures.pak / proto.pak ----------------
        for pak in ("newfeatures.pak", "proto.pak"):
            if pak not in ordered:
                continue
            src_root = os.path.join(diff_dir, pak) if diff_dir else None
            if not src_root or not os.path.isdir(src_root):
                raise RuntimeError(
                    "Falta %s para construir %s.\n"
                    "Ese .pak es 100%% diferencia OptiCraft: clona este "
                    "repositorio completo (script + diff/), indica otra "
                    "carpeta diff con --diff / el campo Diferencia, o "
                    "activa la descarga de diff/ desde el repo "
                    "(--no-download-diff esta desactivandola)." % (src_root, pak))
            progress(0.95, "empaquetando " + pak)
            out_path = os.path.join(out_dir, pak)
            n, size = build_pak(src_root, out_path, PAK_ALIGN[pak])
            results.append((pak, n, size, out_path))
            log("%s: %d entradas, %.1f MB -> %s" % (pak, n, size / 1048576.0, out_path))
            exp = PAK_EXPECTED_ENTRIES[pak]
            if n != exp:
                log("AVISO: %s tiene %d entradas y la build 105.0 USB "
                    "tiene %d (revisar diff/)." % (pak, n, exp))

    progress(1.0, "listo")
    return results


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def cli_main(argv):
    p = argparse.ArgumentParser(
        description="Constructor OptiCraft Heritage 1.2.5 de assets.pak "
                    "(desde la API de Mojang + diff/ de este repo).")
    p.add_argument("--cli", action="store_true", help="modo consola (sin ventana)")
    p.add_argument("--gui", action="store_true", help="abrir la ventana clasica")
    p.add_argument("--out", default=None,
                   help="carpeta de salida de los .pak (default: ./salida junto al script)")
    p.add_argument("--diff", default=None,
                   help="carpeta diff/ del repositorio (default: ./diff junto al script)")
    p.add_argument("--cache", default=None,
                   help="cache de descargas de Mojang (default: ./cache junto al script)")
    p.add_argument("--ffmpeg", default=None, help="ruta a ffmpeg/ffmpeg.exe")
    p.add_argument("--only", default=None,
                   help="lista separada por comas: assets.pak,newfeatures.pak,proto.pak")
    p.add_argument("--refresh", action="store_true",
                   help="descargar de nuevo aunque este en cache")
    p.add_argument("--no-download-diff", action="store_true",
                   help="no bajar diff/ desde el repo si falta localmente "
                        "(por defecto se baja solo lo que falta, con SHA-256)")
    p.add_argument("--diff-url", default=None,
                   help="base raw del repo de diff/ "
                        "(default: %s)" % DIFF_REPO_RAW_BASE)
    args = p.parse_args(argv[1:])
    if args.gui:
        return run_gui()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.abspath(args.out) if args.out else os.path.join(script_dir, "salida")
    diff_dir = os.path.abspath(args.diff) if args.diff else os.path.join(script_dir, "diff")
    cache_dir = os.path.abspath(args.cache) if args.cache else os.path.join(script_dir, "cache")
    if args.only:
        only = [s.strip() for s in args.only.split(",") if s.strip()]
        bad = [s for s in only if s not in PAK_ALIGN]
        if bad:
            p.error("pak desconocido(s): %s (validos: %s)" % (", ".join(bad), ", ".join(PAK_ALIGN)))
    else:
        only = list(PAK_ALIGN)
    if "assets.pak" not in only:
        print("AVISO: assets.pak es el unico obligatorio y no se va a construir.")

    def log(msg):
        print(msg, flush=True)

    def progress(frac, _msg):
        if frac is not None:
            bar = int(frac * 40)
            print("\r[%s] %3d%%" % ("#" * bar + "." * (40 - bar), int(frac * 100)), end="", flush=True)

    try:
        results = build_all(out_dir, diff_dir, cache_dir, args.ffmpeg, only,
                            log, progress, refresh=args.refresh,
                            download_diff=not args.no_download_diff,
                            diff_raw_base=args.diff_url)
    except Exception as e:
        import traceback
        print("\nERROR: %s" % e, file=sys.stderr)
        traceback.print_exc()
        return 1
    print("")
    for pak, n, size, path in results:
        print("%s: %d entradas, %.1f MB  (%s)" % (pak, n, size / 1048576.0, path))
    return 0


# --------------------------------------------------------------------------
# GUI clasica de Windows (tkinter, estilo clasico: gris, bisel, Tahoma)
# --------------------------------------------------------------------------

def run_gui():
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as e:
        print("No se pudo cargar tkinter (%s).\n"
              "En Windows viene con el instalador oficial de Python; "
              "en Linux instala python3-tk. Modo consola: --cli" % e, file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except Exception as e:
        print("No se pudo abrir la ventana (%s).\nProba el modo consola: --cli" % e,
              file=sys.stderr)
        return 1

    script_dir = os.path.dirname(os.path.abspath(__file__))
    BG = "#ece9d8"       # clasico de Windows (2000/XP clasico)
    PANEL = "#f5f4ec"

    root.title("OptiCraft Heritage 1.2.5 - Constructor de assets.pak")
    root.configure(bg=BG)
    root.resizable(True, True)
    root.minsize(640, 520)
    root.geometry("760x600")

    queue = []
    lock = threading.Lock()
    worker_state = {"running": False}

    def qput(kind, value):
        with lock:
            queue.append((kind, value))

    def log_gui(msg):
        qput("log", msg)

    def progress_gui(frac, _msg):
        qput("progress", frac)

    def pump():
        with lock:
            items = list(queue)
            del queue[:]
        for kind, value in items:
            if kind == "log":
                log_text.configure(state="normal")
                log_text.insert("end", value + "\n")
                log_text.see("end")
                log_text.configure(state="disabled")
            elif kind == "progress" and value is not None:
                bar["value"] = int(value * 100)
                status_var.set("Construyendo... %d%%" % int(value * 100))
            elif kind == "done":
                worker_state["running"] = False
                for w in set_busy_widgets:
                    w.configure(state="normal")
                build_btn.configure(state="normal")
                bar["value"] = 100 if value[0] else 0
                if value[0]:
                    names = "\n".join("%s: %d entradas, %.1f MB" % (p, n, s / 1048576.0)
                                      for p, n, s, _ in value[1])
                    status_var.set("Listo.")
                    append_log("=== Terminado ===")
                    messagebox.showinfo(
                        "OptiCraft Heritage 1.2.5",
                        "Assets reconstruidos desde Mojang + diff/:\n\n%s\n\nCarpeta:\n%s"
                        % (names, out_var.get()))
                else:
                    status_var.set("ERROR (ver el registro).")
                    append_log("=== ERROR ===")
                    messagebox.showerror("OptiCraft Heritage 1.2.5",
                                         "No se pudo construir:\n\n%s" % value[1])
        root.after(120, pump)

    def append_log(text):
        log_text.configure(state="normal")
        log_text.insert("end", text + "\n")
        log_text.see("end")
        log_text.configure(state="disabled")

    # ---- encabezado ----
    header = tk.Frame(root, bg="#3b3b3b", height=54)
    header.pack(fill="x")
    tk.Label(header, bg="#3b3b3b", fg="white",
             text="OptiCraft Heritage 1.2.5 — assets.pak (PS2)",
             font=("Tahoma", 13, "bold")).pack(anchor="w", padx=12, pady=(8, 0))
    tk.Label(header, bg="#3b3b3b", fg="#cfcfcf",
             text="Descarga los assets oficiales de Mojang (API), los convierte y les suma diff/. "
                  "Ningun archivo de Mojang viene en este repositorio.",
             font=("Tahoma", 9)).pack(anchor="w", padx=12, pady=(0, 8))

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=10, pady=8)

    def panel(text):
        f = tk.LabelFrame(body, text=text, bg=PANEL, fg="black",
                          font=("Tahoma", 9, "bold"), padx=8, pady=6)
        f.pack(fill="x", pady=4)
        return f

    def row(parent, label, var):
        r = tk.Frame(parent, bg=PANEL)
        r.pack(fill="x", pady=2)
        tk.Label(r, text=label, bg=PANEL, font=("Tahoma", 9), width=16,
                 anchor="w").pack(side="left")
        e = tk.Entry(r, textvariable=var, font=("Tahoma", 9))
        e.pack(side="left", fill="x", expand=True, padx=(4, 6))
        return r

    set_busy_widgets = []

    def pick_dir(var):
        d = filedialog.askdirectory(title="Elegir carpeta", initialdir=var.get() or script_dir)
        if d:
            var.set(d)

    def pick_ffmpeg():
        f = filedialog.askopenfilename(title="Elegir ffmpeg",
                                       filetypes=[("ffmpeg", "ffmpeg.exe;ffmpeg"), ("Todos", "*.*")])
        if f:
            ffmpeg_var.set(f)

    # ---- carpetas ----
    f1 = panel(" Carpetas ")
    out_var = tk.StringVar(value=os.path.join(script_dir, "salida"))
    r = row(f1, "Salida de .pak:", out_var)
    b = tk.Button(r, text="Examinar...", font=("Tahoma", 9), width=12,
                  command=lambda: pick_dir(out_var))
    b.pack(side="right"); set_busy_widgets.append(b)

    diff_var = tk.StringVar(value=os.path.join(script_dir, "diff"))
    r = row(f1, "Diferencia (diff):", diff_var)
    b = tk.Button(r, text="Examinar...", font=("Tahoma", 9), width=12,
                  command=lambda: pick_dir(diff_var))
    b.pack(side="right"); set_busy_widgets.append(b)

    cache_var = tk.StringVar(value=os.path.join(script_dir, "cache"))
    r = row(f1, "Cache Mojang:", cache_var)
    b = tk.Button(r, text="Examinar...", font=("Tahoma", 9), width=12,
                  command=lambda: pick_dir(cache_var))
    b.pack(side="right"); set_busy_widgets.append(b)

    # ---- que construir ----
    f2 = panel(" Que construir ")
    assets_var = tk.BooleanVar(value=True)
    c = tk.Checkbutton(f2, text="assets.pak  (obligatorio — texturas/sonidos/musica 1.2.5 + diff)",
                       variable=assets_var, bg=PANEL, font=("Tahoma", 9), state="disabled")
    c.pack(anchor="w")
    nf_var = tk.BooleanVar(value=True)
    c = tk.Checkbutton(f2, text="newfeatures.pak  (bloques/items nuevos Heritage, 100% diff/)",
                       variable=nf_var, bg=PANEL, font=("Tahoma", 9))
    c.pack(anchor="w"); set_busy_widgets.append(c)
    proto_var = tk.BooleanVar(value=True)
    c = tk.Checkbutton(f2, text="proto.pak  (formatos de mundo .ocproto, 100% diff/)",
                       variable=proto_var, bg=PANEL, font=("Tahoma", 9))
    c.pack(anchor="w"); set_busy_widgets.append(c)

    # ---- ffmpeg / opciones ----
    f3 = panel(" ffmpeg y opciones ")
    ffmpeg_var = tk.StringVar(value=find_ffmpeg() or "")
    r = row(f3, "ffmpeg.exe:", ffmpeg_var)
    b = tk.Button(r, text="Examinar...", font=("Tahoma", 9), width=12, command=pick_ffmpeg)
    b.pack(side="right"); set_busy_widgets.append(b)
    tk.Label(f3, bg=PANEL, font=("Tahoma", 8), fg="#555555",
             text="Necesario para convertir .ogg/.mus. Si esta en el PATH no hace falta tocarlo "
                  "(Windows: winget install Gyan.FFmpeg).").pack(anchor="w")
    use_cache_var = tk.BooleanVar(value=True)
    c = tk.Checkbutton(f3, text="Reutilizar la cache de descargas de Mojang (recomendado)",
                       variable=use_cache_var, bg=PANEL, font=("Tahoma", 9))
    c.pack(anchor="w"); set_busy_widgets.append(c)
    download_diff_var = tk.BooleanVar(value=True)
    c = tk.Checkbutton(f3, text="Si diff/ falta o esta incompleto, bajarlo del repo de GitHub "
                                "(erluza/ocheritage-125-assets, SHA-256)",
                       variable=download_diff_var, bg=PANEL, font=("Tahoma", 9))
    c.pack(anchor="w"); set_busy_widgets.append(c)

    # ---- botones ----
    btns = tk.Frame(body, bg=BG)
    btns.pack(fill="x", pady=6)

    def open_out():
        p = out_var.get()
        os.makedirs(p, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(p)  # noqa: S606 - abrir carpeta elegida por el usuario
        elif sys.platform == "darwin":
            subprocess.run(["open", p], check=False)
        else:
            subprocess.run(["xdg-open", p], check=False)

    def start_build():
        if worker_state["running"]:
            return
        only = ["assets.pak"]
        if nf_var.get():
            only.append("newfeatures.pak")
        if proto_var.get():
            only.append("proto.pak")
        out_dir = out_var.get().strip()
        diff_dir = diff_var.get().strip() or os.path.join(script_dir, "diff")
        cache_dir = cache_var.get().strip() or os.path.join(script_dir, "cache")
        ff = ffmpeg_var.get().strip() or None
        refresh = not use_cache_var.get()
        if not out_dir:
            messagebox.showerror("OptiCraft", "Falta la carpeta de salida.")
            return
        worker_state["running"] = True
        build_btn.configure(state="disabled")
        for w in set_busy_widgets:
            w.configure(state="disabled")
        bar["value"] = 0
        status_var.set("Construyendo...")
        append_log("=== Construccion iniciada: %s ===" % ", ".join(only))
        append_log("Salida: %s" % out_dir)

        def run():
            try:
                res = build_all(out_dir, diff_dir, cache_dir, ff, only,
                                log_gui, progress_gui, refresh=refresh,
                                download_diff=download_diff_var.get())
                qput("done", (True, res))
            except Exception as e:
                qput("done", (False, str(e)))
        threading.Thread(target=run, daemon=True).start()

    build_btn = tk.Button(btns, text="Construir los .pak", font=("Tahoma", 10, "bold"),
                          width=22, command=start_build)
    build_btn.pack(side="left", padx=(0, 6))
    tk.Button(btns, text="Abrir carpeta de salida", font=("Tahoma", 9), width=24,
              command=open_out).pack(side="left", padx=6)
    tk.Button(btns, text="Salir", font=("Tahoma", 9), width=10,
              command=root.destroy).pack(side="right")

    # ---- progreso y registro ----
    bar = ttk.Progressbar(body, orient="horizontal", mode="determinate", maximum=100)
    bar.pack(fill="x", pady=(4, 2))
    status_var = tk.StringVar(value="Listo. assets.pak es obligatorio; newfeatures/proto "
                                    "vienen 100% de diff/.")
    tk.Label(body, textvariable=status_var, bg=BG, font=("Tahoma", 9),
             anchor="w").pack(fill="x")
    log_frame = tk.LabelFrame(body, text=" Registro ", bg=PANEL, font=("Tahoma", 9, "bold"))
    log_frame.pack(fill="both", expand=True, pady=4)
    log_text = tk.Text(log_frame, font=("Consolas", 9), bg="white", fg="#111111",
                       state="disabled", wrap="word")
    scroll = tk.Scrollbar(log_frame, command=log_text.yview)
    log_text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    log_text.pack(fill="both", expand=True)

    # Centro la ventana en la pantalla (clasico).
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    x = (root.winfo_screenwidth() - w) // 2
    y = (root.winfo_screenheight() - h) // 2
    root.geometry("+%d+%d" % (max(x, 0), max(y, 0)))

    append_log("OptiCraft Heritage 1.2.5 - Constructor de assets.pak")
    append_log("1) baja client.jar 1.2.5 + recursos pre-1.6 desde la API de Mojang (SHA-1 ok)")
    append_log("2) convierte sonidos a .adp y musica/discos a .pcm (ffmpeg + XOR de .mus)")
    append_log("3) suma diff/ (lo propio de OptiCraft) y empaqueta MCPK")
    append_log("Si diff/ no esta junto al script, lo baja solo desde el repo de GitHub "
               "(SHA-256 del MANIFEST; sin pisar archivos locales).")
    if ffmpeg_var.get():
        append_log("ffmpeg detectado: %s" % ffmpeg_var.get())
    else:
        append_log("AVISO: no se detecto ffmpeg; indicalo en el campo ffmpeg.")

    pump()
    root.mainloop()
    return 0


def main():
    argv = sys.argv
    if len(argv) <= 1 or "--gui" in argv:
        return run_gui()
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
