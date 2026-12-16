[Setup]
AppId=org.rec.cntrl
AppName=CNTRL
AppVersion={#CNTRLVersion}
DefaultDirName={localappdata}\Programs\CNTRL
DefaultGroupName=CNTRL
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#CNTRLBundle}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\CNTRL"; Filename: "{app}\CNTRL.exe"
