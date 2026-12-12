; Hana Editor 安装程序（Inno Setup 6）
; 由 build.ps1 调用：ISCC.exe HanaEditor.iss

#define AppName "Hana Editor"
#define AppVersion "1.1"
#define AppExe "HanaEditor.exe"

[Setup]
AppId={{6F3B2A71-4C8E-4D19-9B2E-5A7C1E0D8F42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 默认只为当前用户安装，不需要管理员权限；也可以在对话框中选择为所有用户安装
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=HanaEditor-Setup-{#AppVersion}
SetupIconFile=..\hana.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ShowLanguageDialog=yes
LanguageDetectionMethod=uilanguage
ChangesAssociations=yes
CloseApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
chinesesimp.DiffShortcut=Hana 文件对比
chinesesimp.TaskContext=在资源管理器右键菜单中添加「用 Hana Editor 打开」
chinesesimp.TaskSendTo=添加到「发送到」菜单（选中两个文件发送到「Hana 文件对比」即可对比）
chinesesimp.TaskGroupIntegration=与资源管理器集成:
chinesesimp.ContextLabel=用 Hana Editor 打开
japanese.DiffShortcut=Hana ファイル比較
japanese.TaskContext=エクスプローラーの右クリックメニューに「Hana Editor で開く」を追加
japanese.TaskSendTo=「送る」メニューに追加（2 つのファイルを「Hana ファイル比較」に送ると比較できます）
japanese.TaskGroupIntegration=エクスプローラーとの統合:
japanese.ContextLabel=Hana Editor で開く
english.DiffShortcut=Hana File Compare
english.TaskContext=Add "Open with Hana Editor" to the Explorer context menu
english.TaskSendTo=Add to the "Send to" menu (send two files to "Hana File Compare" to compare them)
english.TaskGroupIntegration=Explorer integration:
english.ContextLabel=Open with Hana Editor

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "contextmenu"; Description: "{cm:TaskContext}"; GroupDescription: "{cm:TaskGroupIntegration}"
Name: "sendto"; Description: "{cm:TaskSendTo}"; GroupDescription: "{cm:TaskGroupIntegration}"

[Files]
Source: "..\dist\HanaEditor\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "HanaEditor.TextEditor"
Name: "{autoprograms}\{cm:DiffShortcut}"; Filename: "{app}\{#AppExe}"; Parameters: "--diff"; AppUserModelID: "HanaEditor.TextEditor"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "HanaEditor.TextEditor"
Name: "{usersendto}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: sendto
Name: "{usersendto}\{cm:DiffShortcut}"; Filename: "{app}\{#AppExe}"; Parameters: "--diff"; Tasks: sendto

[Registry]
; 所有文件的右键菜单
Root: HKA; Subkey: "Software\Classes\*\shell\HanaEditor"; ValueType: string; ValueName: ""; ValueData: "{cm:ContextLabel}"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\*\shell\HanaEditor"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#AppExe}"",0"; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\*\shell\HanaEditor\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: contextmenu
; 出现在「打开方式」列表中
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppName}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".txt"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".log"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".csv"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".md"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".ini"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".json"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".xml"; ValueData: ""

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
