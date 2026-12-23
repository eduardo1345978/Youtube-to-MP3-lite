# -*- coding: utf-8 -*-
"""
YouTube na MP3 Pro – rozšírená verzia pre náročnejších.

Používa jadro obyčajnej verzie (youtube_na_mp3.pyw): vzhľad, YouTube Music,
čistenie názvov, značky a obaly. Pridáva:
  * Stiahnuť   – akýkoľvek odkaz (YouTube, SoundCloud, Bandcamp…), playlisty, kanály,
                 zvuk aj video, úsek od–do, kapitoly, SponsorBlock, šablóna názvu
  * Kanály     – sledovanie kanálov a playlistov (nové videá)
  * Spotify    – playlist zo Spotify -> nájsť na YouTube Music -> stiahnuť
  * Nástroje   – BPM a tónina, strih + fade, prevod formátov, rozdelenie na stopy
  * Knižnica   – značky, hromadné premenovanie, duplikáty
  * História   – čo sa kedy stiahlo
"""
import os
import re
import sys
import json
import time
import queue
import shutil
import threading
import subprocess
import webbrowser
import importlib.util
from datetime import datetime
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog


# ---------------------------------------------------------------------------
# Jadro obyčajnej verzie
# ---------------------------------------------------------------------------
def _nacitaj_jadro():
    try:
        import youtube_na_mp3 as jadro              # v zostavenom programe (skopírované ako .py)
        return jadro
    except ImportError:
        from importlib.machinery import SourceFileLoader
        cesta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "youtube_na_mp3.pyw")
        loader = SourceFileLoader("youtube_na_mp3", cesta)
        spec = importlib.util.spec_from_loader("youtube_na_mp3", loader)
        jadro = importlib.util.module_from_spec(spec)
        sys.modules["youtube_na_mp3"] = jadro
        loader.exec_module(jadro)
        return jadro


J = _nacitaj_jadro()
F, px, yt_dlp = J.F, J.px, J.yt_dlp
log = J.log

NAZOV = "YouTube na MP3 Pro"
VERZIA = "1.0.0"
PRIECINOK = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "YouTubeNaMP3Pro")
SUBOR_NASTAVENI = os.path.join(PRIECINOK, "nastavenia.json")
SUBOR_HISTORIE = os.path.join(PRIECINOK, "historia.json")

# (popis, kodek pre yt-dlp, kvalita, prípona, extra argumenty pre ffmpeg)
ZVUK = [
    ("MP3 192 kbps",               "mp3",  "192", "mp3",  []),
    ("MP3 320 kbps",               "mp3",  "320", "mp3",  []),
    ("M4A (AAC)",                  "m4a",  "192", "m4a",  []),
    ("OPUS (najmenšie)",           "opus", "160", "opus", []),
    ("FLAC (bezstratové)",         "flac", None,  "flac", []),
    ("WAV 44,1 kHz / 16 bit",      "wav",  None,  "wav",  ["-ar", "44100", "-c:a", "pcm_s16le"]),
    ("WAV pre Cubase 48 kHz / 24 bit", "wav", None, "wav", ["-ar", "48000", "-c:a", "pcm_s24le"]),
]
VIDEO = [
    ("Najlepšia", None), ("1080p", 1080), ("720p", 720), ("480p", 480), ("360p", 360),
]
SABLONY = [
    ("Interpret - Názov",          "%(artist,creator,uploader)s - %(track,title)s.%(ext)s"),
    ("Názov",                      "%(title)s.%(ext)s"),
    ("01 Názov (poradie v playliste)", "%(playlist_index|0)02d %(title)s.%(ext)s"),
    ("Kanál / Názov (priečinok)",  "%(uploader)s/%(title)s.%(ext)s"),
    ("Playlist / 01 Názov",        "%(playlist_title,playlist|Ostatné)s/%(playlist_index|0)02d %(title)s.%(ext)s"),
]
PREHLIADACE = ["Nie", "chrome", "edge", "firefox", "brave", "opera"]
PREDVOLBY = {
    "priecinok": os.path.join(os.path.expanduser("~"), "Music", "YouTube na MP3 Pro"),
    "typ": "zvuk", "zvuk": ZVUK[0][0], "video": VIDEO[0][0], "sablona": SABLONY[0][0],
    "hlasitost": False, "lufs": -14, "znacky": True, "kapitoly": False, "sponsorblock": True,
    "titulky": False, "sucasne": 2, "limit_kb": 0, "prehliadac": "Nie", "schranka": True,
    "max_poloziek": 300, "kontrolovat_kanaly": True, "tmavy": False,
}


