; Word add-in COM registration for the current user (64-bit and 32-bit Word). Included by LitManager.iss.
; Same keys as word\install.ps1. Removed again on uninstall.
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}"; ValueType: string; ValueData: "LitManager.Word.Connect"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueData: "mscoree.dll"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "ThreadingModel"; ValueData: "Both"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Connect"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Connect"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\ProgId"; ValueType: string; ValueData: "LitManager.WordAddin"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\Implemented Categories\{{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}"; ValueType: none
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}"; ValueType: string; ValueData: "LitManager.Word.Pane"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueData: "mscoree.dll"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "ThreadingModel"; ValueData: "Both"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Pane"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Pane"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\ProgId"; ValueType: string; ValueData: "LitManager.WordPane"
Root: HKCU; Subkey: "Software\Classes\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\Implemented Categories\{{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}"; ValueType: none
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}"; ValueType: string; ValueData: "LitManager.Word.Connect"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueData: "mscoree.dll"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "ThreadingModel"; ValueData: "Both"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Connect"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Connect"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\ProgId"; ValueType: string; ValueData: "LitManager.WordAddin"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}\Implemented Categories\{{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}"; ValueType: none
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}"; ValueType: string; ValueData: "LitManager.Word.Pane"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueData: "mscoree.dll"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "ThreadingModel"; ValueData: "Both"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Pane"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Class"; ValueData: "LitManager.Word.Pane"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "Assembly"; ValueData: "{#AddinAssembly}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "RuntimeVersion"; ValueData: "v4.0.30319"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\InprocServer32\1.0.0.0"; ValueType: string; ValueName: "CodeBase"; ValueData: "{code:AddinCodeBase}"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\ProgId"; ValueType: string; ValueData: "LitManager.WordPane"
Root: HKCU; Subkey: "Software\Classes\Wow6432Node\CLSID\{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}\Implemented Categories\{{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}"; ValueType: none
Root: HKCU; Subkey: "Software\Classes\LitManager.WordAddin"; ValueType: string; ValueData: "LitManager.Word.Connect"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\LitManager.WordAddin\CLSID"; ValueType: string; ValueData: "{{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}"
Root: HKCU; Subkey: "Software\Classes\LitManager.WordPane"; ValueType: string; ValueData: "LitManager.Word.Pane"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\LitManager.WordPane\CLSID"; ValueType: string; ValueData: "{{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}"

