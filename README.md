# YouTube na MP3

[![Build](../../actions/workflows/build.yml/badge.svg)](../../actions/workflows/build.yml)

Jednoduchý program pre Windows, ktorý vyhľadá hudbu na YouTube, dovolí si ju vypočuť
a uloží ju na USB kľúč tak, aby ju zahralo autorádio.
Veľké tlačidlá, nič zbytočné, všetko na jednom mieste.

![Hlavné okno](obrazky/svetly.png)

## Čo vie

- **Hľadanie pesničiek aj celých albumov** – hľadá sa už počas písania (aj s preklepmi),
  alebo stačí vložiť odkaz z YouTube (aj bez `https://`).
- **Rozkliknutie albumu** – počet skladieb pri každom albume, po otvorení si vyberieš len tie, ktoré chceš.
- **Stránka interpreta** – klik na interpreta ukáže jeho albumy a pesničky; ← Späť funguje ako v prehliadači.
- **Pôvodné nahrávky, nie hudobné videá** – hľadá sa v YouTube Music (sekcie Songs a Albums),
  takže pesnička znie ako na albume, bez úvodov a scénok z videoklipov. Keď tam nič nie je,
  použije sa bežný YouTube a hudobné videá sú označené 🎬.
- **Pôvodná verzia k videu** – keď vložíš odkaz na hudobné video, program k nemu nájde tú istú
  pesničku v YouTube Music a vyberie ju. Video ostane pod ňou, keby si chcel jeho verziu.
- **Ukážka priamo v programe** – pauza, posúvanie, ← → o 10 sekúnd.
- **Formáty pre auto** – MP3, MP3 320 kbps, M4A, FLAC, WAV.
- **Rovnaká hlasitosť** všetkých pesničiek (ffmpeg `loudnorm`, −14 LUFS), netreba stále krútiť hlasitosťou.
- **Fronta** – kým sa sťahuje, dá sa hľadať ďalej. Sťahovanie sa dá kedykoľvek zrušiť.
- **Záložka Na kľúči** – čo už na kľúči je, vypočutie aj mazanie. Pri výsledkoch hľadania je napísané **„✓ už máš“**.
- **Voľné miesto** a odhad, koľko pesničiek sa ešte zmestí.
- **Naplniť kľúč** – zadáš veľkosť (napr. 2 GB) a interpretov; vyberie ich najlepšie pesničky, ktoré ešte nemáš,
  a zamieša ich, aby v aute nehral jeden interpret za druhým.
- **Mix na cestu** – na stránke interpreta jedným klikom vyberie jeho top 20 pesničiek.
- **Texty pesničiek** pri ukážke (lrclib.net), časovaný text sa zvýrazňuje s hudbou.
- **Ťahanie odkazu** z prehliadača rovno do okna; program si pamätá posledný kľúč alebo priečinok.
- **Kontrola kľúča** – nájde poškodené a neúplné súbory, prázdne súbory a pesničky bez obalu či názvu.
  **Opraviť problémy** doplní obal a značky podľa YouTube Music a poškodené súbory stiahne znova.
- **USB kľúč sa nájde sám**, dá sa aj bezpečne odobrať priamo z programu.
- Albumy idú do vlastného priečinka, skladby sú očíslované **01, 02…**, názvy sú bez diakritiky (staršie rádiá ju nevedia).
- **Čisté názvy** – preč „(Official Video)“, „[HD]“, „(Lyrics)“… Interpret, názov, album a číslo skladby
  sa zapíšu do súboru, takže ich rádio ukáže správne.
- **Obal na displeji v aute** – do MP3, M4A a FLAC sa vloží obrázok 500×500 (baseline JPEG, ID3v2.3).
- **Tmavý režim**, **väčšie písmo**, **história hľadania**, obrázky pesničiek a albumov.
- **Celá obrazovka** (F11) – pri veľkom okne sa ukáže **bočný panel**: detail pesničky s obalom,
  fronta, **obľúbení interpreti**, kľúč a história.
- **Automatická aktualizácia** – program sám zistí novú verziu v Releases, stiahne ju,
  overí SHA-256 a nainštaluje.
- **Bezpečné** – berie len odkazy z YouTube, nikdy neprepíše existujúci súbor, pred mazaním sa pýta.

![Veľké okno s bočným panelom](obrazky/velke-okno.png)

| Tmavý režim | Na kľúči |
|---|---|
| ![Tmavý režim](obrazky/tmavy.png) | ![Na kľúči](obrazky/na-kluci.png) |

## Stiahnuť hotový program

Najjednoduchšie: v **[Releases](../../releases/latest)** stiahni `YouTube-na-MP3-Instalator.exe` a spusti ho.
Python ani nič iné netreba.

Inštalátor sa zostavuje sám cez GitHub Actions ([`build.yml`](.github/workflows/build.yml)):
pri novom tagu `v…`, po kliknutí na **Actions → Build → Run workflow**
a automaticky každý pondelok, aby mal vždy najnovšie yt-dlp.

## Inštalácia zo zdrojového kódu

