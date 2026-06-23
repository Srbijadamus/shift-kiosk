content = open('C:/ShiftKiosk/deploy/Deploy-Application.ps1', encoding='utf-8').read()

# Add Test-Tkinter function before Find-Python
old = 'function Find-Python {'
new = '''function Test-Tkinter {
    param()
    try {  = &  -c "import tkinter" 2>&1; return (1 -eq 0) } catch { return False }
}
function Find-Python {'''

print('Found:', old in content)
content = content.replace(old, new, 1)

# Fix search order - user path first
old2 = '''     = @(
        "C:\\\\Program Files\\\\Python312\\\\python.exe",
        "C:\\\\Program Files (x86)\\\\Python312\\\\python.exe",
        "C:\Users\S69307\AppData\Local\\\\Programs\\\\Python\\\\Python312\\\\python.exe"
    )
    foreach ( in ) { if (Test-Path ) { return  } }'''
new2 = '''     = @(
        "C:\Users\S69307\AppData\Local\\Programs\\Python\\Python312\\python.exe",
        "C:\\Program Files\\Python312\\python.exe",
        "C:\\Program Files (x86)\\Python312\\python.exe"
    )
    foreach ( in ) { if ((Test-Path ) -and (Test-Tkinter )) { return  } }'''
print('Found2:', old2 in content)
content = content.replace(old2, new2)

open('C:/ShiftKiosk/deploy/Deploy-Application.ps1', 'w', encoding='utf-8').write(content)
print('OK')
