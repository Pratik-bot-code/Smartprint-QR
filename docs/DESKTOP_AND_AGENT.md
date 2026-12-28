# Windows Desktop App & Print Agent Guide

## 1. Running from Source (Python 3.12 `.venv`)

Install the Windows Desktop & Print Agent dependencies into `.venv`:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
```

### Launch SmartPrint QR Desktop (GUI)
```powershell
.\.venv\Scripts\python.exe -m desktop_app.main
```

### Run Windows Print Agent (Background/CLI)
```powershell
# 1. List installed Windows printers & capabilities
.\.venv\Scripts\python.exe -m print_agent.agent --list-printers

# 2. Save credentials (encrypted with Windows DPAPI in %LOCALAPPDATA%\SmartPrintQR)
.\.venv\Scripts\python.exe -m print_agent.agent --configure --server-url "https://print.yourdomain.com" --device-id "<DEVICE_ID>" --token "<TOKEN>"

# 3. Start polling & automatic printing
.\.venv\Scripts\python.exe -m print_agent.agent --run
```

## 2. Building Standalone Windows Executables (PyInstaller)

### Build Desktop App (`SmartPrintQRDesktop.exe`)
```powershell
cd desktop_app
..\.venv\Scripts\pyinstaller.exe --clean --noconfirm build_desktop.spec
# Output: desktop_app\dist\SmartPrintQRDesktop.exe
```

### Build Print Agent (`SmartPrintQRAgent.exe`)
```powershell
cd print_agent
..\.venv\Scripts\pyinstaller.exe --clean --noconfirm build_agent.spec
# Output: print_agent\dist\SmartPrintQRAgent.exe
```

## 3. Windows Startup Integration
Run PowerShell as Administrator or current user to auto-start the Print Agent on Windows logon:
```powershell
powershell -ExecutionPolicy Bypass -File .\print_agent\install_startup.ps1 -ExecutablePath ".\print_agent\dist\SmartPrintQRAgent.exe"
```

## 4. Troubleshooting Printer Issues
- **Printer shows Offline:** Check USB/network cable and Windows *Printers & Scanners* queue, then click **Rescan Windows Printers & Sync** in Desktop App.
- **Job stuck in "Needs Verification":** This happens when Windows accepted the job into the spooler or the connection dropped mid-print. Physically check the printer output tray, then go to **Dashboard → Printers & Agent** and click either **Printed OK** or **Not Printed → Retry** to prevent duplicate pages.
- **Logs location:** `%LOCALAPPDATA%\SmartPrintQR\smartprint_agent.log` and `smartprint_desktop.log`.