1. Nainštaluj [Python](https://www.python.org/downloads/) – pri inštalácii zaškrtni **„Add python.exe to PATH“**.
2. Spusti **`1 - Instaluj.bat`** – nainštaluje knižnice (yt-dlp, ffmpeg, deno, pygame, Pillow).
3. Spusti **`2 - Spusti.bat`** – pri každom štarte aktualizuje yt-dlp a otvorí program.

### Vlastná aplikácia s inštalátorom

**`3 - Vyrob aplikaciu.bat`** zabalí program cez PyInstaller a cez [Inno Setup](https://jrsoftware.org/isinfo.php)
vyrobí `YouTube na MP3 - Instalator.exe`. Ten sa dá skopírovať na iný počítač (Windows 10 / 11, 64-bit)
a nainštaluje sa ako normálny program – ponuka Štart, ikona na ploche, odinštalovanie v Nastaveniach.
Python na cieľovom počítači netreba.

Aby program nevyzeral pre antivírusy podozrivo, balí sa ako priečinok (`--onedir`), bez UPX kompresie,
s údajmi o autorovi a verzii (`verzia.txt`) a inštaluje sa bez práv administrátora.
Okno SmartScreen pri prvom spustení môže aj tak vyskočiť (program nie je digitálne podpísaný) –
stačí **Ďalšie informácie → Spustiť aj tak**.

> Keď YouTube niečo zmení a sťahovanie prestane fungovať, stačí znova spustiť `3 - Vyrob aplikaciu.bat`
> (stiahne najnovšie yt-dlp).

## Klávesové skratky

| Skratka | Čo urobí |
|---|---|
| `Ctrl+F` | písať do vyhľadávania |
| `Enter` | hľadať / vybrať riadok |
| `↑` `↓` | pohyb v zozname |
| `Medzerník` | vypočuť / zastaviť ukážku |
| `←` `→` | ukážka o 10 s späť / dopredu |
| `Ctrl+Enter` | stiahnuť (na záložke Na kľúči zmazať) |
| `Ctrl+A` | vybrať všetko |
| `Esc` | zastaviť ukážku / zrušiť výber / späť |
| `Backspace` | späť z albumu / interpreta |
| dvojklik | otvoriť album |
| `Ctrl+1` / `2` / `3` | Pesničky / Albumy / Na kľúči |
| `Ctrl+D` | tmavý režim |
| `Ctrl +` / `Ctrl −` | väčšie / menšie písmo |
| `F11` | celá obrazovka |
| `F1` | zoznam skratiek |
| `Ctrl+Shift+R` | rozšírený režim |

## Rozšírený režim

Skryté okno (`Ctrl+Shift+R`) na pomoc na diaľku:

- **Nastavenia** – zjednotenie hlasitosti a jej cieľ, diakritika v názvoch, číslovanie albumov,
  názov priečinka na kľúči, počet výsledkov hľadania, čisté názvy, obal, kontrola aktualizácií.
- **Diagnostika** – verzie súčastí, kľúč, voľné miesto; tlačidlo **Kopírovať diagnostiku**.
- **Test YouTube** a **Aktualizovať yt-dlp**.
- **Záznam** – chyby aj s detailmi sa zapisujú do `%APPDATA%\YouTubeNaMP3\zaznam.txt`.

![Rozšírený režim](obrazky/rozsirene.png)

## Ako to funguje

| Časť | Na čo |
|---|---|
| `tkinter` + `ttk` | okno v štýle Windows 10, svetlé aj tmavé |
| [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) + `deno` | vyhľadávanie a sťahovanie z YouTube |
| `ffmpeg` (`imageio-ffmpeg`) | prevod formátov, rovnaká hlasitosť, ukážka |
| `pygame-ce` | prehrávač ukážky |
| `Pillow` | obrázky v zozname |
| vlákna + `queue` | pomalé veci bežia bokom, okno nezamrzne |

Všetko je v jednom súbore [`youtube_na_mp3.pyw`](youtube_na_mp3.pyw), s komentármi po slovensky.

## Bezpečnosť

Pripnuté verzie knižníc, SHA-256 pri každom vydaní, aktualizácie len z tohto repozitára s overením.
Podrobnosti a návod na overenie inštalátora: **[BEZPECNOST.md](BEZPECNOST.md)**.
Pravidlá podpisovania a ochrana súkromia: **[CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md)**.

## Upozornenie

Program je na súkromné použitie. Sťahuj len to, na čo máš právo – podmienky YouTube sťahovanie
bez ich súhlasu nepovoľujú a väčšina hudby je chránená autorským právom.

## Licencia

[GPL-3.0](LICENSE) © 2026 Šimon Brtáň

## YouTube na MP3 Pro

Samostatná appka s viac funkciami (inštalátor `YouTube-na-MP3-Pro-Instalator.exe` v Releases):

- **Stiahnuť** – odkaz z YouTube, SoundCloudu, Bandcampu, Vimea… aj celé playlisty a kanály; zvuk
  (MP3, M4A, OPUS, FLAC, WAV, WAV 48 kHz/24 bit pre Cubase) alebo video MP4 s titulkami; len úsek od–do;
  rozdelenie videa podľa kapitol; vystrihnutie nehudobných častí (SponsorBlock); šablóna názvu.
- **Kanály** – sledovanie kanálov a playlistov, nové videá pri spustení.
- **Spotify** – verejný playlist/album zo Spotify sa nájde na YouTube Music a stiahne.
- **Nástroje** – BPM a tónina (aj Camelot) a zápis do značiek; strih, fade, rovnaká hlasitosť, prevod;
  rozdelenie na stopy cez [Demucs](https://github.com/facebookresearch/demucs) (`pip install demucs`).
- **Knižnica** – úprava značiek, hromadné premenovanie, hľadanie duplikátov.
- **História**, sledovanie schránky, limit rýchlosti, prihlásenie cez prehliadač (vekové obmedzenie).

Spustenie zo zdrojákov: `5 - Spusti Pro.bat`, zostavenie: `4 - Vyrob Pro.bat`.