def nacitaj_json(cesta, prazdne):
    try:
        with open(cesta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return prazdne


def uloz_json(cesta, data):
    os.makedirs(os.path.dirname(cesta), exist_ok=True)
    docasny = cesta + ".tmp"
    with open(docasny, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(docasny, cesta)                  # zápis naraz – súbor sa nepokazí ani pri páde


def je_odkaz(text):
    try:
        u = urlparse(text.strip())
        return u.scheme in ("http", "https") and "." in (u.hostname or "")
    except ValueError:
        return False


def na_sekundy(text):
    """'1:20' -> 80, '' -> None"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return sum(float(c) * 60 ** k for k, c in enumerate(reversed(text.replace(",", ".").split(":"))))
    except ValueError:
        raise ValueError(f"Čas „{text}“ nerozumiem – napíš napr. 1:20")


# ---------------------------------------------------------------------------
# Načítanie odkazu: jedno video / playlist / kanál
# ---------------------------------------------------------------------------
def nacitaj_info(odkaz, max_poloziek, posta, kolo):
    try:
        n = J.zakladne_nastavenia()
        n.update({"extract_flat": "in_playlist", "playlistend": max_poloziek, "skip_download": True})
        with yt_dlp.YoutubeDL(n) as ydl:
            info = ydl.extract_info(odkaz, download=False)
        polozky = []
        if info.get("_type") == "playlist" or info.get("entries"):
            def zbieraj(zoznam):
                for e in zoznam or []:
                    if not e:
                        continue
                    if e.get("_type") == "playlist" and e.get("entries"):   # kanál: karty Videá, Shorts…
                        zbieraj(e["entries"])
                        continue
                    url = e.get("url") or e.get("webpage_url")
                    if not url:
                        continue
                    if not je_odkaz(url) and e.get("ie_key") == "Youtube":
                        url = f"https://www.youtube.com/watch?v={e['id']}"
                    polozky.append({"nazov": e.get("title") or url, "kanal": e.get("uploader") or e.get("channel") or
                                    info.get("uploader") or "", "dlzka": e.get("duration"), "odkaz": url,
                                    "id": e.get("id")})
            zbieraj(info.get("entries"))
            nadpis = info.get("title") or "Playlist"
        else:
            polozky.append({"nazov": info.get("title") or odkaz, "kanal": info.get("uploader") or "",
                            "dlzka": info.get("duration"), "odkaz": info.get("webpage_url") or odkaz,
                            "id": info.get("id"), "kapitoly": len(info.get("chapters") or [])})
            nadpis = info.get("title") or odkaz
        posta.put(("info", kolo, nadpis, polozky[:max_poloziek]))
    except Exception as chyba:
        log.exception("Načítanie %s zlyhalo", odkaz)
        posta.put(("info_chyba", kolo, str(chyba).replace("ERROR: ", "")))


# ---------------------------------------------------------------------------
# Sťahovanie
# ---------------------------------------------------------------------------
def nastavenia_stahovania(uloha, priecinok_tmp, posta, zrus):
    """Zostaví nastavenia yt-dlp podľa voľby používateľa."""
    v = uloha["volby"]
    n = J.zakladne_nastavenia()
    sablona = dict(SABLONY)[v["sablona"]]
    n.update({
        "paths": {"home": v["priecinok"], "temp": priecinok_tmp},
        "outtmpl": {"default": sablona,
                    "chapter": "%(title)s/%(section_number)02d %(section_title)s.%(ext)s"},
        "ffmpeg_location": J.FFMPEG,
        "noplaylist": True,
        "windowsfilenames": True,
        "trim_file_name": 120,
        "overwrites": False,
        "postprocessors": [],
    })
    if v.get("limit_kb"):
        n["ratelimit"] = int(v["limit_kb"]) * 1024
    if v.get("prehliadac") and v["prehliadac"] != "Nie":
        n["cookiesfrombrowser"] = (v["prehliadac"],)

    def hak(d):
        if zrus.is_set():
            raise yt_dlp.utils.DownloadCancelled("Zrušené")
        if d["status"] == "downloading":
            spolu = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            pct = int(d.get("downloaded_bytes", 0) * 100 / spolu) if spolu else 0
            rychlost = d.get("speed")
            text = f"{pct} %" + (f" · {J.velkost(rychlost)}/s" if rychlost else "")
            posta.put(("priebeh", uloha["id"], min(pct, 99), text))
        elif d["status"] == "finished":
            posta.put(("priebeh", uloha["id"], 99, "upravujem…"))
    n["progress_hooks"] = [hak]

    pp = n["postprocessors"]
    if v.get("sponsorblock"):          # vystrihne nehudobné časti (reči, intro) – dáta od ľudí zo SponsorBlock
        pp.append({"key": "SponsorBlock", "categories": ["music_offtopic"], "when": "after_filter"})
        pp.append({"key": "ModifyChapters", "remove_sponsor_segments": ["music_offtopic"]})

    if v["typ"] == "video":
        vyska = dict(VIDEO)[v["video"]]
        obmedz = f"[height<={vyska}]" if vyska else ""
        # najprv MP4 kompatibilné s každým prehrávačom (H.264 + AAC), inak hocičo a zlúčiť
        n["format"] = (f"bv*{obmedz}[vcodec^=avc1]+ba[ext=m4a]/bv*{obmedz}+ba/b{obmedz}/b")
        n["merge_output_format"] = "mp4"
        if v.get("titulky"):
            n.update({"writesubtitles": True, "subtitleslangs": ["sk.*", "cs.*", "en.*"]})
            pp.append({"key": "FFmpegEmbedSubtitle"})
        pp.append({"key": "FFmpegMetadata", "add_chapters": True})
        if v.get("znacky"):
            n["writethumbnail"] = True
            pp.append({"key": "EmbedThumbnail"})
    else:
        _, kodek, kvalita, pripona, extra = next(z for z in ZVUK if z[0] == v["zvuk"])
        n["format"] = "bestaudio/best"
        extrakcia = {"key": "FFmpegExtractAudio", "preferredcodec": kodek}
        if kvalita:
            extrakcia["preferredquality"] = kvalita
        pp.append(extrakcia)
        args = []
        if v.get("hlasitost"):
            args += ["-af", f"loudnorm=I={v.get('lufs', -14)}:TP=-1.5:LRA=11"]
            if not extra:
                args += ["-ar", "44100"]
        args += extra
        if args:
            n["postprocessor_args"] = {"extractaudio": args}
        if v.get("znacky") and pripona != "wav":
            n["writethumbnail"] = True
            pp.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
            pp.append({"key": "FFmpegMetadata"})
            pp.append({"key": "EmbedThumbnail"})

    if v.get("kapitoly"):
        n["split_chapters"] = True     # spracuje sa nižšie ako PP
        pp.append({"key": "FFmpegSplitChapters", "force_keyframes": False})

    od, do = uloha.get("od"), uloha.get("do")
    if od is not None or do is not None:
        n["download_ranges"] = yt_dlp.utils.download_range_func(None, [(od or 0, do or float("inf"))])
        n["force_keyframes_at_cuts"] = True
    return n


def stiahni(uloha, posta, zrus):
    """Stiahne jednu položku. Vráti zoznam uložených súborov."""
    import tempfile
    docasny = tempfile.mkdtemp(prefix="ytpro_")
    ulozene = []
    try:
        n = nastavenia_stahovania(uloha, docasny, posta, zrus)
        n["post_hooks"] = [ulozene.append]
        os.makedirs(uloha["volby"]["priecinok"], exist_ok=True)
        with yt_dlp.YoutubeDL(n) as ydl:
            info = ydl.extract_info(uloha["odkaz"], download=True)
        if uloha["volby"].get("kapitoly") and info:     # po rozdelení na kapitoly sú súbory inde
            for k in info.get("chapters") or []:
                if k.get("filepath") and os.path.exists(k["filepath"]):
                    ulozene.append(k["filepath"])
        ulozene = [s for s in dict.fromkeys(ulozene) if os.path.exists(s)]
        if uloha["volby"]["typ"] == "zvuk" and uloha["volby"].get("znacky"):
            for subor in ulozene:
                dotiahni_znacky(subor, info or {})
        return ulozene, info or {}
    except yt_dlp.utils.DownloadCancelled:
        raise J.Zrusene()
    finally:
        shutil.rmtree(docasny, ignore_errors=True)


def dotiahni_znacky(subor, info):
    """Čisté meno interpreta a skladby (bez „Official Video“) ako v obyčajnej verzii."""
    try:
        import mutagen
        pripona = os.path.splitext(subor)[1][1:].lower()
        if pripona == "wav":
            return
        nazov = J.cisty_nazov(info.get("track") or info.get("title") or os.path.splitext(os.path.basename(subor))[0])
        interpret = (info.get("artists") or [None])[0] or info.get("artist") or info.get("creator")
        if interpret and " - " not in nazov:
            nazov = f"{interpret} - {nazov}"
        interpret, skladba = J.interpret_a_skladba(nazov, info.get("uploader") or "")
        m = mutagen.File(subor, easy=True)
        if m is None:
            return
        if m.tags is None:
            m.add_tags()
        m["artist"] = interpret
        if not info.get("chapters") or len(info.get("chapters")) < 2:
            m["title"] = skladba
        if info.get("album"):
            m["album"] = info["album"]
        m.save()
    except Exception:
        log.warning("Značky pre %s sa nepodarilo doplniť", subor, exc_info=True)


def stahovac(fronta, posta, zrus):
    while True:
        uloha = fronta.get()
        if uloha is None:
            return
        posta.put(("zacina", uloha["id"]))
        try:
            if zrus.is_set():
                raise J.Zrusene()
            subory, info = None, None
            for pokus in range(3):
                try:
                    subory, info = stiahni(uloha, posta, zrus)
                    break
                except J.Zrusene:
                    raise
                except Exception as chyba:
                    text = str(chyba).lower()
                    if pokus == 2 or any(s in text for s in ("private", "unavailable", "copyright", "sign in",
                                                             "not available", "unsupported url")):
                        raise
                    posta.put(("priebeh", uloha["id"], 0, "spojenie vypadlo, skúšam znova…"))
                    time.sleep(5 * (pokus + 1))
            posta.put(("hotovo", uloha["id"], subory, (info or {}).get("title")))
        except J.Zrusene:
            posta.put(("zrusene", uloha["id"]))
        except Exception as chyba:
            log.exception("Sťahovanie %s zlyhalo", uloha.get("odkaz"))
            posta.put(("chyba", uloha["id"], str(chyba).replace("ERROR: ", "")[:300]))


# ---------------------------------------------------------------------------
# Kanály: nové videá
# ---------------------------------------------------------------------------
def skontroluj_kanaly(kanaly, posta):
    nove = []
    for k in kanaly:
        try:
            n = J.zakladne_nastavenia()
            n.update({"extract_flat": "in_playlist", "playlistend": 15, "skip_download": True})
            odkaz = k["odkaz"]
            if re.search(r"youtube\.com/(@|channel/|c/|user/)", odkaz) and not re.search(r"/(videos|streams|shorts|playlists)/?$", odkaz):
                odkaz = odkaz.rstrip("/") + "/videos"
            with yt_dlp.YoutubeDL(n) as ydl:
                info = ydl.extract_info(odkaz, download=False)
            polozky = [e for e in (info.get("entries") or []) if e and e.get("id")]
            videne = set(k.get("videne", []))
            prvy_raz = not k.get("videne")
            for e in polozky:
                if e["id"] not in videne and not prvy_raz:
                    url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
                    nove.append({"nazov": e.get("title") or url, "kanal": k.get("nazov") or info.get("title", ""),
                                 "dlzka": e.get("duration"), "odkaz": url, "id": e["id"], "zdroj": k["odkaz"]})
            posta.put(("kanal_ok", k["odkaz"], info.get("title") or k.get("nazov"), [e["id"] for e in polozky],
                       prvy_raz))
        except Exception as chyba:
            log.warning("Kanál %s: %s", k.get("odkaz"), chyba)
            posta.put(("kanal_chyba", k["odkaz"], str(chyba)[:150]))
    posta.put(("kanaly_hotovo", nove))


# ---------------------------------------------------------------------------
# Spotify -> YouTube Music
# ---------------------------------------------------------------------------
def nacitaj_spotify(odkaz, posta, kolo):
    """Verejný playlist/album zo Spotify (bez prihlásenia) -> zoznam skladieb -> nájde ich na YouTube Music."""
    try:
        m = re.search(r"open\.spotify\.com/(?:intl-\w+/)?(playlist|album|track)/([A-Za-z0-9]+)", odkaz)
        if not m:
            raise ValueError("To nie je odkaz na Spotify playlist, album ani skladbu.")
        druh, ident = m.groups()
        html = J.stiahni_text(f"https://open.spotify.com/embed/{druh}/{ident}", timeout=20).decode("utf-8", "replace")
        data = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
        if not data:
            raise RuntimeError("Spotify vrátil niečo neznáme – skús to neskôr.")
        entita = json.loads(data.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
        nazov = entita.get("name") or entita.get("title") or "Spotify"
        skladby = entita.get("trackList") or [{"title": entita.get("title") or entita.get("name"),
                                               "subtitle": ", ".join(a.get("name", "") for a in entita.get("artists", [])),
                                               "duration": entita.get("duration")}]
        zoznam = [{"spotify": f"{s.get('subtitle', '')} – {s.get('title', '')}".strip(" –"),
                   "interpret": (s.get("subtitle") or "").split(",")[0].strip(), "skladba": s.get("title") or "",
                   "dlzka": (s.get("duration") or 0) / 1000 or None} for s in skladby]
        posta.put(("spotify_zoznam", kolo, nazov, zoznam))

        def najdi(i, s):
            try:
                from difflib import SequenceMatcher
                vysledky = J.ytm_hladaj(f"{s['interpret']} {s['skladba']}", "songs", 5)
                najlepsi, skore = None, 0.0
                for v in vysledky:
                    if not v.get("id"):
                        continue
                    sk = SequenceMatcher(None, J._zaklad(s["skladba"]).lower(), J._zaklad(v["title"]).lower()).ratio()
                    if s["dlzka"] and v.get("duration"):
                        sk -= min(0.3, abs(s["dlzka"] - v["duration"]) / 100)   # iná dĺžka = asi iná verzia
                    if sk > skore:
                        interpret = (v.get("artists") or [""])[0]
                        najlepsi, skore = {"nazov": f"{interpret} - {v['title']}" if interpret else v["title"],
                                           "odkaz": f"https://music.youtube.com/watch?v={v['id']}",
                                           "dlzka": v.get("duration")}, sk
                posta.put(("spotify_nasiel", kolo, i, najlepsi, skore))
            except Exception as chyba:
                posta.put(("spotify_nasiel", kolo, i, None, 0.0))
                log.warning("Spotify hľadanie %s: %s", s, chyba)
        with ThreadPoolExecutor(4) as vlakna:
            for i, s in enumerate(zoznam):
                vlakna.submit(najdi, i, s)
    except Exception as chyba:
        log.exception("Spotify %s", odkaz)
        posta.put(("spotify_chyba", kolo, str(chyba)))


# ---------------------------------------------------------------------------
# Nástroje: BPM a tónina (numpy), strih, prevod, Demucs
# ---------------------------------------------------------------------------
TONY = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "H"]
# profily tónin (Krumhansl–Kessler): ako často sa ktorý tón v dur / mol objavuje
DUR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
MOL = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
# Camelot koleso (DJ zápis): dur = B, mol = A
CAMELOT_DUR = {"H": "1B", "F#": "2B", "C#": "3B", "G#": "4B", "D#": "5B", "A#": "6B",
               "F": "7B", "C": "8B", "G": "9B", "D": "10B", "A": "11B", "E": "12B"}
CAMELOT_MOL = {"G#": "1A", "D#": "2A", "A#": "3A", "F": "4A", "C": "5A", "G": "6A",
               "D": "7A", "A": "8A", "E": "9A", "H": "10A", "F#": "11A", "C#": "12A"}


def nacitaj_pcm(subor, sr=22050, od=20, dlzka=120):
    """Dekóduje kus pesničky na mono čísla (float32) cez ffmpeg."""
    import numpy as np
    vystup = subprocess.run([J.FFMPEG, "-v", "error", "-ss", str(od), "-t", str(dlzka), "-i", subor,
                             "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                            capture_output=True, creationflags=J.BEZ_OKNA).stdout
    if len(vystup) < sr * 4 * 5 and od:            # krátka nahrávka – skúsime od začiatku
        return nacitaj_pcm(subor, sr, 0, dlzka)
    return np.frombuffer(vystup, dtype=np.float32), sr


def analyzuj(subor):
    """Vráti (bpm, tónina, camelot). BPM z rytmu nástupov tónov, tónina z chromy."""
    import numpy as np
    zvuk, sr = nacitaj_pcm(subor)
    if len(zvuk) < sr * 5:
        raise ValueError("Nahrávka je príliš krátka.")
    okno, krok = 2048, 512
    pocet = 1 + (len(zvuk) - okno) // krok
    ramce = np.lib.stride_tricks.as_strided(zvuk, shape=(pocet, okno),
                                            strides=(zvuk.strides[0] * krok, zvuk.strides[0]))
    spektrum = np.abs(np.fft.rfft(ramce * np.hanning(okno), axis=1)).astype(np.float32)

    # --- BPM: kde v spektre pribudla energia (nástupy úderov), potom autokorelácia
    log_spektrum = np.log1p(spektrum * 10)
    tok = np.maximum(0, np.diff(log_spektrum, axis=0)).sum(axis=1)
    tok = tok - np.convolve(tok, np.ones(16) / 16, mode="same")      # odstráni pomalé zmeny
    tok = np.maximum(tok, 0)
    tok = (tok - tok.mean()) / (tok.std() + 1e-9)
    ramcov_za_s = sr / krok
    auto = np.correlate(tok, tok, mode="full")[len(tok) - 1:]
    najlepsie, skore = 120.0, -1e9
    for bpm in np.arange(60, 200.01, 0.25):
        oneskorenie = ramcov_za_s * 60 / bpm
        i = int(round(oneskorenie))
        if i + 1 >= len(auto):
            continue
        hodnota = auto[i] + 0.5 * auto[min(len(auto) - 1, int(round(oneskorenie * 2)))]
        hodnota *= np.exp(-0.5 * (np.log2(bpm / 120) / 0.9) ** 2)      # ľudia najčastejšie počítajú okolo 120
        if hodnota > skore:
            najlepsie, skore = bpm, hodnota
    bpm = round(float(najlepsie))

    # --- Tónina: koľko energie má každý z 12 tónov (chroma), porovnať s profilmi dur/mol
    frekvencie = np.fft.rfftfreq(okno, 1 / sr)
    platne = (frekvencie > 55) & (frekvencie < 2000)
    tony = (np.round(12 * np.log2(frekvencie[platne] / 440.0)) + 9) % 12          # 0 = C
    energia = spektrum[:, platne].sum(axis=0)
    chroma = np.array([energia[tony == t].sum() for t in range(12)])
    chroma = chroma / (chroma.max() + 1e-9)
    najlepsia, skore = ("C", "dur"), -2.0
    for t in range(12):
        for profil, rod in ((DUR, "dur"), (MOL, "mol")):
            r = np.corrcoef(chroma, np.roll(profil, t))[0, 1]
            if r > skore:
                najlepsia, skore = (TONY[t], rod), r
    ton, rod = najlepsia
    camelot = (CAMELOT_DUR if rod == "dur" else CAMELOT_MOL)[ton]
    return bpm, f"{ton} {rod}", camelot


def zapis_bpm_toninu(subor, bpm, tonina):
    import mutagen
    pripona = os.path.splitext(subor)[1].lower()
    m = mutagen.File(subor)
    if m is None:
        raise ValueError("Tento súbor nemá značky.")
    kluc = tonina.replace(" dur", "").replace(" mol", "m").replace("H", "B")    # štandard: Am, C#, Bm…
    if pripona == ".mp3":
        from mutagen.id3 import TBPM, TKEY
        if m.tags is None:
            m.add_tags()
        m.tags.add(TBPM(encoding=3, text=str(bpm)))
        m.tags.add(TKEY(encoding=3, text=kluc))
    elif pripona in (".m4a", ".mp4"):
        m["tmpo"] = [int(bpm)]
        m["----:com.apple.iTunes:initialkey"] = [kluc.encode()]
    elif pripona in (".flac", ".ogg", ".opus"):
        m["BPM"] = str(bpm)
        m["INITIALKEY"] = kluc
    else:
        raise ValueError("Do tohto formátu sa BPM nedá zapísať.")
    m.save()


def dlzka_suboru(subor):
    try:
        import mutagen
        m = mutagen.File(subor)
        return m.info.length if m and m.info else None
    except Exception:
        return None


def uprav_subor(subor, od, do, fade_in, fade_out, hlasitost, ciel_format):
    """Strih + fade + rovnaká hlasitosť + prevod. Vytvorí nový súbor vedľa pôvodného."""
    zaklad, pripona = os.path.splitext(subor)
    _, kodek, kvalita, nova_pripona, extra = next(z for z in ZVUK if z[0] == ciel_format) \
        if ciel_format else (None, None, None, pripona[1:], [])
    ciel = J.volne_meno(os.path.dirname(subor), os.path.basename(zaklad) + " (upravené)", nova_pripona)
    dlzka = dlzka_suboru(subor) or 0
    koniec = do if do is not None else dlzka
    zaciatok = od or 0
    filtre = []
    if fade_in:
        filtre.append(f"afade=t=in:st=0:d={fade_in}")
    if fade_out and koniec:
        filtre.append(f"afade=t=out:st={max(0, koniec - zaciatok - fade_out)}:d={fade_out}")
    if hlasitost:
        filtre.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    prikaz = [J.FFMPEG, "-v", "error", "-y"]
    if od:
        prikaz += ["-ss", str(od)]
    if do is not None:
        prikaz += ["-to", str(do)]
    prikaz += ["-i", subor, "-map_metadata", "0", "-vn"]
    if filtre:
        prikaz += ["-af", ",".join(filtre)]
    kodeky = {"mp3": ["-c:a", "libmp3lame", "-b:a", f"{kvalita or 192}k"], "m4a": ["-c:a", "aac", "-b:a", "192k"],
              "opus": ["-c:a", "libopus", "-b:a", "160k"], "flac": ["-c:a", "flac"], "wav": []}
    prikaz += kodeky.get(nova_pripona, []) + extra + ([] if extra or nova_pripona != "wav" else
                                                       ["-c:a", "pcm_s16le"])
    if hlasitost and not extra:
        prikaz += ["-ar", "44100"]
    prikaz.append(ciel)
    vysledok = subprocess.run(prikaz, capture_output=True, text=True, creationflags=J.BEZ_OKNA)
    if vysledok.returncode != 0:
        raise RuntimeError(vysledok.stderr.strip()[-300:] or "ffmpeg zlyhal")
    return ciel


def najdi_demucs():
    return shutil.which("demucs")


def rozdel_na_stopy(subor, posta):
    """Demucs (umelá inteligencia) rozdelí pesničku na vokál, bicie, basu a zvyšok."""
    try:
        ciel = os.path.join(os.path.dirname(subor), "Stopy")
        prikaz = [najdi_demucs(), "-o", ciel, "--mp3", subor]
        vysledok = subprocess.run(prikaz, capture_output=True, text=True, creationflags=J.BEZ_OKNA)
        if vysledok.returncode != 0:
            raise RuntimeError(vysledok.stderr.strip()[-300:])
        posta.put(("nastroj_hotovo", f"Stopy sú v priečinku {ciel}", ciel))
    except Exception as chyba:
        posta.put(("nastroj_chyba", str(chyba)))


# ---------------------------------------------------------------------------
# Knižnica
# ---------------------------------------------------------------------------
def nacitaj_kniznicu(priecinok, posta, kolo):
    import mutagen
    riadky = []
    for koren, _, subory in os.walk(priecinok):
        for meno in sorted(subory):
            if not meno.lower().endswith(J.ZVUKOVE + (".opus",)):
                continue
            cesta = os.path.join(koren, meno)
            riadok = {"cesta": cesta, "subor": os.path.relpath(cesta, priecinok), "interpret": "", "nazov": "",
                      "album": "", "dlzka": None, "velkost": os.path.getsize(cesta)}
            try:
                m = mutagen.File(cesta, easy=True)
                if m is not None:
                    riadok["dlzka"] = m.info.length if m.info else None
                    if m.tags:
                        riadok["interpret"] = (m.tags.get("artist") or [""])[0]
                        riadok["nazov"] = (m.tags.get("title") or [""])[0]
                        riadok["album"] = (m.tags.get("album") or [""])[0]
            except Exception:
                pass
            riadky.append(riadok)
            if len(riadky) % 200 == 0:
                posta.put(("kniznica_priebeh", kolo, len(riadky)))
    posta.put(("kniznica", kolo, riadky))


def najdi_duplikaty(riadky):
    """Skupiny rovnakých pesničiek: rovnaké meno (bez čísiel, zátvoriek) a dĺžka ±3 s."""
    skupiny = {}
    for i, r in enumerate(riadky):
        meno = f"{r['interpret']} - {r['nazov']}" if r["nazov"] else os.path.splitext(os.path.basename(r["cesta"]))[0]
        kluc = J.porovnavacie_meno(J._zaklad(meno))
        skupiny.setdefault(kluc, []).append(i)
    vysledok = []
    for indexy in skupiny.values():
        if len(indexy) < 2:
            continue
        indexy.sort(key=lambda i: riadky[i]["dlzka"] or 0)
        skupina = [indexy[0]]
        for i in indexy[1:]:
            a, b = riadky[skupina[-1]]["dlzka"], riadky[i]["dlzka"]
            if a and b and abs(a - b) > 3:
                if len(skupina) > 1:
                    vysledok.append(skupina)
                skupina = [i]
            else:
                skupina.append(i)
        if len(skupina) > 1:
            vysledok.append(skupina)
    return vysledok


def premenuj_podla_znaciek(riadok, sablona):
    if not riadok["nazov"]:
        return None
    meno = sablona.replace("{interpret}", riadok["interpret"] or "Neznámy").replace("{nazov}", riadok["nazov"]) \
                  .replace("{album}", riadok["album"] or "")
    meno = J.ciste_meno(meno, False, 120).strip(" -")
    pripona = os.path.splitext(riadok["cesta"])[1]
    if meno + pripona == os.path.basename(riadok["cesta"]):
        return None
    novy = J.volne_meno(os.path.dirname(riadok["cesta"]), meno, pripona[1:])
    os.rename(riadok["cesta"], novy)
    return novy


# ---------------------------------------------------------------------------
# Okno
# ---------------------------------------------------------------------------
ZALOZKY = [("stiahnut", "Stiahnuť"), ("kanaly", "Kanály"), ("spotify", "Spotify"), ("nastroje", "Nástroje"),
           ("kniznica", "Knižnica"), ("historia", "História"), ("nastavenia", "Nastavenia")]


class Tabulka(ttk.Frame):
    """Zoznam so stĺpcami, zaškrtávaním (☐/☑) a posuvníkom."""

    def __init__(self, rodic, stlpce, vyber=True, vyska=10):
        super().__init__(rodic)
        self.vyber = vyber
        self.stlpce = (["v"] if vyber else []) + [s[0] for s in stlpce]
        self.strom = ttk.Treeview(self, columns=self.stlpce, show="headings", style="Pro.Treeview",
                                  height=vyska, selectmode="extended")
        if vyber:
            self.strom.heading("v", text="☐", command=self.prepni_vsetko)
            self.strom.column("v", width=px(34), stretch=False, anchor="center")
        for kluc, nadpis, sirka, roztiahni, zarovnanie in stlpce:
            self.strom.heading(kluc, text=nadpis, anchor="w" if zarovnanie == "w" else "e")
            self.strom.column(kluc, width=px(sirka), stretch=roztiahni, anchor=zarovnanie)
        posun = ttk.Scrollbar(self, orient="vertical", command=self.strom.yview, style="Pro.Vertical.TScrollbar")
        self.strom.configure(yscrollcommand=posun.set)
        self.strom.pack(side="left", fill="both", expand=True)
        posun.pack(side="right", fill="y")
        self.data = []
        self.vybrane = set()
        if vyber:
            self.strom.bind("<Button-1>", self.klik, add="+")
            self.strom.bind("<space>", lambda e: [self.prepni(int(i)) for i in self.strom.selection()])

    def napln(self, data, hodnoty, vybrat_vsetko=False):
        self.strom.delete(*self.strom.get_children())
        self.data = list(data)
        self.vybrane = set(range(len(data))) if vybrat_vsetko else set()
        for i, d in enumerate(self.data):
            riadok = hodnoty(d)
            if self.vyber:
                riadok = ("☑" if i in self.vybrane else "☐",) + tuple(riadok)
            self.strom.insert("", "end", iid=str(i), values=riadok)

    def nastav(self, i, stlpec, hodnota):
        if self.strom.exists(str(i)):
            self.strom.set(str(i), stlpec, hodnota)

    def klik(self, udalost):
        if self.strom.identify_region(udalost.x, udalost.y) != "cell":
            return
        riadok = self.strom.identify_row(udalost.y)
        if riadok and self.strom.identify_column(udalost.x) == "#1":
            self.prepni(int(riadok))
            return "break"

    def prepni(self, i):
        if i in self.vybrane:
            self.vybrane.discard(i)
        else:
            self.vybrane.add(i)
        self.nastav(i, "v", "☑" if i in self.vybrane else "☐")
        self.event_generate("<<Vyber>>")

    def prepni_vsetko(self):
        vsetky = len(self.vybrane) < len(self.data)
        self.vybrane = set(range(len(self.data))) if vsetky else set()
        for i in range(len(self.data)):
            self.nastav(i, "v", "☑" if vsetky else "☐")
        self.event_generate("<<Vyber>>")

    def oznacene(self):
        """Zaškrtnuté, a keď nič, tak riadky označené myšou."""
        if self.vybrane:
            return sorted(self.vybrane)
        return sorted(int(i) for i in self.strom.selection())


class Pro(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(NAZOV)
        J.DPI = max(1.0, self.winfo_fpixels("1i") / 96)
        self.minsize(px(980), px(660))
        self.nastavenia = {**PREDVOLBY, **nacitaj_json(SUBOR_NASTAVENI, {})}
        self.geometry(self.nastavenia.get("okno") or f"{px(1180)}x{px(780)}")
        self.historia = nacitaj_json(SUBOR_HISTORIE, [])
        self.kanaly = self.nastavenia.get("kanaly_zoznam", [])
        F.update(J.TMAVA if self.nastavenia["tmavy"] else J.SVETLA)
        self.pisma = J.vytvor_pisma(self)
        self.zvacsenie = float(self.nastavenia.get("zvacsenie", 1.0))
        self.styl()
        try:
            ikona = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "ikona_pro.ico")
            if os.path.exists(ikona):
                self.iconbitmap(ikona)
        except tk.TclError:
            pass

        self.posta = queue.Queue()
        self.fronta = queue.Queue()
        self.zrus = threading.Event()
        self.ulohy = {}                    # id -> úloha
        self.dalsie_id = 0
        self.kolo = 0
        self.tk_prvky = []
        self.vlakna = []
        self.posledna_schranka = ""

        self.postav()
        self.spusti_stahovace()
        self.protocol("WM_DELETE_WINDOW", self.zavri)
        self.after(100, self.skontroluj_postu)
        self.after(1500, self.sleduj_schranku)
        if self.kanaly and self.nastavenia.get("kontrolovat_kanaly"):
            self.after(2500, self.kontroluj_kanaly)
        J.tmavy_titulok(self, self.nastavenia["tmavy"])

    # ------------------------------------------------------------------ vzhľad
    def styl(self):
        J.nastav_styl(self, self.zvacsenie)
        s = ttk.Style(self)
        s.configure("Pro.Treeview", background=F["pozadie"], fieldbackground=F["pozadie"], foreground=F["text"],
                    rowheight=px(30 * self.zvacsenie), font="p_normal", borderwidth=0)
        s.map("Pro.Treeview", background=[("selected", F["riadok_vybrany"])], foreground=[("selected", F["text"])])
        s.layout("Pro.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Treeview.Heading", background=F["pozadie"], foreground=F["sivy"], font="p_maly",
                    relief="flat", borderwidth=0, padding=(6, 6))
        s.map("Treeview.Heading", background=[("active", F["pozadie"])], foreground=[("active", F["text"])])
        s.configure("Pro.Vertical.TScrollbar", background=F["lista"], troughcolor=F["pozadie"], borderwidth=0,
                    bordercolor=F["pozadie"], lightcolor=F["lista"], darkcolor=F["lista"], arrowsize=0, width=px(8))
        s.layout("Pro.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        s.map("Pro.Vertical.TScrollbar", background=[("active", F["sivy"])])
        s.configure("TRadiobutton", background=F["pozadie"], foreground=F["text"], font="p_maly",
                    indicatorbackground=F["pozadie"], indicatorforeground=F["text"])
        s.map("TRadiobutton", background=[("active", F["pozadie"])],
              indicatorbackground=[("selected", F["text"])], indicatorforeground=[("selected", F["pozadie"])])
        # zaškrtávanie čiernou (červená je len na hlavné tlačidlo a chyby)
        s.map("TCheckbutton", background=[("active", F["pozadie"])],
              indicatorbackground=[("selected", F["text"]), ("active", F["tlacidlo_hover"])],
              indicatorforeground=[("selected", F["pozadie"])])
        s.configure("Panel.TFrame", background=F["pozadie"])
        # pole v tenkom rámiku (rámik kreslí tk.Frame, ttk okraj skryjeme)
        s.configure("Volba.TEntry", bordercolor=F["pozadie"], lightcolor=F["pozadie"], darkcolor=F["pozadie"],
                    fieldbackground=F["pozadie"], foreground=F["text"], padding=(8, 4))
        s.map("Volba.TEntry", bordercolor=[("focus", F["pozadie"])], lightcolor=[("focus", F["pozadie"])])
        self.configure(bg=F["pozadie"])

    def tk_prvok(self, widget, bg="pozadie", fg=None):
        self.tk_prvky.append((widget, bg, fg))
        widget.configure(bg=F[bg])
        if fg:
            widget.configure(fg=F[fg])
        return widget

    def ramik(self, rodic):
        r = tk.Frame(rodic, highlightthickness=1, bd=0, highlightbackground=F["pole_okraj"],
                     highlightcolor=F["pole_okraj"])
        self.tk_prvky.append((r, "pozadie", None))
        return r

    def roletka(self, rodic, premenna, hodnoty, sirka=22):
        r = self.ramik(rodic)
        box = ttk.Combobox(r, textvariable=premenna, values=hodnoty, state="readonly", font="p_maly",
                           width=sirka, style="Volba.TCombobox")
        box.pack()
        return r, box

    def pole(self, rodic, premenna, sirka=10):
        return ttk.Entry(rodic, textvariable=premenna, width=sirka, font="p_maly")

    def odkaz(self, rodic, text, prikaz):
        l = ttk.Label(rodic, text=text, style="Odkaz.TLabel", cursor="hand2")
        l.bind("<Button-1>", lambda e: prikaz())
        return l

    def sekcia(self, rodic, text, hore=14):
        ttk.Label(rodic, text=text.upper(), style="Sekcia.TLabel").pack(anchor="w", pady=(px(hore), px(4)))

    # ------------------------------------------------------------------ kostra
    def postav(self):
        obsah = self.obsah = ttk.Frame(self, padding=(px(34), px(22), px(34), px(16)))
        obsah.pack(fill="both", expand=True)

        self.banner = ttk.Frame(obsah, style="Banner.TFrame", padding=(14, 8))
        self.banner_text = ttk.Label(self.banner, text="", style="Banner.TLabel")
        self.banner_text.pack(side="left")
        x = ttk.Label(self.banner, text="✕", style="Banner.TLabel", cursor="hand2")
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self.banner.pack_forget())
        self.banner_akcia = ttk.Label(self.banner, text="", style="BannerOdkaz.TLabel", cursor="hand2")
        self.banner_akcia.pack(side="right", padx=(0, 18))
        self.banner_prikaz = None
        self.banner_akcia.bind("<Button-1>", lambda e: self.banner_prikaz and self.banner_prikaz())

        hore = self.hore = ttk.Frame(obsah)
        hore.pack(fill="x")
        ttk.Label(hore, text="YouTube na MP3", style="Nadpis.TLabel").pack(side="left")
        self.tk_prvok(tk.Label(hore, text=" PRO", font="p_nadpis"), fg="cerveny_text").pack(side="left")
        self.tl_pismo = self.tk_prvok(tk.Label(hore, text="Aa Písmo", font="p_maly", cursor="hand2"), fg="sivy")
        self.tl_pismo.pack(side="right", padx=(16, 0))
        self.tl_pismo.bind("<Button-1>", lambda e: self.prepni_pismo())
        self.tl_rezim = self.tk_prvok(tk.Label(hore, text="", font="p_maly", cursor="hand2"), fg="sivy")
        self.tl_rezim.pack(side="right", padx=(22, 0))
        self.tl_rezim.bind("<Button-1>", lambda e: self.prepni_tmavy())
        self.zalozky = {}
        for kluc, text in reversed(ZALOZKY):
            ram = ttk.Frame(hore)
            ram.pack(side="right", padx=(16, 0))
            napis = self.tk_prvok(tk.Label(ram, text=text, font="p_zalozka", cursor="hand2"))
            napis.pack()
            ciara = tk.Frame(ram, height=3)
            ciara.pack(fill="x", pady=(2, 0))
            napis.bind("<Button-1>", lambda e, k=kluc: self.ukaz(k))
            self.zalozky[kluc] = (napis, ciara)
        self.tk_prvok(tk.Frame(obsah, height=2), bg="text").pack(fill="x", pady=(px(12), 0))

        # spodný riadok: fronta sťahovania (spoločná pre všetky záložky)
        spodok = ttk.Frame(obsah)
        spodok.pack(side="bottom", fill="x")
        self.tk_prvok(tk.Frame(spodok, height=1), bg="okraj").pack(fill="x", pady=(px(8), px(8)))
        riadok = ttk.Frame(spodok)
        riadok.pack(fill="x")
        self.stav = ttk.Label(riadok, text="Pripravené.", style="Maly.TLabel")
        self.stav.pack(side="left")
        self.tl_zrus = self.odkaz(riadok, "✕ Zrušiť všetko", self.zrus_vsetko)
        self.lista = ttk.Progressbar(spodok, mode="determinate", maximum=100)

        self.strany = {}
        telo = ttk.Frame(obsah)
        telo.pack(fill="both", expand=True, pady=(px(16), 0))
        for kluc, _ in ZALOZKY:
            strana = ttk.Frame(telo)
            self.strany[kluc] = strana
            getattr(self, f"postav_{kluc}")(strana)
        self.ukaz("stiahnut")
        self.obnov_rezim_text()

    def ukaz(self, kluc):
        for k, strana in self.strany.items():
            strana.pack_forget()
        self.strany[kluc].pack(fill="both", expand=True)
        self.aktivna = kluc
        for k, (napis, ciara) in self.zalozky.items():
            napis.configure(font="p_zalozka_hrube" if k == kluc else "p_zalozka",
                            fg=F["text"] if k == kluc else F["sivy"])
            ciara.configure(bg=F["cerveny_text"] if k == kluc else F["pozadie"])
        if kluc == "historia":
            self.obnov_historiu()

    def ukaz_banner(self, text, akcia="", prikaz=None):
        self.banner_text.configure(text=text)
        self.banner_akcia.configure(text=akcia)
        self.banner_prikaz = prikaz
        if not self.banner.winfo_ismapped():
            self.banner.pack(fill="x", pady=(0, 14), before=self.hore)

    def oznam(self, text, chyba=False):
        self.stav.configure(text=text, foreground=F["cerveny_text"] if chyba else F["sivy"])

    # ================================================================== Stiahnuť
    def postav_stiahnut(self, s):
        riadok = ttk.Frame(s)
        riadok.pack(fill="x")
        self.v_odkaz = tk.StringVar()
        r = self.ramik(riadok)
        r.pack(side="left", fill="x", expand=True)
        self.pole_odkaz = ttk.Entry(r, textvariable=self.v_odkaz, font="p_pole", style="Volba.TEntry")
        self.pole_odkaz.pack(fill="x", ipady=px(4))
        self.pole_odkaz.bind("<Return>", lambda e: self.nacitaj())
        self.tl_nacitaj = ttk.Button(riadok, text="Načítať", style="Hlavne.TButton", command=self.nacitaj)
        self.tl_nacitaj.pack(side="left", padx=(px(10), 0), ipadx=px(16))
        ttk.Label(s, text="Odkaz z YouTube, SoundCloudu, Bandcampu, Vimea… (aj playlist alebo kanál), "
                          "alebo napíš, čo hľadáš.", style="Maly.TLabel").pack(anchor="w", pady=(px(6), 0))

        stred = ttk.Frame(s)
        stred.pack(fill="both", expand=True, pady=(px(12), 0))
        # ---- voľby vpravo
        volby = ttk.Frame(stred, width=px(330))
        volby.pack(side="right", fill="y", padx=(px(24), 0))
        volby.pack_propagate(False)
        n = self.nastavenia
        self.v = {k: (tk.BooleanVar(value=n[k]) if isinstance(n[k], bool) else tk.StringVar(value=str(n[k])))
                  for k in ("typ", "zvuk", "video", "sablona", "hlasitost", "znacky", "kapitoly", "sponsorblock",
                            "titulky")}
        self.sekcia(volby, "Čo stiahnuť", 0)
        r = self.r_typ = ttk.Frame(volby)
        r.pack(fill="x")
        ttk.Radiobutton(r, text="Zvuk", value="zvuk", variable=self.v["typ"], command=self.zmena_typu).pack(side="left")
        ttk.Radiobutton(r, text="Video MP4", value="video", variable=self.v["typ"],
                        command=self.zmena_typu).pack(side="left", padx=(px(16), 0))
        self.r_zvuk, _ = self.roletka(volby, self.v["zvuk"], [z[0] for z in ZVUK], 30)
        self.r_video, _ = self.roletka(volby, self.v["video"], [x[0] for x in VIDEO], 30)

        self.sekcia(volby, "Len úsek (nepovinné)")
        r = ttk.Frame(volby)
        r.pack(fill="x")
        self.v_od, self.v_do = tk.StringVar(), tk.StringVar()
        ttk.Label(r, text="od", style="Maly.TLabel").pack(side="left")
        self.pole(r, self.v_od, 7).pack(side="left", padx=(6, 12))
        ttk.Label(r, text="do", style="Maly.TLabel").pack(side="left")
        self.pole(r, self.v_do, 7).pack(side="left", padx=(6, 0))
        ttk.Label(volby, text="napr. 1:20 – 2:05", style="Maly.TLabel").pack(anchor="w")

        self.sekcia(volby, "Úpravy")
        self.ch_hlasitost = ttk.Checkbutton(volby, text="Rovnaká hlasitosť (−14 LUFS)", variable=self.v["hlasitost"])
        self.ch_hlasitost.pack(anchor="w")
        ttk.Checkbutton(volby, text="Obal a čisté značky", variable=self.v["znacky"]).pack(anchor="w")
        ttk.Checkbutton(volby, text="Rozdeliť podľa kapitol (album z 1 videa)",
                        variable=self.v["kapitoly"]).pack(anchor="w")
        ttk.Checkbutton(volby, text="Vystrihnúť nehudobné časti (SponsorBlock)",
                        variable=self.v["sponsorblock"]).pack(anchor="w")
        self.ch_titulky = ttk.Checkbutton(volby, text="Titulky (SK, CZ, EN)", variable=self.v["titulky"])

        self.sekcia(volby, "Názov súboru")
        self.roletka(volby, self.v["sablona"], [x[0] for x in SABLONY], 30)[0].pack(anchor="w")
        self.sekcia(volby, "Uložiť do")
        self.l_priecinok = ttk.Label(volby, text="", style="TLabel", wraplength=px(320))
        self.l_priecinok.pack(anchor="w")
        r = ttk.Frame(volby)
        r.pack(anchor="w", pady=(px(4), 0))
        self.odkaz(r, "Zmeniť", self.zmen_priecinok).pack(side="left")
        self.odkaz(r, "Otvoriť", lambda: self.otvor(self.nastavenia["priecinok"])).pack(side="left", padx=(px(16), 0))
        self.obnov_priecinok()
        self.zmena_typu()

        # ---- zoznam vľavo
        vlavo = ttk.Frame(stred)
        vlavo.pack(side="left", fill="both", expand=True)
        hlavicka = ttk.Frame(vlavo)
        hlavicka.pack(fill="x", pady=(0, px(6)))
        self.l_zoznam = ttk.Label(hlavicka, text="", style="Hrube.TLabel")
        self.l_zoznam.pack(side="left")
        self.l_pocet = ttk.Label(hlavicka, text="", style="Maly.TLabel")
        self.l_pocet.pack(side="left", padx=(px(10), 0))
        self.t_stiahnut = Tabulka(vlavo, [("nazov", "Názov", 380, True, "w"), ("kanal", "Kanál", 160, False, "w"),
                                          ("dlzka", "Dĺžka", 60, False, "e"), ("stav", "Stav", 130, False, "e")])
        self.t_stiahnut.pack(fill="both", expand=True)
        self.t_stiahnut.bind("<<Vyber>>", lambda e: self.obnov_tlacidlo())
        self.t_stiahnut.strom.bind("<Double-1>", self.dvojklik_stiahnut)
        self.tl_stiahnut = ttk.Button(vlavo, text="Stiahnuť", style="Hlavne.TButton", command=self.stiahni_vybrane)
        self.tl_stiahnut.pack(fill="x", pady=(px(10), 0), ipady=px(6))
        self.obnov_tlacidlo()
        self.prazdny = ttk.Label(self.t_stiahnut, text="Vlož odkaz hore alebo skopíruj odkaz – appka ho sama ponúkne.",
                                 style="Maly.TLabel")
        self.prazdny.place(relx=0.5, rely=0.45, anchor="center")

    def zmena_typu(self):
        video = self.v["typ"].get() == "video"
        self.r_zvuk.pack_forget()
        self.r_video.pack_forget()
        (self.r_video if video else self.r_zvuk).pack(anchor="w", pady=(px(8), 0), after=self.r_typ)
        if video:
            self.ch_titulky.pack(anchor="w", after=self.ch_hlasitost)
            self.ch_hlasitost.state(["disabled"])
        else:
            self.ch_titulky.pack_forget()
            self.ch_hlasitost.state(["!disabled"])

    def obnov_priecinok(self):
        self.l_priecinok.configure(text=self.nastavenia["priecinok"])

    def zmen_priecinok(self):
        p = filedialog.askdirectory(initialdir=self.nastavenia["priecinok"], title="Kam ukladať")
        if p:
            self.nastavenia["priecinok"] = os.path.normpath(p)
            self.obnov_priecinok()
            self.uloz()

    def nacitaj(self, text=None):
        text = (text or self.v_odkaz.get()).strip()
        if not text:
            return
        self.v_odkaz.set(text)
        self.kolo += 1
        self.prazdny.place_forget()
        self.t_stiahnut.napln([], lambda d: ())
        self.l_zoznam.configure(text="Načítavam…")
        self.l_pocet.configure(text="")
        if je_odkaz(text):
            threading.Thread(target=nacitaj_info, args=(text, int(self.nastavenia["max_poloziek"]), self.posta,
                                                         self.kolo), daemon=True).start()
        else:
            threading.Thread(target=J.vyhladaj, args=(text, False, 30, self.posta, True, self.kolo),
                             daemon=True).start()

    def ukaz_zoznam(self, nadpis, polozky):
        self.prazdny.place_forget()
        self.l_zoznam.configure(text=nadpis if len(nadpis) < 70 else nadpis[:68] + "…")
        self.l_pocet.configure(text=J.kusov(len(polozky), "položka", "položky", "položiek"))
        self.t_stiahnut.napln(polozky, lambda d: (d["nazov"], d.get("kanal", ""), J.cas(d.get("dlzka")) if
                                                  d.get("dlzka") else "", ""), vybrat_vsetko=len(polozky) == 1)
        kapitoly = polozky[0].get("kapitoly") if len(polozky) == 1 else 0
        if kapitoly and kapitoly > 1:
            self.oznam(f"Video má {kapitoly} kapitol – zaškrtni „Rozdeliť podľa kapitol“, ak chceš samostatné skladby.")
        self.obnov_tlacidlo()

    def obnov_tlacidlo(self):
        n = len(self.t_stiahnut.vybrane)
        self.tl_stiahnut.configure(text=f"Stiahnuť  ({n})" if n else "Zaškrtni ☐ čo chceš stiahnuť")
        self.tl_stiahnut.state(["!disabled"] if n else ["disabled"])

    def dvojklik_stiahnut(self, udalost):
        riadok = self.t_stiahnut.strom.identify_row(udalost.y)
        if riadok:
            webbrowser.open(self.t_stiahnut.data[int(riadok)]["odkaz"])

    def aktualne_volby(self):
        volby = {k: v.get() for k, v in self.v.items()}
        for k in ("priecinok", "lufs", "limit_kb", "prehliadac"):
            volby[k] = self.nastavenia[k]
        return volby

    def stiahni_vybrane(self):
        polozky = [self.t_stiahnut.data[i] for i in sorted(self.t_stiahnut.vybrane)]
        try:
            od, do = na_sekundy(self.v_od.get()), na_sekundy(self.v_do.get())
        except ValueError as chyba:
            messagebox.showwarning(NAZOV, str(chyba))
            return
        if od is not None and do is not None and do <= od:
            messagebox.showwarning(NAZOV, "Koniec úseku musí byť za začiatkom.")
            return
        self.pridaj_do_fronty(polozky, od, do, tabulka=self.t_stiahnut)
        self.uloz()

    def pridaj_do_fronty(self, polozky, od=None, do=None, tabulka=None, volby=None):
        volby = volby or self.aktualne_volby()
        for i, p in enumerate(polozky):
            self.dalsie_id += 1
            uloha = {"id": self.dalsie_id, "odkaz": p["odkaz"], "nazov": p["nazov"], "volby": dict(volby),
                     "od": od, "do": do, "tabulka": tabulka,
                     "riadok": tabulka.data.index(p) if tabulka and p in tabulka.data else None}
            self.ulohy[uloha["id"]] = uloha
            self.fronta.put(uloha)
            self.stav_ulohy(uloha, "čaká")
        self.zrus.clear()
        self.obnov_frontu()

    def stav_ulohy(self, uloha, text):
        if uloha.get("tabulka") is not None and uloha.get("riadok") is not None:
            uloha["tabulka"].nastav(uloha["riadok"], "stav", text)

    def spusti_stahovace(self):
        for _ in range(int(self.nastavenia["sucasne"])):
            t = threading.Thread(target=stahovac, args=(self.fronta, self.posta, self.zrus), daemon=True)
            t.start()
            self.vlakna.append(t)

    def obnov_frontu(self):
        aktivne = [u for u in self.ulohy.values() if u.get("stav") not in ("hotovo", "chyba", "zrusene")]
        if aktivne:
            pct = sum(u.get("pct", 0) for u in aktivne) / len(aktivne)
            bezi = [u for u in aktivne if u.get("bezi")]
            text = f"Sťahujem {len(bezi)} · čaká {len(aktivne) - len(bezi)}"
            if bezi:
                text += f" · {bezi[0]['nazov'][:50]}"
            self.oznam(text)
            self.lista["value"] = pct
            if not self.lista.winfo_ismapped():
                self.lista.pack(fill="x", pady=(px(6), 0))
                self.tl_zrus.pack(side="right")
        else:
            self.lista.pack_forget()
            self.tl_zrus.pack_forget()

    def zrus_vsetko(self):
        self.zrus.set()
        while not self.fronta.empty():
            try:
                u = self.fronta.get_nowait()
                if u:
                    u["stav"] = "zrusene"
                    self.stav_ulohy(u, "zrušené")
            except queue.Empty:
                break
        self.obnov_frontu()

    def zapis_historiu(self, uloha, subory, nazov):
        v = uloha["volby"]
        self.historia.insert(0, {"kedy": datetime.now().strftime("%Y-%m-%d %H:%M"), "nazov": nazov or uloha["nazov"],
                                 "odkaz": uloha["odkaz"], "format": v["video"] + " video" if v["typ"] == "video" else v["zvuk"],
                                 "subory": subory, "priecinok": v["priecinok"]})
        del self.historia[3000:]
        uloz_json(SUBOR_HISTORIE, self.historia)

    # ================================================================== Kanály
    def postav_kanaly(self, s):
        hore = ttk.Frame(s)
        hore.pack(fill="x")
        self.v_kanal = tk.StringVar()
        r = self.ramik(hore)
        r.pack(side="left", fill="x", expand=True)
        e = ttk.Entry(r, textvariable=self.v_kanal, font="p_pole", style="Volba.TEntry")
        e.pack(fill="x", ipady=px(4))
        e.bind("<Return>", lambda ev: self.pridaj_kanal())
        ttk.Button(hore, text="Sledovať", style="Hlavne.TButton", command=self.pridaj_kanal).pack(
            side="left", padx=(px(10), 0), ipadx=px(16))
        ttk.Label(s, text="Odkaz na kanál (napr. youtube.com/@warprecords) alebo playlist. Pri spustení appka "
                          "ukáže nové videá.", style="Maly.TLabel").pack(anchor="w", pady=(px(6), 0))
        stred = ttk.Frame(s)
        stred.pack(fill="both", expand=True, pady=(px(12), 0))
        vlavo = ttk.Frame(stred, width=px(380))
        vlavo.pack(side="left", fill="y")
        vlavo.pack_propagate(False)
        self.sekcia(vlavo, "Sledované", 0)
        self.t_kanaly = Tabulka(vlavo, [("nazov", "Kanál", 220, True, "w"), ("kontrola", "Kontrola", 110, False, "e")],
                                vyber=False)
        self.t_kanaly.pack(fill="both", expand=True)
        r = ttk.Frame(vlavo)
        r.pack(fill="x", pady=(px(6), 0))
        self.odkaz(r, "Skontrolovať teraz", self.kontroluj_kanaly).pack(side="left")
        self.odkaz(r, "Prestať sledovať", self.odober_kanal).pack(side="right")
        vpravo = ttk.Frame(stred)
        vpravo.pack(side="left", fill="both", expand=True, padx=(px(24), 0))
        self.sekcia(vpravo, "Nové videá", 0)
        self.t_nove = Tabulka(vpravo, [("nazov", "Názov", 300, True, "w"), ("kanal", "Kanál", 150, False, "w"),
                                       ("dlzka", "Dĺžka", 60, False, "e"), ("stav", "Stav", 110, False, "e")])
        self.t_nove.pack(fill="both", expand=True)
        r = ttk.Frame(vpravo)
        r.pack(fill="x", pady=(px(10), 0))
        ttk.Button(r, text="Stiahnuť vybrané (voľby zo Stiahnuť)", style="Hlavne.TButton",
                   command=lambda: self.pridaj_do_fronty([self.t_nove.data[i] for i in self.t_nove.oznacene()],
                                                         tabulka=self.t_nove)).pack(side="left", ipady=px(4))
        self.odkaz(r, "Vymazať zoznam", lambda: self.t_nove.napln([], lambda d: ())).pack(side="right")
        self.obnov_kanaly()

    def obnov_kanaly(self):
        self.t_kanaly.napln(self.kanaly, lambda k: (k.get("nazov") or k["odkaz"], k.get("kontrola", "–")))

    def pridaj_kanal(self):
        odkaz = self.v_kanal.get().strip()
        if not je_odkaz(odkaz):
            messagebox.showwarning(NAZOV, "Vlož odkaz na kanál alebo playlist.")
            return
        if any(k["odkaz"] == odkaz for k in self.kanaly):
            return
        self.kanaly.append({"odkaz": odkaz, "nazov": "", "videne": []})
        self.v_kanal.set("")
        self.obnov_kanaly()
        self.uloz()
        self.kontroluj_kanaly([self.kanaly[-1]])

    def odober_kanal(self):
        for i in sorted((int(x) for x in self.t_kanaly.strom.selection()), reverse=True):
            del self.kanaly[i]
        self.obnov_kanaly()
        self.uloz()

    def kontroluj_kanaly(self, ktore=None):
        self.oznam("Kontrolujem kanály…")
        threading.Thread(target=skontroluj_kanaly, args=([dict(k) for k in (ktore or self.kanaly)], self.posta),
                         daemon=True).start()

    # ================================================================== Spotify
    def postav_spotify(self, s):
        hore = ttk.Frame(s)
        hore.pack(fill="x")
        self.v_spotify = tk.StringVar()
        r = self.ramik(hore)
        r.pack(side="left", fill="x", expand=True)
        e = ttk.Entry(r, textvariable=self.v_spotify, font="p_pole", style="Volba.TEntry")
        e.pack(fill="x", ipady=px(4))
        e.bind("<Return>", lambda ev: self.nacitaj_spotify())
        ttk.Button(hore, text="Nájsť na YouTube", style="Hlavne.TButton", command=self.nacitaj_spotify).pack(
            side="left", padx=(px(10), 0), ipadx=px(16))
        ttk.Label(s, text="Odkaz na verejný Spotify playlist, album alebo skladbu. Appka ku každej skladbe nájde "
                          "pôvodnú nahrávku na YouTube Music.", style="Maly.TLabel").pack(anchor="w", pady=(px(6), 0))
        self.l_spotify = ttk.Label(s, text="", style="Hrube.TLabel")
        self.l_spotify.pack(anchor="w", pady=(px(12), px(6)))
        self.t_spotify = Tabulka(s, [("spotify", "Na Spotify", 300, True, "w"), ("youtube", "Našiel na YouTube", 300, True, "w"),
                                     ("zhoda", "Zhoda", 70, False, "e"), ("stav", "Stav", 110, False, "e")])
        self.t_spotify.pack(fill="both", expand=True)
        self.tl_spotify = ttk.Button(s, text="Stiahnuť vybrané (voľby zo Stiahnuť)", style="Hlavne.TButton",
                                     command=self.stiahni_spotify)
        self.tl_spotify.pack(fill="x", pady=(px(10), 0), ipady=px(6))

    def nacitaj_spotify(self):
        odkaz = self.v_spotify.get().strip()
        if not odkaz:
            return
        self.kolo += 1
        self.l_spotify.configure(text="Načítavam zo Spotify…")
        self.t_spotify.napln([], lambda d: ())
        threading.Thread(target=nacitaj_spotify, args=(odkaz, self.posta, self.kolo), daemon=True).start()

    def stiahni_spotify(self):
        polozky = []
        for i in self.t_spotify.oznacene():
            d = self.t_spotify.data[i]
            if d.get("najdene"):
                polozky.append(dict(d["najdene"], _riadok=i))
        if not polozky:
            messagebox.showinfo(NAZOV, "Zaškrtni skladby, ktoré sa našli na YouTube.")
            return
        volby = self.aktualne_volby()
        for p in polozky:
            self.dalsie_id += 1
            uloha = {"id": self.dalsie_id, "odkaz": p["odkaz"], "nazov": p["nazov"], "volby": dict(volby),
                     "od": None, "do": None, "tabulka": self.t_spotify, "riadok": p["_riadok"]}
            self.ulohy[uloha["id"]] = uloha
            self.fronta.put(uloha)
            self.stav_ulohy(uloha, "čaká")
        self.zrus.clear()
        self.obnov_frontu()

    # ================================================================== Nástroje
    def postav_nastroje(self, s):
        hore = ttk.Frame(s)
        hore.pack(fill="x")
        ttk.Button(hore, text="Pridať súbory…", command=self.pridaj_subory).pack(side="left")
        ttk.Button(hore, text="Z priečinka sťahovania", command=lambda: self.pridaj_subory(
            self.nastavenia["priecinok"])).pack(side="left", padx=(px(8), 0))
        self.odkaz(hore, "Vymazať zoznam", lambda: self.t_nastroje.napln([], lambda d: ())).pack(side="right")
        self.t_nastroje = Tabulka(s, [("subor", "Súbor", 360, True, "w"), ("dlzka", "Dĺžka", 60, False, "e"),
                                      ("bpm", "BPM", 60, False, "e"), ("tonina", "Tónina", 80, False, "e"),
                                      ("camelot", "Camelot", 70, False, "e"), ("stav", "Stav", 150, False, "e")])
        self.t_nastroje.pack(fill="both", expand=True, pady=(px(10), 0))
        dole = ttk.Frame(s)
        dole.pack(fill="x", pady=(px(10), 0))
        # analýza
        st1 = ttk.Frame(dole)
        st1.pack(side="left", fill="y", anchor="n")
        self.sekcia(st1, "Do Cubase", 0)
        ttk.Button(st1, text="Zistiť BPM a tóninu", style="Hlavne.TButton", command=self.analyzuj_vybrane).pack(
            anchor="w", ipadx=px(8))
        self.odkaz(st1, "Zapísať BPM a tóninu do súborov", self.zapis_bpm).pack(anchor="w", pady=(px(6), 0))
        self.l_demucs = ttk.Label(st1, text="", style="Maly.TLabel", wraplength=px(260))
        self.tl_demucs = self.odkaz(st1, "Rozdeliť na stopy (vokál, bicie, basa)", self.stopy)
        self.tl_demucs.pack(anchor="w", pady=(px(6), 0))
        self.l_demucs.pack(anchor="w")
        if not najdi_demucs():
            self.l_demucs.configure(text="Potrebuje Demucs: v príkazovom riadku  pip install demucs")
        # strih
        st2 = ttk.Frame(dole)
        st2.pack(side="left", fill="y", anchor="n", padx=(px(40), 0))
        self.sekcia(st2, "Strih a úpravy", 0)
        self.n = {k: tk.StringVar() for k in ("od", "do", "fin", "fout")}
        self.n_hlasitost = tk.BooleanVar(value=False)
        self.n_format = tk.StringVar(value="Rovnaký formát")
        mriezka = ttk.Frame(st2)
        mriezka.pack(anchor="w")
        for stlpec, (kluc, text) in enumerate((("od", "Od"), ("do", "Do"), ("fin", "Fade in s"), ("fout", "Fade out s"))):
            ttk.Label(mriezka, text=text, style="Maly.TLabel").grid(row=0, column=stlpec, sticky="w", padx=(0, 10))
            self.pole(mriezka, self.n[kluc], 8).grid(row=1, column=stlpec, sticky="w", padx=(0, 10))
        r = ttk.Frame(st2)
        r.pack(anchor="w", pady=(px(8), 0))
        self.roletka(r, self.n_format, ["Rovnaký formát"] + [z[0] for z in ZVUK], 28)[0].pack(side="left")
        ttk.Checkbutton(r, text="Rovnaká hlasitosť", variable=self.n_hlasitost).pack(side="left", padx=(px(12), 0))
        ttk.Button(st2, text="Upraviť vybrané (uloží nový súbor)", command=self.uprav_vybrane).pack(
            anchor="w", pady=(px(8), 0))

    def pridaj_subory(self, priecinok=None):
        if priecinok:
            subory = [os.path.join(k, f) for k, _, fs in os.walk(priecinok) for f in fs
                      if f.lower().endswith(J.ZVUKOVE + (".opus",))][:500]
        else:
            subory = filedialog.askopenfilenames(title="Vyber zvukové súbory", filetypes=[
                ("Zvuk", "*.mp3 *.m4a *.flac *.wav *.ogg *.opus *.aac *.wma"), ("Všetko", "*.*")])
        if not subory:
            return
        data = list(self.t_nastroje.data)
        zname = {d["cesta"] for d in data}
        for cesta in subory:
            if cesta not in zname:
                data.append({"cesta": cesta, "dlzka": dlzka_suboru(cesta)})
        self.napln_nastroje(data)

    def napln_nastroje(self, data):
        self.t_nastroje.napln(data, lambda d: (os.path.basename(d["cesta"]), J.cas(d["dlzka"]) if d.get("dlzka") else "",
                                               d.get("bpm", ""), d.get("tonina", ""), d.get("camelot", ""),
                                               d.get("stav", "")), vybrat_vsetko=True)

    def analyzuj_vybrane(self):
        indexy = self.t_nastroje.oznacene()
        if not indexy:
            return
        data = self.t_nastroje.data

        def prace():
            for i in indexy:
                self.posta.put(("nastroj_stav", i, "analyzujem…"))
                try:
                    bpm, tonina, camelot = analyzuj(data[i]["cesta"])
                    self.posta.put(("analyza", i, bpm, tonina, camelot))
                except Exception as chyba:
                    self.posta.put(("nastroj_stav", i, f"chyba: {chyba}"[:40]))
        threading.Thread(target=prace, daemon=True).start()

    def zapis_bpm(self):
        hotove, chyby = 0, []
        for i in self.t_nastroje.oznacene():
            d = self.t_nastroje.data[i]
            if not d.get("bpm"):
                continue
            try:
                zapis_bpm_toninu(d["cesta"], d["bpm"], d["tonina"])
                self.t_nastroje.nastav(i, "stav", "✓ zapísané")
                hotove += 1
            except Exception as chyba:
                chyby.append(f"{os.path.basename(d['cesta'])}: {chyba}")
        self.oznam(f"BPM a tónina zapísané do {hotove} súborov." + (f" Chyby: {len(chyby)}" if chyby else ""),
                   bool(chyby))
        if not hotove and not chyby:
            messagebox.showinfo(NAZOV, "Najprv klikni na „Zistiť BPM a tóninu“.")

    def uprav_vybrane(self):
        try:
            od, do = na_sekundy(self.n["od"].get()), na_sekundy(self.n["do"].get())
            fin = float(self.n["fin"].get().replace(",", ".") or 0)
            fout = float(self.n["fout"].get().replace(",", ".") or 0)
        except ValueError as chyba:
            messagebox.showwarning(NAZOV, str(chyba) if "Čas" in str(chyba) else "Fade napíš v sekundách, napr. 2")
            return
        format_ = None if self.n_format.get() == "Rovnaký formát" else self.n_format.get()
        indexy = self.t_nastroje.oznacene()
        data = self.t_nastroje.data
        hlasitost = self.n_hlasitost.get()

        def prace():
            for i in indexy:
                self.posta.put(("nastroj_stav", i, "upravujem…"))
                try:
                    novy = uprav_subor(data[i]["cesta"], od, do, fin, fout, hlasitost, format_)
                    self.posta.put(("nastroj_stav", i, "✓ " + os.path.basename(novy)[-30:]))
                except Exception as chyba:
                    self.posta.put(("nastroj_stav", i, f"chyba: {chyba}"[:60]))
        threading.Thread(target=prace, daemon=True).start()

    def stopy(self):
        if not najdi_demucs():
            messagebox.showinfo(NAZOV, "Rozdelenie na stopy robí Demucs (umelá inteligencia od Meta).\n\n"
                                       "Nainštaluj ho: otvor príkazový riadok a napíš\n    pip install demucs\n\n"
                                       "Potom appku zavri a otvor znova. Prvé rozdelenie trvá dlhšie "
                                       "(stiahne si model, asi 80 MB).")
            return
        for i in self.t_nastroje.oznacene():
            self.t_nastroje.nastav(i, "stav", "delím na stopy…")
            threading.Thread(target=rozdel_na_stopy, args=(self.t_nastroje.data[i]["cesta"], self.posta),
                             daemon=True).start()

    # ================================================================== Knižnica
    def postav_kniznica(self, s):
        hore = ttk.Frame(s)
        hore.pack(fill="x")
        ttk.Button(hore, text="Otvoriť priečinok…", command=self.vyber_kniznicu).pack(side="left")
        self.l_kniznica = ttk.Label(hore, text="", style="Maly.TLabel")
        self.l_kniznica.pack(side="left", padx=(px(12), 0))
        self.v_filter = tk.StringVar()
        self.v_filter.trace_add("write", lambda *a: self.filtruj_kniznicu())
        r = self.ramik(hore)
        r.pack(side="right")
        ttk.Entry(r, textvariable=self.v_filter, width=28, font="p_maly", style="Volba.TEntry").pack(ipady=px(2))
        ttk.Label(hore, text="Hľadať", style="Maly.TLabel").pack(side="right", padx=(0, px(8)))
        self.t_kniznica = Tabulka(s, [("subor", "Súbor", 320, True, "w"), ("interpret", "Interpret", 160, False, "w"),
                                      ("nazov", "Názov", 200, False, "w"), ("album", "Album", 160, False, "w"),
                                      ("dlzka", "Dĺžka", 60, False, "e"), ("velkost", "Veľkosť", 80, False, "e")])
        self.t_kniznica.pack(fill="both", expand=True, pady=(px(10), 0))
        self.t_kniznica.strom.bind("<Double-1>", lambda e: self.uprav_znacky())
        dole = ttk.Frame(s)
        dole.pack(fill="x", pady=(px(10), 0))
        ttk.Button(dole, text="Upraviť značky…", command=self.uprav_znacky).pack(side="left")
        ttk.Button(dole, text="Premenovať podľa značiek…", command=self.premenuj).pack(side="left", padx=(px(8), 0))
        ttk.Button(dole, text="Nájsť duplikáty", command=self.duplikaty).pack(side="left", padx=(px(8), 0))
        ttk.Button(dole, text="Do Nástrojov", command=self.do_nastrojov).pack(side="left", padx=(px(8), 0))
        ttk.Button(dole, text="Zmazať vybrané", style="Zmazat.TButton", command=self.zmaz_z_kniznice).pack(side="right")
        self.kniznica = []
        self.kniznica_priecinok = self.nastavenia.get("kniznica")

    def vyber_kniznicu(self, priecinok=None):
        priecinok = priecinok or filedialog.askdirectory(initialdir=self.kniznica_priecinok or self.nastavenia["priecinok"])
        if not priecinok:
            return
        self.kniznica_priecinok = self.nastavenia["kniznica"] = priecinok
        self.uloz()
        self.kolo += 1
        self.l_kniznica.configure(text=f"Načítavam {priecinok}…")
        threading.Thread(target=nacitaj_kniznicu, args=(priecinok, self.posta, self.kolo), daemon=True).start()

    def filtruj_kniznicu(self, oznac=None):
        text = self.v_filter.get().lower().strip()
        data = [r for r in self.kniznica if not text or text in (r["subor"] + r["interpret"] + r["nazov"] +
                                                                  r["album"]).lower()]
        self.t_kniznica.napln(data, lambda r: (r["subor"], r["interpret"], r["nazov"], r["album"],
                                               J.cas(r["dlzka"]) if r["dlzka"] else "", J.velkost(r["velkost"])))
        celkom = sum(r["velkost"] for r in self.kniznica)
        self.l_kniznica.configure(text=f"{J.kusov(len(self.kniznica), 'súbor', 'súbory', 'súborov')} · "
                                       f"{J.velkost(celkom)} · {self.kniznica_priecinok}")

    def uprav_znacky(self):
        indexy = self.t_kniznica.oznacene()
        if not indexy:
            return
        riadky = [self.t_kniznica.data[i] for i in indexy]
        okno = tk.Toplevel(self)
        okno.title("Upraviť značky")
        okno.configure(bg=F["pozadie"])
        okno.transient(self)
        ram = ttk.Frame(okno, padding=px(20))
        ram.pack(fill="both", expand=True)
        ttk.Label(ram, text=os.path.basename(riadky[0]["cesta"]) if len(riadky) == 1 else
                  f"{len(riadky)} súborov – vyplnené polia sa zmenia všetkým", style="Hrube.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(12)))
        polia = {}
        for r, (kluc, text) in enumerate((("artist", "Interpret"), ("title", "Názov"), ("album", "Album"),
                                          ("albumartist", "Interpret albumu"), ("date", "Rok"),
                                          ("genre", "Žáner"), ("tracknumber", "Číslo skladby")), start=1):
            ttk.Label(ram, text=text, style="Maly.TLabel").grid(row=r, column=0, sticky="w", pady=3, padx=(0, 12))
            var = tk.StringVar()
            if len(riadky) == 1:
                try:
                    import mutagen
                    m = mutagen.File(riadky[0]["cesta"], easy=True)
                    var.set(((m.tags or {}).get(kluc) or [""])[0] if m else "")
                except Exception:
                    pass
            ttk.Entry(ram, textvariable=var, width=40, font="p_maly").grid(row=r, column=1, sticky="we", pady=3)
            polia[kluc] = var
            if len(riadky) > 1 and kluc in ("title", "tracknumber"):
                ttk.Label(ram, text="(len pri jednom súbore)", style="Maly.TLabel").grid(row=r, column=1, sticky="e")

        def uloz():
            import mutagen
            chyby = 0
            for riadok in riadky:
                try:
                    m = mutagen.File(riadok["cesta"], easy=True)
                    if m.tags is None:
                        m.add_tags()
                    for kluc, var in polia.items():
                        hodnota = var.get().strip()
                        if len(riadky) > 1 and (not hodnota or kluc in ("title", "tracknumber")):
                            continue
                        if hodnota:
                            m[kluc] = hodnota
                        elif kluc in m:
                            del m[kluc]
                    m.save()
                    riadok["interpret"] = (m.get("artist") or [""])[0]
                    riadok["nazov"] = (m.get("title") or [""])[0]
                    riadok["album"] = (m.get("album") or [""])[0]
                except Exception:
                    log.exception("Značky %s", riadok["cesta"])
                    chyby += 1
            okno.destroy()
            self.filtruj_kniznicu()
            self.oznam(f"Značky uložené." + (f" Nepodarilo sa: {chyby}" if chyby else ""), bool(chyby))
        ttk.Button(ram, text="Uložiť", style="Hlavne.TButton", command=uloz).grid(
            row=10, column=0, columnspan=2, sticky="we", pady=(px(14), 0), ipady=px(4))
        okno.bind("<Return>", lambda e: uloz())
        okno.bind("<Escape>", lambda e: okno.destroy())

    def premenuj(self):
        indexy = self.t_kniznica.oznacene()
        if not indexy:
            messagebox.showinfo(NAZOV, "Vyber súbory (zaškrtni ☐ alebo označ myšou).")
            return
        sablona = simpledialog.askstring(NAZOV, "Ako pomenovať súbory?\n{interpret}  {nazov}  {album}",
                                            initialvalue="{interpret} - {nazov}", parent=self)
        if not sablona:
            return
        zmenene, preskocene = 0, 0
        for i in indexy:
            r = self.t_kniznica.data[i]
            try:
                novy = premenuj_podla_znaciek(r, sablona)
                if novy:
                    r["cesta"] = novy
                    r["subor"] = os.path.relpath(novy, self.kniznica_priecinok)
                    zmenene += 1
                else:
                    preskocene += 1
            except OSError:
                preskocene += 1
        self.filtruj_kniznicu()
        self.oznam(f"Premenované: {zmenene}" + (f", bez zmeny / bez značiek: {preskocene}" if preskocene else ""))

    def duplikaty(self):
        if not self.kniznica:
            return
        skupiny = najdi_duplikaty(self.kniznica)
        if not skupiny:
            messagebox.showinfo(NAZOV, "Žiadne duplikáty som nenašiel.")
            return
        poradie = [self.kniznica[i] for skupina in skupiny for i in skupina]
        self.t_kniznica.napln(poradie, lambda r: (r["subor"], r["interpret"], r["nazov"], r["album"],
                                                  J.cas(r["dlzka"]) if r["dlzka"] else "", J.velkost(r["velkost"])))
        # v každej skupine zaškrtne všetko okrem najväčšieho (najlepšia kvalita) – na zmazanie
        pozicia = 0
        for skupina in skupiny:
            najlepsi = max(range(len(skupina)), key=lambda k: self.kniznica[skupina[k]]["velkost"])
            for k in range(len(skupina)):
                if k != najlepsi:
                    self.t_kniznica.prepni(pozicia + k)
            pozicia += len(skupina)
        self.l_kniznica.configure(text=f"Duplikáty: {len(skupiny)} skupín · zaškrtnuté sú horšie kópie "
                                       f"(ponechá sa najväčší súbor). Hľadanie vráti celý zoznam.")

    def zmaz_z_kniznice(self):
        indexy = self.t_kniznica.oznacene()
        if not indexy:
            return
        if not messagebox.askyesno(NAZOV, f"Naozaj natrvalo zmazať {J.kusov(len(indexy), 'súbor', 'súbory', 'súborov')}?\n"
                                          "Nedá sa to vrátiť.", icon="warning"):
            return
        zmazane = set()
        for i in indexy:
            r = self.t_kniznica.data[i]
            try:
                os.remove(r["cesta"])
                zmazane.add(r["cesta"])
            except OSError:
                pass
        self.kniznica = [r for r in self.kniznica if r["cesta"] not in zmazane]
        self.filtruj_kniznicu()
        self.oznam(f"Zmazané: {len(zmazane)}")

    def do_nastrojov(self):
        data = [{"cesta": self.t_kniznica.data[i]["cesta"], "dlzka": self.t_kniznica.data[i]["dlzka"]}
                for i in self.t_kniznica.oznacene()]
        if data:
            self.napln_nastroje(data)
            self.ukaz("nastroje")

    # ================================================================== História
    def postav_historia(self, s):
        hore = ttk.Frame(s)
        hore.pack(fill="x")
        self.l_historia = ttk.Label(hore, text="", style="Maly.TLabel")
        self.l_historia.pack(side="left")
        self.odkaz(hore, "Vymazať históriu", self.vymaz_historiu).pack(side="right")
        self.t_historia = Tabulka(s, [("kedy", "Kedy", 130, False, "w"), ("nazov", "Názov", 380, True, "w"),
                                      ("format", "Formát", 190, False, "w"), ("stav", "Stav", 100, False, "e")])
        self.t_historia.pack(fill="both", expand=True, pady=(px(10), 0))
        self.t_historia.strom.bind("<Double-1>", lambda e: self.otvor_z_historie())
        dole = ttk.Frame(s)
        dole.pack(fill="x", pady=(px(10), 0))
        ttk.Button(dole, text="Otvoriť priečinok", command=self.otvor_z_historie).pack(side="left")
        ttk.Button(dole, text="Stiahnuť znova (voľby zo Stiahnuť)", command=lambda: self.pridaj_do_fronty(
            [self.t_historia.data[i] for i in self.t_historia.oznacene()], tabulka=self.t_historia)).pack(
            side="left", padx=(px(8), 0))
        ttk.Button(dole, text="Otvoriť na webe", command=lambda: [webbrowser.open(self.t_historia.data[i]["odkaz"])
                                                                  for i in self.t_historia.oznacene()[:5]]).pack(
            side="left", padx=(px(8), 0))

    def obnov_historiu(self):
        self.t_historia.napln(self.historia, lambda h: (h["kedy"], h["nazov"], h["format"], ""))
        self.l_historia.configure(text=J.kusov(len(self.historia), "stiahnutie", "stiahnutia", "stiahnutí"))

    def otvor_z_historie(self):
        for i in self.t_historia.oznacene()[:3]:
            h = self.t_historia.data[i]
            subor = next((s for s in h.get("subory") or [] if os.path.exists(s)), None)
            self.otvor(os.path.dirname(subor) if subor else h["priecinok"])

    def vymaz_historiu(self):
        if messagebox.askyesno(NAZOV, "Vymazať celú históriu? (Súbory ostanú.)"):
            self.historia = []
            uloz_json(SUBOR_HISTORIE, self.historia)
            self.obnov_historiu()

    # ================================================================== Nastavenia
    def postav_nastavenia(self, s):
        n = self.nastavenia
        self.nv = {"sucasne": tk.StringVar(value=str(n["sucasne"])), "limit_kb": tk.StringVar(value=str(n["limit_kb"] or "")),
                   "prehliadac": tk.StringVar(value=n["prehliadac"]), "lufs": tk.StringVar(value=str(n["lufs"])),
                   "max_poloziek": tk.StringVar(value=str(n["max_poloziek"])),
                   "schranka": tk.BooleanVar(value=n["schranka"]),
                   "kontrolovat_kanaly": tk.BooleanVar(value=n["kontrolovat_kanaly"])}
        st = ttk.Frame(s)
        st.pack(anchor="w")

        def riadok(text, prvok, napoveda=""):
            r = ttk.Frame(st)
            r.pack(fill="x", pady=px(5))
            ttk.Label(r, text=text, width=34).pack(side="left")
            prvok(r).pack(side="left")
            if napoveda:
                ttk.Label(r, text=napoveda, style="Maly.TLabel").pack(side="left", padx=(px(12), 0))
        self.sekcia(st, "Sťahovanie", 0)
        riadok("Naraz sťahovať", lambda r: self.roletka(r, self.nv["sucasne"], ["1", "2", "3", "4"], 6)[0],
               "platí po reštarte appky")
        riadok("Limit rýchlosti (KB/s)", lambda r: self.pole(r, self.nv["limit_kb"], 10),
               "prázdne = bez limitu (aby nebrzdilo wifi ostatným)")
        riadok("Max. položiek z playlistu/kanála", lambda r: self.pole(r, self.nv["max_poloziek"], 10))
        riadok("Cieľová hlasitosť (LUFS)", lambda r: self.pole(r, self.nv["lufs"], 10), "−14 = Spotify, YouTube")
        riadok("Prihlásenie cez prehliadač", lambda r: self.roletka(r, self.nv["prehliadac"], PREHLIADACE, 12)[0],
               "pre videá s vekovým obmedzením – použije tvoje prihlásenie z prehliadača")
        self.sekcia(st, "Pohodlie")
        ttk.Checkbutton(st, text="Sledovať schránku (skopíruješ odkaz -> appka ponúkne stiahnutie)",
                        variable=self.nv["schranka"]).pack(anchor="w")
        ttk.Checkbutton(st, text="Pri spustení skontrolovať sledované kanály",
                        variable=self.nv["kontrolovat_kanaly"]).pack(anchor="w")
        self.sekcia(st, "Program")
        r = ttk.Frame(st)
        r.pack(anchor="w")
        ttk.Button(r, text="Uložiť nastavenia", style="Hlavne.TButton", command=self.uloz_nastavenia).pack(
            side="left", ipadx=px(12))
        ttk.Button(r, text="Aktualizovať yt-dlp", command=self.aktualizuj_ytdlp).pack(side="left", padx=(px(8), 0))
        ttk.Button(r, text="Priečinok so záznamom", command=lambda: self.otvor(PRIECINOK)).pack(
            side="left", padx=(px(8), 0))
        try:
            verzia_yt = yt_dlp.version.__version__
        except Exception:
            verzia_yt = "?"
        ttk.Label(st, text=f"{NAZOV} {VERZIA} · yt-dlp {verzia_yt} · jadro {J.VERZIA}",
                  style="Maly.TLabel").pack(anchor="w", pady=(px(14), 0))

    def uloz_nastavenia(self):
        try:
            self.nastavenia["sucasne"] = int(self.nv["sucasne"].get())
            self.nastavenia["limit_kb"] = int(self.nv["limit_kb"].get() or 0)
            self.nastavenia["lufs"] = float(self.nv["lufs"].get().replace(",", ".").replace("−", "-"))
            self.nastavenia["max_poloziek"] = max(1, int(self.nv["max_poloziek"].get()))
        except ValueError:
            messagebox.showwarning(NAZOV, "Niektoré číslo nie je číslo.")
            return
        self.nastavenia["prehliadac"] = self.nv["prehliadac"].get()
        self.nastavenia["schranka"] = self.nv["schranka"].get()
        self.nastavenia["kontrolovat_kanaly"] = self.nv["kontrolovat_kanaly"].get()
        self.uloz()
        self.oznam("Nastavenia uložené.")

    def aktualizuj_ytdlp(self):
        if getattr(sys, "frozen", False):
            messagebox.showinfo(NAZOV, "V nainštalovanej appke sa yt-dlp aktualizuje s novou verziou programu "
                                       "(GitHub ju zostaví každý týždeň).")
            return
        self.oznam("Aktualizujem yt-dlp…")
        threading.Thread(target=J.aktualizuj_ytdlp, args=(self.posta,), daemon=True).start()

    # ================================================================== schránka
    def sleduj_schranku(self):
        if self.nastavenia.get("schranka"):
            try:
                text = self.clipboard_get().strip()
            except tk.TclError:
                text = ""
            if text != self.posledna_schranka:
                prvy = not self.posledna_schranka
                self.posledna_schranka = text
                if not prvy and je_odkaz(text) and len(text) < 500 and text != self.v_odkaz.get().strip():
                    self.ukaz_banner(f"V schránke je odkaz: {text[:70]}", "Načítať",
                                     lambda t=text: (self.banner.pack_forget(), self.ukaz("stiahnut"), self.nacitaj(t)))
        self.after(1200, self.sleduj_schranku)

    # ================================================================== pošta z vlákien
    def skontroluj_postu(self):
        try:
            while True:
                self.spracuj(self.posta.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self.skontroluj_postu)

    def spracuj(self, sprava):
        druh = sprava[0]
        if druh == "info":
            _, kolo, nadpis, polozky = sprava
            if kolo == self.kolo:
                self.ukaz_zoznam(nadpis, polozky)
        elif druh == "info_chyba":
            if sprava[1] == self.kolo:
                self.l_zoznam.configure(text="Nepodarilo sa načítať")
                self.oznam(sprava[2][:200], True)
        elif druh == "vysledky":            # vyhľadávanie (z jadra)
            _, hladane, vysledky, _, kolo = sprava
            if kolo == self.kolo:
                polozky = [{"nazov": v["nazov"], "kanal": v["kanal"].lstrip("♪ "), "odkaz": v["odkaz"],
                            "dlzka": J.cas_na_sekundy(v["info"]) or None} for v in vysledky if not v.get("album")]
                self.ukaz_zoznam(f"„{hladane}“", polozky)
        elif druh == "chyba" and isinstance(sprava[1], str):          # chyba vyhľadávania (z jadra)
            if sprava[2] == self.kolo:
                self.l_zoznam.configure(text="Nepodarilo sa vyhľadať")
                self.oznam(sprava[1][:200], True)
        elif druh == "zacina":
            u = self.ulohy.get(sprava[1])
            if u:
                u["bezi"] = True
                self.stav_ulohy(u, "začína…")
                self.obnov_frontu()
        elif druh == "priebeh":
            u = self.ulohy.get(sprava[1])
            if u:
                u["pct"] = sprava[2]
                self.stav_ulohy(u, sprava[3])
                self.obnov_frontu()
        elif druh in ("hotovo", "chyba", "zrusene"):
            u = self.ulohy.get(sprava[1])
            if not u:
                return
            u["bezi"] = False
            u["stav"] = druh
            if druh == "hotovo":
                subory = sprava[2] or []
                self.stav_ulohy(u, "✓ hotovo" if len(subory) < 2 else f"✓ {len(subory)} súborov")
                self.zapis_historiu(u, subory, sprava[3])
            elif druh == "chyba":
                self.stav_ulohy(u, "✕ chyba")
                u["chyba"] = sprava[2]
            else:
                self.stav_ulohy(u, "zrušené")
            if all(x.get("stav") in ("hotovo", "chyba", "zrusene") for x in self.ulohy.values()):
                hotove = sum(1 for x in self.ulohy.values() if x["stav"] == "hotovo")
                chyby = [x for x in self.ulohy.values() if x["stav"] == "chyba"]
                self.ulohy.clear()
                self.zrus.clear()
                self.obnov_frontu()
                if chyby:
                    self.oznam(f"Hotovo: {hotove}, nepodarilo sa: {len(chyby)}", True)
                    messagebox.showwarning(NAZOV, "Nepodarilo sa:\n\n" + "\n".join(
                        f"{c['nazov'][:50]} – {c.get('chyba', '')[:120]}" for c in chyby[:8]))
                elif hotove:
                    self.oznam(f"✓ Hotovo – stiahnuté: {hotove}")
                    self.ukaz_banner(f"✓ Hotovo – stiahnuté: {hotove}", "Otvoriť priečinok",
                                     lambda: self.otvor(self.nastavenia["priecinok"]))
                J.Aplikacia.upozorni(self)
            else:
                self.obnov_frontu()
        elif druh == "kanal_ok":
            _, odkaz, nazov, idcka, _ = sprava
            for k in self.kanaly:
                if k["odkaz"] == odkaz:
                    k["nazov"] = nazov or k.get("nazov")
                    k["kontrola"] = datetime.now().strftime("%d.%m. %H:%M")
                    k.setdefault("cakajuce", [])
                    k["videne"] = list(dict.fromkeys(idcka + k.get("videne", [])))[:500]
            self.obnov_kanaly()
            self.uloz()
        elif druh == "kanal_chyba":
            for k in self.kanaly:
                if k["odkaz"] == sprava[1]:
                    k["kontrola"] = "chyba"
            self.obnov_kanaly()
        elif druh == "kanaly_hotovo":
            nove = sprava[1]
            stare = [d for d in self.t_nove.data if d["id"] not in {n["id"] for n in nove}]
            self.t_nove.napln(nove + stare, lambda d: (d["nazov"], d["kanal"], J.cas(d["dlzka"]) if d.get("dlzka") else "", "nové" if d in nove else ""))
            self.oznam(f"Kanály skontrolované – nové videá: {len(nove)}")
            if nove:
                self.ukaz_banner(f"Nové videá zo sledovaných kanálov: {len(nove)}", "Zobraziť",
                                 lambda: (self.banner.pack_forget(), self.ukaz("kanaly")))
        elif druh == "spotify_zoznam":
            _, kolo, nazov, zoznam = sprava
            if kolo == self.kolo:
                self.l_spotify.configure(text=f"{nazov} · {J.kusov(len(zoznam), 'skladba', 'skladby', 'skladieb')} · hľadám na YouTube…")
                self.spotify_hladam = len(zoznam)
                self.t_spotify.napln(zoznam, lambda d: (d["spotify"], "hľadám…", "", ""))
        elif druh == "spotify_nasiel":
            _, kolo, i, najdene, skore = sprava
            if kolo == self.kolo and i < len(self.t_spotify.data):
                self.t_spotify.data[i]["najdene"] = najdene
                self.t_spotify.nastav(i, "youtube", najdene["nazov"] if najdene else "nenašiel som")
                self.t_spotify.nastav(i, "zhoda", f"{int(max(0, skore) * 100)} %" if najdene else "")
                if najdene and skore >= 0.6:
                    self.t_spotify.prepni(i)
                self.spotify_hladam -= 1
                if self.spotify_hladam <= 0:
                    self.l_spotify.configure(text=self.l_spotify.cget("text").replace(" · hľadám na YouTube…", "") +
                                             " · nízku zhodu skontroluj (dvojklik = otvoriť)")
        elif druh == "spotify_chyba":
            if sprava[1] == self.kolo:
                self.l_spotify.configure(text="Nepodarilo sa")
                self.oznam(sprava[2][:200], True)
        elif druh == "analyza":
            _, i, bpm, tonina, camelot = sprava
            if i < len(self.t_nastroje.data):
                self.t_nastroje.data[i].update({"bpm": bpm, "tonina": tonina, "camelot": camelot})
                for k, v in (("bpm", bpm), ("tonina", tonina), ("camelot", camelot), ("stav", "✓")):
                    self.t_nastroje.nastav(i, k, v)
        elif druh == "nastroj_stav":
            self.t_nastroje.nastav(sprava[1], "stav", sprava[2])
        elif druh == "nastroj_hotovo":
            self.oznam(sprava[1])
            self.ukaz_banner(sprava[1], "Otvoriť", lambda p=sprava[2]: self.otvor(p))
        elif druh == "nastroj_chyba":
            self.oznam(sprava[1][:200], True)
        elif druh == "kniznica_priebeh":
            if sprava[1] == self.kolo:
                self.l_kniznica.configure(text=f"Načítavam… {sprava[2]}")
        elif druh == "kniznica":
            if sprava[1] == self.kolo:
                self.kniznica = sprava[2]
                self.filtruj_kniznicu()
        elif druh == "aktualizacia":
            self.oznam(str(sprava[2])[:200], not sprava[1])

    # ================================================================== ostatné
    def otvor(self, cesta):
        if not os.path.exists(cesta):
            os.makedirs(cesta, exist_ok=True)
        if os.name == "nt":
            os.startfile(cesta)
        else:
            webbrowser.open(cesta)

    def obnov_rezim_text(self):
        self.tl_rezim.configure(text="☀ Svetlé" if self.nastavenia["tmavy"] else "☾ Tmavé")

    def prepni_tmavy(self):
        self.nastavenia["tmavy"] = not self.nastavenia["tmavy"]
        F.update(J.TMAVA if self.nastavenia["tmavy"] else J.SVETLA)
        self.styl()
        for widget, bg, fg in self.tk_prvky:
            try:
                widget.configure(bg=F[bg])
                if fg:
                    widget.configure(fg=F[fg])
                if isinstance(widget, tk.Frame) and int(widget.cget("highlightthickness")):
                    widget.configure(highlightbackground=F["pole_okraj"], highlightcolor=F["pole_okraj"])
            except tk.TclError:
                pass
        self.ukaz(self.aktivna)
        self.obnov_rezim_text()
        J.tmavy_titulok(self, self.nastavenia["tmavy"])
        self.uloz()

    def prepni_pismo(self):
        self.zvacsenie = 1.0 if self.zvacsenie > 1.0 else 1.25
        self.nastavenia["zvacsenie"] = self.zvacsenie
        for meno, zakladna in J.VELKOSTI.items():
            self.pisma[meno].configure(size=round(zakladna * self.zvacsenie))
        self.styl()
        self.uloz()

    def uloz(self):
        for k, var in getattr(self, "v", {}).items():
            self.nastavenia[k] = var.get()
        self.nastavenia["kanaly_zoznam"] = self.kanaly
        try:
            uloz_json(SUBOR_NASTAVENI, self.nastavenia)
        except OSError:
            log.exception("Nastavenia sa nepodarilo uložiť")

    def zavri(self):
        if any(u.get("stav") not in ("hotovo", "chyba", "zrusene") for u in self.ulohy.values()):
            if not messagebox.askyesno(NAZOV, "Ešte sa sťahuje. Naozaj zavrieť?"):
                return
            self.zrus.set()
        if self.state() == "normal":
            self.nastavenia["okno"] = f"{self.winfo_width()}x{self.winfo_height()}"
        self.uloz()
        self.destroy()


if __name__ == "__main__":
    J.nastav_zaznam()
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    Pro().mainloop()
