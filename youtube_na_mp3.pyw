# -*- coding: utf-8 -*-
"""
YouTube na MP3
Vyhľadá pesničky alebo celé albumy na YouTube, dovolí si ich vypočuť
a stiahne ich na USB kľúč vo formáte, ktorý zahrá autorádio.

Časti programu:
  1. tkinter + ttk -> okno v štýle Windows 10 (svetlé aj tmavé)
  2. yt-dlp        -> vyhľadávanie a sťahovanie z YouTube
  3. ffmpeg        -> prevod formátov + rovnaká hlasitosť (meranie ebur128 + zosilnenie)
  4. pygame        -> prehrávač ukážky (pauza, posúvanie)
  5. Pillow        -> obrázky pesničiek a albumov v zozname
  6. vlákna+queue  -> pomalé veci bežia "bokom", aby okno nezamrzlo
  7. logging       -> záznam chýb do súboru (pre rozšírený režim)

Skryté: Ctrl+Shift+R otvorí rozšírený režim (nastavenia, diagnostika, záznam).
"""

import os
import re
import sys
import json
import shutil
import string
import ctypes
import queue
import logging
import logging.handlers
import platform
import tempfile
import threading
import time
import subprocess
import unicodedata
import webbrowser
import urllib.request
from io import BytesIO
from urllib.parse import quote_plus, urlparse
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox, filedialog

NAZOV = "YouTube na MP3"
VERZIA = "1.14.0"

import importlib.util
try:
    if importlib.util.find_spec("yt_dlp") is None:
        raise ImportError("yt_dlp")
    import imageio_ffmpeg
except ImportError:
    tk.Tk().withdraw()
    messagebox.showerror(NAZOV, "Chýbajú súčasti. Najprv spusti  1 - Instaluj.bat")
    sys.exit(1)

class _Neskoro:
    """yt-dlp je veľký – načíta sa až pri prvom použití (alebo potichu v pozadí po štarte),
    aby okno naskočilo rýchlejšie. Navonok sa správa ako obyčajný modul."""
    _modul = None
    _zamok = threading.Lock()

    def nacitaj(self):
        with self._zamok:
            if _Neskoro._modul is None:
                import yt_dlp as m
                import yt_dlp.utils  # noqa: F401
                _Neskoro._modul = m
        return _Neskoro._modul

    def __getattr__(self, meno):
        return getattr(self.nacitaj(), meno)


yt_dlp = _Neskoro()


# nepovinné súčasti – bez nich program beží, len bez ukážky / obrázkov
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = None                        # načíta sa až pri prvej ukážke – program tak rýchlejšie naštartuje


def nacitaj_pygame():
    global pygame
    if pygame is None:
        try:
            import pygame as _pygame
            pygame = _pygame
        except ImportError:
            return False
    return True
try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None
try:
    import tkinterdnd2                 # ťahanie odkazov z prehliadača do okna
except ImportError:
    tkinterdnd2 = None

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
BEZ_OKNA = 0x08000000 if os.name == "nt" else 0    # ffmpeg nebude blikať čiernym oknom

# Formáty: (názov, kodek, kvalita, prípona, MB na minútu – na odhad miesta)
FORMATY = [
    ("MP3",          "mp3",  "192", "mp3",  1.45),
    ("MP3 320 kbps", "mp3",  "320", "mp3",  2.4),
    ("M4A",          "m4a",  "192", "m4a",  1.45),
    ("FLAC",         "flac", None,  "flac", 5.5),
    ("WAV",          "wav",  None,  "wav",  10.1),
]
ZVUKOVE = (".mp3", ".m4a", ".flac", ".wav", ".wma", ".ogg", ".aac")

REPO = "eduardo1345978/Youtube-to-MP3-lite"          # odtiaľto prichádzajú aktualizácie
POVOLENE_STRANKY = ("youtube.com", "youtu.be")       # bezpečnosť: iné odkazy neberieme
OBRAZOK = (64, 36)                                     # veľkosť náhľadu v zozname (16:9), prepočíta sa podľa DPI
DPI = 1.0                                              # zväčšenie obrazovky vo Windows (1.5 = 150 %)


def px(n):
    """Pixely podľa zväčšenia obrazovky: pri 150 % je 100 -> 150."""
    return int(round(n * DPI))
SIROKE_OKNO = 1280                                     # od tejto šírky (× DPI) sa ukáže bočný panel

# Nastavenia rozšíreného režimu a ich predvolené hodnoty
PREDVOLBY = {
    "hlasitost": True,      # zjednotiť hlasitosť
    "lufs": -14,            # cieľová hlasitosť (Spotify/YouTube používajú -14)
    "priecinok": "Hudba",   # priečinok na kľúči
    "diakritika": True,     # odstrániť diakritiku z názvov súborov
    "cislovanie": True,     # 01, 02... pred skladbami albumu
    "pocet": 25,            # počet výsledkov vyhľadávania (z každého zdroja)
    "aktualizacie": True,   # pri štarte skontrolovať novú verziu na GitHube
    "ciste_nazvy": True,    # odstrániť "(Official Video)" a pod., zapísať interpreta a názov zvlášť
    "obal": True,           # vložiť obal (obrázok) do MP3/M4A/FLAC
    "youtube_music": True,  # hľadať pôvodné nahrávky v YouTube Music (nie hudobné videá)
}

SKRATKY = [
    ("Ctrl+F", "písať do vyhľadávania"),
    ("Enter", "hľadať / vybrať riadok"),
    ("↑  ↓", "pohyb v zozname"),
    ("Medzerník", "vypočuť / zastaviť ukážku"),
    ("←  →", "ukážka o 10 s späť / dopredu"),
    ("Ctrl+Enter", "stiahnuť (na záložke Na kľúči zmazať)"),
    ("Ctrl+A", "vybrať všetko"),
    ("Esc", "zastaviť ukážku / zrušiť výber / späť z albumu"),
    ("Dvojklik", "otvoriť album (skladby)"),
    ("Backspace", "späť (z albumu / interpreta)"),
    ("Ctrl+1 / 2 / 3", "Pesničky / Albumy / Na kľúči"),
    ("Ctrl+D", "tmavý režim"),
    ("Ctrl + / Ctrl -", "väčšie / menšie písmo"),
    ("F11", "celá obrazovka"),
    ("F1", "tento zoznam skratiek"),
    ("Ctrl+Shift+R", "rozšírený režim"),
]


# ---------------------------------------------------------------------------
# Nastavenia a záznam (súbory v %APPDATA%\YouTubeNaMP3)
# ---------------------------------------------------------------------------
PRIECINOK_NASTAVENI = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "YouTubeNaMP3")
SUBOR_NASTAVENI = os.path.join(PRIECINOK_NASTAVENI, "nastavenia.json")
SUBOR_ZAZNAMU = os.path.join(PRIECINOK_NASTAVENI, "zaznam.txt")

log = logging.getLogger("ytmp3")


