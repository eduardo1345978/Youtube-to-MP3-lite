# Bezpečnosť

## Čo program robí, aby bol bezpečný

- **Otvorený kód.** Všetko je v [`youtube_na_mp3.pyw`](youtube_na_mp3.pyw). Inštalátor v Releases zostavuje
  GitHub Actions priamo z tohto kódu ([`build.yml`](.github/workflows/build.yml)), nikto ho neskladá ručne.
- **Pripnuté verzie knižníc** ([`requirements.txt`](requirements.txt)). Výnimkou je `yt-dlp`, ktoré sa kvôli
  zmenám na YouTube inštaluje vždy najnovšie.
- **Kontrolný súčet SHA-256** je pri každom vydaní (súbor `.sha256` aj v popise vydania).
- **Automatická aktualizácia** sťahuje len z `https://github.com/eduardo1345978/Youtube-to-MP3-lite/releases/download/…`.
  Pred spustením overí SHA-256. Ak nesedí, súbor zmaže a nič nenainštaluje.
- Berie len odkazy z YouTube, nikdy neprepíše existujúci súbor, pred mazaním sa pýta
  a inštaluje sa bez práv administrátora.
- Stiahnuté pesničky prechádzajú cez ffmpeg, takže v nich ostane len zvuk a názov.
- Nikam neposiela žiadne údaje okrem požiadaviek na YouTube a GitHub (kontrola novej verzie,
  dá sa vypnúť v rozšírenom režime). Záznam chýb ostáva na počítači.

## Ako overiť stiahnutý inštalátor

V PowerShelli:

```powershell
Get-FileHash .\YouTube-na-MP3-Instalator.exe -Algorithm SHA256
```

Výsledok musí byť rovnaký ako SHA-256 v popise vydania na GitHube.

## Pre správcu repozitára

### Zapni dvojfaktorové overenie (2FA) – najdôležitejšie

Keby sa niekto dostal k GitHub účtu, mohol by vymeniť inštalátor v Releases a program by ho
ponúkol ako aktualizáciu (SHA-256 by bol tiež jeho). 2FA tomu zabráni.

1. GitHub → klik na profilovku → **Settings** → **Password and authentication**.
2. **Enable two-factor authentication**.
3. Vyber **Authenticator app** (napr. Google Authenticator, Microsoft Authenticator alebo Aegis
   na Androide) a naskenuj QR kód.
4. **Ulož si záložné kódy** (recovery codes) – napr. vytlač, alebo do správcu hesiel.
   Bez nich sa pri strate mobilu do účtu nedostaneš.
5. Odporúčané navyše: **Passkeys** na tej istej stránke – prihlásenie odtlačkom prsta/PIN-om.

### Digitálny podpis (preč s varovaním SmartScreen)

Nepodpísaný `.exe` Windows označí „neznámy vydavateľ“. Pre open-source projekty sa dá podpis
získať zadarmo cez **[SignPath Foundation](https://signpath.org/)**:

1. Prečítaj si podmienky na signpath.org (projekt musí byť open source s OSI licenciou – GPL-3.0 je OK –
   a mať verejný build, čo GitHub Actions spĺňa).
2. Pošli žiadosť cez ich formulár pre open-source projekty.
3. Po schválení pridajú do `build.yml` krok, ktorý pošle `.exe` na podpis a vráti podpísaný.

Platená alternatíva: **Azure Trusted Signing** (Microsoft, mesačný poplatok).
Podpis neodstráni SmartScreen hneď – Windows potrebuje, aby si program „vybudoval reputáciu“
(dosť ľudí ho stiahne bez problémov). Pomôže to ale výrazne.

### Ďalšie odporúčania

- **Settings → Branches → Add rule** pre `main`: zakáž mazanie vetvy a force-push.
- **Settings → Actions → General**: *Workflow permissions* nechaj na „Read repository contents“;
  zápis do Releases má `build.yml` povolený len pre seba (`permissions: contents: write`).
- **Dependabot** (Settings → Code security): upozorní, keď má niektorá pripnutá knižnica bezpečnostnú chybu.
