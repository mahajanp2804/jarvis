# Making Jarvis work on Windows

**Status: Jarvis doesn't run on Windows yet, and nothing has been tested
there.** This page is the path for anyone who wants to add Windows support:
how the code is split, what to build in which order, what to use on Windows
for each Mac feature, and how to tell when it's done. Today, on Windows,
every feature stops with "… isn't implemented on Windows" and a pointer to
this page, rather than crashing.

Jarvis has no licence yet, so please **open an issue on GitHub before you
start a port**, to agree how the work can be contributed.

## How the code is split

* **The shared core** imports nothing from macOS: the agent loop, planner,
  dispatcher, policy, config, memory, audit log, date parsing, tool logic,
  n8n, weather and the phone endpoint. A few POSIX habits remain in it; they're
  listed under [Mac-only code outside the adapter](#mac-only-code-outside-the-adapter).
* **Everything that touches the operating system** goes through a
  `PlatformAdapter` (`src/jarvis/platforms/base.py`). `get_platform()` in
  `platforms/__init__.py` picks one from `sys.platform`. The macOS adapter is
  `platforms/macos*.py`. The Windows adapter, `platforms/windows.py`, is a
  placeholder.
* **Each feature can be built on its own.** The base class answers every
  method with `UnsupportedPlatformError` ("Reminders aren't available on
  Windows"), and tools ask the platform for an app only when they run. So a
  port can implement one method at a time, and the rest of Jarvis keeps
  working.
* **The boundary holds in practice.** CI runs the tests on Linux, where there
  is no adapter at all: 1,006 pass, and the 65 macOS-only ones are skipped
  (December 2026, `.github/workflows/ci.yml`).

## Set up a Windows development machine

* Windows 11 on x64. Windows 10 22H2 should work too, but it's out of
  mainstream support. On ARM64, the speech library (`pywhispercpp`) has no
  prebuilt wheels and must be built from source.
* Python 3.11 or newer from python.org, matching the CPU.
* Git, and for the local AI: Visual Studio Build Tools (the C++ workload)
  and CMake, because PyPI has only the source package of
  `llama-cpp-python` (see milestone W4 for a way around this).

```powershell
git clone https://github.com/mahajanp2804/jarvis.git
cd jarvis
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
```

Expect the test run to fail today: `runtime/lifecycle.py` imports `fcntl`,
which doesn't exist on Windows. Fixing that is the first milestone.

## The path, in order

Each milestone ends with its tests passing on GitHub Actions'
`windows-latest`, plus a check on a real PC where CI can't help (shortcuts,
dialogs, the microphone). Effort is a rough guess for one developer.

| # | Milestone | What to build | Done when | Effort |
|---|---|---|---|---|
| W0 | **The core runs** | Import `fcntl` only on POSIX; a `windows-latest` CI job like the Linux one (`pip install -e ".[dev]"`, `pytest`); skip macOS-only tests the way Linux does; Windows defaults in `config.py` (below) | The core tests pass on Windows CI | 1–2 days |
| W1 | **Apps, files, websites** | `AppControlAdapter`, `open_path`, `open_url`, `move_to_trash`, `find_by_name`, `process_stats` | `apps.*` open and quit Notepad on CI; file tests pass | 3–5 days |
| W2 | **Terminal and projects** | Process groups and job objects, `.exe`/`.cmd` lookup, `Scripts\python.exe` for virtual environments, `open_terminal` | Terminal and project tests pass on CI | 3–5 days |
| W3 | **Background service** | Event loop, global shortcut, dialogs, start at sign-in, control channel, single instance, shutdown | Headless service tests pass on CI; shortcut and dialogs checked on a real PC | 1–2 weeks |
| W4 | **Local AI, voice, screen** | The model on Windows, `speech_output`, the voice worker, `capture_screen`, `recognize_text` | Real-model tests pass on a PC; OCR and speech tests on CI; microphone checked on a real PC | 1 week |
| W5 | **Everyday commands** | `system_controls`, `music`, `play_alert`; a decision on Shortcuts | `system.*`, `music.*` and `timers.*` tests pass on CI | 3–5 days |
| W6 | **Personal data** | `secrets`, then `calendar`, `contacts`, `mail`, `reminders`, `notes` (see the options below); `messages` probably stays unsupported | Each app's tests pass against fakes; one real account checked by hand | 2–3 weeks |
| W7 | **iPhone, n8n, browser** | Certificates without `/usr/bin/openssl`, `jarvis browser login` without `open`, firewall notes | `jarvis remote test` passes on a PC; an iPhone checked by hand | 3–5 days |
| W8 | **Install and docs** | `scripts/setup_windows.ps1`, install and uninstall, a Windows quick start in the README, Windows notes in `docs/YOUR_DATA.md` | A fresh PC goes from clone to a working shortcut by following the README | 2–3 days |

Until a feature exists, leave its tools out of the Windows defaults for
`[policy] enabled_tools`, so the model isn't offered tools that can only
fail.

## What to use on Windows

Each row is a `PlatformAdapter` method (or a group of them), what macOS does
today, and a suggested Windows approach. These are suggestions: none of them
has been tried in Jarvis yet.

### Apps, files and terminal (W1, W2)

| Feature | macOS today | Windows |
|---|---|---|
| Config, logs, models | `~/Library/Application Support/Jarvis`, `~/Library/Logs/Jarvis` | `%APPDATA%\Jarvis`, `%LOCALAPPDATA%\Jarvis\Logs`, `%LOCALAPPDATA%\Jarvis\models`: **already in `paths.py`** |
| Finding apps | Scan `.app` bundles, read `Info.plist` | Start Menu shortcuts (`.lnk` in `%ProgramData%` and `%APPDATA%\Microsoft\Windows\Start Menu\Programs`); Store apps with `Get-StartApps` |
| Opening an app | `/usr/bin/open -a` | `ShellExecuteW` or `os.startfile` on the shortcut; `explorer.exe shell:AppsFolder\<AppUserModelID>` for Store apps. Never `shell=True` |
| Is it running | `NSRunningApplication` | `psutil`, matched by executable path |
| Quitting | `NSRunningApplication.terminate()` (the app can ask to save) | Post `WM_CLOSE` to its windows. `TerminateProcess` only as a separate, always-confirmed action |
| `process_stats` | `proc_pid_rusage` | `psutil` (or `GetProcessMemoryInfo`) |
| `open_path`, `open_url` | `/usr/bin/open [-a app]` | `os.startfile`; `ShellExecuteW` with the browser's path for a named browser |
| `move_to_trash` | `NSFileManager.trashItemAtURL` | `IFileOperation` with `FOF_ALLOWUNDO` (the Recycle Bin), or the `send2trash` package |
| `find_by_name` | Spotlight (`mdfind`) | Windows Search (`SystemIndex`), or the time-limited scan that already exists as a fallback |
| `open_terminal` | Terminal.app | Windows Terminal: `wt.exe -d <folder>` |
| Terminal commands | Process groups, `killpg` | `CREATE_NEW_PROCESS_GROUP`, `CTRL_BREAK_EVENT`, then `TerminateProcess`; a job object so child processes end with Jarvis |
| Screen (W4) | `screencapture` and Apple Vision | `Windows.Graphics.Capture` and `Windows.Media.Ocr` (both on-device) |

### Background service (W3)

| Feature | macOS today | Windows |
|---|---|---|
| `event_loop` | AppKit run loop | A Win32 message loop on the main thread; `call_soon` through `PostThreadMessage`. Headless mode already uses the portable `QueueEventLoop`, so `jarvis daemon --headless` is the first target |
| `hotkey_listener` | Carbon `RegisterEventHotKey` | `RegisterHotKey` (needs no special permission); `WM_HOTKEY` in the message loop |
| `user_interface` | `NSAlert` dialogs | `MessageBoxW` for questions; a small Win32 or Tk window for typing a request or editing a transcript |
| `service_manager` | A launchd Launch Agent | A Task Scheduler task that runs at sign-in for the current user. Not a Windows Service: services run in session 0 and can't show dialogs or get shortcuts |
| Control channel | Unix socket, `0600`, peer uid check | A named pipe with an access list for the current user only |
| Single instance | `flock` | A named mutex (`CreateMutexW`) |
| Shutdown | SIGTERM through `SignalBridge` | `WM_CLOSE` / `WM_ENDSESSION` to a hidden window; `SetConsoleCtrlHandler` in a console |

### Local AI and voice (W4)

| Feature | macOS today | Windows |
|---|---|---|
| The model | `llama-cpp-python` built with Metal | Build `llama-cpp-python` (CPU; CUDA or Vulkan optional). Or skip the build: run llama.cpp's own prebuilt `llama-server` for Windows and set `[ai] backend = "server"`, which already works |
| Voice worker | `sounddevice` + `pywhispercpp` | The same code: both publish Windows x64 wheels |
| `speech_output` | `/usr/bin/say`, text on stdin | SAPI (`SpVoice`) or WinRT `Windows.Media.SpeechSynthesis`, with the same non-blocking `speak`/`stop` |
| Terminal push-to-talk | `select()` on stdin | `msvcrt.kbhit()` polling |
| Voice benchmark | `say` and `afconvert` make the test audio | SAPI writing a 16 kHz mono WAV |
| Microphone permission | macOS asks per program | Settings > Privacy & security > Microphone > "Let desktop apps access your microphone" |

### Everyday commands (W5)

| Feature | macOS today | Windows |
|---|---|---|
| Volume and mute | AppleScript Standard Additions | Core Audio `IAudioEndpointVolume` (for example with `pycaw`) |
| Battery, dark mode | `pmset -g batt`; `defaults read -g AppleInterfaceStyle` | `GetSystemPowerStatus`; the registry value `AppsUseLightTheme` |
| Display sleep | `pmset displaysleepnow` | `SendMessage(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)` |
| Wi-Fi on/off | `networksetup` | `netsh interface set interface` needs administrator rights, so it's probably best left unsupported |
| `music` | Music.app through AppleScript | Media keys with `SendInput` for play, pause and skip; what's playing from WinRT `GlobalSystemMediaTransportControlsSessionManager`. There's no general playlist API |
| `play_alert` | `afplay` with a sound from `/System/Library/Sounds` | `winsound.PlaySound` with a Windows sound; the `[timers] sound` default (`Glass`) needs a Windows value |
| Shortcuts | The Shortcuts app | No direct equivalent. Leave `shortcuts.*` out, or run Power Automate Desktop flows if that proves reliable |
| Weather, timers | Portable already | Nothing to do |

### Personal data (W6)

The Mac apps share one approach: fixed scripts, with names and text passed
as arguments. Windows has no single equivalent, so each app needs a choice.
Classic Outlook (the desktop app) can be driven over COM, works offline, and
covers calendar, contacts, mail and tasks. The new Outlook for Windows has no
COM support. Microsoft Graph works with any Microsoft account, but it needs an
app registration and a sign-in, and the requests go to Microsoft's servers, so
make it opt-in and say so in `docs/YOUR_DATA.md`.

| Feature | macOS today | Windows options |
|---|---|---|
| `secrets` | The Keychain, through `/usr/bin/security -i` (values on stdin) | Windows Credential Manager (`CredWriteW`/`CredReadW` through `ctypes`, or the `keyring` package). Never on a command line |
| `calendar` | Calendar.app | Classic Outlook over COM (`Outlook.Application`, the calendar folder), or Graph `calendarView` |
| `contacts` | Contacts.app; relations from your own card | Outlook contacts over COM, or Graph contacts. Both have spouse, manager, assistant and children fields that can stand in for "related names" |
| `mail` | Mail.app | Outlook over COM (`CreateItem`, then `Display` for a draft or `Send`), or a `mailto:` link for drafts in any mail app |
| `reminders` | Reminders.app | Outlook tasks over COM, or Microsoft To Do through Graph |
| `notes` | Notes.app | OneNote through Graph, or simply a folder of text files, which is offline and the easiest |
| `messages` | Messages.app (iMessage, SMS through the iPhone) | No iMessage on Windows, and Phone Link has no public API. Leave `messages.*` out, or send through an n8n workflow (Telegram, WhatsApp Business, an SMS service) |

COM needs `pywin32` or `comtypes`, installed only on Windows with an
environment marker: `"pywin32>=…; sys_platform == 'win32'"`.

### iPhone, n8n and browser (W7)

| Feature | macOS today | Windows |
|---|---|---|
| n8n | Portable (`urllib`) | Nothing to do |
| Phone endpoint | Portable (`http.server`, `ssl`) | Windows Firewall asks the first time Jarvis listens; document the answer |
| `jarvis remote cert` | `/usr/bin/openssl` | Windows has no openssl by default: build the certificates with the `cryptography` package instead, which also works on macOS. Send `Jarvis.cer` to the iPhone by email or a cloud drive, since there's no AirDrop |
| Browser tools | Playwright with an installed Chrome | The same code; Edge is preinstalled (`channel="msedge"`) |
| `jarvis browser login` | `open -n -a <app> --args …`; checks for Chrome's `SingletonLock` | Start the browser's `.exe` directly with the same flags. Chrome's lock file has another name on Windows: check it on a real PC |

## Mac-only code outside the adapter

Found by searching the source (December 2026). Each needs a Windows branch:

| Where | What assumes macOS or POSIX | Windows replacement |
|---|---|---|
| `runtime/lifecycle.py` | `import fcntl` at load, `flock`; `os.getuid()` in the socket path | Import lazily; a named mutex; a per-user pipe name |
| `runtime/control.py` | Unix socket and peer uid check | A named pipe with a current-user access list |
| `runtime/event_loop.py` | `signal.set_wakeup_fd`, SIGTERM | The console control handler and window messages above |
| `tools/terminal.py` | `start_new_session=True`, `os.killpg` | Process groups and job objects |
| `tools/projects.py` | `.venv/bin/python` | `.venv\Scripts\python.exe` |
| `voice_cli.py` | `select()` on stdin | `msvcrt.kbhit()` |
| `browser_cli.py` | `/usr/bin/open`, `SingletonLock` | See W7 |
| `runtime/remote_tls.py` | `/usr/bin/openssl` | The `cryptography` package |
| `voice/benchmark.py` | `/usr/bin/say`, `/usr/bin/afconvert` | SAPI to WAV |
| `config.py` | `terminal.search_path` (`/opt/homebrew/bin`…), `files.blocked_paths` (`~/Library`), `timers.sound` (`Glass`) | Per-OS defaults: block `%APPDATA%`, `%LOCALAPPDATA%` and `C:\Windows`; compare paths case-insensitively |
| `service_cli.py` | `PATH` for the launchd job | The Task Scheduler action's environment |
| Logs, memory, prompt cache, browser profile, undo lists | Owner-only modes `0600`/`0700`, which Windows ignores | Rely on the per-user `%APPDATA%` and `%LOCALAPPDATA%` permissions, and check them in `jarvis doctor` |

## Rules that must hold on Windows too

A port changes how Jarvis reaches the system, not what it's allowed to do:

* **No shell.** Run programs with argument lists, never `shell=True`. Never
  build a PowerShell or COM script out of user text. Pass names and text as
  arguments or on stdin, the way the AppleScripts take `argv`.
* **Secrets never appear on a command line, in a log or in a file.** Tokens
  go to Credential Manager.
* **Confirmations stay as they are.** Cancel is the default; sending a text or
  an email always asks; headless and unattended runs deny or ask on the
  phone; approvals are never stored.
* **The path sandbox stays strict.** Resolve symlinks and junctions, compare
  case-insensitively, and block app data folders by default.
* **Local by default.** Any online backend (such as Microsoft Graph) is
  opt-in and documented, like weather and n8n.

## Definition of done

1. All tests pass on GitHub Actions' `windows-latest`.
2. Windows integration tests exist (read-only app discovery; opt-in opening
   and quitting of Notepad) and pass on a real PC.
3. `jarvis doctor` reports Windows checks.
4. The README lists the Windows versions it was tested on. Until then, the
   README says Windows isn't supported.

## Contributing a port

* Open an issue first (there's no licence yet).
* One milestone per pull request, in small commits, with tests in each.
* Run `jarvis eval` after anything that changes the tools the model sees,
  and compare with the score in `docs/BENCHMARKS.md`.
