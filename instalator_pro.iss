; Inno Setup – vyrobí normálny inštalátor (ako majú bežné programy):
; ponuka Štart, ikona na ploche, odinštalovanie cez Nastavenia -> Aplikácie.
#define Nazov "YouTube na MP3 Pro"
#ifndef Verzia
  #define Verzia "1.0.0"
#endif

[Setup]
AppId={{B4E7A1C9-2F6D-4B83-A5E0-7C19D3F6B2A4}
AppName={#Nazov}
AppVersion={#Verzia}
AppVerName={#Nazov} {#Verzia}
AppPublisher=Šimon Brtáň
VersionInfoVersion={#Verzia}
VersionInfoDescription={#Nazov} – inštalátor
; inštalácia len pre aktuálneho používateľa = netreba administrátora (žiadne strašidelné okno UAC)
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Nazov}
DisableProgramGroupPage=yes
SetupIconFile=ikona_pro.ico
UninstallDisplayIcon={app}\{#Nazov}.exe
OutputDir=.
OutputBaseFilename={#Nazov} - Instalator
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; pri aktualizácii zavrie bežiaci program, aby sa dal prepísať
CloseApplications=force
RestartApplications=no

[Languages]
Name: "sk"; MessagesFile: "compiler:Languages\Slovak.isl"

[Tasks]
Name: "plocha"; Description: "Ikona na ploche"; Flags: checkedonce

[Files]
Source: "dist\{#Nazov}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Nazov}"; Filename: "{app}\{#Nazov}.exe"
Name: "{autodesktop}\{#Nazov}"; Filename: "{app}\{#Nazov}.exe"; Tasks: plocha

[Run]
Filename: "{app}\{#Nazov}.exe"; Description: "Spustiť {#Nazov}"; Flags: nowait postinstall