def nastav_zaznam():
    """Všetko dôležité (a hlavne chyby) sa zapisuje do zaznam.txt – max. 2 × 300 kB."""
    try:
        os.makedirs(PRIECINOK_NASTAVENI, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(SUBOR_ZAZNAMU, maxBytes=300_000, backupCount=1,
                                                 encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    except Exception:
        pass


def nacitaj_nastavenia():
    try:
        with open(SUBOR_NASTAVENI, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def uloz_nastavenia(data):
    try:
        os.makedirs(PRIECINOK_NASTAVENI, exist_ok=True)
        with open(SUBOR_NASTAVENI, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        log.exception("Nastavenia sa nepodarilo uložiť")


def najdi_deno():
    """Nájde deno. V .exe verzii leží priamo vedľa programu (sys._MEIPASS)."""
    meno = "deno.exe" if os.name == "nt" else "deno"
    if getattr(sys, "frozen", False):
        cesta = os.path.join(sys._MEIPASS, meno)
        if os.path.isfile(cesta):
            return cesta
    try:
        import deno
        return deno.find_deno_bin()
    except Exception:
        return shutil.which("deno")


def info_o_zostaveni():
    """
    zostavenie.json pribalí GitHub pri zostavení (.exe): {"verzia": ..., "datum": "2026-12-19T20:27:00Z"}.
    Pri spustení cez Python neexistuje -> aktualizácie sa nekontrolujú.
    """
    try:
        with open(os.path.join(sys._MEIPASS, "zostavenie.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def zakladne_nastavenia():
    n = {"quiet": True, "noprogress": True, "no_warnings": True,
         # pomalá / vypadávajúca wifi: skúšaj znova a pokračuj tam, kde to prestalo
         "retries": 10, "fragment_retries": 10, "extractor_retries": 3, "file_access_retries": 5,
         "socket_timeout": 30, "continuedl": True}
    deno = najdi_deno()
    if deno:
        n["js_runtimes"] = {"deno": {"path": deno}}
    return n


# ---------------------------------------------------------------------------
# Pomocné funkcie
# ---------------------------------------------------------------------------
def je_youtube(odkaz):
    host = (urlparse(odkaz).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in POVOLENE_STRANKY)


def najdi_usb_kluce():
    """Vráti zoznam USB kľúčov: [('E:\\', 'KINGSTON'), ...]."""
    kluce = []
    if os.name != "nt":
        return kluce
    k32 = ctypes.windll.kernel32
    maska = k32.GetLogicalDrives()              # každý bit = jedno písmeno disku
    for i, pismeno in enumerate(string.ascii_uppercase):
        if not maska & (1 << i):
            continue
        koren = f"{pismeno}:\\"
        if k32.GetDriveTypeW(koren) == 2:       # 2 = vymeniteľný disk (USB kľúč)
            nazov = ctypes.create_unicode_buffer(261)
            if k32.GetVolumeInformationW(koren, nazov, 261, None, None, None, None, 0):
                kluce.append((koren, nazov.value or "USB kľúč"))
    return kluce


def odober_kluc(pismeno):
    """Bezpečne odoberie USB kľúč (ako ikonka pri hodinách)."""
    prikaz = ("(New-Object -ComObject Shell.Application).Namespace(17)"
              f".ParseName('{pismeno}:').InvokeVerb('Eject')")
    subprocess.run(["powershell", "-NoProfile", "-Command", prikaz],
                   creationflags=BEZ_OKNA, timeout=30)


def ciste_meno(text, bez_diakritiky=True, max_dlzka=60):
    """
    Bezpečný názov súboru. Autorádiá nemajú rady diakritiku: 'Čerešničky' -> 'Ceresnicky'.
    S bez_diakritiky=False ostane 'Čerešničky', odstránia sa len zakázané znaky.
    """
    if bez_diakritiky:
        text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
        povolene = set(string.ascii_letters + string.digits + " -_.,()&'")
        text = "".join(z for z in text if z in povolene)
    else:
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    text = " ".join(text.split())
    return text[:max_dlzka].strip(" .") or "pesnicka"


# Doplnky v názvoch videí, ktoré do auta nepatria: (Official Video), [HD], (Lyrics)...
_SMETIE = (r"official|video|audio|lyrics?|lyric video|visuali[sz]er|music video|clip|videoclip|"
           r"hd|hq|4k|1080p|720p|remaster(?:ed)?(?: \d{4})?|full album|explicit|clean|"
           r"oficiálny|oficialny|videoklip|klip|text|s textom")


def cisty_nazov(nazov):
    """
    'Aphex Twin - Avril 14th (Official Video) [HD]' -> 'Aphex Twin - Avril 14th'
    Zátvorky s inými slovami ostanú: '(Pappy Mix)', '(feat. X)', '(Live)'.
    """
    def smetie(m):
        vnutro = m.group(1).lower()
        slova = re.split(r"[\s/|,&+-]+", vnutro)
        zvysok = [w for w in slova if w and not re.fullmatch(_SMETIE, w) and w not in ("the", "in", "music")]
        return "" if not zvysok or re.fullmatch(rf"(?:{_SMETIE})(?:\s+(?:{_SMETIE}))*", vnutro.strip()) else m.group(0)
    nazov = re.sub(r"\s*[\(\[]([^\)\]]*)[\)\]]", smetie, nazov)
    nazov = re.sub(r"\s*\|.*$", "", nazov)                     # 'Pesnička | Kanál TV' -> 'Pesnička'
    nazov = re.sub(r"\s*\b(?:official\s+)?(?:music\s+)?video\s*$", "", nazov, flags=re.I)
    nazov = re.sub(r"\s+", " ", nazov).strip(" -–—_")
    return nazov or "pesnicka"


def interpret_a_skladba(nazov, kanal=""):
    """'Aphex Twin - Avril 14th' -> ('Aphex Twin', 'Avril 14th'). Bez pomlčky: interpret = kanál."""
    for oddelovac in (" - ", " – ", " — ", " ~ "):
        if oddelovac in nazov:
            a, b = nazov.split(oddelovac, 1)
            return a.strip(), b.strip()
    kanal = re.sub(r"\s*(- Topic|VEVO|Official)\s*$", "", kanal or "", flags=re.I).strip()
    return kanal, nazov


def priprav_obal(cesta_obrazka):
    """Obrázok -> štvorec 500×500, obyčajný (baseline) JPEG – ten zvládnu aj staršie autorádiá."""
    if Image is None or not cesta_obrazka:
        return None
    obr = Image.open(cesta_obrazka).convert("RGB")
    s, v = obr.size
    strana = min(s, v)                                          # orežeme na štvorec zo stredu
    obr = obr.crop(((s - strana) // 2, (v - strana) // 2, (s + strana) // 2, (v + strana) // 2))
    obr = obr.resize((500, 500), Image.LANCZOS)
    vystup = BytesIO()
    obr.save(vystup, "JPEG", quality=85, progressive=False, optimize=False)
    return vystup.getvalue()


def zapis_znacky(subor, pripona, interpret, skladba, album=None, cislo=None, obal=None):
    """Zapíše interpreta, názov, album, číslo skladby a obal priamo do súboru (mutagen)."""
    import mutagen
    if pripona == "mp3":
        from mutagen.id3 import ID3, TIT2, TPE1, TALB, TRCK, APIC, ID3NoHeaderError
        try:
            z = ID3(subor)
        except ID3NoHeaderError:
            z = ID3()
        z.delall("APIC")
        z.add(TIT2(encoding=3, text=skladba))
        if interpret:
            z.add(TPE1(encoding=3, text=interpret))
        if album:
            z.add(TALB(encoding=3, text=album))
        if cislo:
            z.add(TRCK(encoding=3, text=str(cislo)))
        if obal:
            z.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=obal))
        z.save(subor, v2_version=3)                             # ID3v2.3 – číta ho takmer každé rádio
    elif pripona == "m4a":
        from mutagen.mp4 import MP4, MP4Cover
        z = MP4(subor)
        z["\xa9nam"] = [skladba]
        if interpret:
            z["\xa9ART"] = [interpret]
        if album:
            z["\xa9alb"] = [album]
        if cislo:
            z["trkn"] = [(cislo, 0)]
        if obal:
            z["covr"] = [MP4Cover(obal, imageformat=MP4Cover.FORMAT_JPEG)]
        z.save()
    elif pripona == "flac":
        from mutagen.flac import FLAC, Picture
        z = FLAC(subor)
        z["title"] = skladba
        if interpret:
            z["artist"] = interpret
        if album:
            z["album"] = album
        if cislo:
            z["tracknumber"] = str(cislo)
        if obal:
            z.clear_pictures()
            obrazok = Picture()
            obrazok.type, obrazok.mime, obrazok.width, obrazok.height, obrazok.depth = 3, "image/jpeg", 500, 500, 24
            obrazok.data = obal
            z.add_picture(obrazok)
        z.save()
    # WAV značky ani obal nepodporuje – názov je len v mene súboru
    return mutagen


def porovnavacie_meno(meno):
    """'03 Goralska zabava (2)' -> 'goralska zabava' – na zistenie, či už pesničku máme."""
    meno = re.sub(r"^\d{1,3} ", "", meno)
    meno = re.sub(r" \(\d+\)$", "", meno)
    return meno.lower().strip()


def volne_meno(priecinok, meno, pripona):
    """Ak súbor už existuje, pridá (2), (3)... aby sa nič neprepísalo."""
    cesta = os.path.join(priecinok, f"{meno}.{pripona}")
    n = 2
    while os.path.exists(cesta):
        cesta = os.path.join(priecinok, f"{meno} ({n}).{pripona}")
        n += 1
    return cesta


def cas(sekundy):
    if not sekundy:
        return ""
    s = int(sekundy)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def kusov(n, jeden, dva_styri, pat):
    """Slovenské skloňovanie: kusov(1,'album','albumy','albumov') -> '1 album'."""
    return f"{n} {jeden if n == 1 else dva_styri if 2 <= n <= 4 else pat}"


def cas_na_sekundy(text):
    """'3:34' -> 214"""
    try:
        return sum(int(c) * 60 ** k for k, c in enumerate(reversed(text.split(":"))))
    except (ValueError, AttributeError):
        return 0


def velkost(bajty):
    for jednotka in ("B", "kB", "MB", "GB"):
        if bajty < 1024 or jednotka == "GB":
            return f"{bajty:.1f} {jednotka}".replace(".0 ", " ").replace(".", ",")
        bajty /= 1024


def subory_na_kluci(priecinok):
    """Všetky pesničky v priečinku na kľúči (aj v podpriečinkoch albumov)."""
    vysledok = []
    if not priecinok or not os.path.isdir(priecinok):
        return vysledok
    for koren, _, subory in os.walk(priecinok):
        for s in sorted(subory):
            if s.lower().endswith(ZVUKOVE):
                cesta = os.path.join(koren, s)
                album = os.path.relpath(koren, priecinok)
                vysledok.append({
                    "nazov": os.path.splitext(s)[0],
                    "kanal": "" if album == "." else album,
                    "info": velkost(os.path.getsize(cesta)),
                    "cesta": cesta,
                })
    return vysledok


def co_uz_mame(priecinok):
    """Mená pesničiek a albumov, ktoré už na kľúči sú (na označenie „už máš“)."""
    pesnicky, albumy = set(), set()
    for s in subory_na_kluci(priecinok):
        pesnicky.add(porovnavacie_meno(s["nazov"]))
        if s["kanal"]:
            albumy.add(s["kanal"].lower())
    return pesnicky, albumy


# ---------------------------------------------------------------------------
# Práca s YouTube (všetko beží vo vedľajšom vlákne a výsledky posiela "poštou")
# ---------------------------------------------------------------------------
def nahlad_z(e):
    """Adresa malého obrázka pre výsledok vyhľadávania."""
    if e.get("thumbnails") and "googleusercontent" in (e["thumbnails"][-1].get("url") or ""):
        return re.sub(r"=w\d+-h\d+", "=w544-h544", e["thumbnails"][-1]["url"])   # obal z YouTube Music
    if e.get("ie_key") == "Youtube" or (e.get("id") and len(e.get("id", "")) == 11):
        return f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"
    obrazky = e.get("thumbnails") or []
    return obrazky[-1]["url"] if obrazky else None


def _hladaj_raz(adresa, pocet):
    n = zakladne_nastavenia()
    n["extract_flat"] = "in_playlist"           # len zoznam, nič nesťahujeme
    n["playlistend"] = pocet
    with yt_dlp.YoutubeDL(n) as ydl:
        return [e for e in (ydl.extract_info(adresa, download=False).get("entries") or []) if e]


# --- YouTube Music: vlastné čítanie výsledkov (yt-dlp pri albumoch nevracia názvy) ---
_YTM_FILTRE = {"songs": "EgWKAQIIAWoKEAoQAxAEEAkQBQ==", "albums": "EgWKAQIYAWoKEAoQAxAEEAkQBQ=="}


def _texty(stlpec):
    """Texty z jedného stĺpca riadku YouTube Music (napr. ['Aphex Twin', ' • ', 'Drukqs', ' • ', '2001'])."""
    runs = (stlpec.get("musicResponsiveListItemFlexColumnRenderer", {}).get("text", {}).get("runs") or [])
    return [r.get("text", "") for r in runs]


def ytm_hladaj(hladane, sekcia, pocet=25):
    """
    Pýta sa priamo rozhrania YouTube Music (to isté, čo používa jeho stránka) a vráti
    záznamy v rovnakom tvare ako yt-dlp: title, artists, id/url, duration, thumbnails.
    """
    telo = {"context": {"client": {"clientName": "WEB_REMIX", "clientVersion": "1.20251201.01.00",
                                   "hl": "sk", "gl": "SK"}},
            "query": hladane, "params": _YTM_FILTRE[sekcia]}
    poziadavka = urllib.request.Request(
        "https://music.youtube.com/youtubei/v1/search?prettyPrint=false", data=json.dumps(telo).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                 "Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/"})
    with urllib.request.urlopen(poziadavka, timeout=15) as r:
        data = json.loads(r.read())

    # všetky riadky výsledkov kdekoľvek v odpovedi
    riadky = []

    def prejdi(x):                                  # rekurzia: zachová poradie ako na stránke
        if isinstance(x, dict):
            if "musicResponsiveListItemRenderer" in x:
                riadky.append(x["musicResponsiveListItemRenderer"])
            else:
                for hodnota in x.values():
                    prejdi(hodnota)
        elif isinstance(x, list):
            for hodnota in x:
                prejdi(hodnota)
    prejdi(data)

    vysledky = []
    for r in riadky:
        stlpce = r.get("flexColumns") or []
        if not stlpce:
            continue
        nazov = "".join(_texty(stlpce[0])).strip()
        detail = [t.strip() for t in (_texty(stlpce[1]) if len(stlpce) > 1 else []) if t.strip() not in ("", "•")]
        obrazky = (r.get("thumbnail", {}).get("musicThumbnailRenderer", {}).get("thumbnail", {})
                   .get("thumbnails") or [])
        if not nazov:
            continue
        zaznam = {"title": nazov, "thumbnails": obrazky}
        if sekcia == "songs":
            video_id = (r.get("playlistItemData") or {}).get("videoId")
            if not video_id:
                continue
            # detail: [Interpret, Album, 3:34] (niekedy na začiatku "Song"/"Skladba")
            if detail and detail[0].lower() in ("song", "skladba", "pieseň"):
                detail = detail[1:]
            dlzka = next((t for t in reversed(detail) if re.fullmatch(r"\d+:\d\d(:\d\d)?", t)), None)
            zaznam.update({"id": video_id, "artists": detail[:1], "album": detail[1] if len(detail) > 2 else None,
                           "duration": sum(int(c) * 60 ** k for k, c in enumerate(reversed(dlzka.split(":"))))
                           if dlzka else None})
        else:
            browse = (r.get("navigationEndpoint", {}).get("browseEndpoint", {}).get("browseId")) or ""
            if not browse.startswith("MPRE"):
                continue
            # detail: [Album / EP / Singel, Interpret, 2001]
            typ = detail[0] if detail else "Album"
            interpret = detail[1] if len(detail) > 1 else ""
            rok = next((t for t in detail if re.fullmatch(r"\d{4}", t)), "")
            zaznam.update({"url": f"https://music.youtube.com/browse/{browse}", "artists": [interpret] if interpret else [],
                           "channel": interpret, "typ": typ, "rok": rok})
        vysledky.append(zaznam)
        if len(vysledky) >= pocet:
            break
    return vysledky


def _polozka_z(e, albumy, z_music):
    """Jeden výsledok vyhľadávania -> riadok do zoznamu (alebo None)."""
    if albumy:
        odkaz = e.get("url") or ""
        if not odkaz or (not z_music and "list=" not in odkaz):
            return None
        pocet_skladieb = e.get("playlist_count")
        info_text = (kusov(pocet_skladieb, "skladba", "skladby", "skladieb") if pocet_skladieb else
                     " ".join(x for x in (e.get("typ"), e.get("rok")) if x) or "album")
        if not e.get("title"):
            return None                               # bez názvu je riadok nepoužiteľný
    else:
        if not e.get("id") or not e.get("title"):
            return None
        odkaz = f"https://www.youtube.com/watch?v={e['id']}"
        info_text = cas(e.get("duration"))
    kanal = e.get("channel") or e.get("uploader") or ", ".join(e.get("artists") or []) or ""
    nazov = e.get("title") or "?"
    interpreti = (e.get("artists") or [None])[0] or (e.get("artist") or "").split(",")[0].strip()
    if z_music and not albumy and interpreti and " - " not in nazov:
        nazov = f"{interpreti} - {nazov}"            # YouTube Music dáva len názov skladby
    return {
        "nazov": nazov,
        "kanal": "♪ " + kanal if z_music and kanal else kanal,
        "info": info_text,
        "odkaz": odkaz,
        "album": albumy,
        "obrazok": nahlad_z(e),
        "pozretia": e.get("view_count"),
        # z bežného YouTube: upozorníme, keď to vyzerá na hudobné video
        "video": (not z_music and not albumy and
                  bool(re.search(r"official (music )?video|music video|videoklip|\(video\)|\[video\]",
                                 e.get("title") or "", re.I))),
    }


def vyhladaj(hladane, albumy, pocet, posta, youtube_music=True, cislo=0):
    """
    Hľadá naraz v YouTube Music (pôvodné nahrávky / oficiálne albumy) aj na bežnom YouTube
    (aby bolo výsledkov dosť). Pôvodné nahrávky idú hore, z YouTube sa pridá len to, čo tam ešte nie je.
    cislo = poradové číslo hľadania – okno zahodí výsledky starších hľadaní.
    """
    from concurrent.futures import ThreadPoolExecutor
    try:
        q = quote_plus(hladane)
        adresa_yt = (f"https://www.youtube.com/results?search_query={q}&sp=EgIQAw%253D%253D" if albumy
                     else f"ytsearch{pocet}:{hladane}")
        adresa_music = f"https://music.youtube.com/search?q={q}#{'albums' if albumy else 'songs'}"
        vlakna = ThreadPoolExecutor(2)                   # obe hľadania bežia súčasne
        try:
            # Najprv len YouTube Music (rýchla priama otázka). yt-dlp je na starom PC ťažké (rieši
            # JavaScript cez deno) – spustíme ho, len keď YouTube Music nestačí.
            buduce_music = (vlakna.submit(ytm_hladaj, hladane, "albums" if albumy else "songs", pocet)
                            if youtube_music else None)
            zaznamy_music = []
            if buduce_music:
                try:
                    zaznamy_music = buduce_music.result()
                except Exception:
                    log.info("YouTube Music (vlastné čítanie) zlyhalo", exc_info=True)
                if not zaznamy_music:                     # záloha: yt-dlp
                    try:
                        zaznamy_music = [e for e in _hladaj_raz(adresa_music, pocet) if e.get("title")]
                    except Exception:
                        log.info("YouTube Music cez yt-dlp zlyhalo", exc_info=True)
            # YouTube Music je rýchle (priama otázka); yt-dlp je pomalé. Keď YouTube Music
            # našlo dosť, na yt-dlp nečakáme – výsledky sú hneď.
            if zaznamy_music and (albumy or len(zaznamy_music) >= min(12, pocet)):
                zaznamy_yt = []
            else:
                try:
                    zaznamy_yt = _hladaj_raz(adresa_yt, pocet)
                except Exception:
                    if not zaznamy_music:
                        raise
                    zaznamy_yt = []
        finally:
            vlakna.shutdown(wait=False)

        if albumy:
            if zaznamy_music:
                zaznamy_yt = []          # oficiálne albumy z YouTube Music stačia – žiadne playlisty od ľudí
            else:
                # záloha: oficiálne albumy (playlisty OLAK5uy_…) prednostne, ostatné za nimi
                zaznamy_yt.sort(key=lambda e: 0 if "OLAK5uy_" in (e.get("url") or e.get("id") or "") else 1)
        vysledky, videne = [], set()
        for zaznamy, z_music in ((zaznamy_music, True), (zaznamy_yt, False)):
            for e in zaznamy:
                v = _polozka_z(e, albumy, z_music)
                if not v:
                    continue
                kluc = _zaklad(cisty_nazov(v["nazov"]))       # rovnaká pesnička z oboch zdrojov len raz
                if kluc in videne:
                    continue
                videne.add(kluc)
                vysledky.append(v)
        z_music = bool(zaznamy_music)
        log.info("Hľadanie %r (%s): %d z YouTube Music + %d spolu", hladane,
                 "albumy" if albumy else "pesničky", len(zaznamy_music), len(vysledky))
        posta.put(("vysledky", hladane, vysledky, z_music, cislo))
    except Exception as chyba:
        log.exception("Vyhľadávanie %r zlyhalo", hladane)
        posta.put(("chyba", f"Vyhľadávanie nefunguje:\n{chyba}", cislo))


def _porovnaj(text):
    """Text na porovnávanie: malé písmená, bez diakritiky a interpunkcie."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())


def _zaklad(nazov):
    """'Get Lucky (feat. Pharrell) [Remastered]' / 'Get Lucky ft. X' -> 'get lucky'."""
    nazov = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", nazov or "")
    nazov = re.split(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+", nazov, flags=re.I)[0]
    return _porovnaj(nazov)


def najdi_povodnu_nahravku(info):
    """
    K hudobnému videu nájde tú istú pesničku v YouTube Music (pôvodná albumová nahrávka).
    Vráti položku do zoznamu alebo None, keď nič dosť podobné nenájde.
    """
    from difflib import SequenceMatcher
    if info.get("artist") and info.get("track"):                # YouTube to o hudobnom videu často vie
        interpret, skladba = info["artist"].split(",")[0].strip(), info["track"]
    else:
        interpret, skladba = interpret_a_skladba(cisty_nazov(info.get("title") or ""),
                                                 info.get("channel") or info.get("uploader"))
    if not skladba:
        return None
    hladane = f"{interpret} {skladba}".strip()
    try:
        kandidati = ytm_hladaj(hladane, "songs", 5)
    except Exception:
        kandidati = []
    if not kandidati:
        kandidati = [k for k in _hladaj_raz(f"https://music.youtube.com/search?q={quote_plus(hladane)}#songs", 5)
                     if k.get("title")]
    najlepsi, skore = None, 0.0
    for k in kandidati:
        if not k.get("id") or k["id"] == info.get("id"):
            continue
        k_interpret = ", ".join(k.get("artists") or []) or k.get("artist") or k.get("channel") or ""
        # hlavne sa porovná základ názvu (bez zátvoriek a feat.), celý názov rozhodne pri zhode
        # – tak vyhrá "Windowlicker" nad "Windowlicker (Acid Edit)"
        podobnost_nazvu = (0.9 * SequenceMatcher(None, _zaklad(skladba), _zaklad(k.get("title"))).ratio() +
                           0.1 * SequenceMatcher(None, _porovnaj(skladba), _porovnaj(k.get("title") or "")).ratio())
        # stačí, že sedí jeden z interpretov ("Daft Punk" v "Daft Punk, Pharrell Williams")
        podobnost_interpreta = (max(SequenceMatcher(None, _porovnaj(interpret), _porovnaj(x)).ratio()
                                    for x in re.split(r",|&| and | x ", k_interpret) if x.strip())
                                if interpret and k_interpret else 0.5)
        sucet = 0.65 * podobnost_nazvu + 0.35 * podobnost_interpreta
        if sucet > skore:
            najlepsi, skore = k, sucet
    log.info("Pôvodná nahrávka k %r: %r (zhoda %.2f)", info.get("title"), najlepsi and najlepsi.get("title"), skore)
    if not najlepsi or skore < 0.72:                            # radšej nič, ako zlá pesnička
        return None
    k_interpret = (najlepsi.get("artists") or [None])[0] or interpret     # len hlavný interpret
    nazov = najlepsi.get("title") or skladba
    return {
        "nazov": f"{k_interpret} - {nazov}" if k_interpret and " - " not in nazov else nazov,
        "kanal": "♪ pôvodná nahrávka",
        "info": cas(najlepsi.get("duration")),
        "odkaz": f"https://www.youtube.com/watch?v={najlepsi['id']}",
        "album": False,
        "obrazok": nahlad_z(najlepsi),
        "pozretia": najlepsi.get("view_count"),
    }


def nacitaj_odkaz(odkaz, posta, youtube_music=True, cislo=0):
    """
    Zistí názov, kanál a dĺžku vloženého odkazu (pesnička alebo playlist/album).
    Pri videu skúsi nájsť aj pôvodnú nahrávku z YouTube Music a dá ju na prvé miesto.
    """
    try:
        n = zakladne_nastavenia()
        n["extract_flat"] = "in_playlist"
        with yt_dlp.YoutubeDL(n) as ydl:
            info = ydl.extract_info(odkaz, download=False)
        album = info.get("_type") == "playlist"
        if album:
            pocet = info.get("playlist_count") or len([e for e in info.get("entries") or [] if e])
            info_text = kusov(pocet, "skladba", "skladby", "skladieb") if pocet else "album"
        else:
            info_text = cas(info.get("duration"))
        polozka = {
            "nazov": info.get("title") or odkaz,
            "kanal": info.get("channel") or info.get("uploader") or "",
            "info": info_text,
            "odkaz": odkaz,
            "album": album,
            "pozretia": info.get("view_count"),
            "obrazok": (info.get("thumbnails") or [{}])[-1].get("url") if album else nahlad_z(info),
        }
        polozky = [polozka]
        if not album and youtube_music and "music.youtube.com" not in odkaz:
            try:
                povodna = najdi_povodnu_nahravku(info)
            except Exception:
                log.info("Hľadanie pôvodnej nahrávky zlyhalo", exc_info=True)
                povodna = None
            if povodna:
                polozka["video"] = True
                polozky = [povodna, polozka]
        posta.put(("odkaz", polozky, cislo))
    except Exception as chyba:
        log.exception("Odkaz %s sa nedal otvoriť", odkaz)
        posta.put(("chyba", f"Tento odkaz sa nedá otvoriť:\n{chyba}", cislo))


_PAMAT_ALBUMOV = {}                 # odkaz -> (info, skladby); albumy sa nemenia, netreba ich sťahovať znova


def _info_albumu(odkaz):
    """Zoznam skladieb albumu (rýchlo, bez sťahovania). Druhýkrát z pamäte."""
    if odkaz in _PAMAT_ALBUMOV:
        return _PAMAT_ALBUMOV[odkaz]
    n = zakladne_nastavenia()
    n["extract_flat"] = "in_playlist"
    with yt_dlp.YoutubeDL(n) as ydl:
        info = ydl.extract_info(odkaz, download=False)
    vysledok = (info, [e for e in (info.get("entries") or []) if e and e.get("id")])
    _PAMAT_ALBUMOV[odkaz] = vysledok
    return vysledok


def nacitaj_pocty_skladieb(albumy, kolo, posta):
    """Na pozadí zistí, koľko skladieb má každý album (4 naraz)."""
    from concurrent.futures import ThreadPoolExecutor

    def jeden(i, odkaz):
        try:
            _, skladby = _info_albumu(odkaz)
            posta.put(("pocet_skladieb", kolo, i, len(skladby)))
        except Exception:
            pass
    with ThreadPoolExecutor(4) as vlakna:
        for i, a in enumerate(albumy):
            if a.get("album"):
                vlakna.submit(jeden, i, a["odkaz"])


def nacitaj_skladby_albumu(album, posta, cislo):
    """Otvorenie albumu: skladby ako samostatné riadky, aby si z nich dalo vybrať."""
    try:
        info, skladby = _info_albumu(album["odkaz"])
        interpret = (album.get("kanal") or "").lstrip("♪ ").strip()
        nazov_albumu = re.sub(r"^(Album|EP|Single|Singel)\s*[-–]\s*", "", album.get("nazov") or info.get("title") or "")
        polozky = []
        for c, e in enumerate(skladby, start=1):
            nazov = e.get("title") or "?"
            kto = interpret or re.sub(r"\s*- Topic$", "", e.get("channel") or e.get("uploader") or "")
            if kto and " - " not in nazov:
                nazov = f"{kto} - {nazov}"
            polozky.append({
                "nazov": nazov, "kanal": f"{c}.", "info": cas(e.get("duration")),
                "odkaz": f"https://www.youtube.com/watch?v={e['id']}", "album": False,
                "obrazok": nahlad_z(e), "album_nazov": nazov_albumu, "cislo": c,
            })
        posta.put(("skladby_albumu", album, polozky, cislo))
    except Exception as chyba:
        log.exception("Album %s sa nedal otvoriť", album.get("odkaz"))
        posta.put(("chyba", f"Album sa nedal otvoriť:\n{chyba}", cislo))


def nacitaj_interpreta(meno, posta, cislo, pocet=25):
    """Stránka interpreta: jeho albumy (z YouTube Music) a pesničky. Bežný YouTube ako záloha."""
    from concurrent.futures import ThreadPoolExecutor
    from difflib import SequenceMatcher

    def je_on(kto):
        return bool(kto) and SequenceMatcher(None, _porovnaj(meno), _porovnaj(kto)).ratio() >= 0.8

    try:
        with ThreadPoolExecutor(2) as vlakna:
            b_albumy = vlakna.submit(ytm_hladaj, meno, "albums", pocet)
            b_piesne = vlakna.submit(ytm_hladaj, meno, "songs", pocet)
            try:
                albumy = [e for e in b_albumy.result() if je_on((e.get("artists") or [""])[0])]
            except Exception:
                albumy = []
            try:
                piesne = [e for e in b_piesne.result() if je_on((e.get("artists") or [""])[0])]
            except Exception:
                piesne = []
        polozky = [v for v in (_polozka_z(e, True, True) for e in albumy) if v]
        polozky += [v for v in (_polozka_z(e, False, True) for e in piesne) if v]
        if not piesne:                                      # záloha: bežný YouTube
            for e in _hladaj_raz(f"ytsearch{pocet}:{meno}", pocet):
                v = _polozka_z(e, False, False)
                if v and not any(_zaklad(cisty_nazov(v["nazov"])) == _zaklad(cisty_nazov(x["nazov"])) for x in polozky):
                    polozky.append(v)
        log.info("Interpret %r: %d albumov, %d pesničiek", meno, len(albumy), len(polozky) - len(albumy))
        posta.put(("interpret", meno, polozky, len(albumy), cislo))
    except Exception as chyba:
        log.exception("Interpret %r sa nedal načítať", meno)
        posta.put(("chyba", f"Interpreta sa nepodarilo načítať:\n{chyba}", cislo))


PRIECINOK_OBALOV = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "YouTubeNaMP3", "obaly")


def obrazok_z_pamati(adresa, rozmer):
    """Obal stiahne len raz – zmenšený ho uloží na disk a nabudúce ho vezme odtiaľ (bez internetu)."""
    import hashlib
    meno = hashlib.sha1(f"{adresa}|{rozmer[0]}x{rozmer[1]}".encode()).hexdigest() + ".jpg"
    cesta = os.path.join(PRIECINOK_OBALOV, meno)
    try:
        if os.path.exists(cesta):
            with Image.open(cesta) as o:
                return o.convert("RGB")
    except Exception:
        pass
    obr = Image.open(BytesIO(stiahni_text(adresa, timeout=10))).convert("RGB")
    s, v = obr.size                             # orežeme na požadovaný pomer a zmenšíme
    nova_v = int(s * rozmer[1] / rozmer[0])
    if nova_v < v:
        hore = (v - nova_v) // 2
        obr = obr.crop((0, hore, s, hore + nova_v))
    obr = obr.resize(rozmer, Image.LANCZOS)
    try:
        os.makedirs(PRIECINOK_OBALOV, exist_ok=True)
        obr.save(cesta, "JPEG", quality=88)
    except OSError:
        pass
    return obr


def uprac_obaly(max_suborov=3000):
    """Aby pamäť obalov nerástla donekonečna: zmaže najstaršie."""
    try:
        subory = [os.path.join(PRIECINOK_OBALOV, f) for f in os.listdir(PRIECINOK_OBALOV)]
        if len(subory) > max_suborov:
            subory.sort(key=os.path.getmtime)
            for f in subory[:len(subory) - max_suborov]:
                os.remove(f)
    except OSError:
        pass


def nacitaj_obrazky(polozky, kolo, posta):
    """Načíta náhľady – najprv tie hore (viditeľné), z pamäte na disku hneď, ostatné z internetu.
    Len 4 naraz, aby na pomalej wifi nebrzdili ostatné. PhotoImage sa robí až v hlavnom vlákne."""
    if Image is None:
        return
    from concurrent.futures import ThreadPoolExecutor

    def jeden(i, adresa):
        try:
            posta.put(("obrazok", kolo, i, obrazok_z_pamati(adresa, OBRAZOK)))
        except Exception:
            pass
    with ThreadPoolExecutor(4) as vlakna:
        for i, p in enumerate(polozky):        # poradie = zhora nadol, viditeľné idú prvé
            if p.get("obrazok"):
                vlakna.submit(jeden, i, p["obrazok"])


def nacitaj_velky_obrazok(adresa, kolo, posta, rozmer=None):
    """Väčší obrázok do detailu v bočnom paneli."""
    if Image is None or not adresa:
        return
    rozmer = rozmer or (px(272), px(153))
    try:
        adresa = adresa.replace("/mqdefault.jpg", "/hqdefault.jpg")
        posta.put(("detail_obrazok", kolo, obrazok_z_pamati(adresa, tuple(rozmer))))
    except Exception:
        pass


def pocet_pozreti(n):
    if not n:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".replace(".", ",") + " mil. pozretí"
    if n >= 1000:
        return f"{n // 1000} tis. pozretí"
    return f"{n} pozretí"


def priprav_ukazku(zdroj, je_subor, posta, vopred=False):
    """
    Pripraví celú pesničku na vypočutie ako OGG (pygame v ňom vie posúvať).
    zdroj = odkaz na YouTube (pri albume sa vezme 1. pesnička) alebo súbor na kľúči.
    """
    docasny = tempfile.mkdtemp(prefix="yt_ukazka_")
    try:
        if je_subor:
            vstup, nazov = zdroj, os.path.splitext(os.path.basename(zdroj))[0]
        else:
            n = zakladne_nastavenia()
            n.update({"format": "bestaudio/best", "outtmpl": os.path.join(docasny, "zvuk.%(ext)s"),
                      "playlist_items": "1", "noplaylist": True})
            with yt_dlp.YoutubeDL(n) as ydl:
                info = ydl.extract_info(zdroj, download=True)
            if info and info.get("entries"):
                info = next((e for e in info["entries"] if e), None)
            subory = [f for f in os.listdir(docasny) if f.startswith("zvuk.")]
            if not info or not subory:
                raise RuntimeError("Ukážku sa nepodarilo načítať.")
            vstup, nazov = os.path.join(docasny, subory[0]), info.get("title", "")

        ogg = os.path.join(docasny, "ukazka.ogg")
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-i", vstup, "-vn", "-ac", "2", "-ar", "44100",
                        "-c:a", "libvorbis", "-q:a", "4", ogg], check=True, creationflags=BEZ_OKNA)
        vypis = subprocess.run([FFMPEG, "-i", ogg], capture_output=True, text=True,
                               creationflags=BEZ_OKNA).stderr
        h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", vypis).groups()
        dlzka = int(h) * 3600 + int(m) * 60 + float(s)
        posta.put(("ukazka_vopred" if vopred else "ukazka", ogg, nazov, dlzka, docasny) +
                  ((zdroj,) if vopred else ()))
    except Exception as chyba:
        shutil.rmtree(docasny, ignore_errors=True)
        if vopred:                                 # nevadí – pri kliknutí sa skúsi normálne
            posta.put(("ukazka_vopred_zlyhala", zdroj))
            return
        log.exception("Ukážka %s zlyhala", zdroj)
        posta.put(("chyba_ukazky", f"Ukážka nefunguje:\n{chyba}"))


# ---------------------------------------------------------------------------
# Kontrola kľúča: poškodené súbory, chýbajúci obal a značky
# ---------------------------------------------------------------------------
def kontroluj_subor(cesta):
    """Vráti zoznam problémov jedného súboru, napr. ['bez obalu']. Prázdny zoznam = všetko OK."""
    import mutagen
    if os.path.getsize(cesta) == 0:
        return ["prázdny súbor"]
    try:
        m = mutagen.File(cesta)
    except Exception:
        m = None
    if m is None or not getattr(m, "info", None) or (getattr(m.info, "length", 0) or 0) < 1:
        return ["poškodený"]
    # celé dekódovanie: zachytí aj súbory, ktoré sa v strede zaseknú alebo skončia skôr
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-v", "error", "-i", cesta, "-map", "0:a",
                            "-f", "null", "-progress", "pipe:1", "-"],
                           capture_output=True, text=True, timeout=120, creationflags=BEZ_OKNA)
        if r.returncode != 0 or len([l for l in r.stderr.splitlines() if l.strip()]) > 2:
            return ["poškodený"]
        # useknutý súbor sa dekóduje bez chyby, len je kratší, ako hovorí jeho hlavička
        prehrane = re.findall(r"out_time_us=(\d+)", r.stdout)
        if prehrane and m.info.length > 10 and int(prehrane[-1]) / 1e6 < m.info.length * 0.9 - 2:
            return ["poškodený (neúplný)"]
    except subprocess.TimeoutExpired:
        return ["poškodený"]
    problemy = []
    pripona = cesta.rsplit(".", 1)[-1].lower()
    tagy = m.tags
    if pripona == "mp3":
        ma_obal = bool(tagy and tagy.getall("APIC"))
        ma_nazov = bool(tagy and tagy.get("TIT2") and tagy.get("TPE1"))
    elif pripona == "m4a":
        ma_obal = bool(tagy and tagy.get("covr"))
        ma_nazov = bool(tagy and tagy.get("\xa9nam") and tagy.get("\xa9ART"))
    elif pripona == "flac":
        ma_obal = bool(m.pictures)
        ma_nazov = bool(tagy and tagy.get("title") and tagy.get("artist"))
    else:
        return []                                   # WAV a iné nemajú obal ani značky
    if not ma_obal:
        problemy.append("bez obalu")
    if not ma_nazov:
        problemy.append("bez názvu")
    return problemy


def skontroluj_kluc(subory, kolo, posta):
    """Skontroluje všetky súbory (2 naraz) a priebežne posiela výsledky."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    hotove = 0
    with ThreadPoolExecutor(2) as vlakna:
        buduce = {vlakna.submit(kontroluj_subor, s["cesta"]): i for i, s in enumerate(subory)}
        for b in as_completed(buduce):
            hotove += 1
            try:
                problemy = b.result()
            except Exception:
                problemy = ["poškodený"]
            posta.put(("kontrola", kolo, buduce[b], problemy, hotove, len(subory)))
    posta.put(("kontrola_hotova", kolo))


def _meno_zo_suboru(cesta):
    """'E:\\Hudba\\Drukqs\\09 Aphex Twin - Avril 14th (2).mp3' -> ('Aphex Twin - Avril 14th', 'Drukqs', 9)"""
    stem = os.path.splitext(os.path.basename(cesta))[0]
    cislo = re.match(r"^(\d{1,3}) ", stem)
    meno = re.sub(r" \(\d+\)$", "", re.sub(r"^\d{1,3} ", "", stem))     # bez čísla skladby a "(2)"
    priecinok = os.path.basename(os.path.dirname(cesta))
    return meno, priecinok, int(cislo.group(1)) if cislo else None


def oprav_subory(polozky, korenovy_priecinok, posta):
    """
    Doplní obal a značky (nájde pesničku na YouTube Music podľa mena súboru).
    Poškodené súbory pošle naspäť oknu, aby ich zaradilo do fronty na nové stiahnutie.
    """
    for i, p in polozky:
        meno, priecinok, cislo = _meno_zo_suboru(p["cesta"])
        album = priecinok if os.path.normpath(os.path.dirname(p["cesta"])) != os.path.normpath(korenovy_priecinok) \
            else None
        try:
            interpret, skladba = interpret_a_skladba(meno)
            najdena = najdi_povodnu_nahravku({"title": meno, "channel": interpret, "id": None})
            if not najdena and " - " not in meno and album:
                najdena = najdi_povodnu_nahravku({"title": f"{album} {meno}", "channel": "", "id": None})
            if "poškodený" in p.get("problem", "") or "prázdny" in p.get("problem", ""):
                if not najdena:
                    posta.put(("oprava", i, "✕ nenašiel som na YouTube"))
                    continue
                najdena.update({"nahradit": p["cesta"], "album_nazov": album, "cislo": cislo})
                posta.put(("oprava_stiahnut", i, najdena))
                continue
            obal = None
            if najdena and najdena.get("obrazok") and Image is not None:
                adresa = najdena["obrazok"].replace("/mqdefault.jpg", "/hqdefault.jpg")
                docasny = os.path.join(tempfile.mkdtemp(prefix="yt_obal_"), "obal.jpg")
                with open(docasny, "wb") as f:
                    f.write(stiahni_text(adresa))
                obal = priprav_obal(docasny)
                shutil.rmtree(os.path.dirname(docasny), ignore_errors=True)
            if najdena and " - " in najdena["nazov"]:
                interpret, skladba = interpret_a_skladba(najdena["nazov"])
            if not obal and not interpret:
                posta.put(("oprava", i, "✕ nenašiel som na YouTube"))
                continue
            zapis_znacky(p["cesta"], p["cesta"].rsplit(".", 1)[-1].lower(), interpret, skladba, album, cislo, obal)
            log.info("Opravené značky/obal: %s", p["cesta"])
            posta.put(("oprava", i, "✓ opravené" if obal else "✓ doplnený názov (obal sa nenašiel)"))
        except Exception as chyba:
            log.exception("Oprava %s zlyhala", p["cesta"])
            posta.put(("oprava", i, f"✕ {chyba}"[:40]))
    posta.put(("oprava_hotova",))


def nacitaj_text_piesne(nazov, dlzka, kolo, posta):
    """Text pesničky z LRCLIB (zadarmo, bez registrácie). Časovaný text sa zvýrazňuje s hudbou."""
    try:
        interpret, skladba = interpret_a_skladba(cisty_nazov(nazov))
        skladba = re.sub(r"\s*[\(\[].*?[\)\]]", "", skladba).strip()        # bez (feat. ...) a pod.
        parametre = {"artist_name": interpret, "track_name": skladba}
        if dlzka:
            parametre["duration"] = int(dlzka)
        from urllib.parse import urlencode
        zaznam = None
        try:
            zaznam = json.loads(stiahni_text("https://lrclib.net/api/get?" + urlencode(parametre), timeout=10))
        except Exception:
            pass
        if not zaznam or not (zaznam.get("syncedLyrics") or zaznam.get("plainLyrics")):
            najdene = json.loads(stiahni_text("https://lrclib.net/api/search?" +
                                              urlencode({"q": f"{interpret} {skladba}"}), timeout=10))
            zaznam = next((z for z in najdene if z.get("syncedLyrics") or z.get("plainLyrics")), None)
        if not zaznam:
            posta.put(("text_piesne", kolo, nazov, [], False))
            return
        if zaznam.get("instrumental"):
            posta.put(("text_piesne", kolo, nazov, [(None, "♪ inštrumentálna skladba")], False))
            return
        riadky = []
        if zaznam.get("syncedLyrics"):
            for r in zaznam["syncedLyrics"].splitlines():
                m = re.match(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)", r)
                if m:
                    riadky.append((int(m.group(1)) * 60 + float(m.group(2)), m.group(3).strip()))
            posta.put(("text_piesne", kolo, nazov, riadky, True))
        else:
            posta.put(("text_piesne", kolo, nazov, [(None, r) for r in zaznam["plainLyrics"].splitlines()], False))
    except Exception:
        log.info("Text pesničky sa nepodarilo načítať", exc_info=True)
        posta.put(("text_piesne", kolo, nazov, [], False))


def vyber_na_naplnenie(interpreti, limit_bajtov, mb_za_minutu, na_interpreta, uz_mame, posta):
    """
    Vyberie najlepšie pesničky zadaných interpretov, ktoré ešte nie sú na kľúči, a zamieša ich
    tak, aby za sebou nešli dve od rovnakého interpreta. Zastaví sa pri limite miesta.
    """
    import random
    from concurrent.futures import ThreadPoolExecutor
    from difflib import SequenceMatcher

    def piesne_od(meno):
        try:
            zaznamy = [e for e in ytm_hladaj(meno, "songs", na_interpreta * 2)
                       if SequenceMatcher(None, _porovnaj(meno), _porovnaj((e.get("artists") or [""])[0])).ratio() >= 0.8]
            polozky = [_polozka_z(e, False, True) for e in zaznamy]
        except Exception:
            polozky = []
        if not polozky:                                         # záloha: bežný YouTube
            try:
                polozky = [_polozka_z(e, False, False) for e in _hladaj_raz(f"ytsearch{na_interpreta * 2}:{meno}",
                                                                              na_interpreta * 2)]
            except Exception:
                polozky = []
        vysledok, videne = [], set()
        for v in polozky:
            if not v or v.get("video"):
                continue
            kluc = _zaklad(cisty_nazov(v["nazov"]))
            if kluc in videne or ciste_meno(cisty_nazov(v["nazov"])).lower() in uz_mame:
                continue
            dlzka = cas_na_sekundy(v["info"])
            if dlzka and (dlzka < 60 or dlzka > 15 * 60):         # bez úryvkov a hodinových mixov
                continue
            videne.add(kluc)
            vysledok.append(v)
        return vysledok[:na_interpreta]

    try:
        with ThreadPoolExecutor(4) as vlakna:
            zoznamy = [z for z in vlakna.map(piesne_od, interpreti) if z]
        vybrane, spolu = [], 0
        while any(zoznamy):
            poradie = [z for z in zoznamy if z]
            random.shuffle(poradie)                             # každé kolo iné poradie interpretov
            if vybrane and len(poradie) > 1:
                posledny = vybrane[-1]["nazov"].split(" - ")[0]
                if poradie[0][0]["nazov"].split(" - ")[0] == posledny:
                    poradie.append(poradie.pop(0))              # nie dve od toho istého za sebou
            for z in poradie:
                v = z.pop(0)
                velkost_p = (cas_na_sekundy(v["info"]) or 230) / 60 * mb_za_minutu * 1024 * 1024
                if spolu + velkost_p > limit_bajtov:
                    zoznamy = []
                    break
                vybrane.append(v)
                spolu += velkost_p
        posta.put(("naplnenie", vybrane, spolu))
    except Exception as chyba:
        log.exception("Naplnenie kľúča zlyhalo")
        posta.put(("chyba", f"Výber pesničiek sa nepodaril:\n{chyba}", getattr(posta, "cislo", 0)))


class Zrusene(Exception):
    pass


def zmeraj_hlasitost(subor):
    """Integrovaná hlasitosť v LUFS (ako loudnorm, ale len meranie – oveľa rýchlejšie)."""
    vystup = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", subor, "-vn",
                             "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                            capture_output=True, text=True, errors="replace", creationflags=BEZ_OKNA).stderr
    hodnoty = re.findall(r"I:\s+(-?[\d.]+) LUFS", vystup)
    return float(hodnoty[-1]) if hodnoty else None


def meranie_hlasitosti(ydl, ciel_lufs):
    """Spracovanie pre yt-dlp, ktoré beží PRED prevodom: zmeria pesničku a nastaví zosilnenie."""
    from yt_dlp.postprocessor.common import PostProcessor

    class Meranie(PostProcessor):
        def run(self, info):
            argumenty = ["-ar", "44100"]
            try:
                lufs = zmeraj_hlasitost(info["filepath"])
                if lufs is not None and lufs > -70:
                    zisk = max(-20.0, min(24.0, ciel_lufs - lufs))
                    # alimiter: keď zosilnenie vytiahne špičky nad 0 dB, jemne ich stlačí (bez praskania)
                    argumenty = ["-af", f"volume={zisk:.2f}dB,alimiter=limit=0.95:attack=5:release=50:level=disabled",
                                 "-ar", "44100"]
                    log.info("Hlasitosť %.1f LUFS -> zosilnenie %+.1f dB", lufs, zisk)
            except Exception:
                log.warning("Meranie hlasitosti zlyhalo", exc_info=True)
            self._downloader.params.setdefault("postprocessor_args", {})["extractaudio"] = argumenty
            return [], info

    return Meranie(ydl)


def stiahni_polozku(uloha, posta, zrus):
    """Stiahne jednu pesničku alebo celý album. Vráti počet uložených súborov."""
    polozka, cielovy_priecinok, volby = uloha["polozka"], uloha["ciel"], uloha["volby"]
    _, kodek, kvalita, pripona, _ = FORMATY[uloha["format"]]
    docasny = tempfile.mkdtemp(prefix="yt_mp3_")
    posledne = {"percent": -1}

    def pri_stahovani(d):
        if zrus.is_set():
            raise yt_dlp.utils.DownloadCancelled("Zrušené")          # takto sa dá yt-dlp zastaviť
        info = d.get("info_dict", {})
        poradie = ""
        if info.get("playlist_index") and info.get("n_entries"):
            poradie = f"  ({info['playlist_index']}/{info['n_entries']})"
        if d["status"] == "downloading":
            spolu = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            percent = int(d.get("downloaded_bytes", 0) * 100 / spolu) if spolu else 0
            if percent == posledne["percent"]:
                return                                 # bez zmeny – okno zbytočne neprekresľujeme
            posledne["percent"] = percent
            posta.put(("priebeh", f"{info.get('title', '')}{poradie}", percent, uloha))
        elif d["status"] == "finished":
            posta.put(("priebeh", f"Upravujem zvuk{poradie}", 100, uloha))

    prevod = {"key": "FFmpegExtractAudio", "preferredcodec": kodek}
    if kvalita:
        prevod["preferredquality"] = kvalita
    spracovanie = [prevod]
    if kodek != "wav":
        spracovanie.append({"key": "FFmpegMetadata"})   # názov a interpret do súboru

    n = zakladne_nastavenia()
    n.update({
        "format": "bestaudio/best",
        "outtmpl": os.path.join(docasny, "%(id)s.%(ext)s"),
        "ffmpeg_location": FFMPEG,
        "postprocessors": spracovanie,
        "progress_hooks": [pri_stahovani],
        "ignoreerrors": True,                   # keď jedna pesnička albumu zlyhá, ide sa ďalej
    })
    if volby.get("obal", True) and kodek != "wav":
        n["writethumbnail"] = True              # obrázok sa uloží vedľa ako ID.webp / ID.jpg
    if volby["hlasitost"]:
        # Rovnaká hlasitosť RÝCHLO: filter loudnorm vnútorne prevzorkuje na 192 kHz a na starom PC
        # je veľmi pomalý. Namiesto neho hlasitosť najprv len zmeriame (ebur128 – rýchle) a pri
        # prevode ju posunieme obyčajným zosilnením (volume) + jemným limiterom proti skresleniu.
        n["postprocessor_args"] = {"extractaudio": ["-ar", "44100"]}
        n["postprocessors"] = []                          # pridáme ich nižšie v správnom poradí

    try:
        if zrus.is_set():
            raise Zrusene()
        try:
            with yt_dlp.YoutubeDL(n) as ydl:
                if volby["hlasitost"]:
                    ydl.add_post_processor(meranie_hlasitosti(ydl, volby["lufs"]), when="post_process")
                    for pp in spracovanie:
                        trieda = yt_dlp.postprocessor.get_postprocessor(pp["key"])
                        argumenty = {k: v for k, v in pp.items() if k != "key"}
                        ydl.add_post_processor(trieda(ydl, **argumenty), when="post_process")
                info = ydl.extract_info(polozka["odkaz"], download=True)
        except yt_dlp.utils.DownloadCancelled:
            raise Zrusene()
        if not info:
            raise RuntimeError("Nedá sa stiahnuť (možno len pre Premium alebo s vekovým obmedzením).")

        je_album = info.get("_type") == "playlist"
        ciel = cielovy_priecinok
        if je_album:
            nazov_priecinka = re.sub(r"^(Album|EP|Single|Singel)\s*[-–]\s*", "", info.get("title") or "Album")
            ciel = os.path.join(cielovy_priecinok, ciste_meno(nazov_priecinka, volby["diakritika"]))
        os.makedirs(ciel, exist_ok=True)

        ulozene = 0
        pesnicky = [e for e in (info.get("entries") or [info]) if e]
        nazov_albumu = re.sub(r"^(Album|EP|Single|Singel)\s*[-–]\s*", "", cisty_nazov(info.get("title", ""))) \
            if je_album else polozka.get("album_nazov")
        if polozka.get("nahradit"):
            ciel = os.path.dirname(polozka["nahradit"])
        elif not je_album and polozka.get("album_nazov"):     # jedna skladba vybraná z otvoreného albumu
            ciel = os.path.join(cielovy_priecinok, ciste_meno(polozka["album_nazov"], volby["diakritika"]))
            os.makedirs(ciel, exist_ok=True)
        for i, p in enumerate(pesnicky, start=1):
            subor = os.path.join(docasny, f"{p['id']}.{pripona}")
            if not os.path.exists(subor):
                continue
            nazov = p.get("title", "pesnicka")
            interpreti = (p.get("artists") or [None])[0] or (p.get("artist") or "").split(",")[0].strip()
            if interpreti and " - " not in nazov:          # aj v albume: "01 Aphex Twin - Xtal"
                nazov = f"{interpreti} - {nazov}"           # pesnička z YouTube Music: doplníme interpreta
            if volby.get("ciste_nazvy", True):
                nazov = cisty_nazov(nazov)
            try:
                interpret, skladba = interpret_a_skladba(nazov, p.get("artist") or p.get("channel") or p.get("uploader"))
                obrazok = next((os.path.join(docasny, f) for f in os.listdir(docasny)
                                if f.startswith(p["id"] + ".") and f.rsplit(".", 1)[-1].lower() in ("webp", "jpg", "jpeg", "png")),
                               None)
                obal = priprav_obal(obrazok) if volby.get("obal", True) else None
                if volby.get("ciste_nazvy", True) or obal:
                    zapis_znacky(subor, pripona, interpret, skladba, nazov_albumu,
                                 i if je_album else polozka.get("cislo"), obal)
            except Exception:
                log.warning("Značky/obal pre %s sa nepodarilo zapísať", nazov, exc_info=True)
            meno = ciste_meno(nazov, volby["diakritika"])
            if je_album and volby["cislovanie"]:
                meno = f"{i:02d} {meno}"     # 01, 02... aby hrali v poradí
            elif polozka.get("cislo") and volby["cislovanie"]:
                meno = f"{polozka['cislo']:0{polozka.get('sirka_cisla', 2)}d} {meno}"
            if polozka.get("nahradit"):                       # oprava poškodeného súboru: rovnaké meno a miesto
                stary = polozka["nahradit"]
                novy = os.path.splitext(stary)[0] + "." + pripona
                if os.path.exists(stary):
                    os.remove(stary)
                if os.path.exists(novy):
                    os.remove(novy)
                shutil.move(subor, novy)
            else:
                shutil.move(subor, volne_meno(ciel, meno, pripona))
            ulozene += 1
        if ulozene == 0:
            raise RuntimeError("Nedá sa stiahnuť (možno len pre Premium alebo s vekovým obmedzením).")
        log.info("Stiahnuté: %s -> %s (%d súborov, %s)", polozka["nazov"], ciel, ulozene, FORMATY[uloha["format"]][0])
        return ulozene
    finally:
        shutil.rmtree(docasny, ignore_errors=True)


SUCASNE_STAHOVANIA = 2


def pockaj_na_kluc(uloha, posta, zrus):
    """Keď kľúč počas sťahovania vytiahnu, nečakáme chybu – počkáme, kým ho zastrčia späť."""
    if os.path.isdir(uloha["ciel"]):
        return
    koren = os.path.splitdrive(uloha["ciel"])[0] or uloha["ciel"]
    posta.put(("kluc_chyba", koren))
    while not os.path.isdir(uloha["ciel"]):
        if zrus.is_set():
            raise Zrusene()
        time.sleep(1)
    posta.put(("kluc_spat", koren))


def stahovac(fronta, posta, zrus):
    """Beží stále v pozadí: berie úlohy z fronty a sťahuje ich jednu po druhej."""
    while True:
        uloha = fronta.get()
        posta.put(("zacina", uloha))
        try:
            pocet = None
            for pokus in range(3):
                pockaj_na_kluc(uloha, posta, zrus)
                try:
                    pocet = stiahni_polozku(uloha, posta, zrus)
                    break
                except Zrusene:
                    raise
                except Exception as chyba:
                    text = str(chyba).lower()
                    natrvalo = any(s in text for s in ("premium", "sign in", "private", "unavailable",
                                                       "copyright", "nedá sa stiahnuť"))
                    if natrvalo or pokus == 2:
                        if not os.path.isdir(uloha["ciel"]):
                            if pokus < 2:
                                continue           # kľúč vytiahnutý – pockaj_na_kluc v ďalšom kole
                        raise
                    log.warning("Pokus %d zlyhal (%s), skúšam znova", pokus + 1, chyba)
                    posta.put(("priebeh", "Spojenie vypadlo – skúšam znova…", 0, uloha))
                    for _ in range(5 * (pokus + 1)):     # 5 s, potom 10 s
                        if zrus.is_set():
                            raise Zrusene()
                        time.sleep(1)
            posta.put(("hotova", uloha, pocet))
        except Zrusene:
            log.info("Zrušené: %s", uloha["polozka"]["nazov"])
            posta.put(("zrusena", uloha))
        except Exception as chyba:
            log.exception("Sťahovanie %s zlyhalo", uloha["polozka"].get("odkaz"))
            posta.put(("zlyhala", uloha, str(chyba)))


def stiahni_text(adresa, timeout=15):
    poziadavka = urllib.request.Request(adresa, headers={"User-Agent": f"YouTubeNaMP3/{VERZIA}",
                                                         "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(poziadavka, timeout=timeout) as r:
        return r.read()


def je_odkaz_na_vydanie(adresa):
    """Bezpečnosť: aktualizáciu berieme len z Releases nášho repozitára na github.com."""
    u = urlparse(adresa)
    return u.scheme == "https" and u.hostname == "github.com" and u.path.lower().startswith(
        f"/{REPO.lower()}/releases/download/")


def skontroluj_aktualizaciu(datum_zostavenia, posta):
    """Pozrie najnovšie vydanie na GitHube. Je novšie ako toto zostavenie? -> ponúkneme ho."""
    try:
        vydanie = json.loads(stiahni_text(f"https://api.github.com/repos/{REPO}/releases/latest"))
        exe = next((a for a in vydanie.get("assets", []) if a["name"].lower().endswith(".exe")), None)
        sha = next((a for a in vydanie.get("assets", []) if a["name"].lower().endswith(".sha256")), None)
        if not exe or not sha:
            return
        # o pár minút neskôr = to isté zostavenie (vydanie sa vytvorí až po zostavení)
        if vydanie["published_at"][:16] > datum_zostavenia[:16] and \
                vydanie["published_at"] > posun_cas(datum_zostavenia, 15):
            posta.put(("nova_verzia", {"nazov": vydanie.get("name") or vydanie["tag_name"],
                                       "exe": exe["browser_download_url"], "sha": sha["browser_download_url"],
                                       "velkost": exe.get("size", 0)}))
    except Exception:
        log.info("Kontrola aktualizácie sa nepodarila", exc_info=True)


def posun_cas(iso, minuty):
    """'2026-12-19T20:27:00Z' + 15 min -> '2026-12-19T20:42:00Z' (na porovnanie textov)."""
    from datetime import datetime, timedelta, timezone
    d = datetime.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc) + timedelta(minutes=minuty)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def stiahni_aktualizaciu(info, posta):
    """Stiahne inštalátor, overí jeho SHA-256 a pošle cestu k nemu."""
    import hashlib
    try:
        if not (je_odkaz_na_vydanie(info["exe"]) and je_odkaz_na_vydanie(info["sha"])):
            raise RuntimeError("Neočakávaná adresa aktualizácie.")
        ocakavany = stiahni_text(info["sha"]).decode().split()[0].lower()
        cesta = os.path.join(tempfile.mkdtemp(prefix="yt_mp3_aktualizacia_"), "YouTube-na-MP3-Instalator.exe")
        hash_ = hashlib.sha256()
        poziadavka = urllib.request.Request(info["exe"], headers={"User-Agent": f"YouTubeNaMP3/{VERZIA}"})
        with urllib.request.urlopen(poziadavka, timeout=30) as r, open(cesta, "wb") as f:
            spolu, stiahnute = int(r.headers.get("Content-Length") or info.get("velkost") or 0), 0
            while True:
                kus = r.read(256 * 1024)
                if not kus:
                    break
                f.write(kus)
                hash_.update(kus)
                stiahnute += len(kus)
                if spolu:
                    posta.put(("priebeh_aktualizacie", int(stiahnute * 100 / spolu)))
        if hash_.hexdigest().lower() != ocakavany:
            os.remove(cesta)
            raise RuntimeError("Stiahnutý súbor nesedí s kontrolným súčtom SHA-256 – inštalácia zrušená.")
        log.info("Aktualizácia %s stiahnutá a overená", info["nazov"])
        posta.put(("aktualizacia_pripravena", cesta))
    except Exception as chyba:
        log.exception("Aktualizácia zlyhala")
        posta.put(("chyba_aktualizacie", str(chyba)))


def test_youtube(posta):
    """Rozšírený režim: rýchlo overí, či vyhľadávanie na YouTube funguje."""
    try:
        n = zakladne_nastavenia()
        n["extract_flat"] = "in_playlist"
        with yt_dlp.YoutubeDL(n) as ydl:
            info = ydl.extract_info("ytsearch1:test", download=False)
        ok = bool([e for e in info.get("entries") or [] if e])
        posta.put(("test", ok, "YouTube funguje ✓" if ok else "YouTube nevrátil žiadny výsledok"))
    except Exception as chyba:
        log.exception("Test YouTube zlyhal")
        posta.put(("test", False, f"Chyba: {chyba}"))


def aktualizuj_ytdlp(posta):
    """Rozšírený režim: aktualizuje yt-dlp cez pip (len keď nebežíme ako .exe)."""
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp[default]"],
                           capture_output=True, text=True, creationflags=BEZ_OKNA, timeout=300)
        ok = r.returncode == 0
        log.info("Aktualizácia yt-dlp: %s", "OK" if ok else r.stderr[-500:])
        posta.put(("aktualizacia", ok, "Aktualizované – reštartuj program." if ok else r.stderr[-300:]))
    except Exception as chyba:
        posta.put(("aktualizacia", False, str(chyba)))


# ---------------------------------------------------------------------------
# Farby: svetlý a tmavý režim (Windows 10). F = práve používané farby.
# ---------------------------------------------------------------------------
# Svetlý: biela, čierna, jedna červená (švajčiarsky štýl). Tmavý: čistá čierna a biela.
SVETLA = {
    "pozadie": "#ffffff", "text": "#111111", "sivy": "#6e6e6e", "napoveda": "#a0a0a0",
    "okraj": "#e4e4e4", "pole_okraj": "#111111",
    "tlacidlo": "#ffffff", "tlacidlo_hover": "#f2f2f2", "tlacidlo_stlacene": "#e6e6e6",
    "tlacidlo_vypnute": "#ffffff", "text_vypnute": "#b5b5b5", "tlacidlo_okraj": "#111111",
    "riadok_vybrany": "#f4f4f4", "riadok_zmazat": "#fdeced", "riadok_aktivny": "#fafafa",
    "lista": "#e4e4e4", "obrazok": "#111111",
    "modra": "#e3262f", "modra_hover": "#ec3e46", "modra_stlacena": "#c11c24", "modra_vypnuta": "#efefef",
    "na_akcente": "#ffffff", "modry_text": "#111111", "zelena": "#111111",
    "cervena": "#e3262f", "cervena_hover": "#ec3e46", "cervena_stlacena": "#c11c24",
    "cervena_vypnuta": "#efefef", "cerveny_text": "#e3262f",
}
TMAVA = {
    "pozadie": "#000000", "text": "#ffffff", "sivy": "#8a8a8a", "napoveda": "#5c5c5c",
    "okraj": "#1f1f1f", "pole_okraj": "#ffffff",
    "tlacidlo": "#000000", "tlacidlo_hover": "#141414", "tlacidlo_stlacene": "#222222",
    "tlacidlo_vypnute": "#000000", "text_vypnute": "#4a4a4a", "tlacidlo_okraj": "#5c5c5c",
    "riadok_vybrany": "#161616", "riadok_zmazat": "#2a0d0e", "riadok_aktivny": "#0c0c0c",
    "lista": "#2a2a2a", "obrazok": "#ffffff",
    "modra": "#ffffff", "modra_hover": "#e6e6e6", "modra_stlacena": "#cccccc", "modra_vypnuta": "#1a1a1a",
    "na_akcente": "#000000", "modry_text": "#ffffff", "zelena": "#ffffff",
    "cervena": "#ff3b30", "cervena_hover": "#ff5a50", "cervena_stlacena": "#d92b21",
    "cervena_vypnuta": "#1a1a1a", "cerveny_text": "#ff5a50",
}
F = dict(SVETLA)
PISMO = "Segoe UI"

# Pomenované písma: keď zmeníme ich veľkosť, zmení sa naraz v celom okne.
VELKOSTI = {"maly": 10, "normal": 12, "pole": 16, "tlacidlo": 13, "nadpis": 18, "velky": 26,
            "zalozka": 12, "zalozka_hrube": 12, "hrube": 12}


def vytvor_pisma(okno):
    pisma = {}
    for meno, velkost_p in VELKOSTI.items():
        hrube = meno in ("tlacidlo", "nadpis", "velky", "zalozka_hrube", "hrube")
        pisma[meno] = tkfont.Font(okno, name=f"p_{meno}", family=PISMO, size=velkost_p,
                                  weight="bold" if hrube else "normal")
    return pisma


def nastav_styl(okno, zvacsenie=1.0):
    s = ttk.Style(okno)
    s.theme_use("clam")       # jednoduchá téma, ktorú vieme celú prefarbiť
    s.configure(".", background=F["pozadie"], foreground=F["text"], font="p_normal",
                bordercolor=F["okraj"], lightcolor=F["pozadie"], darkcolor=F["pozadie"], focuscolor=F["modra"],
                fieldbackground=F["pozadie"], insertcolor=F["text"], selectbackground=F["modra"],
                selectforeground=F["na_akcente"], troughcolor=F["lista"])
    s.configure("TFrame", background=F["pozadie"])
    s.configure("TLabel", background=F["pozadie"], foreground=F["text"], font="p_normal")
    s.configure("Nadpis.TLabel", font="p_nadpis")
    s.configure("Hrube.TLabel", font="p_hrube")
    s.configure("Maly.TLabel", foreground=F["sivy"], font="p_maly")
    s.configure("Odkaz.TLabel", foreground=F["modry_text"], font="p_maly")
    s.configure("Banner.TFrame", background=F["riadok_vybrany"])
    s.configure("Banner.TLabel", background=F["riadok_vybrany"], foreground=F["text"], font="p_maly")
    s.configure("BannerOdkaz.TLabel", background=F["riadok_vybrany"], foreground=F["modry_text"],
                font=("p_hrube"))
    s.configure("Detail.TLabel", font="p_hrube")
    s.configure("Sekcia.TLabel", foreground=F["sivy"], font="p_maly")
    s.configure("Velky.TLabel", font="p_velky")
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.configure("Detail.TButton", padding=(10, 5))

    s.configure("TButton", background=F["tlacidlo"], foreground=F["text"], borderwidth=1,
                bordercolor=F["tlacidlo_okraj"], lightcolor=F["tlacidlo"], darkcolor=F["tlacidlo"],
                padding=(14, 7), relief="flat", font="p_maly")
    s.map("TButton", background=[("disabled", F["tlacidlo_vypnute"]), ("pressed", F["tlacidlo_stlacene"]),
                                 ("active", F["tlacidlo_hover"])],
          foreground=[("disabled", F["text_vypnute"])],
          bordercolor=[("disabled", F["okraj"])])

    for meno, k in (("Hlavne", "modra"), ("Zmazat", "cervena")):
        s.configure(f"{meno}.TButton", background=F[k], foreground=F["na_akcente"] if k == "modra" else "#ffffff",
                    bordercolor=F[k], lightcolor=F[k], darkcolor=F[k],
                    font="p_tlacidlo", padding=(20, 12))
        s.map(f"{meno}.TButton",
              background=[("disabled", F[k + "_vypnuta"]), ("pressed", F[k + "_stlacena"]), ("active", F[k + "_hover"])],
              foreground=[("disabled", F["text_vypnute"])],
              bordercolor=[("active", F[k + "_hover"]), ("disabled", F[k + "_vypnuta"])])

    for widget in ("TCombobox", "TSpinbox", "TEntry"):
        s.configure(widget, fieldbackground=F["pozadie"], background=F["tlacidlo"], foreground=F["text"],
                    arrowcolor=F["text"], padding=(8, 5), bordercolor=F["pole_okraj"],
                    lightcolor=F["pozadie"], darkcolor=F["pozadie"], insertcolor=F["text"])
        s.map(widget, fieldbackground=[("readonly", F["pozadie"])], selectbackground=[("readonly", F["pozadie"])],
              selectforeground=[("readonly", F["text"])], foreground=[("readonly", F["text"])],
              bordercolor=[("focus", F["text"])], lightcolor=[("focus", F["text"])],
              background=[("active", F["tlacidlo_hover"])])
    s.configure("Hladat.TCombobox", padding=(10, 7))
    # plochá šípka roletky (bez sivého "Windows 95" pásika)
    # vlastná šípka roletky: tenká "v" bez rámika (obrázok sa nakreslí podľa farby režimu)
    w, h = px(18), px(10)
    sipka = tk.PhotoImage(master=okno, width=w, height=h)
    farba = F["sivy"]
    for x in range(px(10)):
        y = min(x, px(10) - 1 - x) * h // px(5) if px(5) else 0
        for hr in range(max(1, px(2) // 1)):
            if 0 <= y + hr < h:
                sipka.put(farba, (px(2) + x, min(h - 1, y + hr)))
    okno._sipka = sipka                       # aby obrázok nezmizol (garbage collector)
    meno_prvku = f"Plocha{F['pozadie'][1:]}.downarrow"
    try:
        s.element_create(meno_prvku, "image", sipka, sticky="")
    except tk.TclError:
        pass
    s.layout("TCombobox", [("Combobox.field", {"sticky": "nswe", "children": [
        ("Combobox.padding", {"sticky": "nswe", "children": [
            (meno_prvku, {"side": "right", "sticky": "ns"}),
            ("Combobox.textarea", {"sticky": "nswe"})]})]})])
    s.layout("Hladat.TCombobox", s.layout("TCombobox"))
    s.layout("Volba.TCombobox", s.layout("TCombobox"))
    s.configure("Volba.TCombobox", bordercolor=F["pozadie"], padding=(8, 4))
    s.map("Volba.TCombobox", bordercolor=[("focus", F["pozadie"])], lightcolor=[("focus", F["pozadie"])])
    s.configure("TCombobox", arrowsize=px(12))
    s.map("TCombobox", background=[("active", F["pozadie"]), ("!active", F["pozadie"])],
          arrowcolor=[("disabled", F["text_vypnute"]), ("!disabled", F["sivy"])])

    s.configure("TCheckbutton", background=F["pozadie"], foreground=F["text"], font="p_maly",
                indicatorbackground=F["pozadie"], indicatorforeground=F["text"], upperbordercolor=F["pole_okraj"],
                lowerbordercolor=F["pole_okraj"])
    s.map("TCheckbutton", background=[("active", F["pozadie"])],
          indicatorbackground=[("selected", F["modra"]), ("active", F["tlacidlo_hover"])],
          indicatorforeground=[("selected", F["na_akcente"])])

    s.configure("Treeview", background=F["pozadie"], fieldbackground=F["pozadie"], foreground=F["text"],
                rowheight=px(48 * zvacsenie), font="p_normal", borderwidth=0)
    s.map("Treeview", background=[("selected", F["riadok_vybrany"])], foreground=[("selected", F["text"])])

    s.configure("Horizontal.TProgressbar", troughcolor=F["pozadie"], background=F["modra"],
                bordercolor=F["pozadie"], lightcolor=F["modra"], darkcolor=F["modra"], thickness=6)
    s.configure("Kluc.Horizontal.TProgressbar", troughcolor=F["lista"], background=F["modra"],
                bordercolor=F["lista"], lightcolor=F["modra"], darkcolor=F["modra"], thickness=8)
    s.configure("Horizontal.TScale", background=F["modra"], troughcolor=F["lista"], bordercolor=F["pozadie"],
                lightcolor=F["modra"], darkcolor=F["modra"], sliderlength=16)
    s.configure("Vertical.TScrollbar", background=F["tlacidlo"], troughcolor=F["pozadie"],
                bordercolor=F["pozadie"], arrowcolor=F["sivy"], relief="flat")
    s.map("Vertical.TScrollbar", background=[("active", F["tlacidlo_hover"])])


def tmavy_titulok(okno, zapnut):
    """Na Windows prefarbí aj horný pruh okna (titulok)."""
    if os.name != "nt":
        return
    try:
        okno.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(okno.winfo_id())
        hodnota = ctypes.c_int(1 if zapnut else 0)
        for atribut in (20, 19):            # 20 = Windows 10 20H1+, 19 = staršie verzie
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, atribut, ctypes.byref(hodnota), 4) == 0:
                break
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Hlavné okno
# ---------------------------------------------------------------------------
class Posuvnik(tk.Canvas):
    """Tenký posuvník: sivá čiara, prejdená časť vo farbe akcentu a malý štvorček.
    Má rovnaké príkazy ako ttk.Scale (set, get, configure(to=), cget("to"))."""

    def __init__(self, rodic, to=100):
        super().__init__(rodic, height=px(18), highlightthickness=0, bd=0, cursor="hand2")
        self._to, self._hodnota = float(to), 0.0
        self.bind("<Configure>", lambda e: self.prekresli())

    def set(self, hodnota):
        self._hodnota = float(hodnota)
        self.prekresli()

    def get(self):
        return self._hodnota

    def configure(self, cnf=None, **kw):
        if "to" in kw:
            self._to = float(kw.pop("to")) or 1.0
            self.prekresli()
        if kw or cnf:
            return super().configure(cnf, **kw)
    config = configure

    def cget(self, kluc):
        return self._to if kluc == "to" else super().cget(kluc)

    def prekresli(self):
        self.delete("all")
        sirka, vyska = self.winfo_width(), self.winfo_height()
        super().configure(bg=F["pozadie"])
        stred, hrubka, pol = vyska // 2, max(2, px(2)), max(4, px(5))
        x = pol + (sirka - 2 * pol) * max(0.0, min(1.0, self._hodnota / (self._to or 1)))
        self.create_rectangle(pol, stred - hrubka // 2, sirka - pol, stred + (hrubka + 1) // 2,
                              fill=F["lista"], width=0)
        self.create_rectangle(pol, stred - hrubka // 2, x, stred + (hrubka + 1) // 2, fill=F["modra"], width=0)
        self.create_rectangle(x - pol, stred - pol, x + pol, stred + pol, fill=F["text"], width=0)


class Aplikacia(tk.Tk):
    INY = "Iný priečinok…"

    def __init__(self):
        super().__init__()
        self.title(NAZOV)
        global DPI, OBRAZOK
        DPI = max(1.0, self.winfo_fpixels("1i") / 96)          # 96 bodov na palec = 100 %
        OBRAZOK = (px(64), px(36))
        self.minsize(px(820), px(620))
        self.nastav_ikonu()
        self.report_callback_exception = self.neocakavana_chyba

        self.nastavenia = nacitaj_nastavenia()
        self.geometry(self.nastavenia.get("okno") or f"{px(980)}x{px(740)}")      # posledná veľkosť okna
        if self.nastavenia.get("maximalizovane"):
            try:
                self.state("zoomed")
            except tk.TclError:
                pass
        self.volby = {**PREDVOLBY, **self.nastavenia.get("rozsirene", {})}
        self.tmavy = bool(self.nastavenia.get("tmavy"))
        F.update(TMAVA if self.tmavy else SVETLA)
        self.configure(bg=F["pozadie"])
        self.pisma = vytvor_pisma(self)
        self.zvacsenie = float(self.nastavenia.get("zvacsenie", 1.0))
        nastav_styl(self, self.zvacsenie)

        self.posta = queue.Queue()
        self.vysledky = []                 # riadky v zozname
        self.vybrane = set()               # indexy zaškrtnutých riadkov
        self.aktivny = None                # riadok, na ktorom stojí "kurzor" (šípky)
        self.hlada = False                 # beží vyhľadávanie / načítanie odkazu
        self.kolo = 0                      # číslo hľadania (aby staré obrázky neprepísali nové)
        self.obrazky = {}                  # PhotoImage musíme držať, inak ich Python zmaže
        self.prazdny_obrazok = tk.PhotoImage(width=OBRAZOK[0], height=OBRAZOK[1])
        self.kluce = []
        self.uz_mame = (set(), set())
        self.tk_prvky = []                 # obyčajné tk prvky, ktoré treba prefarbiť pri zmene režimu
        self.rozsirene_okno = None
        self.bocny_viditelny = False
        self.pamat_hladania = {}           # (text, záložka, YT Music) -> (čas, výsledky, z_music)
        self.fronta_zoznam = []            # pre bočný panel: [{"id", "nazov", "stav", "farba"}]
        self.dalsie_id = 0
        self.disk = None                   # (celkom, pouzite, volne) pre bočný panel
        self.kolo_detailu = 0
        self.detail_foto = None
        self.zostavenie = info_o_zostaveni()
        self.nova_verzia = None

        # prehrávač
        self.hra = None                    # index riadku, ktorý hrá
        self.prehravac = None              # {"dlzka", "zaciatok", "pauza", "priecinok"}
        self.tahame = False                # používateľ práve ťahá posuvník

        # sťahovanie vo fronte
        self.fronta = queue.Queue()
        self.zrus = threading.Event()
        self.v_procese = 0                 # koľko úloh ešte nie je hotových
        self.vysledok_fronty = {"subory": 0, "chyby": []}
        # dve sťahovania naraz: kým jedno prevádza zvuk (procesor), druhé už sťahuje (internet)
        for _ in range(SUCASNE_STAHOVANIA):
            threading.Thread(target=stahovac, args=(self.fronta, self.posta, self.zrus), daemon=True).start()
        self.priebehy = {}
        self.pripravene = {}               # odkaz -> ukážka pripravená vopred (myš nad riadkom)
        self.pripravuje = set()                 # id úlohy -> percento (pre spoločnú lištu)

        self.rezim = tk.StringVar(value="pesnicky")
        self.kluc = tk.StringVar()
        ulozeny_format = self.nastavenia.get("format")
        self.format = tk.StringVar(value=ulozeny_format if ulozeny_format in [f[0] for f in FORMATY]
                                   else FORMATY[0][0])
        self.format.trace_add("write", lambda *a: self.zmena_formatu())

        self.postav_okno()
        self.nastav_skratky()
        self.nastav_tahanie()
        self.nastav_pismo(self.zvacsenie)
        self.prefarbi()
        self.obnov_kluce()
        self.pole.focus()
        self.protocol("WM_DELETE_WINDOW", self.zavri)
        self.after(100, self.skontroluj_postu)
        self.after(250, self.tik_prehravaca)
        self.bind("<Configure>", self.zmena_velkosti)
        if self.zostavenie and self.volby.get("aktualizacie", True):
            threading.Thread(target=skontroluj_aktualizaciu, args=(self.zostavenie["datum"], self.posta),
                             daemon=True).start()
        log.info("Spustené %s %s", NAZOV, VERZIA)

        def zahrej():                      # yt-dlp sa načíta v pozadí, kým sa používateľ rozhliada
            try:
                log.info("yt-dlp %s pripravené", yt_dlp.version.__version__)
            except Exception:
                log.exception("yt-dlp sa nepodarilo načítať")
        threading.Thread(target=zahrej, daemon=True).start()
        threading.Thread(target=uprac_obaly, daemon=True).start()

    def nastav_ikonu(self):
        zaklad = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ikona = os.path.join(zaklad, "ikona.ico")
        if os.name == "nt" and os.path.exists(ikona):
            self.iconbitmap(ikona)

    def neocakavana_chyba(self, typ, hodnota, sled):
        """Chyba v programe: zapíše sa do záznamu a používateľ dostane zrozumiteľnú správu."""
        log.error("Neočakávaná chyba", exc_info=(typ, hodnota, sled))
        messagebox.showerror(NAZOV, f"Niečo sa pokazilo:\n{hodnota}\n\nPodrobnosti sú v zázname (rozšírený režim).")

    def tk_prvok(self, widget, bg="pozadie", fg=None):
        """Zaregistruje obyčajný tk prvok, aby sa prefarbil pri zmene režimu."""
        self.tk_prvky.append((widget, bg, fg))
        return widget

    # =====================================================================
    # Rozloženie okna
    # =====================================================================
    def postav_okno(self):
        # bočný panel s ďalšími funkciami – ukáže sa len pri širokom okne (zmena_velkosti)
        self.bocny = ttk.Frame(self, padding=(26, 26, 32, 22), width=px(330))
        self.bocny.pack_propagate(False)
        self.ciara_bocna = self.tk_prvok(tk.Frame(self, width=1), bg="okraj")
        self.postav_bocny()

        obsah = self.obsah = ttk.Frame(self, padding=(36, 26, 36, 22))
        obsah.pack(fill="both", expand=True)

        # ----- spodok (pridaný prvý, aby bol vždy viditeľný)
        spodok = self.spodok = ttk.Frame(obsah)
        spodok.pack(fill="x", side="bottom")
        self.tk_prvok(tk.Frame(spodok, height=1), bg="okraj").pack(fill="x", pady=(0, 14))

        self.volby_ram = ttk.Frame(spodok)
        self.volby_ram.pack(fill="x")
        ttk.Label(self.volby_ram, text="Uložiť na", style="Maly.TLabel").pack(side="left")
        # roletky v tenkom rámiku (ttk "clam" pri readonly nekreslí pravý okraj)
        self.ramiky = []
        ram_k = self.ramik(self.volby_ram)
        ram_k.pack(side="left", padx=(8, 24))
        self.menu_kluc = ttk.Combobox(ram_k, textvariable=self.kluc, state="readonly",
                                      font="p_maly", width=24, style="Volba.TCombobox")
        self.menu_kluc.pack()
        self.menu_kluc.bind("<<ComboboxSelected>>", self.zmena_ciela)
        self.format_napis = ttk.Label(self.volby_ram, text="Formát", style="Maly.TLabel")
        self.format_napis.pack(side="left")
        self.ram_format = self.ramik(self.volby_ram)
        self.ram_format.pack(side="left", padx=(8, 0))
        self.menu_format = ttk.Combobox(self.ram_format, textvariable=self.format, state="readonly",
                                        font="p_maly", width=12, values=[f[0] for f in FORMATY],
                                        style="Volba.TCombobox")
        self.menu_format.pack()
        self.tl_odober = ttk.Label(self.volby_ram, text="⏏ Odobrať kľúč", style="Odkaz.TLabel", cursor="hand2")
        self.tl_odober.bind("<Button-1>", lambda e: self.odober())

        self.tl_hlavne = ttk.Button(spodok, text="Stiahnuť", style="Hlavne.TButton",
                                    command=self.hlavne_tlacidlo, takefocus=False)
        self.tl_hlavne.pack(fill="x", pady=(16, 8))

        riadok_lista = ttk.Frame(spodok)
        riadok_lista.pack(fill="x")
        self.lista = ttk.Progressbar(riadok_lista, maximum=100)
        self.lista.pack(side="left", fill="x", expand=True)
        self.tl_zrus = ttk.Label(riadok_lista, text="✕ Zrušiť", style="Odkaz.TLabel", cursor="hand2")
        self.tl_zrus.bind("<Button-1>", lambda e: self.zrus_stahovanie())

        riadok_stav = ttk.Frame(spodok)
        riadok_stav.pack(fill="x", pady=(6, 0))
        self.stav = ttk.Label(riadok_stav, text="", style="Maly.TLabel")
        self.stav.pack(side="left")
        self.miesto = ttk.Label(riadok_stav, text="", style="Maly.TLabel")
        self.miesto.pack(side="right")

        # ----- prehrávač (zobrazí sa, keď hrá ukážka)
        self.prehravac_ram = ttk.Frame(obsah)
        self.tl_pauza = self.tk_prvok(tk.Label(self.prehravac_ram, text="❚❚", font="p_normal", cursor="hand2",
                                               width=3), fg="modry_text")
        self.tl_pauza.pack(side="left")
        self.tl_pauza.bind("<Button-1>", lambda e: self.pauza())
        self.prehrava_nazov = ttk.Label(self.prehravac_ram, text="", width=34)
        self.prehrava_nazov.pack(side="left", padx=(4, 12))
        self.posuvnik_cas = Posuvnik(self.prehravac_ram)
        self.posuvnik_cas.pack(side="left", fill="x", expand=True)
        # kliknutie kamkoľvek do lišty skočí na to miesto, ťahanie posúva plynulo
        self.posuvnik_cas.bind("<ButtonPress-1>", self.posuvnik_klik)
        self.posuvnik_cas.bind("<B1-Motion>", self.posuvnik_klik)
        self.posuvnik_cas.bind("<ButtonRelease-1>", self.posun_ukazku)
        self.cas_napis = ttk.Label(self.prehravac_ram, text="0:00 / 0:00", style="Maly.TLabel")
        self.cas_napis.pack(side="left", padx=(12, 12))
        tl_text = self.tk_prvok(tk.Label(self.prehravac_ram, text="Text", font="p_maly", cursor="hand2"),
                                fg="modry_text")
        tl_text.pack(side="left", padx=(0, 12))
        tl_text.bind("<Button-1>", lambda e: self.prepni_text())
        zavriet = self.tk_prvok(tk.Label(self.prehravac_ram, text="✕", font="p_normal", cursor="hand2"), fg="sivy")
        zavriet.pack(side="left")
        zavriet.bind("<Button-1>", lambda e: self.zastav_ukazku())

        # ----- lišta "Je dostupná nová verzia" (skrytá, kým nie je)
        self.banner = ttk.Frame(obsah, style="Banner.TFrame", padding=(14, 8))
        self.banner_text = ttk.Label(self.banner, text="", style="Banner.TLabel")
        self.banner_text.pack(side="left")
        banner_zavri = ttk.Label(self.banner, text="✕", style="Banner.TLabel", cursor="hand2")
        banner_zavri.pack(side="right")
        banner_zavri.bind("<Button-1>", lambda e: self.banner.pack_forget())
        self.banner_akcia = ttk.Label(self.banner, text="Aktualizovať", style="BannerOdkaz.TLabel", cursor="hand2")
        self.banner_akcia.pack(side="right", padx=(0, 18))
        self.banner_akcia.bind("<Button-1>", lambda e: self.klik_banner())
        self.banner_ucel = "aktualizacia"

        # ----- hlavička: nadpis, záložky, tmavý režim, písmo
        hore = self.hore = ttk.Frame(obsah)
        hore.pack(fill="x")
        self.tk_prvok(tk.Frame(obsah, height=2), bg="text").pack(fill="x", pady=(14, 0))
        ttk.Label(hore, text=NAZOV, style="Nadpis.TLabel").pack(side="left")
        self.tl_pismo = self.tk_prvok(tk.Label(hore, text="Aa Písmo", font="p_maly", cursor="hand2"), fg="sivy")
        self.tl_pismo.pack(side="right", padx=(18, 0))
        self.tl_pismo.bind("<Button-1>", lambda e: self.prepni_pismo())
        tl_cela = self.tk_prvok(tk.Label(hore, text="⛶ Celá obrazovka", font="p_maly", cursor="hand2"), fg="sivy")
        tl_cela.pack(side="right", padx=(18, 0))
        tl_cela.bind("<Button-1>", lambda e: self.cela_obrazovka())
        self.tl_rezim = self.tk_prvok(tk.Label(hore, text="☾ Tmavé", font="p_maly", cursor="hand2"), fg="sivy")
        self.tl_rezim.pack(side="right", padx=(26, 0))
        self.tl_rezim.bind("<Button-1>", lambda e: self.prepni_tmavy())
        self.zalozky = {}
        for text, hodnota in (("Na kľúči", "kluc"), ("Albumy", "albumy"), ("Pesničky", "pesnicky")):
            ram = ttk.Frame(hore)
            ram.pack(side="right", padx=(18, 0))
            napis = self.tk_prvok(tk.Label(ram, text=text, font="p_zalozka", cursor="hand2"))
            napis.pack()
            ciara = tk.Frame(ram, height=3)
            ciara.pack(fill="x", pady=(2, 0))
            napis.bind("<Button-1>", lambda e, h=hodnota: self.prepni_rezim(h))
            self.zalozky[hodnota] = (napis, ciara)

        # ----- vyhľadávanie (pri záložke Na kľúči sa namiesto neho ukáže súhrn)
        self.riadok_hladania = ttk.Frame(obsah)
        self.riadok_hladania.pack(fill="x", pady=(20, 14))
        self.pole = ttk.Combobox(self.riadok_hladania, font="p_pole", style="Hladat.TCombobox",
                                 postcommand=self.ukaz_historiu)
        self.pole.pack(side="left", fill="x", expand=True)
        self.pole.bind("<Return>", lambda e: self.hladaj())
        self.pole.bind("<<ComboboxSelected>>", lambda e: (self.napoveda(), self.hladaj()))
        self.pole.bind("<KeyRelease>", self.pise)
        self.pole.bind("<<Paste>>", lambda e: self.after(10, lambda: self.pise(None)))
        self.pole.bind("<Down>", self.zo_pola_do_zoznamu)
        self.pole.bind("<Button-3>", self.menu_pola)
        self.napoveda_text = self.tk_prvok(tk.Label(self.riadok_hladania, font="p_pole", cursor="xterm"),
                                           fg="napoveda")
        self.napoveda_text.bind("<Button-1>", lambda e: self.pole.focus())
        self.tl_hladaj = ttk.Button(self.riadok_hladania, text="Hľadať", style="Hlavne.TButton",
                                    command=self.hladaj, takefocus=False)
        self.tl_hladaj.configure(padding=(24, 8))
        self.tl_hladaj.pack(side="left", padx=(10, 0))

        self.riadok_kluca = ttk.Frame(obsah)
        self.suhrn_kluca = ttk.Label(self.riadok_kluca, text="", style="Maly.TLabel")
        self.suhrn_kluca.pack(side="left")
        self.tl_oprav = ttk.Label(self.riadok_kluca, text="", style="Odkaz.TLabel", cursor="hand2")
        self.tl_oprav.bind("<Button-1>", lambda e: self.oprav_problemy())
        self.tl_kontrola = ttk.Label(self.riadok_kluca, text="Skontrolovať kľúč", style="Odkaz.TLabel",
                                     cursor="hand2")
        self.tl_kontrola.pack(side="right")
        self.tl_napln = ttk.Label(self.riadok_kluca, text="Naplniť kľúč", style="Odkaz.TLabel", cursor="hand2")
        self.tl_napln.pack(side="right", padx=(0, 18))
        self.tl_napln.bind("<Button-1>", lambda e: self.napln_kluc())
        self.tl_kontrola.bind("<Button-1>", lambda e: self.skontroluj())
        self.kontroluje = False

        # ----- zoznam
        # lišta otvoreného albumu: ← Albumy · Drukqs · Aphex Twin · 30 skladieb · Vybrať všetky
        self.album_lista = ttk.Frame(obsah)
        self.album_spat = ttk.Label(self.album_lista, text="← Späť", style="Odkaz.TLabel", cursor="hand2")
        self.album_spat.pack(side="left")
        self.album_spat.bind("<Button-1>", lambda e: self.zatvor_album())
        self.album_nadpis = ttk.Label(self.album_lista, text="", style="Hrube.TLabel")
        self.album_nadpis.pack(side="left", padx=(16, 8))
        self.album_popis = ttk.Label(self.album_lista, text="", style="Maly.TLabel")
        self.album_popis.pack(side="left")
        self.album_vsetky = vsetky = ttk.Label(self.album_lista, text="Vybrať všetky", style="Odkaz.TLabel",
                                               cursor="hand2")
        vsetky.pack(side="right")
        vsetky.bind("<Button-1>", lambda e: self.vyber_vsetko(None))
        self.tl_mix = ttk.Label(self.album_lista, text="Mix na cestu", style="Odkaz.TLabel", cursor="hand2")
        self.tl_mix.bind("<Button-1>", lambda e: self.mix_na_cestu())
        self.otvoreny_album = None
        self.pohlad = None                 # None = výsledky hľadania, "album", "interpret"
        self.zasobnik = []                 # predchádzajúce zoznamy (na tlačidlo Späť)

        # veľký nadpis nad výsledkami: "Aphex Twin   7 výsledkov"
        self.nadpis_vysl = ttk.Frame(obsah)
        self.nadpis_vysl_text = ttk.Label(self.nadpis_vysl, text="", style="Velky.TLabel")
        self.nadpis_vysl_text.pack(side="left")
        self.nadpis_vysl_pocet = ttk.Label(self.nadpis_vysl, text="", style="Maly.TLabel")
        self.nadpis_vysl_pocet.pack(side="left", padx=(14, 0), pady=(px(10), 0))
        self.ram_zoznamu = ttk.Frame(obsah)
        self.ram_zoznamu.pack(fill="both", expand=True, pady=(0, 14))
        self.tabulka = ttk.Treeview(self.ram_zoznamu, columns=("hraj", "vyber", "nazov", "kanal", "info"),
                                    show="tree", selectmode="none", height=4)
        self.tabulka.column("#0", width=OBRAZOK[0] + px(22), stretch=False, anchor="center")
        for stlpec, sirka, natiahni, zarovnaj in (
                ("hraj", 40, False, "center"), ("vyber", 36, False, "center"),
                ("nazov", 380, True, "w"), ("kanal", 190, False, "w"), ("info", 110, False, "e")):
            self.tabulka.column(stlpec, width=px(sirka), minwidth=px(sirka) if not natiahni else px(200),
                                stretch=natiahni, anchor=zarovnaj)
        posuvnik = ttk.Scrollbar(self.ram_zoznamu, orient="vertical", command=self.tabulka.yview)

        def posun(zaciatok, koniec):            # posuvník len keď sa zoznam nezmestí
            if float(zaciatok) <= 0 and float(koniec) >= 1:
                posuvnik.pack_forget()
            else:
                posuvnik.pack(side="right", fill="y", before=self.tabulka)
            posuvnik.set(zaciatok, koniec)
        self.tabulka.configure(yscrollcommand=posun)
        self.tabulka.pack(side="left", fill="both", expand=True)
        self.tabulka.bind("<ButtonRelease-1>", self.klik_v_zozname)
        self.tabulka.bind("<Button-3>", self.prave_tlacidlo)
        self.tabulka.bind("<Double-Button-1>", self.dvojklik)
        self.tabulka.bind("<Motion>", self.kurzor_nad_zoznamom)

        self.prazdny = ttk.Label(self.tabulka, text="", style="Maly.TLabel")

        self.menu = tk.Menu(self, tearoff=False, font="p_maly", relief="flat", borderwidth=0)
        self.menu.add_command(label="Otvoriť na YouTube", command=self.otvor_youtube)
        self.menu.add_command(label="Zobraziť interpreta",
                              command=lambda: self.otvor_interpreta(self.interpret(self.vysledky[self.menu_riadok])))
        self.menu.add_command(label="Mix na cestu od tohto interpreta",
                              command=lambda: (setattr(self, "po_nacitani_mix", True),
                                               self.otvor_interpreta(self.interpret(self.vysledky[self.menu_riadok]))))
        self.menu.add_command(label="☆ Pridať/odobrať interpreta z obľúbených",
                              command=lambda: self.prepni_oblubeny(self.interpret(self.vysledky[self.menu_riadok]))
                              if self.interpret(self.vysledky[self.menu_riadok]) else None)

        self.prepni_rezim(self.nastavenia.get("zalozka") if self.nastavenia.get("zalozka") in ("pesnicky", "albumy")
                          else "pesnicky")

    # =====================================================================
    # Farby (svetlý / tmavý režim)
    # =====================================================================
    def prepni_tmavy(self):
        self.tmavy = not self.tmavy
        F.update(TMAVA if self.tmavy else SVETLA)
        self.nastavenia["tmavy"] = self.tmavy
        uloz_nastavenia(self.nastavenia)
        nastav_styl(self, self.zvacsenie)
        self.prefarbi()

    def prefarbi(self):
        """Prefarbí všetko, čo nefarbí ttk štýl (obyčajné tk prvky, roletky, riadky)."""
        self.configure(bg=F["pozadie"])
        if hasattr(self, "posuvnik_cas"):
            self.posuvnik_cas.prekresli()
        for ram in getattr(self, "ramiky", []):
            ram.configure(highlightbackground=F["pole_okraj"], highlightcolor=F["pole_okraj"], bg=F["pozadie"])
        for widget, bg, fg in self.tk_prvky:
            widget.configure(bg=F[bg])
            if fg:
                widget.configure(fg=F[fg])
        self.tl_rezim.configure(text="☀ Svetlé" if self.tmavy else "☾ Tmavé")
        self.menu.configure(bg=F["pozadie"], fg=F["text"], activebackground=F["modra"], activeforeground=F["na_akcente"])
        for box in (self.pole, self.menu_kluc, self.menu_format):
            roletka = box.tk.call("ttk::combobox::PopdownWindow", box)
            box.tk.call(f"{roletka}.f.l", "configure", "-font", "p_normal", "-background", F["pozadie"],
                        "-foreground", F["text"], "-selectbackground", F["modra"], "-selectforeground", F["na_akcente"])
        self.prazdny_obrazok.put(F["obrazok"], to=(0, 0, OBRAZOK[0], OBRAZOK[1]))
        self.prepni_rezim(self.rezim.get(), len(self.vysledky) > 0)
        for i in range(len(self.vysledky)):
            self.oznac_riadok(i)
        if self.rozsirene_okno and self.rozsirene_okno.winfo_exists():
            self.rozsirene_okno.prefarbi()
        self.obnov_bocny()
        tmavy_titulok(self, self.tmavy)

    # =====================================================================
    # Klávesové skratky
    # =====================================================================
    def nastav_skratky(self):
        b = self.bind
        b("<Control-f>", lambda e: (self.pole.focus(), self.pole.select_range(0, "end"), "break")[-1])
        b("<Control-d>", lambda e: self.prepni_tmavy())
        b("<Control-plus>", lambda e: self.nastav_zvacsenie(+0.125))
        b("<Control-equal>", lambda e: self.nastav_zvacsenie(+0.125))
        b("<Control-KP_Add>", lambda e: self.nastav_zvacsenie(+0.125))
        b("<Control-minus>", lambda e: self.nastav_zvacsenie(-0.125))
        b("<Control-KP_Subtract>", lambda e: self.nastav_zvacsenie(-0.125))
        b("<Control-Key-1>", lambda e: self.prepni_rezim("pesnicky"))
        b("<Control-Key-2>", lambda e: self.prepni_rezim("albumy"))
        b("<Control-Key-3>", lambda e: self.prepni_rezim("kluc"))
        b("<Control-Return>", lambda e: self.hlavne_tlacidlo())
        b("<Control-a>", self.vyber_vsetko)
        b("<F1>", lambda e: self.ukaz_skratky())
        b("<F11>", lambda e: self.cela_obrazovka())
        b("<Control-Shift-R>", lambda e: self.otvor_rozsirene())
        b("<Control-Shift-r>", lambda e: self.otvor_rozsirene())
        b("<Escape>", self.escape)
        b("<BackSpace>", lambda e: self.v_zozname(e, self.zatvor_album))
        # tieto platia, len keď sa nepíše do poľa
        b("<Up>", lambda e: self.v_zozname(e, lambda: self.posun_aktivny(-1)))
        b("<Down>", lambda e: self.v_zozname(e, lambda: self.posun_aktivny(+1)))
        b("<space>", lambda e: self.v_zozname(e, self.medzernik))
        b("<Return>", lambda e: self.v_zozname(e, lambda: self.prepni(self.aktivny)))
        b("<Left>", lambda e: self.v_zozname(e, lambda: self.skoc_v_ukazke(-10)))
        b("<Right>", lambda e: self.v_zozname(e, lambda: self.skoc_v_ukazke(+10)))

    def nastav_tahanie(self):
        """Odkaz z prehliadača (alebo súbor .url) sa dá pretiahnuť do okna."""
        if tkinterdnd2 is None:
            return
        try:
            tkinterdnd2.TkinterDnD._require(self)
            for widget in (self, self.pole, self.tabulka):
                widget.drop_target_register(tkinterdnd2.DND_TEXT, tkinterdnd2.DND_FILES)
                widget.dnd_bind("<<Drop>>", self.pustene)
        except Exception:
            log.info("Ťahanie odkazov nie je dostupné", exc_info=True)

    def pustene(self, udalost):
        data = (udalost.data or "").strip()
        odkaz = None
        for kus in re.split(r"[\s{}]+", data):
            if kus.lower().endswith(".url") and os.path.isfile(kus):      # odkaz uložený na ploche
                try:
                    obsah = open(kus, encoding="utf-8", errors="ignore").read()
                    kus = (re.search(r"URL=(\S+)", obsah) or [None, ""])[1]
                except OSError:
                    continue
            if "youtu" in kus.lower():
                odkaz = kus
                break
        if not odkaz:
            self.stav.configure(text="Sem sa dá pretiahnuť len odkaz z YouTube.", foreground=F["sivy"])
            return udalost.action
        if self.rezim.get() == "kluc":
            self.prepni_rezim("pesnicky")
        self.pole.delete(0, "end")
        self.pole.insert(0, odkaz)
        self.napoveda()
        self.hladaj()
        return udalost.action

    def pise_do_pola(self):
        return self.focus_get() in (self.pole,) or isinstance(self.focus_get(), (tk.Entry, ttk.Entry, ttk.Spinbox))

    def v_zozname(self, _udalost, akcia):
        if self.pise_do_pola():
            return
        akcia()
        return "break"

    def zo_pola_do_zoznamu(self, _udalost):
        """Šípka dole v poli: ak sú výsledky, skočí do zoznamu (inak ukáže históriu)."""
        if self.vysledky:
            self.tabulka.focus_set()
            self.posun_aktivny(0 if self.aktivny is None else 1)
            return "break"

    def posun_aktivny(self, smer):
        if not self.vysledky:
            return
        stary = self.aktivny
        if stary is None:
            self.aktivny = 0
        else:
            self.aktivny = max(0, min(len(self.vysledky) - 1, stary + smer))
        if stary is not None and stary != self.aktivny:
            self.oznac_riadok(stary)
        self.oznac_riadok(self.aktivny)
        self.tabulka.see(str(self.aktivny))
        self.tabulka.focus_set()
        self.ukaz_detail()

    def medzernik(self):
        i = self.aktivny if self.aktivny is not None else self.hra
        if i is None:
            return
        if self.hra == i:
            self.pauza() if self.prehravac else self.zastav_ukazku()
        else:
            self.vypocuj(i)

    def skoc_v_ukazke(self, sekundy):
        p = self.prehravac
        if not p:
            return
        p["zaciatok"] = max(0, min(p["dlzka"] - 1, self.aktualna_pozicia() + sekundy))
        if not p["pauza"]:
            pygame.mixer.music.play(start=p["zaciatok"])
        self.posuvnik_cas.set(p["zaciatok"])

    def vyber_vsetko(self, _udalost):
        if self.pise_do_pola():
            return
        vsetky = len(self.vybrane) < len(self.vysledky)
        for i in range(len(self.vysledky)):
            if (i in self.vybrane) != vsetky:
                self.prepni(str(i))
        return "break"

    def escape(self, _udalost):
        if self.attributes("-fullscreen"):
            self.cela_obrazovka()
        elif self.hra is not None:
            self.zastav_ukazku()
        elif self.pohlad is not None and not self.vybrane:
            self.zatvor_album()
        elif self.vybrane:
            for i in list(self.vybrane):
                self.prepni(str(i))

    def ukaz_skratky(self):
        dlzka = max(len(k) for k, _ in SKRATKY)
        messagebox.showinfo(f"{NAZOV} – klávesové skratky",
                            "\n".join(f"{k.ljust(dlzka)}    {popis}" for k, popis in SKRATKY))

    # =====================================================================
    # Záložky, písmo, nápoveda, história
    # =====================================================================
    def prepni_rezim(self, hodnota, ponechat=False):
        predosly = self.rezim.get()
        if hodnota in ("pesnicky", "albumy") and self.nastavenia.get("zalozka") != hodnota and not ponechat:
            self.nastavenia["zalozka"] = hodnota
            uloz_nastavenia(self.nastavenia)
        self.rezim.set(hodnota)
        for h, (napis, ciara) in self.zalozky.items():
            aktivna = h == hodnota
            napis.configure(fg=F["text"] if aktivna else F["sivy"], font="p_zalozka_hrube" if aktivna else "p_zalozka")
            ciara.configure(bg=F["modra"] if aktivna else F["pozadie"])
        if ponechat:                         # len prefarbenie, nič iné nemeníme
            return

        if hodnota == "kluc":
            self.zatvor_album(obnov=False)
            self.riadok_hladania.pack_forget()
            self.riadok_kluca.pack(fill="x", pady=(20, 14), before=self.ram_zoznamu)
            self.tabulka.column("#0", width=0, minwidth=0)
            self.tabulka.column("kanal", width=px(260))
            self.format_napis.pack_forget()
            self.ram_format.pack_forget()
            self.zastav_ukazku()
            self.nacitaj_kluc()
        else:
            self.riadok_kluca.pack_forget()
            self.riadok_hladania.pack(fill="x", pady=(20, 14), before=self.ram_zoznamu)
            self.tabulka.column("#0", width=OBRAZOK[0] + px(22), minwidth=OBRAZOK[0] + px(22))
            self.tabulka.column("kanal", width=px(190))
            if not self.format_napis.winfo_ismapped():
                self.format_napis.pack(side="left", after=self.menu_kluc.master)
                self.ram_format.pack(side="left", padx=(8, 0), after=self.format_napis)
            if predosly != hodnota:
                self.zatvor_album(obnov=False)
                self.vysledky = []          # pri zmene záložky začíname s prázdnym zoznamom
                self.ukaz_vysledky()
            self.ukaz_prazdny()
            self.napoveda()
        self.aktualizuj_tlacidla()

    def prepni_pismo(self):
        self.nastav_zvacsenie(None)

    def nastav_zvacsenie(self, zmena):
        if zmena is None:                    # tlačidlo Aa: normálne <-> veľké
            self.zvacsenie = 1.0 if self.zvacsenie > 1 else 1.25
        else:
            self.zvacsenie = max(0.875, min(1.75, self.zvacsenie + zmena))
        self.nastavenia["zvacsenie"] = self.zvacsenie
        uloz_nastavenia(self.nastavenia)
        self.nastav_pismo(self.zvacsenie)

    def nastav_pismo(self, zvacsenie):
        for meno, zakladna in VELKOSTI.items():
            self.pisma[meno].configure(size=round(zakladna * zvacsenie))
        ttk.Style(self).configure("Treeview", rowheight=px(48 * zvacsenie))

    def napoveda(self):
        """Sivá nápoveda v prázdnom poli."""
        if self.pole.get():
            self.napoveda_text.place_forget()
        else:
            text = "Napíš album a interpreta" if self.rezim.get() == "albumy" else "Napíš pesničku alebo speváka"
            self.napoveda_text.configure(text=text)
            self.napoveda_text.place(in_=self.pole, x=12, rely=0.5, anchor="w")

    def ukaz_historiu(self):
        self.pole.configure(values=self.nastavenia.get("historia", []))

    def pridaj_do_historie(self, text):
        historia = [h for h in self.nastavenia.get("historia", []) if h.lower() != text.lower()]
        self.nastavenia["historia"] = [text] + historia[:14]
        uloz_nastavenia(self.nastavenia)
        self.obnov_bocny()

    def zmaz_z_historie(self, text):
        """Vymaže jedno hľadanie (alebo všetky, keď text je None)."""
        if text is None:
            if not messagebox.askyesno(NAZOV, "Vymazať celú históriu hľadania?"):
                return
            self.nastavenia["historia"] = []
        else:
            self.nastavenia["historia"] = [h for h in self.nastavenia.get("historia", []) if h != text]
        uloz_nastavenia(self.nastavenia)
        self.pole.configure(values=self.nastavenia["historia"])
        self.obnov_bocny()

    def menu_pola(self, udalost):
        menu = tk.Menu(self, tearoff=False, font="p_maly", bg=F["pozadie"], fg=F["text"],
                       activebackground=F["modra"], activeforeground=F["na_akcente"])
        menu.add_command(label="Vložiť", command=lambda: (self.pole.event_generate("<<Paste>>")))
        menu.add_command(label="Vymazať pole", command=lambda: (self.pole.delete(0, "end"), self.napoveda()))
        menu.add_separator()
        menu.add_command(label="Vymazať históriu hľadania", command=lambda: self.zmaz_z_historie(None),
                         state="normal" if self.nastavenia.get("historia") else "disabled")
        menu.tk_popup(udalost.x_root, udalost.y_root)

    def zmena_formatu(self):
        self.nastavenia["format"] = self.format.get()
        uloz_nastavenia(self.nastavenia)
        self.ukaz_miesto()

    # =====================================================================
    # Zoznam
    # =====================================================================
    def ukaz_vysledky(self):
        self.zastav_ukazku()
        self.kolo += 1
        self.obrazky.clear()
        self.tabulka.delete(*self.tabulka.get_children())
        self.vybrane.clear()
        self.aktivny = None
        je_kluc = self.rezim.get() == "kluc"
        # albumy majú dlhší popis ("Album 2001 · 13 skladieb ›") -> širší stĺpec
        self.tabulka.column("info", width=px(265 if any(v.get("album") for v in self.vysledky) else
                                             240 if je_kluc else 110))                # na kľúči: "⚠ poškodený (neúplný)"
        for i, v in enumerate(self.vysledky):
            self.tabulka.insert("", "end", iid=str(i), text="",
                                image="" if je_kluc else self.prazdny_obrazok,
                                values=("▶", "☐", v["nazov"], v["kanal"], v["info"]))
            self.oznac_riadok(i)
        if not je_kluc:
            self.oznac_uz_mame()
            threading.Thread(target=nacitaj_obrazky, args=(list(self.vysledky), self.kolo, self.posta),
                             daemon=True).start()
            if any(v.get("album") for v in self.vysledky) and self.pohlad != "album":
                threading.Thread(target=nacitaj_pocty_skladieb, args=(list(self.vysledky), self.kolo, self.posta),
                                 daemon=True).start()
        self.ukaz_prazdny()
        self.aktualizuj_tlacidla()
        self.ukaz_detail()
        self.obnov_nadpis_vysledkov()

    def ramik(self, rodic):
        ram = tk.Frame(rodic, highlightthickness=1, bd=0, highlightbackground=F["pole_okraj"],
                       highlightcolor=F["pole_okraj"])
        self.ramiky.append(ram)
        return ram

    def obnov_nadpis_vysledkov(self):
        """Veľký nadpis s tým, čo hľadáš, a počtom výsledkov (len pri hľadaní)."""
        text = self.pole.get().strip()
        if self.vysledky and self.rezim.get() != "kluc" and self.pohlad is None and text:
            album = self.rezim.get() == "albumy"
            self.nadpis_vysl_text.configure(text=text if len(text) < 40 else text[:38] + "…")
            self.nadpis_vysl_pocet.configure(text=kusov(len(self.vysledky), "album" if album else "pesnička",
                                                        "albumy" if album else "pesničky",
                                                        "albumov" if album else "pesničiek"))
            self.nadpis_vysl.pack(fill="x", pady=(0, 10), before=self.ram_zoznamu)
        else:
            self.nadpis_vysl.pack_forget()

    def ukaz_prazdny(self, text=None):
        if text is None:
            if self.vysledky:
                self.prazdny.place_forget()
                return
            if self.rezim.get() == "kluc":
                text = "Na kľúči zatiaľ nie je žiadna hudba." if self.ciel() else "Zastrč USB kľúč."
            else:
                text = ("Napíš hore meno speváka alebo pesničky a stlač Hľadať.\n\n"
                        "▶  vypočuť ukážku          ☐  vybrať na stiahnutie")
        self.prazdny.configure(text=text)
        self.prazdny.configure(justify="center")
        self.prazdny.place(relx=0.5, rely=0.45, anchor="center")

    def oznac_uz_mame(self):
        """Pri pesničkách/albumoch, ktoré už sú na kľúči, napíše „už máš“."""
        pesnicky, albumy = self.uz_mame
        for i, v in enumerate(self.vysledky):
            nazov = cisty_nazov(v["nazov"]) if self.volby.get("ciste_nazvy", True) else v["nazov"]
            meno = ciste_meno(nazov, self.volby["diakritika"]).lower()
            uz = meno in albumy if v.get("album") else meno in pesnicky
            v["uz"] = uz
            if self.tabulka.exists(str(i)):
                info = "✓ už máš" if uz else ("VIDEO · " + v["info"] if v.get("video") else v["info"])
                if v.get("album") and not uz and self.pohlad != "album":
                    info += "  ›"                              # album sa dá otvoriť
                self.tabulka.set(str(i), "info", info)
                self.oznac_riadok(i)

    def klik_v_zozname(self, udalost):
        if self.tabulka.identify_region(udalost.x, udalost.y) not in ("cell", "tree"):
            return
        riadok = self.tabulka.identify_row(udalost.y)
        if not riadok:
            return
        self.tabulka.focus_set()
        stary, self.aktivny = self.aktivny, int(riadok)
        if stary is not None and stary != self.aktivny and stary < len(self.vysledky):
            self.oznac_riadok(stary)
        self.ukaz_detail()
        stlpec = self.tabulka.identify_column(udalost.x)
        v = self.vysledky[int(riadok)] if int(riadok) < len(self.vysledky) else {}
        if stlpec == "#5" and v.get("album") and self.pohlad != "album":   # "14 skladieb ›" -> otvoriť album
            self.otvor_album(int(riadok))
            return
        if stlpec == "#4" and self.rezim.get() != "kluc" and self.pohlad != "album" and self.interpret(v):
            self.otvor_interpreta(self.interpret(v))                  # klik na interpreta
            return
        if self.tabulka.identify_column(udalost.x) == "#1":     # stĺpec ▶
            if self.hra == int(riadok):
                self.zastav_ukazku()
            else:
                self.vypocuj(int(riadok))
            self.oznac_riadok(int(riadok))
        else:
            self.prepni(riadok)

    def kurzor_nad_zoznamom(self, udalost):
        riadok = self.tabulka.identify_row(udalost.y)
        if riadok != getattr(self, "nad_riadkom", None):    # myš prešla na iný riadok
            self.nad_riadkom = riadok
            if getattr(self, "casovac_vopred", None):
                self.after_cancel(self.casovac_vopred)
                self.casovac_vopred = None
            if riadok:
                self.casovac_vopred = self.after(900, lambda r=int(riadok): self.priprav_vopred(r))
        self.tabulka.configure(cursor="hand2" if riadok else "")
        # tooltip-like nápoveda v stavovom riadku
        if riadok and self.rezim.get() != "kluc" and int(riadok) < len(self.vysledky) and not self.v_procese:
            stlpec = self.tabulka.identify_column(udalost.x)
            v = self.vysledky[int(riadok)]
            if stlpec == "#4" and self.interpret(v) and self.pohlad != "album":
                self.stav.configure(text=f"Klikni – všetko od {self.interpret(v)}", foreground=F["sivy"])
            elif stlpec == "#5" and v.get("album") and self.pohlad != "album":
                self.stav.configure(text="Klikni – zobraziť skladby albumu", foreground=F["sivy"])

    def prave_tlacidlo(self, udalost):
        riadok = self.tabulka.identify_row(udalost.y)
        if riadok and self.rezim.get() != "kluc":
            self.menu_riadok = int(riadok)
            self.menu.tk_popup(udalost.x_root, udalost.y_root)

    def oznac_riadok(self, i):
        """
        Farba riadku podľa stavu. Každá kombinácia farieb má vlastný tag –
        tak nezáleží na tom, ktorý tag má v Treeview prednosť.
        """
        if i is None or not self.tabulka.exists(str(i)):
            return
        kluc = self.rezim.get() == "kluc"
        pismo, pozadie = F["text"], F["pozadie"]
        if i == self.aktivny:
            pozadie = F["riadok_aktivny"]
        if i in self.vybrane:
            pismo = F["cerveny_text"] if kluc else F["modry_text"]
            pozadie = F["riadok_zmazat"] if kluc else F["riadok_vybrany"]
        elif i < len(self.vysledky) and self.vysledky[i].get("problem"):
            problem = self.vysledky[i]["problem"]
            pismo = (F["zelena"] if problem.startswith("✓") else
                     F["cerveny_text"] if ("poškod" in problem or "prázdny" in problem or problem.startswith("✕"))
                     else F["modry_text"])
        elif i < len(self.vysledky) and (self.vysledky[i].get("uz") or self.vysledky[i].get("video")):
            pismo = F["sivy"]
        if self.hra == i:
            pismo = F["zelena"]
        tag = f"f{pismo[1:]}{pozadie[1:]}"
        self.tabulka.tag_configure(tag, foreground=pismo, background=pozadie)
        self.tabulka.item(str(i), tags=(tag,))

    def prepni(self, riadok):
        """Klik na riadok (alebo Enter) ho zaškrtne alebo odškrtne."""
        if riadok is None or riadok == "":
            return
        i = int(riadok)
        if i >= len(self.vysledky):
            return
        if i in self.vybrane:
            self.vybrane.remove(i)
            self.tabulka.set(str(i), "vyber", "☐")
        else:
            self.vybrane.add(i)
            self.tabulka.set(str(i), "vyber", "✕" if self.rezim.get() == "kluc" else "☑")
            if getattr(self, "zo_zivo", False) and self.rezim.get() != "kluc" and getattr(self, "posledne_hladane", None):
                self.pridaj_do_historie(self.posledne_hladane)   # niečo si vybral -> hľadanie stálo za to
                self.zo_zivo = False
        self.oznac_riadok(i)
        self.aktualizuj_tlacidla()

    def aktualizuj_tlacidla(self):
        n = len(self.vybrane)
        if self.rezim.get() == "kluc":
            self.tl_hlavne.configure(style="Zmazat.TButton",
                                     text=f"Zmazať z kľúča  ({n})" if n else "Klikni na pesničky, ktoré chceš zmazať")
        else:
            slovo = "Pridať do fronty" if self.v_procese else "Stiahnuť"
            self.tl_hlavne.configure(style="Hlavne.TButton",
                                     text=f"{slovo}  ({n})" if n else "Vyber pesničky ☐ a potom stiahni")
        self.tl_hlavne.state(["!disabled"] if n else ["disabled"])
        self.tl_hladaj.state(["!disabled"])

    # =====================================================================
    # Otvorený album
    # =====================================================================
    def dvojklik(self, udalost):
        riadok = self.tabulka.identify_row(udalost.y)
        if riadok and self.tabulka.identify_column(udalost.x) != "#1" \
                and int(riadok) < len(self.vysledky) and self.vysledky[int(riadok)].get("album"):
            self.otvor_album(int(riadok))

    def _uloz_pohlad(self):
        """Zapamätá si aktuálny zoznam, aby sa dalo vrátiť (← Späť)."""
        self.zasobnik.append({"vysledky": list(self.vysledky), "obrazky": dict(self.obrazky), "pohlad": self.pohlad,
                              "album": self.otvoreny_album, "nadpis": self.album_nadpis.cget("text"),
                              "popis": self.album_popis.cget("text")})

    def _ukaz_listu(self, nadpis, popis, spat_na):
        self.album_nadpis.configure(text=nadpis)
        self.album_popis.configure(text=popis)
        self.album_spat.configure(text=f"← {spat_na}")
        if not self.album_lista.winfo_ismapped():
            self.album_lista.pack(fill="x", pady=(0, 10), before=self.ram_zoznamu)

    def otvor_album(self, i):
        if i >= len(self.vysledky) or not self.vysledky[i].get("album") or self.pohlad == "album":
            return
        album = self.vysledky[i]
        spat_na = "Interpret" if self.pohlad == "interpret" else "Výsledky"
        self._uloz_pohlad()
        self.pohlad, self.otvoreny_album = "album", album
        self._ukaz_listu(album["nazov"], "načítavam skladby…", spat_na)
        self.album_vsetky.pack(side="right")
        self.tl_mix.pack_forget()
        self.zacni_hladat(f"Otváram album „{album['nazov']}“…")
        threading.Thread(target=nacitaj_skladby_albumu, args=(album, self.posta, self.cislo_hladania),
                         daemon=True).start()

    def mix_na_cestu(self, pocet=20):
        """Na stránke interpreta vyberie jeho top pesničky (nie albumy), ktoré ešte nemáš."""
        if self.pohlad != "interpret":
            return
        vybrane = 0
        for i, v in enumerate(self.vysledky):
            if v.get("album") or v.get("uz"):
                continue
            if i not in self.vybrane:
                self.prepni(str(i))
            vybrane += 1
            if vybrane >= pocet:
                break
        self.stav.configure(text=f"Vybraté: {kusov(vybrane, 'pesnička', 'pesničky', 'pesničiek')} – stlač Stiahnuť.",
                            foreground=F["sivy"])

    def otvor_interpreta(self, meno):
        if not meno or self.rezim.get() == "kluc":
            return
        if self.pohlad == "interpret" and self.album_nadpis.cget("text") == meno:
            return
        spat_na = {"album": "Album", "interpret": "Interpret"}.get(self.pohlad, "Výsledky")
        self._uloz_pohlad()
        self.pohlad, self.otvoreny_album = "interpret", None
        self._ukaz_listu(meno, "načítavam…", spat_na)
        self.album_vsetky.pack_forget()
        self.tl_mix.pack(side="right")
        self.zacni_hladat(f"Načítavam interpreta {meno}…")
        threading.Thread(target=nacitaj_interpreta, args=(meno, self.posta, self.cislo_hladania),
                         daemon=True).start()

    def zatvor_album(self, obnov=True):
        """← Späť: vráti predchádzajúci zoznam. obnov=False = zahodí celú históriu (nové hľadanie)."""
        if self.pohlad is None:
            return
        self.cislo_hladania = getattr(self, "cislo_hladania", 0) + 1          # zruší rozbehnuté načítanie
        self.hlada = False
        if not obnov or not self.zasobnik:
            self.zasobnik.clear()
            self.pohlad, self.otvoreny_album = None, None
            self.album_lista.pack_forget()
            return
        stav = self.zasobnik.pop()
        self.pohlad, self.otvoreny_album = stav["pohlad"], stav["album"]
        self.vysledky = stav["vysledky"]
        self.ukaz_vysledky()
        for i, foto in stav["obrazky"].items():                                 # obrázky netreba sťahovať znova
            if self.tabulka.exists(str(i)):
                self.obrazky[i] = foto
                self.tabulka.item(str(i), image=foto)
        if self.pohlad is None:
            self.album_lista.pack_forget()
        else:
            spat_na = {"album": "Album", "interpret": "Interpret"}.get(
                self.zasobnik[-1]["pohlad"] if self.zasobnik else None, "Výsledky")
            self._ukaz_listu(stav["nadpis"], stav["popis"], spat_na)
            if self.pohlad == "album":
                self.album_vsetky.pack(side="right")
                self.tl_mix.pack_forget()
            else:
                self.album_vsetky.pack_forget()
                self.tl_mix.pack(side="right")
        self.aktualizuj_tlacidla()

    # =====================================================================
    # Vyhľadávanie
    # =====================================================================
    def pise(self, udalost):
        """Hľadanie počas písania: spustí sa 0,6 s po poslednom stlačení klávesu."""
        self.napoveda()
        if udalost is not None and udalost.keysym in ("Return", "KP_Enter", "Up", "Down", "Left", "Right",
                                                       "Shift_L", "Shift_R", "Control_L", "Control_R", "Escape",
                                                       "Tab", "Alt_L", "Alt_R"):
            return
        if getattr(self, "casovac_hladania", None):
            self.after_cancel(self.casovac_hladania)
        self.casovac_hladania = self.after(900, lambda: self.hladaj(zo_zivo=True))   # počká, kým dopíše

    def hladaj(self, zo_zivo=False):
        if getattr(self, "casovac_hladania", None):
            self.after_cancel(self.casovac_hladania)
            self.casovac_hladania = None
        text = self.pole.get().strip()
        if not text:
            return
        if zo_zivo and (len(text) < 3 or text == getattr(self, "posledne_hladane", None)):
            return                                    # príliš krátke alebo už hľadané
        self.posledne_hladane = text
        self.zo_zivo = zo_zivo
        self.zatvor_album(obnov=False)
        odkaz = text if text.startswith("http") else "https://" + text
        if text.startswith("http") or je_youtube(odkaz):       # vložený odkaz, aj bez https://
            if not je_youtube(odkaz):
                messagebox.showwarning(NAZOV, "Toto nie je odkaz z YouTube.\n"
                                              "Z bezpečnostných dôvodov beriem len youtube.com.")
                return
            self.zacni_hladat("Načítavam odkaz…")
            threading.Thread(target=nacitaj_odkaz, args=(odkaz, self.posta, self.volby.get("youtube_music", True),
                                                         self.cislo_hladania), daemon=True).start()
            return
        # rovnaké hľadanie za posledných 10 minút -> hneď z pamäte, bez čakania na YouTube
        kluc = (text.lower(), self.rezim.get(), self.volby.get("youtube_music", True))
        ulozene = self.pamat_hladania.get(kluc)
        if ulozene and time.time() - ulozene[0] < 600:
            self.zacni_hladat("")
            self.posta.put(("vysledky", text, [dict(v) for v in ulozene[1]], ulozene[2], self.cislo_hladania))
            return
        self.zacni_hladat(f"Hľadám „{text}“…")
        threading.Thread(target=vyhladaj, args=(text, self.rezim.get() == "albumy", int(self.volby["pocet"]),
                                                self.posta, self.volby.get("youtube_music", True),
                                                self.cislo_hladania), daemon=True).start()

    def zacni_hladat(self, text):
        self.cislo_hladania = getattr(self, "cislo_hladania", 0) + 1   # novšie hľadanie prebije staršie
        self.hlada = True
        self.vysledky = []
        self.ukaz_vysledky()
        self.ukaz_prazdny(text)
        self.aktualizuj_tlacidla()

    # =====================================================================
    # Prehrávač ukážky (pygame)
    # =====================================================================
    def priprav_vopred(self, i):
        """Myš chvíľu stojí nad pesničkou -> potichu pripravíme ukážku, aby ▶ hralo hneď."""
        self.casovac_vopred = None
        if (self.v_procese or self.hra is not None or i >= len(self.vysledky) or pygame is False
                or self.rezim.get() == "kluc"):
            return                                 # pri sťahovaní nezaberáme wifi
        v = self.vysledky[i]
        odkaz = v.get("odkaz")
        if not odkaz or v.get("album") or odkaz in self.pripravene or odkaz in self.pripravuje:
            return
        if len(self.pripravuje) >= 1:
            return                                 # naraz len jedna
        self.pripravuje.add(odkaz)
        threading.Thread(target=priprav_ukazku, args=(odkaz, False, self.posta, True), daemon=True).start()

    def uloz_pripravenu(self, ogg, nazov, dlzka, priecinok, odkaz):
        self.pripravuje.discard(odkaz)
        if getattr(self, "caka_na", None) == odkaz and self.hra is not None:
            self.caka_na = None                    # už naň klikli – hneď hrať
            self.spusti_ukazku(ogg, nazov, dlzka, priecinok)
            return
        self.pripravene[odkaz] = (ogg, nazov, dlzka, priecinok)
        while len(self.pripravene) > 3:            # držíme len posledné 3
            stara = next(iter(self.pripravene))
            shutil.rmtree(self.pripravene.pop(stara)[3], ignore_errors=True)

    def vypocuj(self, i):
        if not nacitaj_pygame():
            messagebox.showinfo(NAZOV, "Prehrávač nie je nainštalovaný. Spusti  1 - Instaluj.bat")
            return
        self.zastav_ukazku()
        self.hra = i
        self.tabulka.set(str(i), "hraj", "…")
        self.oznac_riadok(i)
        v = self.vysledky[i]
        je_subor = "cesta" in v
        if not je_subor and v.get("odkaz") in self.pripravene:
            self.spusti_ukazku(*self.pripravene.pop(v["odkaz"]))      # pripravená vopred -> hneď
            return
        if not je_subor and v.get("odkaz") in self.pripravuje:
            self.caka_na = v["odkaz"]              # práve sa pripravuje – počkáme na ňu
            return
        threading.Thread(target=priprav_ukazku, args=(v["cesta"] if je_subor else v["odkaz"], je_subor,
                                                       self.posta), daemon=True).start()

    def spusti_ukazku(self, ogg, nazov, dlzka, priecinok):
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(44100)
            pygame.mixer.music.load(ogg)
            pygame.mixer.music.play()
        except Exception as chyba:
            log.exception("Prehrávanie zlyhalo")
            shutil.rmtree(priecinok, ignore_errors=True)
            self.zastav_ukazku()
            messagebox.showerror(NAZOV, f"Zvuk sa nedá prehrať:\n{chyba}")
            return
        self.prehravac = {"dlzka": dlzka, "zaciatok": 0.0, "pauza": False, "priecinok": priecinok}
        self.tabulka.set(str(self.hra), "hraj", "■")
        self.ukaz_detail()
        self.prehrava_nazov.configure(text=nazov)
        self.posuvnik_cas.configure(to=max(dlzka, 1))
        self.posuvnik_cas.set(0)
        self.tl_pauza.configure(text="❚❚")
        if not self.prehravac_ram.winfo_ismapped():
            self.prehravac_ram.pack(fill="x", side="bottom", pady=(0, 14), after=self.spodok)
        self.nacitaj_text()                              # ak je otvorené okno s textom, načíta nový text

    def aktualna_pozicia(self):
        p = self.prehravac
        if not p:
            return 0
        if p["pauza"]:
            return p["zaciatok"]
        return p["zaciatok"] + max(pygame.mixer.music.get_pos(), 0) / 1000

    # ----- okno s textom pesničky
    def prepni_text(self):
        okno = getattr(self, "text_okno", None)
        if okno is not None and okno.winfo_exists():
            okno.destroy()
            self.text_okno = None
            return
        okno = self.text_okno = tk.Toplevel(self)
        okno.title("Text pesničky")
        okno.geometry(f"460x620+{self.winfo_rootx() + self.winfo_width() - 480}+{self.winfo_rooty() + 40}")
        okno.configure(bg=F["pozadie"])
        okno.transient(self)
        self.text_nadpis = ttk.Label(okno, text="", style="Hrube.TLabel", wraplength=420)
        self.text_nadpis.pack(anchor="w", padx=20, pady=(16, 8))
        self.text_pole = tk.Text(okno, wrap="word", relief="flat", borderwidth=0, highlightthickness=0,
                                 font="p_normal", bg=F["pozadie"], fg=F["sivy"], padx=20, pady=4, spacing1=4, spacing3=4,
                                 cursor="arrow")
        self.text_pole.pack(fill="both", expand=True)
        self.text_pole.tag_configure("aktualny", foreground=F["text"], font="p_hrube")
        ttk.Label(okno, text="Texty: lrclib.net", style="Maly.TLabel").pack(anchor="e", padx=20, pady=(4, 10))
        okno.bind("<Escape>", lambda e: self.prepni_text())
        tmavy_titulok(okno, self.tmavy)
        self.text_riadky, self.text_aktualny = [], None
        self.nacitaj_text()

    def nacitaj_text(self):
        """Načíta text k pesničke, ktorá práve hrá v ukážke."""
        if not (getattr(self, "text_okno", None) and self.text_okno.winfo_exists()):
            return
        nazov = self.prehrava_nazov.cget("text") if self.prehravac else ""
        self.text_kolo = getattr(self, "text_kolo", 0) + 1
        self.text_nadpis.configure(text=nazov or "Pusti ukážku pesničky (▶).")
        self.text_pole.configure(state="normal")
        self.text_pole.delete("1.0", "end")
        self.text_pole.insert("1.0", "Hľadám text…" if nazov else "")
        self.text_pole.configure(state="disabled")
        if nazov:
            threading.Thread(target=nacitaj_text_piesne, args=(nazov, self.prehravac["dlzka"], self.text_kolo,
                                                               self.posta), daemon=True).start()

    def ukaz_text(self, riadky, casovany):
        self.text_riadky = riadky if casovany else []
        self.text_aktualny = None
        self.text_pole.configure(state="normal")
        self.text_pole.delete("1.0", "end")
        if not riadky:
            self.text_pole.insert("1.0", "Text k tejto pesničke som nenašiel.")
        for _, r in riadky:
            self.text_pole.insert("end", (r or "♪") + "\n")
        self.text_pole.configure(state="disabled")

    def posun_text(self, pozicia):
        """Zvýrazní riadok, ktorý sa práve spieva."""
        if not getattr(self, "text_riadky", None) or not (getattr(self, "text_okno", None)
                                                          and self.text_okno.winfo_exists()):
            return
        index = None
        for k, (t, _) in enumerate(self.text_riadky):
            if t is not None and t <= pozicia + 0.3:
                index = k
        if index == self.text_aktualny:
            return
        self.text_aktualny = index
        self.text_pole.tag_remove("aktualny", "1.0", "end")
        if index is not None:
            self.text_pole.tag_add("aktualny", f"{index + 1}.0", f"{index + 1}.end")
            self.text_pole.see(f"{min(index + 6, len(self.text_riadky))}.0")

    def tik_prehravaca(self):
        """Každú štvrťsekundu posunie posuvník a čas."""
        p = self.prehravac
        if p:
            pozicia = min(self.aktualna_pozicia(), p["dlzka"])
            self.posun_text(pozicia)
            if not self.tahame:
                self.posuvnik_cas.set(pozicia)
            self.cas_napis.configure(text=f"{cas(pozicia) or '0:00'} / {cas(p['dlzka'])}")
            if not p["pauza"] and not pygame.mixer.music.get_busy():
                self.zastav_ukazku()                 # dohralo
        self.after(250, self.tik_prehravaca)

    def pauza(self):
        p = self.prehravac
        if not p:
            return
        if p["pauza"]:
            pygame.mixer.music.play(start=p["zaciatok"])
            p["pauza"] = False
            self.tl_pauza.configure(text="❚❚")
        else:
            p["zaciatok"] = self.aktualna_pozicia()
            pygame.mixer.music.stop()
            p["pauza"] = True
            self.tl_pauza.configure(text="▶")

    def posuvnik_klik(self, udalost):
        """Prepočíta pozíciu myši na sekundy a nastaví posuvník (namiesto malých krokov ttk.Scale)."""
        self.tahame = True
        sirka = max(self.posuvnik_cas.winfo_width(), 1)
        koniec = float(self.posuvnik_cas.cget("to"))
        self.posuvnik_cas.set(max(0.0, min(koniec, udalost.x / sirka * koniec)))
        if self.prehravac:
            self.cas_napis.configure(text=f"{cas(self.posuvnik_cas.get()) or '0:00'} / {cas(self.prehravac['dlzka'])}")
        return "break"                                 # vypne pôvodné správanie ttk.Scale

    def posun_ukazku(self, _udalost=None):
        """Pustí ukážku od miesta, kam sa posunul posuvník."""
        self.tahame = False
        p = self.prehravac
        if not p:
            return
        p["zaciatok"] = float(self.posuvnik_cas.get())
        if not p["pauza"]:
            pygame.mixer.music.play(start=p["zaciatok"])
        return "break"

    def zastav_ukazku(self):
        if self.prehravac:
            try:
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()          # uvoľní súbor, aby sa dal zmazať
            except Exception:
                pass
            shutil.rmtree(self.prehravac["priecinok"], ignore_errors=True)
            self.prehravac = None
        self.prehravac_ram.pack_forget()
        if self.hra is not None and self.tabulka.exists(str(self.hra)):
            stary = self.hra
            self.hra = None
            self.tabulka.set(str(stary), "hraj", "▶")
            self.oznac_riadok(stary)
        self.hra = None
        if hasattr(self, "b_detail"):
            self.ukaz_detail()

    def otvor_youtube(self):
        i = getattr(self, "menu_riadok", None)
        if i is not None and i < len(self.vysledky) and "odkaz" in self.vysledky[i]:
            webbrowser.open(self.vysledky[i]["odkaz"])

    # =====================================================================
    # Kľúč: výber, miesto, obsah (kľúč sa hľadá sám každé 2 sekundy)
    # =====================================================================
    def obnov_kluce(self):
        stary_ciel = self.ciel()
        try:
            self.kluce = najdi_usb_kluce()
        except Exception:
            log.exception("Hľadanie USB kľúčov zlyhalo")
            self.kluce = []
        hodnoty = [f"{nazov}  ({koren[:2]})" for koren, nazov in self.kluce]
        ulozeny = self.nastavenia.get("ciel") or {}
        if not hasattr(self, "vlastny_priecinok") and ulozeny.get("typ") == "priecinok" \
                and os.path.isdir(ulozeny.get("cesta", "")):
            self.vlastny_priecinok = ulozeny["cesta"]           # naposledy vybraný priečinok
        vlastny = getattr(self, "vlastny_priecinok", None)
        if vlastny:
            hodnoty.append(vlastny)
        self.menu_kluc.configure(values=hodnoty + [self.INY])
        if self.kluc.get() not in hodnoty:
            # zapamätaný cieľ má prednosť: kľúč s rovnakým menom (písmeno sa môže zmeniť) alebo priečinok
            zapamatany = None
            if ulozeny.get("typ") == "usb":
                zapamatany = next((h for (k, n), h in zip(self.kluce, hodnoty) if n == ulozeny.get("nazov")), None)
            elif ulozeny.get("typ") == "priecinok" and vlastny in hodnoty:
                zapamatany = vlastny
            self.kluc.set(zapamatany or (hodnoty[0] if hodnoty else "Zastrč USB kľúč"))
        if self.vybrany_usb():
            self.tl_odober.pack(side="right")
        else:
            self.tl_odober.pack_forget()
        if self.ciel() != stary_ciel:
            self.zmena_ciela()
        else:
            self.ukaz_miesto()
        self.after(2000, self.obnov_kluce)

    def vybrany_usb(self):
        for koren, nazov in self.kluce:
            if self.kluc.get() == f"{nazov}  ({koren[:2]})":
                return koren, nazov
        return None

    def ciel(self):
        usb = self.vybrany_usb()
        if usb:
            return os.path.join(usb[0], self.volby["priecinok"] or "Hudba")
        vyber = self.kluc.get()
        return vyber if vyber and os.path.isdir(vyber) else None

    def zmena_ciela(self, _udalost=None):
        if self.kluc.get() == self.INY:
            cesta = filedialog.askdirectory(title="Kam uložiť hudbu?")
            if cesta:
                self.vlastny_priecinok = os.path.normpath(cesta)
                self.kluc.set(self.vlastny_priecinok)
            else:
                self.kluc.set("")
        if _udalost is not None:                                # vybral to človek -> zapamätáme si to
            usb = self.vybrany_usb()
            if usb:
                self.nastavenia["ciel"] = {"typ": "usb", "nazov": usb[1]}
            elif self.ciel():
                self.nastavenia["ciel"] = {"typ": "priecinok", "cesta": self.ciel()}
            uloz_nastavenia(self.nastavenia)
        self.menu_kluc.selection_clear()
        self.uz_mame = co_uz_mame(self.ciel())
        if self.rezim.get() == "kluc":
            self.nacitaj_kluc()
        else:
            self.oznac_uz_mame()
        self.ukaz_miesto()

    def volne_miesto(self):
        ciel = self.ciel()
        if not ciel:
            return None
        try:
            return shutil.disk_usage(os.path.splitdrive(ciel)[0] + os.sep if self.vybrany_usb() else ciel).free
        except Exception:
            return None

    def ukaz_miesto(self):
        """Voľné miesto na kľúči a odhad, koľko pesničiek sa ešte zmestí."""
        volne = self.volne_miesto()
        self.disk = None
        if volne is not None:
            try:
                ciel = self.ciel()
                d = shutil.disk_usage(os.path.splitdrive(ciel)[0] + os.sep if self.vybrany_usb() else ciel)
                self.disk = (d.total, d.used, d.free)
            except Exception:
                pass
        self.obnov_bocny_kluc()
        if volne is None:
            self.miesto.configure(text="")
            return
        index = [f[0] for f in FORMATY].index(self.format.get())
        pesniciek = int(volne / (FORMATY[index][4] * 3.8 * 1024 * 1024))   # priemerná pesnička ~3,8 min
        self.miesto.configure(text=f"Voľné {velkost(volne)}  ·  ešte asi {pesniciek} pesničiek")

    # ----- naplniť kľúč
    def napln_kluc(self):
        if not self.ciel():
            messagebox.showwarning(NAZOV, "Zastrč USB kľúč alebo vyber priečinok.")
            return
        okno = tk.Toplevel(self)
        okno.title("Naplniť kľúč")
        okno.configure(bg=F["pozadie"])
        okno.transient(self)
        okno.resizable(False, False)
        ram = ttk.Frame(okno, padding=(24, 20))
        ram.pack(fill="both", expand=True)
        volne = self.volne_miesto() or 0
        ttk.Label(ram, text="Naplniť kľúč hudbou", style="Hrube.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(ram, text=f"Voľné miesto: {velkost(volne)}. Pesničky sa zamiešajú, aby v aute "
                            "nehral jeden interpret za druhým.", style="Maly.TLabel", wraplength=420,
                  justify="left").grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 14))
        ttk.Label(ram, text="Interpreti (oddeľ čiarkou)").grid(row=2, column=0, columnspan=2, sticky="w")
        interpreti = tk.StringVar(value=", ".join(self.nastavenia.get("oblubeni", [])))
        pole = ttk.Entry(ram, textvariable=interpreti, font="p_normal", width=46)
        pole.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 12))
        ttk.Label(ram, text="Koľko miesta zaplniť (GB)").grid(row=4, column=0, sticky="w")
        gb = tk.DoubleVar(value=round(min(2.0, max(0.5, volne / 1024 ** 3 * 0.9)), 1))
        ttk.Spinbox(ram, from_=0.1, to=max(0.5, round(volne / 1024 ** 3, 1)), increment=0.5, textvariable=gb,
                    width=7, font="p_maly").grid(row=4, column=1, sticky="e")
        ttk.Label(ram, text="Najviac pesničiek od jedného interpreta").grid(row=5, column=0, sticky="w", pady=(8, 0))
        na_jedneho = tk.IntVar(value=20)
        ttk.Spinbox(ram, from_=5, to=50, increment=5, textvariable=na_jedneho, width=7,
                    font="p_maly").grid(row=5, column=1, sticky="e", pady=(8, 0))
        stav = ttk.Label(ram, text="", style="Maly.TLabel")
        stav.grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))

        def spusti():
            mena = [m.strip() for m in interpreti.get().split(",") if m.strip()]
            try:
                limit = float(gb.get()) * 1024 ** 3
                pocet = max(1, min(50, int(na_jedneho.get())))
            except (tk.TclError, ValueError):
                stav.configure(text="Skontroluj čísla.", foreground=F["cerveny_text"])
                return
            if not mena:
                stav.configure(text="Napíš aspoň jedného interpreta.", foreground=F["cerveny_text"])
                return
            if limit > volne:
                stav.configure(text="Toľko miesta na kľúči nie je.", foreground=F["cerveny_text"])
                return
            index = [f[0] for f in FORMATY].index(self.format.get())
            stav.configure(text="Vyberám pesničky…", foreground=F["sivy"])
            tlacidlo.state(["disabled"])
            self.okno_naplnenia = okno
            threading.Thread(target=vyber_na_naplnenie,
                             args=(mena, limit, FORMATY[index][4], pocet, set(self.uz_mame[0]), self.posta),
                             daemon=True).start()
        tlacidlo = ttk.Button(ram, text="Vybrať pesničky", style="Hlavne.TButton", command=spusti)
        tlacidlo.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        okno.bind("<Escape>", lambda e: okno.destroy())
        tmavy_titulok(okno, self.tmavy)
        pole.focus()

    def stiahni_mix(self, polozky, spolu):
        ciel = self.ciel()
        okno = getattr(self, "okno_naplnenia", None)
        if okno is not None and okno.winfo_exists():
            okno.destroy()
        if not polozky:
            messagebox.showinfo(NAZOV, "Nenašiel som žiadne nové pesničky (možno ich už všetky máš).")
            return
        interpretov = len({p["nazov"].split(" - ")[0] for p in polozky})
        if not messagebox.askyesno(NAZOV, f"Vybral som {kusov(len(polozky), 'pesničku', 'pesničky', 'pesničiek')} "
                                          f"od {kusov(interpretov, 'interpreta', 'interpretov', 'interpretov')} "
                                          f"(asi {velkost(spolu)}).\n\nUložia sa do priečinka „Mix na cestu“ "
                                          "v zamiešanom poradí. Stiahnuť?"):
            return
        # číslovanie pokračuje za tým, čo už v priečinku Mix je (001, 002, …)
        mix = os.path.join(ciel, "Mix na cestu")
        uz = [int(m.group(1)) for f in (os.listdir(mix) if os.path.isdir(mix) else [])
              for m in [re.match(r"^(\d{3}) ", f)] if m]
        zaciatok = max(uz, default=0)
        index_formatu = [f[0] for f in FORMATY].index(self.format.get())
        if not self.zmesti_sa(polozky, ciel, index_formatu):
            return
        if not self.v_procese:
            self.vysledok_fronty = {"subory": 0, "chyby": []}
        for k, p in enumerate(polozky, start=zaciatok + 1):
            p = dict(p, album_nazov="Mix na cestu", cislo=k, sirka_cisla=3)
            self.dalsie_id += 1
            self.fronta.put({"id": self.dalsie_id, "polozka": p, "ciel": ciel, "format": index_formatu,
                             "volby": dict(self.volby, cislovanie=True)})
            self.fronta_zoznam.append({"id": self.dalsie_id, "nazov": p["nazov"], "stav": "čaká", "farba": "sivy"})
            self.v_procese += 1
        self.tl_zrus.pack(side="left", padx=(12, 0))
        self.ukaz_frontu()
        self.obnov_bocny()
        self.aktualizuj_tlacidla()

    # ----- kontrola a oprava kľúča
    def skontroluj(self):
        if self.kontroluje or not self.vysledky or self.rezim.get() != "kluc":
            return
        self.kontroluje = True
        self.zastav_ukazku()
        self.tl_oprav.pack_forget()
        self.tl_kontrola.configure(text="Kontrolujem…")
        for i, v in enumerate(self.vysledky):
            v.pop("problem", None)
            self.tabulka.set(str(i), "info", v["info"])
            self.oznac_riadok(i)
        threading.Thread(target=skontroluj_kluc, args=(list(self.vysledky), self.kolo, self.posta),
                         daemon=True).start()

    def problemy(self):
        return [(i, v) for i, v in enumerate(self.vysledky)
                if v.get("problem") and not v["problem"].startswith(("✓", "✕", "↻"))]

    def ukaz_vysledok_kontroly(self):
        zle = self.problemy()
        poskodene = sum(1 for _, v in zle if "poškod" in v["problem"] or "prázdny" in v["problem"])
        if not zle:
            self.stav.configure(text=f"✓ Kľúč je v poriadku – {kusov(len(self.vysledky), 'pesnička', 'pesničky', 'pesničiek')}"
                                     " bez problémov.", foreground=F["zelena"])
            self.tl_oprav.pack_forget()
            return
        casti = [kusov(poskodene, "poškodená", "poškodené", "poškodených")] if poskodene else []
        if len(zle) - poskodene:
            casti.append(kusov(len(zle) - poskodene, "bez obalu/názvu", "bez obalu/názvu", "bez obalu/názvu"))
        self.stav.configure(text="Našiel som: " + ", ".join(casti) + ".", foreground=F["cerveny_text"])
        self.tl_oprav.configure(text=f"🛠 Opraviť problémy ({len(zle)})")
        self.tl_oprav.pack(side="right", padx=(0, 18))

    def oprav_problemy(self):
        zle = self.problemy()
        if not zle or self.kontroluje:
            return
        poskodene = sum(1 for _, v in zle if "poškod" in v["problem"] or "prázdny" in v["problem"])
        text = "Doplním chýbajúce obaly a názvy podľa YouTube Music."
        if poskodene:
            text += f"\n{kusov(poskodene, 'Poškodený súbor', 'Poškodené súbory', 'Poškodených súborov')} stiahnem znova " \
                    "a nahradím pod rovnakým menom."
        if not messagebox.askyesno(NAZOV, text + "\n\nPokračovať?"):
            return
        self.kontroluje = True
        self.tl_oprav.pack_forget()
        for i, v in zle:
            v["problem_povodny"] = v["problem"]
            self.tabulka.set(str(i), "info", "opravujem…")
        self.stav.configure(text="Opravujem…", foreground=F["sivy"])
        threading.Thread(target=oprav_subory, args=(zle, self.ciel(), self.posta), daemon=True).start()

    def nacitaj_kluc(self):
        """Obsah záložky Na kľúči."""
        ciel = self.ciel()
        self.vysledky = subory_na_kluci(ciel)
        spolu = sum(os.path.getsize(v["cesta"]) for v in self.vysledky)
        self.tl_oprav.pack_forget()
        self.tl_kontrola.configure(text="Skontrolovať kľúč")
        if ciel:
            self.suhrn_kluca.configure(text=f"{kusov(len(self.vysledky), 'pesnička', 'pesničky', 'pesničiek')}"
                                            f"  ·  {velkost(spolu)}  ·  {ciel}")
        else:
            self.suhrn_kluca.configure(text="")
        self.ukaz_vysledky()

    def odober(self):
        usb = self.vybrany_usb()
        if not usb:
            return
        if self.v_procese:
            messagebox.showwarning(NAZOV, "Počkaj, kým sa sťahovanie dokončí, alebo ho zruš.")
            return
        self.zastav_ukazku()
        try:
            odober_kluc(usb[0][0])
            self.stav.configure(text=f"✓ Kľúč {usb[0][:2]} môžeš vytiahnuť.", foreground=F["zelena"])
        except Exception:
            log.exception("Odobratie kľúča zlyhalo")
            self.stav.configure(text="Kľúč sa nedal odobrať. Zavri priečinky, ktoré sú na ňom otvorené.",
                                foreground=F["cerveny_text"])

    # =====================================================================
    # Hlavné tlačidlo: Stiahnuť / Pridať do fronty / Zmazať z kľúča
    # =====================================================================
    def hlavne_tlacidlo(self):
        if not self.vybrane:
            return
        if self.rezim.get() == "kluc":
            self.zmaz_vybrane()
        else:
            self.pridaj_do_fronty()

    def pridaj_do_fronty(self):
        ciel = self.ciel()
        if not ciel:
            messagebox.showwarning(NAZOV, "Zastrč USB kľúč alebo vyber priečinok.")
            return
        polozky = [self.vysledky[i] for i in sorted(self.vybrane)]
        if any(p["album"] for p in polozky):
            if not messagebox.askyesno(NAZOV, "Albumy môžu mať veľa skladieb a sťahovanie potrvá dlhšie.\n"
                                              "Pokračovať?"):
                return
        index_formatu = [f[0] for f in FORMATY].index(self.format.get())
        if not self.v_procese:
            self.vysledok_fronty = {"subory": 0, "chyby": []}
        for p in polozky:
            self.dalsie_id += 1
            self.fronta.put({"id": self.dalsie_id, "polozka": p, "ciel": ciel, "format": index_formatu,
                             "volby": dict(self.volby)})
            self.fronta_zoznam.append({"id": self.dalsie_id, "nazov": p["nazov"], "stav": "čaká", "farba": "sivy"})
            self.v_procese += 1
        self.obnov_bocny()
        for i in list(self.vybrane):
            self.prepni(str(i))                       # odškrtneme – dá sa vyberať ďalej
        self.tl_zrus.pack(side="left", padx=(12, 0))
        self.ukaz_frontu()
        self.aktualizuj_tlacidla()

    def zmesti_sa(self, polozky, ciel, index_formatu):
        """Odhadne veľkosť (dĺžka × MB za minútu) a upozorní, ak sa to nezmestí na kľúč."""
        minut = 0.0
        for p in polozky:
            if p.get("album"):
                m = re.search(r"(\d+) skladb", p.get("info") or "")
                minut += (int(m.group(1)) if m else 12) * 4.5
            else:
                minut += (cas_na_sekundy(re.sub(r"^.*?(\d+:\d+(:\d+)?).*$", r"\1", p.get("info") or "")) or 270) / 60
        potrebne = minut * FORMATY[index_formatu][4] * 1024 * 1024
        try:
            volne = shutil.disk_usage(ciel).free
        except OSError:
            return True
        if potrebne <= volne * 0.97:
            return True
        mb = lambda b: f"{b / 1024 / 1024:,.0f} MB".replace(",", " ")
        return messagebox.askyesno(NAZOV, f"Na kľúč sa to asi nezmestí.\n\nTreba približne {mb(potrebne)}, "
                                          f"voľné je {mb(volne)}.\n\nVymaž niečo na záložke Na kľúči, "
                                          f"alebo zvoľ menší formát (MP3).\n\nSkúsiť aj tak?", icon="warning")

    def ukaz_frontu(self, nazov=None):
        self.stav.unbind("<Button-1>")
        self.stav.configure(cursor="")
        if nazov:
            self.aktualne_stahovanie = nazov
        zvysok = self.v_procese - max(1, len(getattr(self, "priebehy", {})))
        text = f"Sťahujem  ·  {getattr(self, 'aktualne_stahovanie', '')}"
        if zvysok > 0:
            text += f"  ·  vo fronte ešte {zvysok}"
        self.stav.configure(text=text, foreground=F["sivy"])

    def upozorni(self):
        """Koniec sťahovania: krátky zvuk a bliknutie na paneli úloh, ak je okno v pozadí."""
        try:
            self.bell()
            if os.name == "nt" and self.focus_displayof() is None:
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
                ctypes.windll.user32.FlashWindow(hwnd, True)
        except Exception:
            pass

    def zrus_stahovanie(self):
        if not self.v_procese:
            return
        while True:                                # vyprázdnime frontu…
            try:
                uloha = self.fronta.get_nowait()
                self.v_procese -= 1
                self.stav_v_bocnom(uloha, "zrušené", "sivy")
            except queue.Empty:
                break
        self.zrus.set()                            # …a zastavíme to, čo sa práve sťahuje
        self.stav.configure(text="Ruším…", foreground=F["sivy"])

    def uloha_skoncila(self, uloha=None):
        if uloha:
            self.priebehy.pop(uloha["id"], None)
        self.v_procese -= 1
        if self.v_procese <= 0:
            self.v_procese = 0
            self.zrus.clear()
            self.tl_zrus.pack_forget()
            self.lista["value"] = 0
            v = self.vysledok_fronty
            if v["chyby"]:
                self.stav.configure(text=f"Uložené: {v['subory']}. Nepodarilo sa: {len(v['chyby'])}.",
                                    foreground=F["cerveny_text"])
                messagebox.showwarning(NAZOV, "Toto sa nepodarilo stiahnuť:\n\n" + "\n".join(v["chyby"][:10]))
            if v["subory"] and self.vybrany_usb():
                self.ukaz_hotovo(v["subory"])
            if v["subory"] and not v["chyby"]:
                self.stav.configure(text=f"✓ Hotovo – uložené: {v['subory']}. Otvoriť priečinok ›",
                                    foreground=F["zelena"], cursor="hand2")
                self.stav.bind("<Button-1>", lambda e: (self.otvor_ciel(), self.stav.configure(cursor="")))
            self.upozorni()
        else:
            self.ukaz_frontu()
        self.uz_mame = co_uz_mame(self.ciel())
        self.oznac_uz_mame()
        self.ukaz_miesto()
        self.aktualizuj_tlacidla()

    def zmaz_vybrane(self):
        subory = [self.vysledky[i] for i in sorted(self.vybrane)]
        zoznam = "\n".join("•  " + s["nazov"] for s in subory[:8])
        if len(subory) > 8:
            zoznam += f"\n…a ďalších {len(subory) - 8}"
        if not messagebox.askyesno(NAZOV, f"Natrvalo zmazať z kľúča {len(subory)} pesničiek?\n\n{zoznam}\n\n"
                                          "Toto sa nedá vrátiť späť.", icon="warning"):
            return
        self.zastav_ukazku()
        ciel = self.ciel()
        for s in subory:
            try:
                os.remove(s["cesta"])
            except OSError:
                log.exception("Mazanie %s zlyhalo", s["cesta"])
        # prázdne priečinky albumov tiež zmažeme (ale nikdy nie hlavný priečinok)
        for koren, _, _ in sorted(os.walk(ciel), reverse=True):
            if os.path.normpath(koren) != os.path.normpath(ciel) and not os.listdir(koren):
                os.rmdir(koren)
        log.info("Zmazané z kľúča: %d súborov", len(subory))
        self.stav.configure(text=f"Zmazané: {len(subory)}.", foreground=F["sivy"])
        self.uz_mame = co_uz_mame(ciel)
        self.nacitaj_kluc()
        self.ukaz_miesto()

    # =====================================================================
    # Veľké okno: celá obrazovka a bočný panel s ďalšími funkciami
    # =====================================================================
    def cela_obrazovka(self):
        self.attributes("-fullscreen", not self.attributes("-fullscreen"))

    def zmena_velkosti(self, udalost):
        if udalost.widget is not self:
            return                              # <Configure> chodí od každého prvku, chceme len okno
        sirke = udalost.width >= px(SIROKE_OKNO)
        if sirke and not self.bocny_viditelny:
            self.bocny.pack(side="right", fill="y", before=self.obsah)
            self.ciara_bocna.pack(side="right", fill="y", pady=26, before=self.obsah)
            self.bocny_viditelny = True
            self.obnov_bocny()
        elif not sirke and self.bocny_viditelny:
            self.bocny.pack_forget()
            self.ciara_bocna.pack_forget()
            self.bocny_viditelny = False

    def postav_bocny(self):
        b = self.bocny
        # Detail vybranej pesničky (ukáže sa, keď je nejaký riadok aktívny)
        self.b_detail = ttk.Frame(b)
        self.b_detail_obr = self.tk_prvok(tk.Label(self.b_detail, bd=0))
        self.b_detail_obr.pack(anchor="w")
        self.b_detail_nazov = ttk.Label(self.b_detail, text="", style="Detail.TLabel", wraplength=px(272), justify="left")
        self.b_detail_nazov.pack(anchor="w", pady=(10, 2))
        self.b_detail_kanal = ttk.Label(self.b_detail, text="", style="Odkaz.TLabel", cursor="hand2")
        self.b_detail_kanal.bind("<Button-1>", lambda e: self.aktivny is not None and
                                 self.otvor_interpreta(self.interpret(self.vysledky[self.aktivny])))
        self.b_detail_kanal.pack(anchor="w")
        self.b_detail_info = ttk.Label(self.b_detail, text="", style="Maly.TLabel")
        self.b_detail_info.pack(anchor="w")
        tlacidla = ttk.Frame(self.b_detail)
        tlacidla.pack(anchor="w", pady=(10, 0))
        self.b_detail_hraj = ttk.Button(tlacidla, text="▶ Vypočuť", takefocus=False, style="Detail.TButton",
                                        command=lambda: self.aktivny is not None and self.medzernik())
        self.b_detail_hraj.pack(side="left")
        self.b_detail_oblubeny = ttk.Button(tlacidla, text="☆ Obľúbený", takefocus=False, style="Detail.TButton",
                                            command=self.prepni_oblubeny_aktivny)
        self.b_detail_oblubeny.pack(side="left", padx=(6, 0))
        self.b_detail_album = ttk.Button(tlacidla, text="☰ Skladby", takefocus=False, style="Detail.TButton",
                                         command=lambda: self.aktivny is not None and self.otvor_album(self.aktivny))
        self.b_detail_yt = ttk.Label(self.b_detail, text="Otvoriť na YouTube", style="Odkaz.TLabel", cursor="hand2")
        self.b_detail_yt.pack(anchor="w", pady=(8, 0))
        self.b_detail_yt.bind("<Button-1>", lambda e: self.aktivny is not None and
                              webbrowser.open(self.vysledky[self.aktivny].get("odkaz", "")))
        self.b_detail_ciara = self.tk_prvok(tk.Frame(b, height=1), bg="okraj")

        self.b_fronta_nadpis = ttk.Label(b, text="FRONTA", style="Sekcia.TLabel")
        self.b_fronta = ttk.Frame(b)
        self.b_vycistit = ttk.Label(b, text="Vyčistiť zoznam", style="Odkaz.TLabel", cursor="hand2")
        self.b_vycistit.bind("<Button-1>", lambda e: self.vycisti_frontu())

        self.b_obl_nadpis = ttk.Label(b, text="OBĽÚBENÍ", style="Sekcia.TLabel")
        self.b_obl_nadpis.pack(anchor="w")
        self.b_oblubeni = ttk.Frame(b)
        self.b_oblubeni.pack(fill="x", pady=(6, 0))

        ttk.Label(b, text="KĽÚČ", style="Sekcia.TLabel").pack(anchor="w", pady=(18, 0))
        self.b_kluc_nazov = ttk.Label(b, text="", style="Maly.TLabel")
        self.b_kluc_nazov.pack(anchor="w", pady=(6, 4))
        self.b_kluc_lista = ttk.Progressbar(b, maximum=100, style="Kluc.Horizontal.TProgressbar")
        self.b_kluc_lista.pack(fill="x")
        self.b_kluc_text = ttk.Label(b, text="", style="Maly.TLabel", justify="left")
        self.b_kluc_text.pack(anchor="w", pady=(4, 0))
        self.b_kluc_otvor = ttk.Label(b, text="Otvoriť priečinok na kľúči", style="Odkaz.TLabel", cursor="hand2")
        self.b_kluc_otvor.bind("<Button-1>", lambda e: self.otvor_ciel())

        ttk.Label(b, text="NAPOSLEDY HĽADANÉ", style="Sekcia.TLabel").pack(anchor="w", pady=(18, 0))
        self.b_historia = ttk.Frame(b)
        self.b_historia.pack(fill="x", pady=(6, 0))

        odkaz = ttk.Label(b, text="Klávesové skratky (F1)", style="Odkaz.TLabel", cursor="hand2")
        odkaz.pack(anchor="w", pady=(18, 0))
        odkaz.bind("<Button-1>", lambda e: self.ukaz_skratky())

    def obnov_bocny(self):
        """Prekreslí bočný panel (len keď je viditeľný)."""
        if not self.bocny_viditelny:
            return
        self.ukaz_detail()

        # fronta – len keď v nej niečo je
        for w in self.b_fronta.winfo_children():
            w.destroy()
        self.b_stavy = {}
        if self.fronta_zoznam:
            if not self.b_fronta_nadpis.winfo_ismapped():
                self.b_fronta_nadpis.pack(anchor="w", before=self.b_obl_nadpis)
                self.b_fronta.pack(fill="x", pady=(6, 16), before=self.b_obl_nadpis)
            for z in self.fronta_zoznam[-5:]:
                riadok = ttk.Frame(self.b_fronta)
                riadok.pack(fill="x", pady=1)
                nazov = z["nazov"] if len(z["nazov"]) <= 30 else z["nazov"][:29] + "…"
                ttk.Label(riadok, text=nazov, style="Maly.TLabel", foreground=F["text"]).pack(side="left")
                stav = ttk.Label(riadok, text=z["stav"], style="Maly.TLabel", foreground=F[z["farba"]])
                stav.pack(side="right")
                self.b_stavy[z["id"]] = stav
            if any(z["stav"] in ("✓ hotovo", "✕ chyba", "zrušené") for z in self.fronta_zoznam):
                self.b_vycistit.pack(anchor="w", pady=(0, 16), after=self.b_fronta)
                self.b_fronta.pack_configure(pady=(6, 4))
            else:
                self.b_vycistit.pack_forget()
        else:
            self.b_fronta_nadpis.pack_forget()
            self.b_fronta.pack_forget()
            self.b_vycistit.pack_forget()

        # obľúbení interpreti
        for w in self.b_oblubeni.winfo_children():
            w.destroy()
        oblubeni = self.nastavenia.get("oblubeni", [])
        if not oblubeni:
            ttk.Label(self.b_oblubeni, text="Pridaj cez ☆ pri pesničke.", style="Maly.TLabel").pack(anchor="w")
        for meno in oblubeni[:6]:
            riadok = ttk.Frame(self.b_oblubeni)
            riadok.pack(fill="x", pady=1)
            odkaz = ttk.Label(riadok, text="★ " + meno, style="Odkaz.TLabel", cursor="hand2")
            odkaz.pack(side="left")
            odkaz.bind("<Button-1>", lambda e, t=meno: self.otvor_interpreta_z_panela(t))
            zmaz = ttk.Label(riadok, text="✕", style="Maly.TLabel", cursor="hand2")
            zmaz.pack(side="right")
            zmaz.bind("<Button-1>", lambda e, t=meno: self.prepni_oblubeny(t))

        # história
        for w in self.b_historia.winfo_children():
            w.destroy()
        historia = self.nastavenia.get("historia", [])[:4]
        if not historia:
            ttk.Label(self.b_historia, text="Zatiaľ nič.", style="Maly.TLabel").pack(anchor="w")
        for h in historia:
            riadok = ttk.Frame(self.b_historia)
            riadok.pack(fill="x", pady=1)
            odkaz = ttk.Label(riadok, text=h, style="Odkaz.TLabel", cursor="hand2")
            odkaz.pack(side="left")
            odkaz.bind("<Button-1>", lambda e, t=h: self.hladaj_z_historie(t))
            zmaz = ttk.Label(riadok, text="✕", style="Maly.TLabel", cursor="hand2")
            zmaz.pack(side="right")
            zmaz.bind("<Button-1>", lambda e, t=h: self.zmaz_z_historie(t))
        if historia:
            vsetko = ttk.Label(self.b_historia, text="Vymazať všetko", style="Odkaz.TLabel", cursor="hand2")
            vsetko.pack(anchor="w", pady=(4, 0))
            vsetko.bind("<Button-1>", lambda e: self.zmaz_z_historie(None))
        self.obnov_bocny_kluc()

    # ----- detail pesničky
    def ukaz_detail(self):
        if not self.bocny_viditelny:
            return
        i = self.aktivny
        if i is None or i >= len(self.vysledky):
            self.b_detail.pack_forget()
            self.b_detail_ciara.pack_forget()
            return
        v = self.vysledky[i]
        kluc = self.rezim.get() == "kluc"
        if not self.b_detail.winfo_ismapped():
            self.b_detail.pack(fill="x", before=self.b_obl_nadpis if not self.b_fronta_nadpis.winfo_ismapped()
                               else self.b_fronta_nadpis)
            self.b_detail_ciara.pack(fill="x", pady=16, after=self.b_detail)
        self.b_detail_nazov.configure(text=v["nazov"])
        if kluc:
            self.b_detail_kanal.configure(text=("Album: " + v["kanal"]) if v["kanal"] else "", style="Maly.TLabel")
        else:
            self.b_detail_kanal.configure(text=self.interpret(v) or v["kanal"], style="Odkaz.TLabel")
        info = [v["info"]] if v.get("info") else []
        if v.get("pozretia"):
            info.append(pocet_pozreti(v["pozretia"]))
        if v.get("uz"):
            info.append("✓ už máš")
        if v.get("video"):
            info.append("Hudobné video – môže znieť inak")
        self.b_detail_info.configure(text="  ·  ".join(info))
        self.b_detail_hraj.configure(text="■ Zastaviť" if self.hra == i else "▶ Vypočuť")
        if v.get("album") and self.pohlad != "album":
            self.b_detail_album.pack(side="left", padx=(6, 0))
        else:
            self.b_detail_album.pack_forget()
        interpret = self.interpret(v)
        if kluc or not interpret:
            self.b_detail_oblubeny.pack_forget()
            self.b_detail_yt.pack_forget()
        else:
            self.b_detail_oblubeny.pack(side="left", padx=(6, 0))
            self.b_detail_yt.pack(anchor="w", pady=(8, 0))
            je = interpret in self.nastavenia.get("oblubeni", [])
            self.b_detail_oblubeny.configure(text="★ Obľúbený" if je else "☆ Obľúbený")
        # obrázok: najprv sivý, potom väčší z YouTube
        if kluc or not v.get("obrazok"):
            self.b_detail_obr.configure(image="", width=0, height=0)
            self.b_detail_obr.pack_forget()
        else:
            self.b_detail_obr.pack(anchor="w", before=self.b_detail_nazov)
            if getattr(self, "detail_pre", None) != v.get("obrazok"):
                self.detail_pre = v.get("obrazok")
                self.kolo_detailu += 1
                self.b_detail_obr.configure(image=self.prazdny_detail())
                threading.Thread(target=nacitaj_velky_obrazok, args=(v["obrazok"], self.kolo_detailu, self.posta),
                                 daemon=True).start()

    def prazdny_detail(self):
        if not hasattr(self, "_prazdny_detail"):
            self._prazdny_detail = tk.PhotoImage(width=px(272), height=px(153))
        self._prazdny_detail.put(F["obrazok"], to=(0, 0, px(272), px(153)))
        return self._prazdny_detail

    # ----- obľúbení
    @staticmethod
    def interpret(v):
        """
        Meno interpreta: z názvu 'Aphex Twin - Xtal' -> 'Aphex Twin' (spoľahlivejšie, kanál môže byť
        vydavateľstvo), inak z kanála: 'Aphex Twin - Topic' -> 'Aphex Twin'.
        """
        nazov = v.get("nazov", "")
        if " - " in nazov and not v.get("album"):
            return nazov.split(" - ")[0].strip()
        kanal = (v.get("kanal") or "").lstrip("♪ ").strip()
        if re.fullmatch(r"\d+\.", kanal):                 # v otvorenom albume je v stĺpci číslo skladby
            return ""
        return re.sub(r"\s*(- Topic|VEVO|Official)\s*$", "", kanal, flags=re.I).strip()

    def prepni_oblubeny(self, meno):
        oblubeni = self.nastavenia.setdefault("oblubeni", [])
        if meno in oblubeni:
            oblubeni.remove(meno)
        else:
            oblubeni.insert(0, meno)
        uloz_nastavenia(self.nastavenia)
        self.obnov_bocny()

    def prepni_oblubeny_aktivny(self):
        if self.aktivny is not None and self.aktivny < len(self.vysledky):
            meno = self.interpret(self.vysledky[self.aktivny])
            if meno:
                self.prepni_oblubeny(meno)

    def obnov_bocny_kluc(self):
        if not self.bocny_viditelny:
            return
        usb = self.vybrany_usb()
        if not self.disk:
            self.b_kluc_nazov.configure(text="Zastrč USB kľúč.")
            self.b_kluc_lista["value"] = 0
            self.b_kluc_text.configure(text="")
            self.b_kluc_otvor.pack_forget()
            return
        celkom, pouzite, volne = self.disk
        self.b_kluc_nazov.configure(text=f"{usb[1]}  ({usb[0][:2]})" if usb else self.ciel())
        self.b_kluc_lista["value"] = pouzite * 100 / celkom if celkom else 0
        pesniciek = len(subory_na_kluci(self.ciel()))     # skutočný počet súborov (aj v priečinkoch)
        self.b_kluc_text.configure(text=f"Použité {velkost(pouzite)} z {velkost(celkom)}\n"
                                        f"Pesničiek na kľúči: {pesniciek}")
        self.b_kluc_otvor.pack(anchor="w", pady=(4, 0), after=self.b_kluc_text)

    def stav_v_bocnom(self, uloha, stav, farba):
        for z in self.fronta_zoznam:
            if z["id"] == uloha.get("id"):
                if z["stav"] != stav:
                    rovnaka_farba = z["farba"] == farba
                    z["stav"], z["farba"] = stav, farba
                    stitok = getattr(self, "b_stavy", {}).get(z["id"])
                    if rovnaka_farba and stitok is not None and self.bocny_viditelny:
                        stitok.configure(text=stav)          # len percentá – stačí prepísať text
                    else:
                        self.obnov_bocny()
                break

    def vycisti_frontu(self):
        self.fronta_zoznam = [z for z in self.fronta_zoznam if z["stav"] not in ("✓ hotovo", "✕ chyba", "zrušené")]
        self.obnov_bocny()

    def otvor_interpreta_z_panela(self, meno):
        if self.rezim.get() == "kluc":
            self.prepni_rezim("pesnicky")
        self.otvor_interpreta(meno)

    def hladaj_z_historie(self, text):
        if self.rezim.get() == "kluc":
            self.prepni_rezim("pesnicky")
        self.pole.delete(0, "end")
        self.pole.insert(0, text)
        self.napoveda()
        self.hladaj()

    def otvor_ciel(self):
        ciel = self.ciel()
        if ciel:
            os.makedirs(ciel, exist_ok=True)
            if os.name == "nt":
                os.startfile(ciel)
            else:
                webbrowser.open(ciel)

    # =====================================================================
    # Automatická aktualizácia programu
    # =====================================================================
    def klik_banner(self):
        if self.banner_ucel == "odober":
            self.banner.pack_forget()
            self.odober()
        else:
            self.aktualizuj_program()

    def ukaz_hotovo(self, pocet):
        """Po stiahnutí veľký pruh: hotovo + bezpečne odobrať kľúč (posledný a dôležitý krok)."""
        self.banner_ucel = "odober"
        slovo = kusov(pocet, "pesnička je", "pesničky sú", "pesničiek je")
        self.banner_text.configure(text=f"✓ Hotovo – {slovo} na kľúči. Pred vytiahnutím ho bezpečne odober.")
        self.banner_akcia.configure(text="Odobrať kľúč")
        if not self.banner.winfo_ismapped():
            self.banner.pack(fill="x", pady=(0, 18), before=self.hore)

    def aktualizuj_program(self):
        if not self.nova_verzia:
            return
        if self.v_procese:
            messagebox.showinfo(NAZOV, "Počkaj, kým sa dokončí sťahovanie pesničiek, potom aktualizuj.")
            return
        if not messagebox.askyesno(NAZOV, f"Stiahnuť a nainštalovať {self.nova_verzia['nazov']}?\n\n"
                                          "Program sa na chvíľu zavrie a sám sa znova otvorí."):
            return
        self.banner_akcia.configure(text="")
        self.banner_text.configure(text="Sťahujem novú verziu…")
        threading.Thread(target=stiahni_aktualizaciu, args=(self.nova_verzia, self.posta), daemon=True).start()

    def spusti_instalator(self, cesta):
        """Spustí overený inštalátor potichu a zavrie program (inštalátor ho potom znova otvorí)."""
        log.info("Spúšťam inštalátor aktualizácie %s", cesta)
        try:
            subprocess.Popen([cesta, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"])
        except Exception as chyba:
            log.exception("Inštalátor sa nedal spustiť")
            messagebox.showerror(NAZOV, f"Inštalátor sa nedal spustiť:\n{chyba}")
            return
        self.v_procese = 0
        self.zavri()

    # =====================================================================
    # Rozšírený režim
    # =====================================================================
    def otvor_rozsirene(self):
        if self.rozsirene_okno and self.rozsirene_okno.winfo_exists():
            self.rozsirene_okno.lift()
            self.rozsirene_okno.focus_force()
        else:
            self.rozsirene_okno = RozsireneOkno(self)

    def uloz_volby(self):
        self.nastavenia["rozsirene"] = self.volby
        uloz_nastavenia(self.nastavenia)
        self.uz_mame = co_uz_mame(self.ciel())
        if self.rezim.get() == "kluc":
            self.nacitaj_kluc()
        else:
            self.oznac_uz_mame()

    def diagnostika(self):
        """Text na skopírovanie a poslanie tomu, kto pomáha s programom."""
        riadky = [
            f"{NAZOV} {VERZIA}" + (f" (.exe, zostavené {self.zostavenie['datum']})" if self.zostavenie
                                   else " (.exe)" if getattr(sys, "frozen", False) else " (Python)"),
            f"Windows:   {platform.platform()}",
            f"Python:    {platform.python_version()}",
            f"yt-dlp:    {yt_dlp.version.__version__}",
            f"ffmpeg:    {'OK' if os.path.isfile(FFMPEG) else 'CHÝBA'}  {FFMPEG}",
            f"deno:      {najdi_deno() or 'CHÝBA – YouTube nemusí fungovať'}",
            f"pygame:    {pygame.version.ver if pygame else ('OK (načíta sa pri ukážke)' if __import__('importlib').util.find_spec('pygame') else 'chýba (bez ukážky)')}",
            f"Pillow:    {getattr(sys.modules.get('PIL'), '__version__', 'OK') if Image else 'chýba (bez obrázkov)'}",
            f"Kľúče:     {', '.join(f'{k[:2]} {n}' for k, n in self.kluce) or 'žiadny'}",
            f"Cieľ:      {self.ciel() or '-'}",
            f"Voľné:     {velkost(self.volne_miesto()) if self.volne_miesto() is not None else '-'}",
            f"Formát:    {self.format.get()}",
            f"Voľby:     {json.dumps(self.volby, ensure_ascii=False)}",
            f"Nastavenia: {SUBOR_NASTAVENI}",
        ]
        return "\n".join(riadky)

    # =====================================================================
    # Pošta od vedľajších vlákien (každých 100 ms)
    # =====================================================================
    def skontroluj_postu(self):
        try:
            while True:
                sprava = self.posta.get_nowait()
                druh = sprava[0]

                if druh == "vysledky":
                    _, hladane, vysledky, z_music, cislo = sprava
                    if cislo != getattr(self, "cislo_hladania", 0):
                        continue                           # výsledok staršieho hľadania – zahodíme
                    self.hlada = False
                    if vysledky:
                        self.pamat_hladania[(hladane.lower(), self.rezim.get(), self.volby.get("youtube_music", True))] = \
                            (time.time(), [dict(v) for v in vysledky], z_music)
                    if self.rezim.get() != "kluc":
                        if not getattr(self, "zo_zivo", False):
                            self.pridaj_do_historie(hladane)   # do histórie len potvrdené hľadania
                        self.vysledky = vysledky
                        self.ukaz_vysledky()
                        if not vysledky:
                            self.ukaz_prazdny("Nič som nenašiel.")
                        elif not self.v_procese:
                            self.stav.configure(text=("♪ = pôvodná nahrávka z YouTube Music,  VIDEO = hudobné video"
                                                      if z_music else "Výsledky z YouTube"), foreground=F["sivy"])
                    self.aktualizuj_tlacidla()

                elif druh == "odkaz":
                    if sprava[2] != getattr(self, "cislo_hladania", 0):
                        continue
                    self.hlada = False
                    polozky = sprava[1]
                    self.prepni_rezim("albumy" if polozky[0]["album"] else "pesnicky")
                    self.vysledky = polozky
                    self.ukaz_vysledky()
                    self.prepni("0")                       # rovno zaškrtnuté (pôvodná nahrávka, ak sa našla)
                    if len(polozky) > 1:
                        self.stav.configure(text="♪ Našiel som pôvodnú nahrávku – je vybraná. "
                                                 "Video je pod ňou, keby si chcel jeho verziu.",
                                            foreground=F["sivy"])

                elif druh == "kontrola":
                    _, kolo, i, problemy, hotove, spolu = sprava
                    if kolo != self.kolo or self.rezim.get() != "kluc" or i >= len(self.vysledky):
                        continue
                    self.tl_kontrola.configure(text=f"Kontrolujem {hotove}/{spolu}…")
                    if problemy:
                        v = self.vysledky[i]
                        v["problem"] = ", ".join(problemy)
                        self.tabulka.set(str(i), "info", "⚠ " + v["problem"])
                        self.oznac_riadok(i)

                elif druh == "kontrola_hotova":
                    self.kontroluje = False
                    self.tl_kontrola.configure(text="Skontrolovať znova")
                    if sprava[1] == self.kolo and self.rezim.get() == "kluc":
                        self.ukaz_vysledok_kontroly()

                elif druh == "oprava":
                    _, i, text = sprava
                    if i < len(self.vysledky) and self.rezim.get() == "kluc":
                        self.vysledky[i]["problem"] = text
                        self.tabulka.set(str(i), "info", text)
                        self.oznac_riadok(i)

                elif druh == "oprava_stiahnut":
                    _, i, polozka = sprava
                    ciel = self.ciel()
                    if ciel:
                        index_formatu = next((k for k, f in enumerate(FORMATY)
                                              if f[3] == polozka["nahradit"].rsplit(".", 1)[-1].lower()), 0)
                        self.dalsie_id += 1
                        self.fronta.put({"id": self.dalsie_id, "polozka": polozka, "ciel": ciel,
                                         "format": index_formatu, "volby": dict(self.volby)})
                        self.fronta_zoznam.append({"id": self.dalsie_id, "nazov": polozka["nazov"], "stav": "čaká",
                                                   "farba": "sivy"})
                        if not self.v_procese:
                            self.vysledok_fronty = {"subory": 0, "chyby": []}
                        self.v_procese += 1
                        self.tl_zrus.pack(side="left", padx=(12, 0))
                        if i < len(self.vysledky):
                            self.vysledky[i]["problem"] = "↻ sťahujem znova"
                            self.tabulka.set(str(i), "info", "↻ sťahujem znova")
                            self.oznac_riadok(i)
                        self.obnov_bocny()

                elif druh == "oprava_hotova":
                    self.kontroluje = False
                    if self.rezim.get() == "kluc":
                        ok = sum(1 for v in self.vysledky if (v.get("problem") or "").startswith("✓"))
                        znova = sum(1 for v in self.vysledky if (v.get("problem") or "").startswith("↻"))
                        zle = sum(1 for v in self.vysledky if (v.get("problem") or "").startswith("✕"))
                        casti = [f"opravené {ok}"] + ([f"sťahujem znova {znova}"] if znova else []) + \
                                ([f"nepodarilo sa {zle}"] if zle else [])
                        self.stav.configure(text="🛠 " + ", ".join(casti) + ".",
                                            foreground=F["cerveny_text"] if zle else F["zelena"])

                elif druh == "naplnenie":
                    self.stiahni_mix(sprava[1], sprava[2])

                elif druh == "text_piesne":
                    _, kolo, nazov, riadky, casovany = sprava
                    if kolo == getattr(self, "text_kolo", 0) and getattr(self, "text_okno", None) \
                            and self.text_okno.winfo_exists():
                        self.ukaz_text(riadky, casovany)

                elif druh == "pocet_skladieb":
                    _, kolo, i, pocet = sprava
                    if kolo == self.kolo and i < len(self.vysledky) and self.pohlad != "album":
                        v = self.vysledky[i]
                        zaklad = re.sub(r"\s*·?\s*\d+ skladb(a|y|ieb)$", "", v["info"]).replace("album", "").strip()
                        pocet_text = kusov(pocet, "skladba", "skladby", "skladieb")
                        v["info"] = f"{zaklad} · {pocet_text}" if zaklad else pocet_text
                        if self.tabulka.exists(str(i)) and not v.get("uz"):
                            self.tabulka.set(str(i), "info", v["info"] + "  ›")
                        if i == self.aktivny:
                            self.ukaz_detail()

                elif druh == "interpret":
                    _, meno, polozky, pocet_albumov, cislo = sprava
                    if cislo != getattr(self, "cislo_hladania", 0) or self.pohlad != "interpret":
                        continue
                    self.hlada = False
                    self.vysledky = polozky
                    self.ukaz_vysledky()
                    piesni = len(polozky) - pocet_albumov
                    self.album_popis.configure(text="  ·  ".join(x for x in (
                        kusov(pocet_albumov, "album", "albumy", "albumov") if pocet_albumov else "",
                        kusov(piesni, "pesnička", "pesničky", "pesničiek") if piesni else "") if x))
                    if not polozky:
                        self.ukaz_prazdny("Nič som nenašiel.")
                    elif getattr(self, "po_nacitani_mix", False):
                        self.mix_na_cestu()
                    self.po_nacitani_mix = False
                    self.aktualizuj_tlacidla()

                elif druh == "skladby_albumu":
                    _, album, polozky, cislo = sprava
                    if cislo != getattr(self, "cislo_hladania", 0) or self.pohlad != "album" \
                            or self.otvoreny_album is not album:
                        continue
                    self.hlada = False
                    self.vysledky = polozky
                    self.ukaz_vysledky()
                    spolu = sum(cas_na_sekundy(p["info"]) for p in polozky)
                    popis = (album.get("kanal") or "").lstrip("♪ ").strip()
                    self.album_popis.configure(text="  ·  ".join(x for x in (
                        popis, kusov(len(polozky), "skladba", "skladby", "skladieb"), cas(spolu) if spolu else "") if x))
                    if not polozky:
                        self.ukaz_prazdny("Album je prázdny alebo nedostupný.")
                    self.aktualizuj_tlacidla()

                elif druh == "obrazok":
                    _, kolo, i, obr = sprava
                    if kolo == self.kolo and self.tabulka.exists(str(i)):
                        foto = ImageTk.PhotoImage(obr)
                        self.obrazky[i] = foto
                        self.tabulka.item(str(i), image=foto)

                elif druh == "ukazka_vopred":
                    self.uloz_pripravenu(*sprava[1:])

                elif druh == "ukazka_vopred_zlyhala":
                    self.pripravuje.discard(sprava[1])
                    if getattr(self, "caka_na", None) == sprava[1] and self.hra is not None:
                        self.caka_na = None
                        i = self.hra
                        self.hra = None
                        threading.Thread(target=priprav_ukazku, args=(sprava[1], False, self.posta),
                                         daemon=True).start()
                        self.hra = i

                elif druh == "ukazka":
                    _, ogg, nazov, dlzka, priecinok = sprava
                    if self.hra is None:                   # medzitým to používateľ zrušil
                        shutil.rmtree(priecinok, ignore_errors=True)
                    else:
                        self.spusti_ukazku(ogg, nazov, dlzka, priecinok)

                elif druh == "detail_obrazok":
                    _, kolo, obr = sprava
                    if kolo == self.kolo_detailu:
                        self.detail_foto = ImageTk.PhotoImage(obr)
                        self.b_detail_obr.configure(image=self.detail_foto)

                elif druh == "nova_verzia":
                    self.nova_verzia = sprava[1]
                    self.banner_text.configure(text=f"Je dostupná nová verzia programu ({self.nova_verzia['nazov']}).")
                    self.banner_ucel = "aktualizacia"
                    self.banner_akcia.configure(text="Aktualizovať")
                    self.banner.pack(fill="x", pady=(0, 18), before=self.hore)

                elif druh == "priebeh_aktualizacie":
                    self.banner_text.configure(text=f"Sťahujem novú verziu… {sprava[1]} %")

                elif druh == "aktualizacia_pripravena":
                    self.spusti_instalator(sprava[1])

                elif druh == "chyba_aktualizacie":
                    self.banner_text.configure(text="Aktualizácia sa nepodarila.")
                    self.banner_ucel = "aktualizacia"
                    self.banner_akcia.configure(text="Skúsiť znova")
                    messagebox.showerror(NAZOV, f"Aktualizácia sa nepodarila:\n{sprava[1]}")

                elif druh == "chyba_ukazky":
                    self.zastav_ukazku()
                    messagebox.showerror(NAZOV, sprava[1])

                elif druh == "zacina":
                    self.priebehy[sprava[1]["id"]] = 0
                    self.lista["value"] = sum(self.priebehy.values()) / len(self.priebehy)
                    self.stav_v_bocnom(sprava[1], "sťahujem…", "modry_text")
                    self.ukaz_frontu(sprava[1]["polozka"]["nazov"])

                elif druh == "priebeh":
                    uloha = sprava[3]
                    if uloha["id"] in self.priebehy:
                        self.priebehy[uloha["id"]] = sprava[2]
                        self.lista["value"] = sum(self.priebehy.values()) / len(self.priebehy)
                    self.ukaz_frontu(sprava[1])
                    self.stav_v_bocnom(uloha, f"{sprava[2]} %", "modry_text")

                elif druh == "hotova":
                    self.vysledok_fronty["subory"] += sprava[2]
                    self.stav_v_bocnom(sprava[1], "✓ hotovo", "zelena")
                    self.uloha_skoncila(sprava[1])

                elif druh == "kluc_chyba":
                    self.stav.configure(text=f"Kľúč {sprava[1]} chýba – zastrč ho späť, sťahovanie počká.",
                                        foreground=F["cerveny_text"])
                    self.upozorni()

                elif druh == "kluc_spat":
                    self.stav.configure(text="Kľúč je späť, pokračujem…", foreground=F["sivy"])

                elif druh == "zrusena":
                    self.stav_v_bocnom(sprava[1], "zrušené", "sivy")
                    self.uloha_skoncila(sprava[1])
                    if not self.v_procese:
                        self.stav.configure(text="Sťahovanie zrušené.", foreground=F["sivy"])

                elif druh == "zlyhala":
                    self.stav_v_bocnom(sprava[1], "✕ chyba", "cerveny_text")
                    self.vysledok_fronty["chyby"].append(f"{sprava[1]['polozka']['nazov']} – {sprava[2]}")
                    self.uloha_skoncila(sprava[1])

                elif druh in ("test", "aktualizacia"):
                    if self.rozsirene_okno and self.rozsirene_okno.winfo_exists():
                        self.rozsirene_okno.vysledok(druh, sprava[1], sprava[2])

                elif druh == "chyba":
                    if len(sprava) > 2 and sprava[2] != getattr(self, "cislo_hladania", 0):
                        continue
                    self.hlada = False
                    self.vysledky = []
                    self.ukaz_vysledky()
                    self.aktualizuj_tlacidla()
                    if getattr(self, "zo_zivo", False):
                        self.ukaz_prazdny("Hľadanie sa nepodarilo. Skontroluj internet a stlač Hľadať.")
                    else:
                        messagebox.showerror(NAZOV, sprava[1])
        except queue.Empty:
            pass
        self.after(100, self.skontroluj_postu)

    def zavri(self):
        if self.v_procese and not messagebox.askyesno(NAZOV, "Ešte sa sťahuje. Naozaj zavrieť?"):
            return
        self.zastav_ukazku()
        for ukazka in self.pripravene.values():   # ukážky pripravené vopred už netreba
            shutil.rmtree(ukazka[3], ignore_errors=True)
        try:
            if self.attributes("-fullscreen"):
                self.attributes("-fullscreen", False)
            maximalizovane = self.state() == "zoomed"
            self.nastavenia["maximalizovane"] = maximalizovane
            if not maximalizovane:
                self.nastavenia["okno"] = f"{self.winfo_width()}x{self.winfo_height()}"
            uloz_nastavenia(self.nastavenia)
        except tk.TclError:
            pass
        log.info("Zatvorené")
        self.destroy()


# ---------------------------------------------------------------------------
# Rozšírený režim – samostatné okno (Ctrl+Shift+R)
# ---------------------------------------------------------------------------
class RozsireneOkno(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title(f"{NAZOV} – rozšírený režim")
        self.geometry("800x880")
        self.minsize(620, 560)
        self.transient(app)
        self.tk_prvky = []

        obsah = ttk.Frame(self, padding=(28, 22, 28, 20))
        obsah.pack(fill="both", expand=True)
        ttk.Label(obsah, text="Rozšírený režim", style="Nadpis.TLabel").pack(anchor="w")
        ttk.Label(obsah, text="Pokročilé nastavenia a nástroje na pomoc na diaľku.",
                  style="Maly.TLabel").pack(anchor="w", pady=(0, 14))

        # ----- nastavenia
        self.nadpis(obsah, "Nastavenia")
        v = app.volby
        self.p_hlasitost = tk.BooleanVar(value=v["hlasitost"])
        self.p_lufs = tk.IntVar(value=v["lufs"])
        self.p_priecinok = tk.StringVar(value=v["priecinok"])
        self.p_diakritika = tk.BooleanVar(value=v["diakritika"])
        self.p_cislovanie = tk.BooleanVar(value=v["cislovanie"])
        self.p_pocet = tk.IntVar(value=v["pocet"])
        self.p_aktualizacie = tk.BooleanVar(value=v.get("aktualizacie", True))
        self.p_ciste = tk.BooleanVar(value=v.get("ciste_nazvy", True))
        self.p_obal = tk.BooleanVar(value=v.get("obal", True))
        self.p_music = tk.BooleanVar(value=v.get("youtube_music", True))

        mriezka = ttk.Frame(obsah)
        mriezka.pack(fill="x")
        mriezka.columnconfigure(1, weight=1)
        r = 0
        ttk.Checkbutton(mriezka, text="Zjednotiť hlasitosť pesničiek", variable=self.p_hlasitost).grid(
            row=r, column=0, sticky="w", pady=3)
        lufs = ttk.Frame(mriezka)
        lufs.grid(row=r, column=1, sticky="e")
        ttk.Label(lufs, text="cieľ", style="Maly.TLabel").pack(side="left", padx=(0, 6))
        ttk.Spinbox(lufs, from_=-23, to=-9, textvariable=self.p_lufs, width=5, font="p_maly").pack(side="left")
        ttk.Label(lufs, text="LUFS  (−14 = ako Spotify, −23 = ticho)", style="Maly.TLabel").pack(side="left", padx=(6, 0))
        r += 1
        ttk.Checkbutton(mriezka, text="Bez diakritiky v názvoch (staršie rádiá)", variable=self.p_diakritika).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Checkbutton(mriezka, text="Číslovať skladby v albumoch (01, 02…)", variable=self.p_cislovanie).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Checkbutton(mriezka, text="Hľadať pôvodné nahrávky v YouTube Music (nie hudobné videá)",
                        variable=self.p_music).grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Checkbutton(mriezka, text="Čisté názvy – bez „(Official Video)“, interpret a skladba zvlášť",
                        variable=self.p_ciste).grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Checkbutton(mriezka, text="Vložiť obal do súboru (displej v aute)", variable=self.p_obal).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Checkbutton(mriezka, text="Kontrolovať aktualizácie programu pri štarte (GitHub)",
                        variable=self.p_aktualizacie).grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        r += 1
        ttk.Label(mriezka, text="Priečinok na kľúči", style="Maly.TLabel").grid(row=r, column=0, sticky="w", pady=(8, 3))
        ttk.Entry(mriezka, textvariable=self.p_priecinok, font="p_maly", width=20).grid(
            row=r, column=1, sticky="e", pady=(8, 3))
        r += 1
        ttk.Label(mriezka, text="Počet výsledkov hľadania", style="Maly.TLabel").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Spinbox(mriezka, from_=5, to=50, increment=5, textvariable=self.p_pocet, width=5,
                    font="p_maly").grid(row=r, column=1, sticky="e", pady=3)
        r += 1
        tlacidla = ttk.Frame(mriezka)
        tlacidla.grid(row=r, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(tlacidla, text="Uložiť", style="Hlavne.TButton", command=self.uloz).pack(side="left")
        ttk.Button(tlacidla, text="Predvolené", command=self.predvolene).pack(side="left", padx=(8, 0))
        self.ulozene = ttk.Label(tlacidla, text="", style="Maly.TLabel")
        self.ulozene.pack(side="left", padx=(12, 0))

        # ----- diagnostika
        self.nadpis(obsah, "Diagnostika")
        self.diag = self.tk_prvok(tk.Text(obsah, height=7, font=("Consolas", 10), relief="flat", wrap="none",
                                          borderwidth=0, highlightthickness=1), bg="pozadie", fg="text")
        self.diag.pack(fill="x")
        nastroje = ttk.Frame(obsah)
        nastroje.pack(fill="x", pady=(8, 0))
        ttk.Button(nastroje, text="Kopírovať diagnostiku", command=self.kopiruj).pack(side="left")
        ttk.Button(nastroje, text="Test YouTube", command=self.test).pack(side="left", padx=(8, 0))
        self.tl_aktualizuj = ttk.Button(nastroje, text="Aktualizovať yt-dlp", command=self.aktualizuj)
        self.tl_aktualizuj.pack(side="left", padx=(8, 0))
        if getattr(sys, "frozen", False):
            self.tl_aktualizuj.state(["disabled"])        # v .exe treba znova spustiť 3 - Vyrob aplikaciu.bat
        self.vysledok_napis = ttk.Label(nastroje, text="", style="Maly.TLabel")
        self.vysledok_napis.pack(side="left", padx=(12, 0))

        # ----- záznam
        hlavicka = self.nadpis(obsah, "Záznam (posledné riadky)")
        odkaz = ttk.Label(hlavicka, text="Otvoriť priečinok", style="Odkaz.TLabel", cursor="hand2")
        odkaz.pack(side="right")
        odkaz.bind("<Button-1>", lambda e: self.otvor_priecinok())
        ram = ttk.Frame(obsah)
        ram.pack(fill="both", expand=True)
        self.zaznam = self.tk_prvok(tk.Text(ram, font=("Consolas", 9), relief="flat", wrap="none",
                                            borderwidth=0, highlightthickness=1), bg="pozadie", fg="sivy")
        posuvnik = ttk.Scrollbar(ram, orient="vertical", command=self.zaznam.yview)
        self.zaznam.configure(yscrollcommand=posuvnik.set)
        posuvnik.pack(side="right", fill="y")
        self.zaznam.pack(side="left", fill="both", expand=True)

        ttk.Label(obsah, text="Skratky: F1 v hlavnom okne", style="Maly.TLabel").pack(anchor="w", pady=(10, 0))

        self.obnov()
        self.prefarbi()
        self.bind("<Escape>", lambda e: self.destroy())

    def tk_prvok(self, widget, bg="pozadie", fg=None):
        self.tk_prvky.append((widget, bg, fg))
        return widget

    def nadpis(self, rodic, text):
        riadok = ttk.Frame(rodic)
        riadok.pack(fill="x", pady=(16, 8))
        ttk.Label(riadok, text=text, style="Hrube.TLabel").pack(side="left")
        return riadok

    def prefarbi(self):
        self.configure(bg=F["pozadie"])
        for widget, bg, fg in self.tk_prvky:
            widget.configure(bg=F[bg], highlightbackground=F["okraj"], highlightcolor=F["okraj"])
            if fg:
                widget.configure(fg=F[fg], insertbackground=F["text"])
        tmavy_titulok(self, self.app.tmavy)

    def obnov(self):
        self.diag.configure(state="normal")
        self.diag.delete("1.0", "end")
        self.diag.insert("1.0", self.app.diagnostika())
        self.diag.configure(state="disabled")
        self.zaznam.configure(state="normal")
        self.zaznam.delete("1.0", "end")
        try:
            with open(SUBOR_ZAZNAMU, encoding="utf-8", errors="replace") as f:
                self.zaznam.insert("1.0", "".join(f.readlines()[-200:]))
        except OSError:
            self.zaznam.insert("1.0", "(záznam je zatiaľ prázdny)")
        self.zaznam.see("end")
        self.zaznam.configure(state="disabled")

    def uloz(self):
        try:
            lufs = max(-23, min(-9, int(self.p_lufs.get())))
            pocet = max(5, min(50, int(self.p_pocet.get())))
        except (tk.TclError, ValueError):
            self.ulozene.configure(text="Skontroluj čísla.", foreground=F["cerveny_text"])
            return
        priecinok = ciste_meno(self.p_priecinok.get(), bez_diakritiky=False) if self.p_priecinok.get().strip() else "Hudba"
        self.app.volby.update({
            "hlasitost": self.p_hlasitost.get(), "lufs": lufs, "priecinok": priecinok,
            "diakritika": self.p_diakritika.get(), "cislovanie": self.p_cislovanie.get(), "pocet": pocet,
            "aktualizacie": self.p_aktualizacie.get(),
            "ciste_nazvy": self.p_ciste.get(), "obal": self.p_obal.get(), "youtube_music": self.p_music.get(),
        })
        self.p_lufs.set(lufs)
        self.p_pocet.set(pocet)
        self.p_priecinok.set(priecinok)
        self.app.uloz_volby()
        log.info("Rozšírené nastavenia: %s", self.app.volby)
        self.ulozene.configure(text="✓ Uložené", foreground=F["zelena"])
        self.obnov()

    def predvolene(self):
        for premenna, kluc in ((self.p_hlasitost, "hlasitost"), (self.p_lufs, "lufs"),
                               (self.p_priecinok, "priecinok"), (self.p_diakritika, "diakritika"),
                               (self.p_cislovanie, "cislovanie"), (self.p_pocet, "pocet"),
                               (self.p_aktualizacie, "aktualizacie"), (self.p_ciste, "ciste_nazvy"),
                               (self.p_obal, "obal"), (self.p_music, "youtube_music")):
            premenna.set(PREDVOLBY[kluc])
        self.uloz()

    def kopiruj(self):
        self.clipboard_clear()
        self.clipboard_append(self.app.diagnostika())
        self.vysledok_napis.configure(text="✓ Skopírované – vlož do správy", foreground=F["zelena"])

    def test(self):
        self.vysledok_napis.configure(text="Testujem YouTube…", foreground=F["sivy"])
        threading.Thread(target=test_youtube, args=(self.app.posta,), daemon=True).start()

    def aktualizuj(self):
        self.tl_aktualizuj.state(["disabled"])
        self.vysledok_napis.configure(text="Aktualizujem…", foreground=F["sivy"])
        threading.Thread(target=aktualizuj_ytdlp, args=(self.app.posta,), daemon=True).start()

    def vysledok(self, druh, ok, text):
        self.vysledok_napis.configure(text=text[:80], foreground=F["zelena"] if ok else F["cerveny_text"])
        if druh == "aktualizacia":
            self.tl_aktualizuj.state(["!disabled"])
        self.obnov()

    def otvor_priecinok(self):
        os.makedirs(PRIECINOK_NASTAVENI, exist_ok=True)
        if os.name == "nt":
            os.startfile(PRIECINOK_NASTAVENI)
        else:
            webbrowser.open(PRIECINOK_NASTAVENI)


if __name__ == "__main__":
    nastav_zaznam()
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # ostré písmo na veľkých monitoroch
        except Exception:
            pass
    Aplikacia().mainloop()
